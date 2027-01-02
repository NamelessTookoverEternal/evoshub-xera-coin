"""
XERA discount on EVOS Data bundles.

A signed-in, KYC-verified user can spend a little in-app XERA for a small
promotional discount on a data bundle. Everything is decided on the server:
the browser only sends "use_xera: true" and is told the result.

Lifecycle of one discounted order (all money moves are Postgres functions, see
supabase/migrations/20261107_xera_data_discount_v1.sql):

    quote()       read-only: what would the discount be, can this user have it?
    place_hold()  payment is about to start: the XERA is HELD (cannot be spent twice)
    consume()     Paystack confirmed: the hold becomes a real ledger debit (idempotent)
    release()     the buyer never paid: the hold is freed

It is OFF until xera_discount_config.enabled = true. If anything about the
discount fails, the normal full-price order is never affected.

The discount is a promotional discount set by EVOS. It is not a price for
XERA and does not give XERA a monetary value.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP, ROUND_DOWN
from typing import Any, Optional
from services.evosdata.lane_prices import all_price_rows

logger = logging.getLogger(__name__)

CENT = Decimal("0.01")
XERA_UNIT = Decimal("0.0001")

DEFAULT_CONFIG = {
    "enabled": False,
    "xera_per_ghs": Decimal("100"),
    "discount_pct": Decimal("4"),
    "max_pct": Decimal("10"),
    "hold_minutes": 60,
    "require_kyc": True,          # legacy column, no longer used: see unverified_multiplier
    "unverified_multiplier": Decimal("1.75"),   # unverified users pay 1.75x the XERA (20 -> 35). 0 = KYC required
    # Margin guard: the discount can never push the sale below what the bundle costs EVOS.
    "paystack_fee_pct": Decimal("1.95"),        # Paystack's cut of what the customer pays
    "min_profit_ghs": Decimal("0.30"),          # least EVOS keeps per discounted order
    "no_cost_max_pct": Decimal("2"),            # discount cap for a bundle whose cost is not on file
    "max_discount_ghs": Decimal("8"),           # hard ceiling in cedis on any one order's discount
    "margin_share_pct": Decimal("50"),          # share of the real margin (after fee + min profit) given as discount
    "respect_agent_floor": True,                # never let a customer pay less than the agent base price
}


class DiscountError(Exception):
    """A reason the discount cannot be applied. `code` is stable, `message` is user-facing."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _dec(v: Any, default: Decimal) -> Decimal:
    try:
        return Decimal(str(v))
    except Exception:
        return default


def load_config(sb) -> dict:
    """Settings row, or the safe 'disabled' defaults if the table is missing / unreachable."""
    cfg = dict(DEFAULT_CONFIG)
    try:
        res = sb.table("xera_discount_config").select("*").eq("id", 1).limit(1).execute()
        row = (res.data or [None])[0]
        if row:
            cfg["enabled"] = bool(row.get("enabled"))
            cfg["xera_per_ghs"] = _dec(row.get("xera_per_ghs"), DEFAULT_CONFIG["xera_per_ghs"])
            cfg["discount_pct"] = _dec(row.get("discount_pct"), DEFAULT_CONFIG["discount_pct"])
            cfg["max_pct"] = _dec(row.get("max_pct"), DEFAULT_CONFIG["max_pct"])
            cfg["hold_minutes"] = int(row.get("hold_minutes") or DEFAULT_CONFIG["hold_minutes"])
            cfg["require_kyc"] = bool(row.get("require_kyc", True))
            for k in ("paystack_fee_pct", "min_profit_ghs", "no_cost_max_pct", "max_discount_ghs"):
                if row.get(k) is not None:
                    cfg[k] = _dec(row.get(k), DEFAULT_CONFIG[k])
            if row.get("margin_share_pct") is not None:
                cfg["margin_share_pct"] = _dec(row.get("margin_share_pct"), DEFAULT_CONFIG["margin_share_pct"])
            if row.get("respect_agent_floor") is not None:
                cfg["respect_agent_floor"] = bool(row.get("respect_agent_floor"))
            if row.get("unverified_multiplier") is not None:
                cfg["unverified_multiplier"] = _dec(row.get("unverified_multiplier"),
                                                    DEFAULT_CONFIG["unverified_multiplier"])
    except Exception as exc:  # table not migrated yet, or a transient error -> feature stays off
        logger.warning("XERA DISCOUNT: config unavailable (%s) - treating as disabled", exc)
        cfg["enabled"] = False
    return cfg


