"""
Spin to Win (EVOS Data).

Mounted at the bottom of main.py, the same way dashxera and the WhatsApp bot are:

    import spin
    spin.install(app)

Rules (as agreed with the owner):
  * One spin per user per UTC day. The unique (user_id, spin_date) constraint on
    `spins` is the limit, so two simultaneous requests cannot both spin. It resets
    at 00:00 UTC, which is midnight in Ghana.
  * The wheel alternates 1GB, Try again, 2GB, Try again ... up to the biggest prize.
  * The SERVER picks the result. The prizes and their odds live in Supabase (table
    `spin_prizes`, one row per prize, edited there with no deploy; `spin_settings` holds
    the daily cap and the boost rule). The built-in defaults below are only used if
    Supabase cannot be read:
        normal user ........ 1GB 1%, 2GB 0.5%, 3GB 0.25%, 4GB 0.15%, 5GB 0.10%  = 2% win (2 in 100)
        after a 3GB+ buy ... 1GB 25%, the rest unchanged                          = 26% win
    Buyers therefore have far better odds than people who only spin. The boost is hidden:
    it is worked out here from the user's own orders and each qualifying purchase boosts
    exactly one spin (spin_boost_orders).
  * One win per person per WIN_COOLDOWN_DAYS (default 7, spin_settings.win_cooldown_days, 0 = no limit): someone who
    already won in that time can still spin, but the wheel lands on "Try again" and their boost is NOT used up.
    This stops heavy buyers (boosted every day) from winning again and again.
  * A daily cap on total GB given away (spin_settings.daily_cap_gb, default 50). Once it is
    reached the wheel can only land on "Try again" until the next UTC day.
  * RANDOM GIFT slice (after the data prizes, always followed by Try again). Its own chance
    (spin_settings.gift_normal_pct / gift_boosted_pct, default 4%) comes out of the Try again share.
    A gift is either XERA (a whole number from gift_xera_min to gift_xera_max, 1-20) or wallet money
    (GH₵0.10 steps from gift_cedi_min to gift_cedi_max, default 0.10-1.00), chosen by gift_xera_share_pct
    (default 50/50). It is paid straight to the account, nothing to claim. The gift XERA is spendable
    (data discount) but never counts as claimable on-chain. Only customers with a past paid order can win a
    gift (gift_needs_purchase), the total wallet money given per day is capped (gift_cedi_daily_cap, default
    GH₵20, after that the gift is XERA) and the 7-day win limit covers gifts too.
  * OPENING HOURS: spin_settings.open_hour / close_hour (default 7 and 20 = 7:00 AM to 8:00 PM, UTC which is
    Ghana time). Outside them the wheel is closed. Claiming a prize already won works at any time.
  * A win must be claimed with a phone number and a network. Telecel/Vodafone
    bundles start at 10GB, so Telecel is only allowed for a 10GB prize.
  * A claim creates a normal `orders` row (source 'spin', price 0) and dispatches it
    through the same provider helpers as a paid order. If the first dispatch fails the
    row stays 'processing' with no provider reference, which is exactly what the
    existing retry_stuck_orders() job picks up, so retries/escalation are shared.

Endpoints (all need X-User-Token, issued at login):
    GET  /spin/status?user_id=
    POST /spin          {user_id}
    POST /spin/claim    {user_id, spin_id, phone, network}
"""


from __future__ import annotations

import importlib
import logging
import os
import random
import re
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from services.evosdata import datamart_stock
from services.evosdata.dispatch_safety import hold_if_unknown

logger = logging.getLogger("spin")

# ============================================================================
# CONFIG
# ============================================================================

# (prize GB, % chance for a normal spin, % chance after a 3GB+ purchase)
# DEFAULTS: the live values come from the Supabase table spin_prizes (see refresh_config below).
PRIZE_ODDS = [
    (1, 1.00, 25.00),
    (2, 0.50, 0.50),
    (3, 0.25, 0.25),
    (4, 0.15, 0.15),
    (5, 0.10, 0.10),
]

# Marker for the "Random gift" wheel slice (a wheel slot is a GB prize, None = Try again, or GIFT).
GIFT = "gift"

# (% chance for a normal spin, % chance after a 3GB+ purchase). 0 = no gift slice on the wheel.
# DEFAULT is off here; the live values come from spin_settings (the migration sets 4% / 4%).
GIFT_ODDS = [0.0, 0.0]

# Wheel layout: 1GB, Try again, 2GB, Try again, ..., Random gift, Try again (rebuilt whenever the odds change).
SEGMENTS: list = []


