"""
DataMart wallet -> automatic out-of-stock.

Every few minutes the wallet balance is read from DataMart (GET /balance). A
bundle is "in stock" only while the wallet can cover its selling price (the
`prices.price` figure, the one customers pay) plus a small safety buffer.
Bundles the wallet can't cover show as out of stock and can't be ordered, on
every channel, until a later check sees a bigger balance (top-up).

Failure policy: if DataMart can't be reached, or the last good reading is older
than STALE_AFTER_SECONDS, stock gating switches OFF (everything sells as
normal). A DataMart outage must never shut the whole shop on its own; the
failure is logged and shown on the DashXera panel instead.

Tables (see 20261017_datamart_wallet.sql):
    datamart_wallet      one row (id=1): latest balance + check metadata
    datamart_wallet_log  one row each time the balance changes
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional

import requests
from services.evosdata.lane_prices import all_price_rows

logger = logging.getLogger("datamart_stock")

DATAMART_BASE = "https://api.datamartgh.shop/api/developer"

POLL_SECONDS = max(60, int(os.getenv("DATAMART_BALANCE_POLL_SECONDS", "300")))
BUFFER_GHS = float(os.getenv("DATAMART_STOCK_BUFFER_GHS", "2"))
STALE_AFTER_SECONDS = int(os.getenv("DATAMART_BALANCE_STALE_SECONDS", "1800"))
LOW_BALANCE_GHS = float(os.getenv("DATAMART_LOW_BALANCE_GHS", "50"))
REQUEST_TIMEOUT = 10
_CACHE_TTL = 15          # seconds the wallet row is cached per process
_PRICE_TTL = 30          # seconds the price table is cached per process

_lock = threading.Lock()
_wallet_cache: Dict = {"ts": 0.0, "row": None}
_price_cache: Dict = {"ts": 0.0, "map": {}}
_owner_cache: Dict = {"ts": 0.0, "set": frozenset()}
_OWNER_TTL = 10.0
_refresh_lock = threading.Lock()
RECHECK_MIN_GAP = float(os.getenv("DATAMART_RECHECK_MIN_GAP_SECONDS", "10"))
RECHECK_SETTLE = 2.0     # seconds to let DataMart finish debiting before reading
_recheck_lock = threading.Lock()
_recheck_state: Dict = {"last": 0.0, "timer": None}


def _db():
    from services.evosdata.db import get_supabase   # lazy: keeps this module import-light
    return get_supabase()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_dt(raw) -> Optional[datetime]:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _num(v) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ============================================================================
# DATAMART CALL
# ============================================================================

def fetch_remote_balance() -> float:
    """GET {DATAMART_BASE}/balance. Raises on any failure."""
    key = os.getenv("DATAMART_API_KEY", "")
    if not key:
        raise RuntimeError("DATAMART_API_KEY is not set")
    resp = requests.get(f"{DATAMART_BASE}/balance", headers={"X-API-Key": key}, timeout=REQUEST_TIMEOUT)
    if resp.status_code != 200:
        raise RuntimeError(f"DataMart /balance returned {resp.status_code}: {resp.text[:120]}")
    body = resp.json() or {}
    if body.get("status") != "success":
        raise RuntimeError(f"DataMart /balance rejected: {str(body)[:120]}")
    bal = _num((body.get("data") or {}).get("balance"))
    if bal is None or bal < 0:
        raise RuntimeError("DataMart /balance returned no usable balance")
    return round(bal, 2)


# ============================================================================
# STATE
# ============================================================================

def _clear_cache() -> None:
    with _lock:
        _wallet_cache["ts"] = 0.0


def get_wallet(force: bool = False) -> Optional[dict]:
    """Latest wallet row, cached briefly. None if never checked or unreadable."""
    now = time.time()
    with _lock:
        if not force and now - _wallet_cache["ts"] < _CACHE_TTL:
            return _wallet_cache["row"]
    try:
        res = _db().table("datamart_wallet").select("*").eq("id", 1).limit(1).execute()
        row = res.data[0] if res.data else None
    except Exception as exc:
        logger.warning("DATAMART STOCK: couldn't read wallet row (%s) — gating off", exc)
        row = None
    with _lock:
        _wallet_cache["row"] = row
        _wallet_cache["ts"] = now
    return row


def gating_active(wallet: Optional[dict]) -> bool:
    """True only when there is a fresh, successful balance reading."""
    if not wallet:
        return False
    bal = _num(wallet.get("balance"))
    ok_at = _parse_dt(wallet.get("last_ok_at"))
    if bal is None or ok_at is None:
        return False
    return (_now() - ok_at).total_seconds() <= STALE_AFTER_SECONDS


def available(wallet: Optional[dict]) -> float:
    """Spendable amount: balance minus the safety buffer, never below 0."""
    bal = _num((wallet or {}).get("balance")) or 0.0
    return max(round(bal - BUFFER_GHS, 2), 0.0)


def is_in_stock(price, wallet: Optional[dict] = None) -> bool:
    """Can the wallet cover a bundle selling at `price`? (wallet check only)"""
    w = wallet if wallet is not None else get_wallet()
    if not gating_active(w):
        return True
    p = _num(price)
    if p is None:
        return True
    return p <= available(w) + 1e-9


# ============================================================================
# ONE AVAILABILITY POLICY (every network, every size, every channel)
# ============================================================================

STATUS_AVAILABLE = "available"
STATUS_OUT = "out_of_stock"
STATUS_UNKNOWN = "unknown"

_NETWORK_ALIASES = {
    "MTN": "MTN",
    "VODAFONE": "TELECEL", "TELECEL": "TELECEL", "VODA": "TELECEL",
    "AT": "AIRTELTIGO", "AIRTEL": "AIRTELTIGO", "TIGO": "AIRTELTIGO",
    "AIRTELTIGO": "AIRTELTIGO", "ATISHARE": "AIRTELTIGO", "ATBIGTIME": "AIRTELTIGO",
}

# Networks gated by the DataMart wallet even when their first-choice provider is
# not DataMart (so they show "out of stock" when the wallet can't cover a bundle).
# Comma-separated env override; AirtelTigo follows the wallet by default.
def _follow_wallet_networks() -> set:
    raw = os.getenv("STOCK_FOLLOW_WALLET_NETWORKS", "AIRTELTIGO")
    return {norm_network(x) for x in raw.split(",") if x.strip()}


_route_cache: Dict = {"ts": 0.0, "map": None}


def norm_network(network) -> str:
    key = re.sub(r"[\s_\-]+", "", str(network or "").upper())
    return _NETWORK_ALIASES.get(key, key)


def norm_bundle(bundle) -> str:
    return re.sub(r"\s+", "", str(bundle or "").lower())


def unknown_blocks_purchase() -> bool:
    """Business switch: when True an 'unknown' bundle can't be bought."""
    return os.getenv("STOCK_UNKNOWN_BLOCKS_PURCHASE", "false").strip().lower() in ("1", "true", "yes")