def _lookup(sb, table: str, col: str, network: Any, bundle: Any) -> Optional[Decimal]:
    if sb is None or not network or not bundle:
        return None
    try:
        res = sb.table(table).select(col).eq("network", str(network).upper()).eq("bundle", str(bundle)).limit(1).execute()
        row = (res.data or [None])[0]
        if row and row.get(col) is not None:
            v = _dec(row[col], Decimal("0"))
            return v if v > 0 else None
    except Exception as exc:
        logger.warning("XERA DISCOUNT: %s lookup failed (%s)", table, exc)
    return None


def _room(price_d: Decimal, floor_cost: Decimal, cfg: dict) -> Decimal:
    """How far the price can fall while Paystack's fee still leaves floor_cost + min_profit."""
    keep = Decimal("1") - cfg["paystack_fee_pct"] / Decimal("100")
    min_final = ((floor_cost + cfg["min_profit_ghs"]) / keep).quantize(CENT, ROUND_HALF_UP)
    return max(Decimal("0.00"), (price_d - min_final).quantize(CENT, ROUND_DOWN))


def _cost_lookup(maps, which: str, sb, table: str, col: str, network: Any, bundle: Any) -> Optional[Decimal]:
    """One bundle's cost / agent base price: from the in-memory `maps` (many bundles at once) or one query."""
    if maps is not None:
        return maps[which].get((str(network).upper(), str(bundle)))
    return _lookup(sb, table, col, network, bundle)


def discount_limits(sb, network: Any, bundle: Any, price: Any, cfg: dict, maps: Optional[dict] = None) -> tuple:
    """
    Returns (ceiling, margin_discount):
      margin_discount  the discount worked out from the REAL cost of the bundle (data_bundle_costs, DataMart's price):
                       margin_share_pct of what is left after Paystack's fee and the minimum profit. None when the
                       real cost is not on file - the old percentage rule is used instead.
      ceiling          the most any discount may be: never below the agent base price (base_prices.cost_price) so customers don't undercut agents,
                       or, with no agent price and no real cost, a small flat percentage.
    """
    price_d = _dec(price, Decimal("0")).quantize(CENT, ROUND_HALF_UP)
    if price_d <= 0:
        return Decimal("0.00"), None
    real_cost = _cost_lookup(maps, "cost", sb, "data_bundle_costs", "cost", network, bundle)
    margin_discount = None
    if real_cost is not None:
        margin_discount = (_room(price_d, real_cost, cfg) * cfg["margin_share_pct"] / Decimal("100"))
    agent_base = _cost_lookup(maps, "base", sb, "base_prices", "cost_price", network, bundle)
    if margin_discount is None and agent_base is not None and cfg.get("respect_agent_floor", True):
        # No real DataMart cost on file (Telecel / AirtelTigo today): the agent base price stands in for the cost,
        # so every network is guarded the same way and a discount can never push the sale under the agent price.
        margin_discount = _room(price_d, agent_base, cfg) * cfg["margin_share_pct"] / Decimal("100")
    if agent_base is not None and cfg.get("respect_agent_floor", True):
        # With the real cost known the profit is already protected above, so the agent price is only a floor on what
        # the customer pays. Without it, the agent price stands in for the cost (plus fee and minimum profit).
        ceiling = max(Decimal("0.00"), price_d - agent_base) if real_cost is not None else _room(price_d, agent_base, cfg)
    elif real_cost is not None:
        ceiling = _room(price_d, real_cost, cfg)
    else:
        ceiling = (price_d * cfg["no_cost_max_pct"] / Decimal("100")).quantize(CENT, ROUND_DOWN)
    return ceiling, margin_discount


def margin_cap(sb, network: Any, bundle: Any, price: Any, cfg: dict) -> Optional[Decimal]:
    """Kept for callers/tests that only want the ceiling."""
    return discount_limits(sb, network, bundle, price, cfg)[0]