def apply_odds(odds: list, gift: Optional[tuple] = None) -> None:
    """Replace the prize table (and, if given, the gift chances) and rebuild the wheel
    (in place, so other code holding the lists sees it)."""
    PRIZE_ODDS[:] = [(int(gb), float(n), float(b)) for gb, n, b in odds]
    if gift is not None:
        GIFT_ODDS[:] = [float(gift[0]), float(gift[1])]
    SEGMENTS[:] = []
    for gb, _n, _b in PRIZE_ODDS:
        SEGMENTS.extend([gb, None])
    if GIFT_ODDS[0] > 0 or GIFT_ODDS[1] > 0:
        SEGMENTS.extend([GIFT, None])


apply_odds(list(PRIZE_ODDS))

# Random gift settings (live values: spin_settings). A gift is XERA or wallet money.
GIFT_XERA_SHARE_PCT = 50.0   # chance (%) that a gift is XERA; otherwise wallet money
GIFT_XERA_MIN, GIFT_XERA_MAX = 1, 20                 # whole XERA
GIFT_CEDI_MIN, GIFT_CEDI_MAX = 0.10, 1.00            # GH₵, in steps of 0.10
GIFT_CEDI_DAILY_CAP = 20.0   # most wallet money given as gifts per UTC day (then the gift is XERA)
GIFT_NEEDS_PURCHASE = True   # only customers with a past paid order can win a gift

# Opening hours (UTC = Ghana time). 0 and 24 = always open (the migration sets 7 and 20).
OPEN_HOUR, CLOSE_HOUR = 0, 24

DAILY_CAP_GB = int(os.getenv("SPIN_DAILY_CAP_GB", "50"))
BOOST_MIN_GB = 3             # a purchase of this size or more boosts the next spin
BOOST_WINDOW_HOURS = 48      # how long a qualifying purchase stays usable
CLAIM_WINDOW_DAYS = 7        # an unclaimed win expires after this
TELECEL_MIN_PRIZE_GB = 10    # Telecel/Vodafone bundles start at 10GB

NETWORKS = ("MTN", "AIRTELTIGO", "TELECEL")
_PRICE_NETWORK_ALIASES = {"MTN": ["MTN"], "AIRTELTIGO": ["AIRTELTIGO", "AT"], "TELECEL": ["TELECEL"]}
_PAID_STATUSES = ["paid", "processing", "successful", "delivered"]

_rng = random.SystemRandom()

# ============================================================================
# ACCESS TO main.py (resolved lazily, like dashxera, so there is no import cycle)
# ============================================================================

_MAIN_MODULE_NAME = "services.evosdata.core"


def _main():
    mod = sys.modules.get(_MAIN_MODULE_NAME)
    if mod is not None:
        return mod
    return importlib.import_module(_MAIN_MODULE_NAME)


def _db():
    return _main().supabase


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _today() -> str:
    return _now().date().isoformat()


def _next_reset() -> str:
    d = _now().date() + timedelta(days=1)
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc).isoformat()


def _parse_dt(raw: str) -> datetime:
    dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ============================================================================
# SETTINGS FROM SUPABASE (prizes, odds, daily cap, boost rule)
# ============================================================================

_CONFIG_TTL_SECONDS = 30
_config_at = 0.0


WIN_COOLDOWN_DAYS = 7