def reference_prices() -> Dict[tuple, float]:
    """{(NETWORK, bundle): price} from BOTH `prices` (retail) and `base_prices`
    (agent / store cost), keys normalized, higher figure wins when both exist."""
    now = time.time()
    with _lock:
        if _price_cache["map"] and now - _price_cache["ts"] < _PRICE_TTL:
            return _price_cache["map"]
    mp: Dict[tuple, float] = {}
    ok = False
    for table, col in (("prices", "price"), ("base_prices", "cost_price")):
        try:
            rows = (all_price_rows(_db(), f"network, bundle, {col}") if table == "prices"
                    else _db().table(table).select(f"network, bundle, {col}").execute().data or [])
            ok = True
        except Exception as exc:
            logger.warning("STOCK: couldn't read %s (%s)", table, exc)
            continue
        for r in rows:
            p = _num(r.get(col))
            if p is None:
                continue
            k = (norm_network(r.get("network")), norm_bundle(r.get("bundle")))
            if k not in mp or p > mp[k]:
                mp[k] = p
    if not ok:
        return {}
    with _lock:
        _price_cache["map"] = mp
        _price_cache["ts"] = now
    return mp


def routed_providers() -> Optional[Dict[str, List[str]]]:
    """{NETWORK: [active providers, highest priority first]} from provider_routes;
    None if unreadable."""
    now = time.time()
    with _lock:
        if _route_cache["map"] is not None and now - _route_cache["ts"] < _PRICE_TTL:
            return _route_cache["map"]
    try:
        rows = _db().table("provider_routes").select("network, provider, active, priority").execute().data or []
    except Exception as exc:
        logger.warning("STOCK: couldn't read provider_routes (%s)", exc)
        return None
    rows = sorted(rows, key=lambda r: _num(r.get("priority")) if _num(r.get("priority")) is not None else 999)
    mp: Dict[str, List[str]] = {}
    for r in rows:
        if r.get("active") is False:
            continue
        prov = str(r.get("provider", "")).strip().upper()
        chain = mp.setdefault(norm_network(r.get("network")), [])
        if prov and prov not in chain:
            chain.append(prov)
    with _lock:
        _route_cache["map"] = mp
        _route_cache["ts"] = now
    return mp