def compute(price: Any, cfg: dict, max_discount: Optional[Decimal] = None,
            margin_discount: Optional[Decimal] = None) -> dict:
    """Pure maths. price 5.00 at 4% / 100 XERA per GHS -> discount 0.20, 20 XERA, pay 4.80.
    `margin_discount` (from the real cost) replaces the percentage when known; `max_discount` is an absolute
    ceiling in GHS; max_pct and max_discount_ghs always apply on top. Margin discounts round DOWN to 0.05."""
    price_d = _dec(price, Decimal("0")).quantize(CENT, ROUND_HALF_UP)
    pct = min(cfg["discount_pct"], cfg["max_pct"])
    if margin_discount is not None:
        discount = (margin_discount / Decimal("0.05")).to_integral_value(ROUND_DOWN) * Decimal("0.05")
        discount = discount.quantize(CENT)
    else:
        discount = (price_d * pct / Decimal("100")).quantize(CENT, ROUND_HALF_UP)
    hard_cap = (price_d * cfg["max_pct"] / Decimal("100")).quantize(CENT, ROUND_DOWN)
    discount = min(discount, hard_cap)
    if max_discount is not None:
        discount = min(discount, max_discount)
    if cfg.get("max_discount_ghs") is not None:
        discount = min(discount, cfg["max_discount_ghs"])
    if price_d <= 0 or discount <= 0 or discount >= price_d:
        discount = Decimal("0.00")
    xera = (discount * cfg["xera_per_ghs"]).quantize(XERA_UNIT, ROUND_HALF_UP)
    final = price_d - discount
    return {
        "list_price": price_d,
        "discount_ghs": discount,
        "xera_amount": xera,
        "final_price": final,
        "final_pesewas": int((final * 100).to_integral_value(ROUND_HALF_UP)),
    }


def _scalar(res) -> Decimal:
    data = getattr(res, "data", res)
    if isinstance(data, list):
        data = data[0] if data else 0
    if isinstance(data, dict):
        data = next(iter(data.values()), 0)
    return _dec(data, Decimal("0"))


def _kyc_verified(sb, user_id: int) -> bool:
    res = sb.table("xera_kyc").select("status").eq("user_id", user_id).limit(1).execute()
    row = (res.data or [None])[0]
    return bool(row and row.get("status") == "VERIFIED")


# A brief Supabase hiccup must not hide the discount. The lookup is tried twice, and if both tries fail the last
# good answer for that user (up to _LOOKUP_STALE_SECONDS old) is used for the QUOTE only. place_hold() still checks
# the real balance, so a stale answer can never let someone spend XERA they do not have.
_LOOKUP_STALE_SECONDS = 90
_LOOKUP_FRESH_SECONDS = 45     # a quote shown on screen may reuse an answer this young; an order never does (fresh=True)
_lookup_cache: dict = {}


def _lookup_user(sb, user_id: int, fresh: bool = False):
    """(verified, spendable). Quotes reuse an answer under 45s old, orders (fresh=True) always ask the database.
    One quick retry; falls back to a recent good answer if both tries fail."""
    if not fresh:
        hit = _lookup_cache.get(int(user_id))
        if hit and time.monotonic() - hit[0] <= _LOOKUP_FRESH_SECONDS:
            return hit[1], hit[2]
    last_exc = None
    for attempt in range(2):
        try:
            verified = _kyc_verified(sb, user_id)
            spendable = _scalar(sb.rpc("xera_discount_spendable", {"p_user_id": int(user_id)}).execute())
            if len(_lookup_cache) > 5000:
                _lookup_cache.clear()
            _lookup_cache[int(user_id)] = (time.monotonic(), bool(verified), spendable)
            return verified, spendable
        except Exception as exc:
            last_exc = exc
            if attempt == 0:
                time.sleep(0.4)
    cached = _lookup_cache.get(int(user_id))
    if cached and time.monotonic() - cached[0] <= _LOOKUP_STALE_SECONDS:
        logger.warning("XERA DISCOUNT: lookup failed twice for user %s, using a recent answer: %s", user_id, last_exc)
        return cached[1], cached[2]
    raise last_exc