def _read_gift_and_hours(row: dict) -> None:
    """Gift and opening-hours columns of spin_settings. Each group is checked as a whole and applied only if it is
    valid; a bad edit keeps the values already in use (and raises, so refresh_config logs it)."""
    global GIFT_XERA_SHARE_PCT, GIFT_XERA_MIN, GIFT_XERA_MAX, GIFT_CEDI_MIN, GIFT_CEDI_MAX
    global GIFT_CEDI_DAILY_CAP, GIFT_NEEDS_PURCHASE, OPEN_HOUR, CLOSE_HOUR
    problems = []

    # opening hours
    if row.get("open_hour") is not None and row.get("close_hour") is not None:
        o, c = int(row["open_hour"]), int(row["close_hour"])
        if 0 <= o < c <= 24:
            OPEN_HOUR, CLOSE_HOUR = o, c
        else:
            problems.append(f"opening hours {o}-{c} are invalid")

    # gift amounts
    try:
        share = float(row.get("gift_xera_share_pct") if row.get("gift_xera_share_pct") is not None else GIFT_XERA_SHARE_PCT)
        xmin = int(row.get("gift_xera_min") if row.get("gift_xera_min") is not None else GIFT_XERA_MIN)
        xmax = int(row.get("gift_xera_max") if row.get("gift_xera_max") is not None else GIFT_XERA_MAX)
        cmin = float(row.get("gift_cedi_min") if row.get("gift_cedi_min") is not None else GIFT_CEDI_MIN)
        cmax = float(row.get("gift_cedi_max") if row.get("gift_cedi_max") is not None else GIFT_CEDI_MAX)
        cap = float(row.get("gift_cedi_daily_cap") if row.get("gift_cedi_daily_cap") is not None else GIFT_CEDI_DAILY_CAP)
        if not (0 <= share <= 100 and 1 <= xmin <= xmax and 0.10 <= cmin <= cmax and cap >= 0):
            raise ValueError("out of range")
        GIFT_XERA_SHARE_PCT, GIFT_XERA_MIN, GIFT_XERA_MAX = share, xmin, xmax
        GIFT_CEDI_MIN, GIFT_CEDI_MAX, GIFT_CEDI_DAILY_CAP = cmin, cmax, cap
    except Exception:
        problems.append("the gift amounts are invalid")
    if row.get("gift_needs_purchase") is not None:
        GIFT_NEEDS_PURCHASE = bool(row["gift_needs_purchase"])

    # gift chances: together with the data prizes they may not pass 100%
    if row.get("gift_normal_pct") is not None or row.get("gift_boosted_pct") is not None:
        gn = float(row.get("gift_normal_pct") if row.get("gift_normal_pct") is not None else GIFT_ODDS[0])
        gb_ = float(row.get("gift_boosted_pct") if row.get("gift_boosted_pct") is not None else GIFT_ODDS[1])
        if gn < 0 or gb_ < 0 or gn + sum(o[1] for o in PRIZE_ODDS) > 100 or gb_ + sum(o[2] for o in PRIZE_ODDS) > 100:
            problems.append("the gift chance is invalid or the odds add up to more than 100%")
        else:
            apply_odds(list(PRIZE_ODDS), gift=(gn, gb_))
    if problems:
        raise ValueError("; ".join(problems))


def refresh_config(force: bool = False) -> None:
    """Read spin_prizes / spin_settings (at most every 30s). A missing table, an empty table or an invalid
    row keeps the settings already in use, so a bad edit can never break the wheel."""
    global _config_at, DAILY_CAP_GB, BOOST_MIN_GB, BOOST_WINDOW_HOURS, WIN_COOLDOWN_DAYS
    global GIFT_XERA_SHARE_PCT, GIFT_XERA_MIN, GIFT_XERA_MAX, GIFT_CEDI_MIN, GIFT_CEDI_MAX
    global GIFT_CEDI_DAILY_CAP, GIFT_NEEDS_PURCHASE, OPEN_HOUR, CLOSE_HOUR
    if not force and time.monotonic() - _config_at < _CONFIG_TTL_SECONDS:
        return
    _config_at = time.monotonic()
    try:
        db = _db()
        odds = []
        for r in db.table("spin_prizes").select("gb,normal_pct,boosted_pct,active").execute().data or []:
            if r.get("active") is False:
                continue
            gb, n, b = int(r["gb"]), float(r.get("normal_pct") or 0), float(r.get("boosted_pct") or 0)
            if gb <= 0 or n < 0 or b < 0:
                raise ValueError(f"invalid prize row {r}")
            odds.append((gb, n, b))
        odds.sort()
        if odds:
            if sum(o[1] for o in odds) > 100 or sum(o[2] for o in odds) > 100:
                raise ValueError("the odds add up to more than 100%")
            apply_odds(odds)
        rows = db.table("spin_settings").select("*").eq("id", 1).limit(1).execute().data or []
        if rows:
            row = rows[0]
            if row.get("daily_cap_gb") is not None:
                DAILY_CAP_GB = max(0, int(row["daily_cap_gb"]))
            if row.get("boost_min_gb") is not None:
                BOOST_MIN_GB = max(1, int(row["boost_min_gb"]))
            if row.get("boost_window_hours") is not None:
                BOOST_WINDOW_HOURS = max(1, int(row["boost_window_hours"]))
            if row.get("win_cooldown_days") is not None:
                WIN_COOLDOWN_DAYS = max(0, int(row["win_cooldown_days"]))
            _read_gift_and_hours(row)
    except Exception as exc:
        logger.warning("SPIN: could not use the Supabase spin settings, keeping the current ones: %s", exc)


# ============================================================================
# PURE LOGIC (unit-testable, no database)
# ============================================================================

def parse_gb(bundle: str) -> float:
    """'3GB' -> 3.0, '500MB' -> 0.488, anything unparseable -> 0."""
    m = re.match(r"\s*([\d.]+)\s*(GB|MB)?", str(bundle or "").upper())
    if not m:
        return 0.0
    try:
        n = float(m.group(1))
    except ValueError:
        return 0.0
    return n / 1024 if m.group(2) == "MB" else n