# ============================================================================
# OWNER SWITCHES (a network or one bundle turned OFF by hand from the owner dashboard)
# Table stock_overrides(network, bundle, out). bundle = "" means the whole network.
# Works TOGETHER with the automatic wallet check: a bundle sells only if both agree.
# Fails open: if the table cannot be read nothing is switched off by this layer.
# ============================================================================

def owner_switched_off() -> frozenset:
    """{(NETWORK, bundle_or_"")} currently switched off by the owner (cached ~10 s)."""
    now = time.time()
    with _lock:
        if now - _owner_cache["ts"] < _OWNER_TTL:
            return _owner_cache["set"]
    try:
        rows = _db().table("stock_overrides").select("network, bundle, out").eq("out", True).execute().data or []
        cur = frozenset((norm_network(r.get("network")), norm_bundle(r.get("bundle"))) for r in rows)
    except Exception as exc:
        logger.warning("STOCK: couldn't read stock_overrides (%s): owner switches not applied", exc)
        with _lock:
            _owner_cache["ts"] = now
            return _owner_cache["set"]            # keep the last good answer
    with _lock:
        _owner_cache["set"] = cur
        _owner_cache["ts"] = now
    return cur


def owner_out(network, bundle) -> bool:
    off = owner_switched_off()
    if not off:
        return False
    net = norm_network(network)
    return (net, "") in off or (net, norm_bundle(bundle)) in off


def set_owner_switch(network: str, bundle: str, out: bool, actor: str = "admin") -> dict:
    """Turn a whole network (bundle="") or one bundle off/on. Raises ValueError for an unknown network/bundle."""
    net = norm_network(network)
    bun = norm_bundle(bundle)
    prices = reference_prices()
    if not net or not any(k[0] == net for k in prices):
        raise ValueError("Unknown network")
    if bun and (net, bun) not in prices:
        raise ValueError("Unknown bundle")
    if out:
        _db().table("stock_overrides").upsert(
            {"network": net, "bundle": bun, "out": True, "updated_by": actor[:60], "updated_at": _now().isoformat()},
            on_conflict="network,bundle").execute()
    else:
        _db().table("stock_overrides").delete().eq("network", net).eq("bundle", bun).execute()
    with _lock:
        _owner_cache["ts"] = 0.0                  # take effect on the next request
    return {"network": net, "bundle": bun, "out": bool(out)}


def clear_owner_switches() -> int:
    n = len(owner_switched_off())
    _db().table("stock_overrides").delete().eq("out", True).execute()
    with _lock:
        _owner_cache["ts"] = 0.0
    return n


def switches_status() -> dict:
    """Everything the owner dashboard needs: each network, its bundles, and why each is on or off."""
    wallet = get_wallet()
    prices = reference_prices()
    routes = routed_providers()
    off = owner_switched_off()
    nets: Dict[str, dict] = {}
    for (net, bun), price in prices.items():
        n = nets.setdefault(net, {"network": net.upper(), "owner_out": (net, "") in off, "bundles": []})
        status, reason = _decide(net, bun, wallet, prices, routes)
        n["bundles"].append({
            "bundle": bun.upper(), "price": price,
            "owner_out": (net, bun) in off,
            "available": purchasable(status),
            "reason": reason,
        })
    out = []
    for net in sorted(nets):
        n = nets[net]
        n["bundles"].sort(key=lambda r: _capacity(r["bundle"].lower()))
        n["bundles_total"] = len(n["bundles"])
        n["bundles_off"] = sum(1 for b in n["bundles"] if b["owner_out"] or n["owner_out"])
        out.append(n)
    return {"networks": out, "off_count": len(off)}