def quote(sb, user_id: Optional[int], price: Any, cfg: Optional[dict] = None,
          network: Any = None, bundle: Any = None, maps: Optional[dict] = None,
          user_status: Optional[tuple] = None, fresh: bool = False) -> dict:
    """
    What the user would get. Never raises for 'not eligible': returns eligible=False plus a
    reason and message so the page can show the normal price with a short note.
    """
    cfg = cfg or load_config(sb)
    ceiling, margin_disc = discount_limits(sb, network, bundle, price, cfg, maps)
    calc = compute(price, cfg, ceiling, margin_disc)
    out = {
        "enabled": bool(cfg["enabled"]),
        "eligible": False,
        "reason": "",
        "message": "",
        "list_price": float(calc["list_price"]),
        "discount_ghs": float(calc["discount_ghs"]),
        "xera_amount": float(calc["xera_amount"]),
        "final_price": float(calc["final_price"]),
        "final_pesewas": calc["final_pesewas"],
        "xera_per_ghs": float(cfg["xera_per_ghs"]),
        "spendable": 0.0,
        "xera_short": 0.0,
        "verified": False,
        "xera_if_verified": float(calc["xera_amount"]),
        "hold_minutes": cfg["hold_minutes"],
        "_calc": calc,
    }
    if not cfg["enabled"]:
        out.update(reason="disabled", message="The XERA discount is not available right now.")
        return out
    if not user_id:
        out.update(reason="not_signed_in", message="Sign in to use your XERA discount.")
        return out
    if calc["discount_ghs"] <= 0:
        out.update(reason="no_discount", message="No XERA discount on this bundle.")
        return out
    try:
        verified, spendable = user_status if user_status is not None else _lookup_user(sb, user_id, fresh)
        if not verified:
            mult = cfg["unverified_multiplier"]
            if mult <= 0:
                out.update(reason="kyc_required",
                           message="Verify your identity in the XERA app to use your XERA discount.")
                return out
            # Same cash discount, more XERA for accounts that have not done KYC.
            calc = dict(calc)
            calc["xera_amount"] = (calc["xera_amount"] * mult).quantize(XERA_UNIT, ROUND_HALF_UP)
            out["_calc"] = calc
            out["xera_amount"] = float(calc["xera_amount"])
        out["verified"] = bool(verified)
    except Exception as exc:
        logger.warning("XERA DISCOUNT: quote lookup failed for user %s: %s", user_id, exc)
        out.update(reason="unavailable", message="The XERA discount is unavailable right now.")
        return out

    out["spendable"] = float(spendable)
    if spendable < calc["xera_amount"]:
        short = (calc["xera_amount"] - spendable).quantize(XERA_UNIT)
        out.update(reason="insufficient_xera", xera_short=float(short),
                   message=f"Earn {short.normalize():f} more XERA to get GH₵ {calc['discount_ghs']} off.")
        return out
    out.update(eligible=True, reason="ok", message="")
    return out


# ---- All bundles at once -------------------------------------------------------------------------------------
# The shop asks for this ONCE when EVOSDATA opens (instead of once per bundle). It costs a handful of queries however
# many bundles there are, and the answer is kept 60 seconds per user. It is only what the screen shows: the order
# itself (create_order / wallet buy) always asks again with fresh=True and place_hold() checks the real balance.
_BATCH_SECONDS = 60
_batch_cache: dict = {}


def _cost_map(sb, table: str, col: str) -> dict:
    """{(NETWORK, bundle): cost}. Raises on a failed read: a half-loaded map would give wrong discounts."""
    out: dict = {}
    rows = sb.table(table).select(f"network,bundle,{col}").limit(5000).execute().data or []
    for r in rows:
        v = _dec(r.get(col), Decimal("0"))
        if v > 0:
            out[(str(r.get("network")).upper(), str(r.get("bundle")))] = v
    return out


def quote_all(sb, user_id: int, cfg: Optional[dict] = None) -> dict:
    """{"enabled": bool, "quotes": {"MTN|1GB": <public quote>, ...}} for every bundle that has a discount.
    {"unavailable": True} when it could not be worked out: the page then falls back to one quote per bundle."""
    cfg = cfg or load_config(sb)
    if not cfg["enabled"]:
        return {"enabled": False}
    uid = int(user_id)
    hit = _batch_cache.get(uid)
    if hit and time.monotonic() - hit[0] <= _BATCH_SECONDS:
        return hit[1]
    try:
        status = _lookup_user(sb, uid)
        prices = all_price_rows(sb, "network,bundle,price")
        maps = {"cost": _cost_map(sb, "data_bundle_costs", "cost"), "base": _cost_map(sb, "base_prices", "cost_price")}
    except Exception as exc:
        logger.warning("XERA DISCOUNT: all-bundles quote failed for user %s: %s", uid, exc)
        return {"unavailable": True}
    quotes = {}
    for r in prices:
        try:
            net, bun = str(r["network"]).upper(), str(r["bundle"])
            q = quote(sb, uid, float(r["price"]), cfg, network=net, bundle=bun, maps=maps, user_status=status)
        except Exception as exc:
            logger.warning("XERA DISCOUNT: skipped bundle %s: %s", r, exc)
            continue
        if q["reason"] == "no_discount":
            continue
        quotes[f"{net}|{bun}"] = public_quote(q)
    out = {"enabled": True, "quotes": quotes}
    if len(_batch_cache) > 2000:
        _batch_cache.clear()
    _batch_cache[uid] = (time.monotonic(), out)
    return out


def public_quote(q: dict) -> dict:
    """Quote without internal fields, safe to return to the browser."""
    return {k: v for k, v in q.items() if not k.startswith("_")}