def pick_prize(boosted: bool, budget_left_gb: float, roll: Optional[float] = None):
    """Return the prize in GB, GIFT for the random-gift slice, or None for 'Try again'.
    `roll` (0-100) is injectable for tests. The gift chance sits right after the data prizes."""
    if roll is None:
        roll = _rng.random() * 100
    acc = 0.0
    for gb, normal, boosted_pct in PRIZE_ODDS:
        acc += boosted_pct if boosted else normal
        if roll < acc:
            return gb if gb <= budget_left_gb else None   # daily cap: land on Try again
    acc += GIFT_ODDS[1 if boosted else 0]
    if roll < acc:
        return GIFT
    return None


def segment_for(prize):
    """Which wheel segment the pointer should stop on (prize: GB, GIFT or None for Try again)."""
    if prize is None or prize not in SEGMENTS:
        return _rng.choice([i for i, s in enumerate(SEGMENTS) if s is None])
    return SEGMENTS.index(prize)


def pick_gift(cedis_given_today: float = 0.0) -> dict:
    """What a gift is: {"type": "XERA", "amount": whole 1-20} or {"type": "CEDI", "amount": 0.10-1.00 in 0.10 steps}.
    Wallet money stops once today's total would pass GIFT_CEDI_DAILY_CAP: the gift is XERA instead."""
    want_xera = _rng.random() * 100 < GIFT_XERA_SHARE_PCT
    cmin_c, cmax_c = int(round(GIFT_CEDI_MIN * 100)), int(round(GIFT_CEDI_MAX * 100))
    cents = _rng.randrange(cmin_c, cmax_c + 1, 10) if cmax_c >= cmin_c else cmin_c
    amount = round(cents / 100, 2)
    if want_xera or cedis_given_today + amount > GIFT_CEDI_DAILY_CAP + 1e-9:
        return {"type": "XERA", "amount": _rng.randint(GIFT_XERA_MIN, GIFT_XERA_MAX)}
    return {"type": "CEDI", "amount": amount}


def _cedi_gift_amount() -> float:
    """A random wallet-money amount (used when a XERA gift cannot be paid because the XERA wallet is not active)."""
    cmin_c, cmax_c = int(round(GIFT_CEDI_MIN * 100)), int(round(GIFT_CEDI_MAX * 100))
    return round((_rng.randrange(cmin_c, cmax_c + 1, 10) if cmax_c >= cmin_c else cmin_c) / 100, 2)


# ---- opening hours (UTC = Ghana time) -------------------------------------------------------------------------

def _day_start(dt: datetime) -> datetime:
    return datetime(dt.year, dt.month, dt.day, tzinfo=timezone.utc)


def is_open(at: Optional[datetime] = None) -> bool:
    at = at or _now()
    start = _day_start(at)
    return start + timedelta(hours=OPEN_HOUR) <= at < start + timedelta(hours=CLOSE_HOUR)


def next_open(at: Optional[datetime] = None) -> datetime:
    """The next moment the wheel is open (now, if it is open)."""
    at = at or _now()
    start = _day_start(at)
    if at < start + timedelta(hours=OPEN_HOUR):
        return start + timedelta(hours=OPEN_HOUR)
    if at >= start + timedelta(hours=CLOSE_HOUR):
        return start + timedelta(days=1, hours=OPEN_HOUR)
    return at


def _hours_info(spun_today: bool) -> dict:
    """What the page needs to show opening hours and a countdown."""
    at = _now()
    start = _day_start(at)
    open_now = is_open(at)
    if spun_today:                      # next spin: tomorrow, when the wheel opens
        next_spin = start + timedelta(days=1, hours=OPEN_HOUR)
    else:
        next_spin = None if open_now else next_open(at)
    return {
        "open": open_now,
        "open_hour": OPEN_HOUR,
        "close_hour": CLOSE_HOUR,
        "opens_at": next_open(at).isoformat() if not open_now else (start + timedelta(hours=OPEN_HOUR)).isoformat(),
        "closes_at": (start + timedelta(hours=CLOSE_HOUR)).isoformat(),
        "next_spin_at": next_spin.isoformat() if next_spin else None,
    }


def network_rule_ok(network: str, prize_gb: int) -> bool:
    """Telecel/Vodafone only for the 10GB prize; MTN and AirtelTigo for any prize."""
    if network == "TELECEL":
        return prize_gb >= TELECEL_MIN_PRIZE_GB
    return network in NETWORKS


# ============================================================================
# DATABASE HELPERS
# ============================================================================