def _decide(network, bundle, wallet, prices, routes) -> tuple:
    """(status, reason). The single decision used by listings, admin and checkout.

    - the network's FIRST-choice provider is not DataMart -> available (the DataMart
      wallet doesn't gate it). Lower-priority fallback providers do NOT count: orders
      go to DataMart first, so when its wallet can't cover a bundle it must show as
      out of stock even if a fallback exists.
    - no fresh DataMart reading, or no reference price -> unknown (never out)
    - otherwise the wallet either covers the price or it doesn't
    """
    net = norm_network(network)
    if owner_out(net, bundle):
        return STATUS_OUT, "owner_switch"        # the owner switched it off by hand
    if routes is None:
        return STATUS_UNKNOWN, "routes_unreadable"
    chain = routes.get(net) or []
    if chain and chain[0] != "DATAMART" and net not in _follow_wallet_networks():
        return STATUS_AVAILABLE, "primary_provider_not_datamart"
    if not gating_active(wallet):
        return STATUS_UNKNOWN, "supplier_unverified"
    price = prices.get((net, norm_bundle(bundle)))
    if price is None:
        return STATUS_UNKNOWN, "no_reference_price"
    if price <= available(wallet) + 1e-9:
        return STATUS_AVAILABLE, "wallet_covers"
    return STATUS_OUT, "wallet_short"


def bundle_status(network: str, bundle: str) -> str:
    w = get_wallet()
    return _decide(network, bundle, w, reference_prices(), routed_providers())[0]


def purchasable(status: str) -> bool:
    return status == STATUS_AVAILABLE or (status == STATUS_UNKNOWN and not unknown_blocks_purchase())


def bundle_in_stock(network: str, bundle: str) -> bool:
    """Order-time guard: False only when the bundle can't be sold right now."""
    return purchasable(bundle_status(network, bundle))


def annotate(rows: List[dict]) -> List[dict]:
    """Add `stock_status` and `in_stock` to rows carrying network + bundle."""
    w = get_wallet()
    prices = reference_prices()
    routes = routed_providers()
    for r in rows:
        if not isinstance(r, dict):
            continue
        status = _decide(r.get("network"), r.get("bundle"), w, prices, routes)[0]
        r["stock_status"] = status
        r["in_stock"] = purchasable(status)
    return rows


OUT_OF_STOCK_MESSAGE = "This bundle is temporarily out of stock. Please try a smaller bundle or check back soon."


# ============================================================================
# REFRESH (poller + admin button)
# ============================================================================

def refresh_balance(source: str = "poller") -> dict:
    """Read DataMart's balance, save it, log it if it changed. Never raises."""
    with _refresh_lock:
        now_iso = _now().isoformat()
        try:
            new_bal = fetch_remote_balance()
        except Exception as exc:
            logger.warning("DATAMART STOCK: balance check failed (%s)", exc)
            try:
                _db().table("datamart_wallet").upsert(
                    {"id": 1, "last_checked_at": now_iso, "last_error": str(exc)[:300]}
                ).execute()
            except Exception as db_exc:
                logger.error("DATAMART STOCK: couldn't record failure (%s)", db_exc)
            _clear_cache()
            return {"ok": False, "error": str(exc)[:300]}

        try:
            res = _db().table("datamart_wallet").select("*").eq("id", 1).limit(1).execute()
            prev_row = res.data[0] if res.data else None
        except Exception:
            prev_row = None
        prev_bal = _num((prev_row or {}).get("balance"))
        changed = prev_bal is None or abs(new_bal - prev_bal) >= 0.005

        row = {
            "id": 1,
            "balance": new_bal,
            "last_checked_at": now_iso,
            "last_ok_at": now_iso,
            "last_error": None,
        }
        if changed:
            row["previous_balance"] = prev_bal
            row["last_changed_at"] = now_iso
        try:
            _db().table("datamart_wallet").upsert(row).execute()
            if changed:
                _db().table("datamart_wallet_log").insert({
                    "balance": new_bal,
                    "previous_balance": prev_bal,
                    "delta": None if prev_bal is None else round(new_bal - prev_bal, 2),
                    "source": source,
                }).execute()
        except Exception as exc:
            logger.error("DATAMART STOCK: couldn't save balance (%s)", exc)
            _clear_cache()
            return {"ok": False, "error": f"save failed: {exc}"[:300]}

        if changed:
            logger.info("DATAMART STOCK: balance %s -> %s (%s)", prev_bal, new_bal, source)
            if new_bal < LOW_BALANCE_GHS and (prev_bal is None or prev_bal >= LOW_BALANCE_GHS):
                logger.warning("DATAMART STOCK: wallet is low (GHS %.2f) — some bundles will go out of stock", new_bal)
        _clear_cache()
        return {"ok": True, "balance": new_bal, "previous_balance": prev_bal, "changed": changed}