def place_hold(sb, user_id: int, order_ref: str, q: dict, cfg: Optional[dict] = None) -> None:
    """Hold the XERA for this order. Raises DiscountError if the balance is no longer enough."""
    cfg = cfg or load_config(sb)
    calc = q["_calc"]
    try:
        sb.rpc("xera_discount_hold", {
            "p_user_id": int(user_id),
            "p_order_ref": order_ref,
            "p_xera": str(calc["xera_amount"]),
            "p_discount_ghs": str(calc["discount_ghs"]),
            "p_minutes": int(cfg["hold_minutes"]),
        }).execute()
        _batch_cache.pop(int(user_id), None)      # the balance just changed: the saved answers are out of date
        _lookup_cache.pop(int(user_id), None)
    except Exception as exc:
        text = str(exc)
        if "insufficient_balance" in text:
            raise DiscountError("insufficient_xera",
                                "Your XERA balance changed. Please check the price again.")
        if "wallet_not_found" in text or "wallet_not_active" in text:
            raise DiscountError("wallet_unavailable", "Your XERA wallet is not available for a discount.")
        logger.error("XERA DISCOUNT: hold failed for user %s ref %s: %s", user_id, order_ref, exc)
        raise DiscountError("unavailable", "The XERA discount is unavailable right now.")


def consume(sb, order_ref: Optional[str]) -> Optional[dict]:
    """
    Payment confirmed -> turn the hold into the real debit. Idempotent, and it never raises:
    the customer has paid, so a problem here must not stop the order being fulfilled.
    """
    if not order_ref:
        return None
    try:
        res = sb.rpc("xera_discount_consume", {"p_order_ref": order_ref}).execute()
        data = getattr(res, "data", None)
        row = data[0] if isinstance(data, list) and data else data
        if isinstance(row, dict) and row.get("id") is None:
            return None  # composite NULL: this order had no XERA discount
        if isinstance(row, dict) and (row.get("late") or float(row.get("shortfall") or 0) > 0):
            logger.warning("XERA DISCOUNT: ref %s honoured with late=%s shortfall=%s",
                           order_ref, row.get("late"), row.get("shortfall"))
        return row if isinstance(row, dict) else None
    except Exception as exc:
        logger.error("XERA DISCOUNT: consume failed for ref %s: %s", order_ref, exc)
        return None


def release(sb, order_ref: Optional[str]) -> None:
    """The order will not be paid: free the held XERA. Never raises."""
    if not order_ref:
        return
    try:
        sb.rpc("xera_discount_release", {"p_order_ref": order_ref}).execute()
    except Exception as exc:
        logger.error("XERA DISCOUNT: release failed for ref %s: %s", order_ref, exc)


# An order in one of these states has been paid (the customer was charged), whatever its hold says.
_PAID_STATES = ("paid", "processing", "successful")


def reconcile_paid_orders(sb, lookback_hours: int = 72) -> int:
    """
    Safety sweep: a discount order that has been PAID must always have its XERA taken.
    Finds holds that are still HELD / RELEASED / EXPIRED whose order is already paid or delivered, and
    consumes them (consume is idempotent and honours late payments). Never raises. Returns how many it settled.
    """
    settled = 0
    try:
        since = (datetime.now(timezone.utc) - timedelta(hours=lookback_hours)).isoformat()
        holds = (sb.table("xera_discount_holds").select("order_ref,status")
                 .in_("status", ["HELD", "RELEASED", "EXPIRED"]).gte("created_at", since).execute().data or [])
        for h in holds:
            ref = h.get("order_ref")
            if not ref:
                continue
            if str(ref).startswith("EVOS-GPT-"):    # an EVOSGPT plan purchase
                rows = sb.table("evosgpt_purchases").select("status").eq("reference", ref).limit(1).execute().data or []
                is_paid = bool(rows) and str(rows[0].get("status") or "").lower() == "paid"
            else:                                   # an EVOS Data order
                rows = sb.table("orders").select("status,datamart_ref").eq("paystack_ref", ref).limit(1).execute().data or []
                o = rows[0] if rows else {}
                is_paid = bool(rows) and bool(o.get("datamart_ref") or str(o.get("status") or "").lower() in _PAID_STATES)
            if is_paid:
                if consume(sb, ref) is not None:
                    settled += 1
                    logger.warning("XERA DISCOUNT: reconciled paid order %s (hold was %s)", ref, h.get("status"))
    except Exception as exc:
        logger.error("XERA DISCOUNT: reconcile failed: %s", exc)
    return settled