def _find_bundle(network: str, gb: int) -> Optional[dict]:
    """The row in `prices` for this network that is exactly `gb` GB, or None.
    Prizes are only offered on bundles you actually sell (so a provider can deliver them)."""
    for alias in _PRICE_NETWORK_ALIASES.get(network, [network]):
        res = _db().table("prices").select("network,bundle").eq("network", alias).execute()
        for row in res.data or []:
            if abs(parse_gb(row.get("bundle")) - gb) < 1e-9 and "MB" not in str(row.get("bundle", "")).upper():
                return row
    return None


def available_networks(prize_gb: int) -> Dict[str, dict]:
    out = {}
    for net in NETWORKS:
        if not network_rule_ok(net, prize_gb):
            out[net] = {"available": False, "reason": f"Starts at {TELECEL_MIN_PRIZE_GB}GB"}
        elif not _find_bundle(net, prize_gb):
            out[net] = {"available": False, "reason": f"{prize_gb}GB not available"}
        else:
            out[net] = {"available": True, "reason": None}
    return out


def _given_today_gb() -> float:
    res = _db().table("spins").select("prize_gb").eq("spin_date", _today()).execute()
    return float(sum((r.get("prize_gb") or 0) for r in (res.data or [])))


def _find_boost_order(user_id: int) -> Optional[int]:
    """Oldest unused paid order of BOOST_MIN_GB+ from the last BOOST_WINDOW_HOURS, or None."""
    cutoff = (_now() - timedelta(hours=BOOST_WINDOW_HOURS)).isoformat()
    orders = (_db().table("orders")
              .select("id,bundle,status,source,created_at")
              .eq("user_id", user_id)
              .in_("status", _PAID_STATUSES)
              .gte("created_at", cutoff)
              .order("created_at")
              .execute().data or [])
    used = {r["order_id"] for r in (_db().table("spin_boost_orders").select("order_id")
                                    .eq("user_id", user_id).execute().data or [])}
    for o in orders:
        if o.get("source") == "spin" or o["id"] in used:
            continue
        if parse_gb(o.get("bundle")) >= BOOST_MIN_GB:
            return o["id"]
    return None


def _won_recently(user_id: int) -> bool:
    """True if this user already won a prize in the last WIN_COOLDOWN_DAYS days (claimed or not)."""
    if WIN_COOLDOWN_DAYS <= 0:
        return False
    cutoff = (_now() - timedelta(days=WIN_COOLDOWN_DAYS)).isoformat()
    rows = (_db().table("spins").select("id").eq("user_id", user_id)
            .in_("status", ["won", "claimed", "expired", "gift_pending", "gifted"]).gte("created_at", cutoff).limit(1).execute().data or [])
    return bool(rows)


def _has_paid_order(user_id: int) -> bool:
    """True if the customer has bought something (a spin reward does not count). Needed to win a gift."""
    rows = (_db().table("orders").select("id,source").eq("user_id", user_id)
            .in_("status", _PAID_STATUSES).limit(5).execute().data or [])
    return any(r.get("source") != "spin" for r in rows)


def _gift_cedis_today() -> float:
    rows = (_db().table("spins").select("gift_amount").eq("spin_date", _today()).eq("gift_type", "CEDI").execute().data or [])
    return float(sum(float(r.get("gift_amount") or 0) for r in rows))


def _rpc_value(res):
    """The plain value an rpc() returned (a number, a one-row list, or None)."""
    data = getattr(res, "data", res)
    if isinstance(data, list):
        data = data[0] if data else None
    if isinstance(data, dict):
        data = next(iter(data.values()), None)
    return data


def _settle_gift(spin: dict) -> bool:
    """Pay a gift to the account. Safe to call again: both payouts are idempotent on the reference
    'spin-gift:<spin id>', so a retry can never pay twice. Never raises. True once it is paid."""
    db = _db()
    ref = f"spin-gift:{spin['id']}"
    try:
        gift_type, amount = spin.get("gift_type"), float(spin.get("gift_amount") or 0)
        if gift_type == "XERA":
            bal = _rpc_value(db.rpc("spin_gift_credit_xera", {"p_user_id": int(spin["user_id"]),
                                                              "p_amount": str(int(amount)), "p_reference": ref}).execute())
            if bal is None:   # the XERA wallet cannot take a credit right now: pay wallet money instead
                gift_type, amount = "CEDI", _cedi_gift_amount()
                db.table("spins").update({"gift_type": "CEDI", "gift_amount": amount}).eq("id", spin["id"]).execute()
                spin["gift_type"], spin["gift_amount"] = gift_type, amount
        if gift_type == "CEDI":
            db.rpc("customer_wallet_credit", {"p_user_id": int(spin["user_id"]), "p_amount": f"{amount:.2f}",
                                              "p_reference": ref, "p_note": "Spin to Win gift"}).execute()
        db.table("spins").update({"status": "gifted"}).eq("id", spin["id"]).eq("status", "gift_pending").execute()
        spin["status"] = "gifted"
        return True
    except Exception as exc:
        logger.error("SPIN GIFT: payout failed for spin %s (will retry on the next visit): %s", spin.get("id"), exc)
        return False