def _run_recheck(reason: str) -> None:
    with _recheck_lock:
        _recheck_state["timer"] = None
        _recheck_state["last"] = time.time()
    try:
        refresh_balance(source=reason)
    except Exception as exc:
        logger.error("DATAMART STOCK recheck error: %s", exc)


def schedule_recheck(reason: str = "purchase") -> None:
    """Re-read the wallet shortly after a purchase. Bursts of purchases are
    coalesced: at most one check per RECHECK_MIN_GAP seconds, never blocking the caller."""
    try:
        with _recheck_lock:
            if _recheck_state["timer"] is not None:
                return                      # a check is already queued; it will see this purchase too
            wait = _recheck_state["last"] + RECHECK_MIN_GAP - time.time()
            timer = threading.Timer(max(wait, RECHECK_SETTLE), _run_recheck, args=(reason,))
            timer.daemon = True
            _recheck_state["timer"] = timer
            timer.start()
    except Exception as exc:
        logger.warning("DATAMART STOCK: couldn't schedule recheck (%s)", exc)


PURCHASE_TIMEOUT = 30


def purchase_post(*args, **kwargs):
    """requests.post for any DataMart purchase call. Whatever the outcome
    (success or rejection) the wallet is re-read right after."""
    # DataMart can take the order and answer late: a short timeout turns a sale into a false failure.
    kwargs["timeout"] = max(kwargs.get("timeout") or 0, PURCHASE_TIMEOUT)
    try:
        return requests.post(*args, **kwargs)
    finally:
        schedule_recheck("purchase")


async def poller_loop() -> None:
    """Started from core.startup_event. Survives any single failure."""
    await asyncio.sleep(20)
    while True:
        try:
            await asyncio.to_thread(refresh_balance, "poller")
        except Exception as exc:  # refresh_balance never raises; belt and braces
            logger.error("DATAMART STOCK poller error: %s", exc)
        await asyncio.sleep(POLL_SECONDS)


# ============================================================================
# ADMIN VIEW
# ============================================================================

def _capacity(bundle: str) -> float:
    digits = "".join(c if (c.isdigit() or c == ".") else " " for c in str(bundle)).split()
    try:
        return float(digits[0])
    except (IndexError, ValueError):
        return 1e9


def admin_status() -> dict:
    wallet = get_wallet(force=True)
    active = gating_active(wallet)
    avail = available(wallet)
    out: List[dict] = []
    total = 0
    prices = reference_prices()
    routes = routed_providers()
    for (net, bun), price in prices.items():
        total += 1
        if _decide(net, bun, wallet, prices, routes)[0] == STATUS_OUT:
            out.append({"network": net.upper(), "bundle": bun.upper(), "price": price})
    out.sort(key=lambda r: (r["network"], _capacity(r["bundle"])))
    try:
        log = _db().table("datamart_wallet_log").select("*").order("created_at", desc=True).limit(30).execute().data or []
    except Exception:
        log = []
    w = wallet or {}
    return {
        "configured": bool(os.getenv("DATAMART_API_KEY")),
        "balance": _num(w.get("balance")),
        "previous_balance": _num(w.get("previous_balance")),
        "available": avail if wallet else None,
        "buffer": BUFFER_GHS,
        "low_threshold": LOW_BALANCE_GHS,
        "low": bool(wallet) and (_num(w.get("balance")) or 0) < LOW_BALANCE_GHS,
        "last_checked_at": w.get("last_checked_at"),
        "last_ok_at": w.get("last_ok_at"),
        "last_changed_at": w.get("last_changed_at"),
        "last_error": w.get("last_error"),
        "gating_active": active,
        "poll_seconds": POLL_SECONDS,
        "bundles_total": total,
        "out_of_stock": out,
        "log": log,
    }