def _settle_pending_gifts(user_id: int) -> None:
    """Retry any of this user's gifts that could not be paid the first time."""
    rows = (_db().table("spins").select("*").eq("user_id", user_id).eq("status", "gift_pending").limit(5).execute().data or [])
    for row in rows:
        _settle_gift(row)


def _pending_prize(user_id: int) -> Optional[dict]:
    """The user's newest unclaimed win, expiring it first if it is past the claim window."""
    rows = (_db().table("spins").select("*").eq("user_id", user_id).eq("status", "won")
            .order("created_at", desc=True).limit(1).execute().data or [])
    if not rows:
        return None
    row = rows[0]
    if _now() - _parse_dt(row["created_at"]) > timedelta(days=CLAIM_WINDOW_DAYS):
        _db().table("spins").update({"status": "expired"}).eq("id", row["id"]).eq("status", "won").execute()
        return None
    return {"spin_id": row["id"], "prize_gb": row["prize_gb"],
            "networks": available_networks(int(row["prize_gb"]))}


# ============================================================================
# DISPATCH (mirrors the Paystack webhook, for a single reward order)
# ============================================================================

def _dispatch(order: dict) -> dict:
    """Send a reward order to the highest-priority provider. Returns the columns to store.
    Raises on any failure; the caller leaves the order 'processing' for retry_stuck_orders()."""
    import requests
    m = _main()
    provider = m.get_provider(order["network"])
    ref = order["paystack_ref"]

    if provider == "DATAMART":
        r = datamart_stock.purchase_post(
            f"{m.DATAMART_BASE}/purchase",
            headers={"X-API-Key": m.DATAMART_API_KEY},
            json={"phoneNumber": order["phone_number"], "network": m.NETWORK_MAP.get(order["network"]),
                  "capacity": m.extract_capacity(order["bundle"]), "gateway": "wallet"},
            timeout=m.REQUEST_TIMEOUT,
        ).json()
        d = r.get("data", {}) or {}
        if not d.get("orderReference"):
            raise RuntimeError(f"DATAMART rejected: {r}")
        return {"datamart_ref": d.get("orderReference"), "datamart_order_id": d.get("orderId")}

    if provider == "BUNDLES_GHANA":
        names = {"MTN": "MTN", "TELECEL": "Telecel", "AIRTELTIGO": "AirtelTigo", "AT": "AirtelTigo"}
        net = names.get(order["network"].upper(), order["network"])
        bundles = m.call_bundles_ghana(f"/bundles?network={net}")
        if not bundles.get("success"):
            raise RuntimeError(f"BG fetch failed: {bundles.get('error')}")
        vol = order["bundle"].upper().replace(" ", "")
        match = next((b for b in bundles.get("bundles", [])
                      if b.get("volume", "").upper().replace(" ", "") == vol and b.get("status") == "active"), None)
        if not match:
            raise RuntimeError(f"No active BG bundle for {net} {vol}")
        o = m.call_bundles_ghana("/order", method="POST", body={
            "bundle_id": match["id"], "phone": order["phone_number"],
            "webhook_url": "https://api.evosdata.xyz/webhook/bundlesghana"})
        if not o.get("success"):
            raise RuntimeError(f"BG order failed: {o.get('error', o.get('message'))}")
        return {"datamart_ref": o["order"]["reference"], "datamart_order_id": str(o["order"]["id"])}

    if provider == "SWIFT_DATA_LINK":
        sdl = m.call_swift_data_link(network=order["network"],
                                     volume=float(m.extract_capacity(order["bundle"]) or 0),
                                     phone=order["phone_number"])
        if not sdl.get("success"):
            raise RuntimeError(f"SDL order failed: {sdl.get('error', sdl)}")
        return {"datamart_ref": sdl.get("reference"), "datamart_order_id": sdl.get("orderId")}

    if provider == "AGYEKUMDATA":
        pkg = m.get_agyekumdata_package_id(order["network"], order["bundle"])
        agd = m.call_agyekumdata_purchase(package_id=pkg, phone=order["phone_number"], client_reference=ref)
        if not agd.get("success"):
            raise RuntimeError(f"AGYEKUMDATA order failed: {agd.get('error', agd)}")
        d = agd.get("data", {}) or {}
        return {"datamart_ref": d.get("clientReference") or m.sanitise_agyekumdata_ref(ref),
                "datamart_order_id": d.get("orderId")}

    raise RuntimeError("No provider assigned")


# ============================================================================
# API
# ============================================================================

router = APIRouter(prefix="/spin", tags=["spin"])


class SpinBody(BaseModel):
    user_id: int


class ClaimBody(BaseModel):
    user_id: int
    spin_id: int
    phone: str
    network: str


def _labels() -> List[str]:
    return ["Random gift" if s == GIFT else (f"{s}GB" if s else "Try again") for s in SEGMENTS]


def _gift_view(row: dict) -> Optional[dict]:
    """The gift on a spins row, as the page shows it (None when the spin had no gift)."""
    if not row.get("gift_type"):
        return None
    return {"type": row["gift_type"], "amount": float(row.get("gift_amount") or 0), "paid": row.get("status") == "gifted"}


@router.get("/status")
def spin_status(request: Request, user_id: int):
    _main().require_user(request, user_id)
    refresh_config()
    _settle_pending_gifts(user_id)
    today = (_db().table("spins").select("*").eq("user_id", user_id)
             .eq("spin_date", _today()).limit(1).execute().data or [])
    hours = _hours_info(bool(today))
    return {
        "status": "ok",
        "can_spin": not today and hours["open"],
        "next_reset_at": _next_reset(),
        "segments": _labels(),
        "today": ({"prize_gb": today[0].get("prize_gb"), "won": today[0].get("prize_gb") is not None,
                   "gift": _gift_view(today[0])} if today else None),
        "pending_prize": _pending_prize(user_id),
        **hours,
    }


@router.post("")
def do_spin(request: Request, body: SpinBody):
    m = _main()
    user_id = m.require_user(request, body.user_id)
    db = _db()
    refresh_config()

    if not (db.table("users").select("id").eq("id", user_id).limit(1).execute().data):
        raise HTTPException(404, "User not found")

    def already():
        return {"status": "already_spun", "can_spin": False, "next_reset_at": _next_reset(),
                "pending_prize": _pending_prize(user_id), **_hours_info(True)}

    today = _today()
    if db.table("spins").select("id").eq("user_id", user_id).eq("spin_date", today).limit(1).execute().data:
        return already()

    # Outside the opening hours the wheel is closed (the server decides, not the page).
    if not is_open():
        return {"status": "closed", "can_spin": False, "next_reset_at": _next_reset(),
                "pending_prize": _pending_prize(user_id), **_hours_info(False)}

    # Already won this week: the wheel still spins but lands on Try again, and the purchase boost is kept for later.
    cooling = _won_recently(user_id)

    # Reserve the boost first: the primary key on order_id means one purchase boosts one spin.
    boost_order = None if cooling else _find_boost_order(user_id)
    if boost_order is not None:
        try:
            db.table("spin_boost_orders").insert({"order_id": boost_order, "user_id": user_id}).execute()
        except Exception:
            boost_order = None   # lost a race for that order: spin unboosted

    prize = None if cooling else pick_prize(boost_order is not None, DAILY_CAP_GB - _given_today_gb())

    # The random-gift slice: only customers who have bought something can win it (the wheel lands on Try again for
    # everyone else). The gift is chosen here on the server: XERA 1-20, or wallet money 0.10-1.00 (until today's cap).
    gift = None
    if prize == GIFT:
        prize = None
        try:
            if not GIFT_NEEDS_PURCHASE or _has_paid_order(user_id):
                gift = pick_gift(_gift_cedis_today())
        except Exception as e:
            logger.warning("SPIN: gift check failed for user %s, landing on Try again: %s", user_id, e)

    row = {
        "user_id": user_id, "spin_date": today, "prize_gb": prize,
        "boosted": boost_order is not None, "boost_order_id": boost_order,
        "status": "won" if prize else "lost",
    }
    if gift:
        row.update({"status": "gift_pending", "gift_type": gift["type"], "gift_amount": gift["amount"]})

    try:
        ins = db.table("spins").insert(row).execute()
        spin = ins.data[0]
    except Exception as e:
        # The unique (user_id, spin_date) constraint fired: a parallel request already spun.
        logger.info("SPIN: insert refused for user %s (%s)", user_id, e)
        if boost_order is not None:
            db.table("spin_boost_orders").delete().eq("order_id", boost_order).execute()
        return already()

    if boost_order is not None:
        db.table("spin_boost_orders").update({"spin_id": spin["id"]}).eq("order_id", boost_order).execute()

    # Cap re-check: two users winning at the same instant could jointly pass the cap.
    if prize and _given_today_gb() > DAILY_CAP_GB:
        db.table("spins").update({"prize_gb": None, "status": "lost"}).eq("id", spin["id"]).execute()
        prize = None
        logger.warning("SPIN: daily cap %sGB hit, spin %s downgraded to Try again", DAILY_CAP_GB, spin["id"])

    if gift:
        _settle_gift(spin)    # pays now; if it fails the gift stays 'gift_pending' and is retried on the next visit
        gift = _gift_view(spin)

    logger.info("SPIN: user=%s prize=%s gift=%s boosted=%s", user_id, prize, gift, boost_order is not None)
    return {
        "status": "ok",
        "spin_id": spin["id"],
        "won": prize is not None,
        "prize_gb": prize,
        "gift": gift,
        "segment_index": segment_for(GIFT if gift else prize),
        "networks": available_networks(prize) if prize else None,
        "next_reset_at": _next_reset(),
        "cooldown": cooling,
        **_hours_info(True),
    }


@router.post("/claim")
def claim_prize(request: Request, body: ClaimBody):
    m = _main()
    user_id = m.require_user(request, body.user_id)
    db = _db()

    network = body.network.strip().upper()
    if network in ("VODAFONE", "VODA"):
        network = "TELECEL"
    if network not in NETWORKS:
        raise HTTPException(400, "Choose MTN, AirtelTigo or Telecel")
    phone = m.normalise_phone(body.phone)

    rows = db.table("spins").select("*").eq("id", body.spin_id).eq("user_id", user_id).limit(1).execute().data
    if not rows:
        raise HTTPException(404, "Prize not found")
    spin = rows[0]
    if spin["status"] == "claimed":
        raise HTTPException(409, "This prize was already claimed")
    if spin["status"] != "won" or not spin.get("prize_gb"):
        raise HTTPException(400, "Nothing to claim")
    if _now() - _parse_dt(spin["created_at"]) > timedelta(days=CLAIM_WINDOW_DAYS):
        db.table("spins").update({"status": "expired"}).eq("id", spin["id"]).execute()
        raise HTTPException(410, "This prize has expired")

    gb = int(spin["prize_gb"])
    if not network_rule_ok(network, gb):
        raise HTTPException(400, f"Telecel/Vodafone starts at {TELECEL_MIN_PRIZE_GB}GB. Pick MTN or AirtelTigo for this prize.")
    bundle_row = _find_bundle(network, gb)
    if not bundle_row:
        raise HTTPException(400, f"{gb}GB is not available on that network right now. Pick another network.")

    # Atomic claim: only the request whose update actually changes the row goes on.
    claim = (db.table("spins")
             .update({"status": "claimed", "claim_phone": phone, "claim_network": network,
                      "claimed_at": _now().isoformat()})
             .eq("id", spin["id"]).eq("status", "won").execute())
    if not claim.data:
        raise HTTPException(409, "This prize was already claimed")

    evos_ref = f"EVOS-{uuid.uuid4().hex[:8].upper()}"
    paystack_ref = f"EVOS-SPIN-{spin['id']}-{uuid.uuid4().hex[:6].upper()}"
    try:
        ins = db.table("orders").insert({
            "user_id": user_id, "guest_email": None, "network": network, "bundle": bundle_row["bundle"],
            "price": 0, "phone_number": phone, "paystack_ref": paystack_ref, "evosdata_ref": evos_ref,
            "status": "processing", "source": "spin",
        }).execute()
        order = ins.data[0]
    except Exception as e:
        logger.error("SPIN CLAIM: order insert failed for spin %s: %s", spin["id"], e)
        # Give the prize back so the user can try the claim again.
        db.table("spins").update({"status": "won", "claim_phone": None, "claim_network": None,
                                  "claimed_at": None}).eq("id", spin["id"]).execute()
        raise HTTPException(500, "Could not create your prize order. Please try again.")

    db.table("spins").update({"order_id": order["id"]}).eq("id", spin["id"]).execute()

    delivery = "queued"
    try:
        fields = _dispatch(order)
        db.table("orders").update(fields).eq("id", order["id"]).execute()
        delivery = "sent"
    except Exception as e:
        # Left 'processing' with no provider ref: retry_stuck_orders() picks it up after 10 minutes.
        logger.error("SPIN CLAIM: first dispatch of order %s failed (%s) - retry job will handle it", order["id"], e)
        hold_if_unknown(db, order["id"], _main().get_provider(network), e)

    return {"status": "claimed", "delivery": delivery, "prize_gb": gb, "network": network,
            "phone": phone, "reference": evos_ref}


_installed = False


def install(app) -> None:
    global _installed
    app.include_router(router)
    _installed = True
    logger.info("SPIN: mounted at /spin (daily cap %sGB)", DAILY_CAP_GB)
