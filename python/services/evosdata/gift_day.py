"""
Free gift day (EVOS Data), mounted under /api/evosdata/gift-day.

Rules (as agreed with the owner):
  * A gift day is the default weekday (Saturday) or an extra day the Owner picks in the Owner console.
    The default is never changed by adding an extra day. The Owner can also switch a default day off.
  * On a gift day the Owner generates a set of codes (7 letters/numbers) and pastes them in the channel.
    The bell only shows "Free data" on a gift day that has codes.
  * A customer qualifies with an account and at least `min_purchases` (default 2) PAID data purchases that day
    (card or wallet; free gifts and spin prizes do not count). Day = UTC, which is Ghana time.
  * One code = one person. One person may win `codes_per_person` times a day (Owner setting). Each win takes a
    numbered slot (unique index gift_codes_win_slot), so requests sent together cannot pass the limit.
  * The gift is picked at random when the code is used (the Owner sets the gifts and their chances):
        DATA  1GB      -> the winner picks the phone number and network (a normal order, price 0, source 'gift_day')
        XERA           -> credited to the Hub balance (spendable, never claimable on-chain, like the Spin gift)
        CEDI           -> credited to the customer wallet
  * Daily limits set by the Owner: budget in cedis (data counted at a set cost per gift) and XERA. A gift that would
    pass a limit is not picked. When nothing fits the answer is "gifts finished" and the code is NOT used up.
  * XERA and wallet payouts are idempotent on the reference 'gift-day:<code id>', so a retry never pays twice.
  * Wrong codes are rate limited per account and per IP.

Customer endpoints (X-User-Token):
    GET  /gift-day/status?user_id=
    POST /gift-day/redeem     {user_id, code}
    POST /gift-day/claim-data {user_id, code_id, phone, network}
Owner endpoints are in xera/routes_admin_gifts.py (Owner only).
"""

from __future__ import annotations

import logging
import random
import re
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from services.evosdata import spin
from utils.rate_limit import limiter

logger = logging.getLogger("gift_day")

# 31 characters: no 0/O, 1/I/L, so a code read from a chat message is never mistyped.
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LEN = 7
KINDS = ("DATA", "XERA", "CEDI")
EXCLUDED_SOURCES = ("spin", "gift_day")     # free orders never count as a purchase
CLAIM_WINDOW_DAYS = 7                       # a won data gift must be sent to a number within this time
MAX_CODES_PER_DAY = 500
MAX_WRONG_TRIES, WRONG_WINDOW_SECONDS = 8, 15 * 60

_rng = random.SystemRandom()
_wrong: dict = {}      # user id -> [timestamps of wrong codes]


# ============================================================================
# PURE LOGIC (no database; covered by tests)
# ============================================================================

def make_code() -> str:
    return "".join(_rng.choice(ALPHABET) for _ in range(CODE_LEN))


def clean_code(raw: str) -> str:
    """What a customer typed, as a code: spaces and dashes dropped, upper case. '' when it cannot be a code."""
    s = re.sub(r"[\s\-_]", "", str(raw or "")).upper()
    return s if len(s) == CODE_LEN and all(c in ALPHABET for c in s) else ""


def is_gift_day(d: date, cfg: dict, override: Optional[str]) -> bool:
    """override is the kind in gift_days for that date: 'extra', 'off' or None."""
    if override == "extra":
        return True
    if override == "off":
        return False
    return bool(cfg.get("enabled", True)) and d.weekday() == int(cfg.get("default_weekday", 5))


def validate_pool(pool) -> List[dict]:
    """The gifts the Owner set, checked. Raises ValueError with a plain message."""
    if not isinstance(pool, list) or not (1 <= len(pool) <= 12):
        raise ValueError("Add between 1 and 12 gifts.")
    out, total = [], 0.0
    for g in pool:
        kind = str(g.get("kind", "")).upper()
        if kind not in KINDS:
            raise ValueError("A gift must be DATA, XERA or CEDI.")
        amount, pct = float(g.get("amount", 0)), float(g.get("pct", 0))
        if pct < 0 or pct > 100:
            raise ValueError("A chance must be between 0 and 100.")
        if kind == "DATA" and (amount != int(amount) or not 1 <= amount <= 10):
            raise ValueError("A data gift is a whole number of GB, 1 to 10.")
        if kind == "XERA" and not 1 <= amount <= 1000:
            raise ValueError("A XERA gift is between 1 and 1000.")
        if kind == "CEDI" and not 0.1 <= amount <= 100:
            raise ValueError("A wallet gift is between GH\u20b50.10 and GH\u20b5100.")
        out.append({"kind": kind, "amount": amount, "pct": pct})
        total += pct
    if abs(total - 100.0) > 0.01:
        raise ValueError(f"The chances add up to {total:g}%. They must add up to 100%.")
    return out


def _cost_cedi(g: dict, cfg: dict) -> float:
    if g["kind"] == "CEDI":
        return float(g["amount"])
    if g["kind"] == "DATA":
        return float(cfg.get("data_gift_cost_cedi", 5)) * float(g["amount"])
    return 0.0


def pick_reward(cfg: dict, given_cedi: float, given_xera: float, roll: Optional[float] = None) -> Optional[dict]:
    """One gift, chosen by chance among the gifts that still fit today's limits. None = gifts finished.
    `roll` (0..1) is only for tests."""
    cap_cedi, cap_xera = float(cfg.get("budget_cap_cedi", 0)), float(cfg.get("xera_cap", 0))
    fits = []
    for g in cfg.get("pool") or []:
        if g["pct"] <= 0:
            continue
        if g["kind"] == "XERA":
            if given_xera + float(g["amount"]) > cap_xera + 1e-9:
                continue
        elif given_cedi + _cost_cedi(g, cfg) > cap_cedi + 1e-9:
            continue
        fits.append(g)
    if not fits:
        return None
    total = sum(g["pct"] for g in fits)
    r = (_rng.random() if roll is None else roll) * total
    acc = 0.0
    for g in fits:
        acc += g["pct"]
        if r < acc:
            return g
    return fits[-1]


def purchases_needed(have: int, need: int) -> int:
    return max(0, int(need) - int(have))


# ============================================================================
# DATABASE HELPERS
# ============================================================================

def _db():
    return spin._db()


def _main():
    return spin._main()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def today() -> date:
    return _now().date()


def load_config() -> dict:
    rows = _db().table("gift_day_config").select("*").eq("id", 1).limit(1).execute().data or []
    cfg = dict(rows[0]) if rows else {}
    cfg.setdefault("enabled", True)
    cfg.setdefault("default_weekday", 5)
    cfg.setdefault("min_purchases", 2)
    cfg.setdefault("codes_per_person", 1)       # 1 until the migration has added the setting
    cfg.setdefault("pool", [])
    cfg.setdefault("budget_mode", "fixed")
    cfg.setdefault("profit_pct", 30)
    cfg.setdefault("profit_days", 3)
    cfg.setdefault("pool_min", 0)
    cfg.setdefault("pool_max", 0)
    return cfg


def override_for(d: date) -> Optional[str]:
    rows = _db().table("gift_days").select("kind").eq("gift_date", d.isoformat()).limit(1).execute().data or []
    return rows[0]["kind"] if rows else None


def day_totals(d: date) -> dict:
    """Codes and what was given on one gift day."""
    rows = _db().table("gift_codes").select("status,reward_kind,reward_amount").eq("gift_date", d.isoformat()).execute().data or []
    cedi = xera = gb = 0.0
    used = open_ = 0
    for r in rows:
        if r["status"] == "open":
            open_ += 1
        elif r["status"] == "used":
            used += 1
            amt = float(r.get("reward_amount") or 0)
            if r["reward_kind"] == "CEDI":
                cedi += amt
            elif r["reward_kind"] == "XERA":
                xera += amt
            elif r["reward_kind"] == "DATA":
                gb += amt
    return {"codes": len(rows), "open": open_, "used": used, "given_cedi": cedi, "given_xera": xera, "given_gb": gb}


def budget_info(cfg: dict, d: Optional[date] = None) -> dict:
    """Today's gift pool (fixed / auto from profit / manual override) with the numbers behind it."""
    from services.evosdata import gift_budget
    return gift_budget.effective_budget(_db(), cfg, d or today(), spin._PAID_STATUSES, EXCLUDED_SOURCES)


def spent_cedi(totals: dict, cfg: dict) -> float:
    return totals["given_cedi"] + totals["given_gb"] * float(cfg.get("data_gift_cost_cedi", 5))


def day_status(d: Optional[date] = None) -> dict:
    """Is it a gift day with codes? Used by the bell and by redeem."""
    d = d or today()
    cfg = load_config()
    is_day = is_gift_day(d, cfg, override_for(d))
    totals = day_totals(d) if is_day else {"codes": 0, "open": 0, "used": 0}
    return {"date": d.isoformat(), "is_gift_day": is_day, "cfg": cfg, "totals": totals,
            "active": bool(is_day and totals["codes"] > 0)}


def count_purchases(user_id: int, d: date) -> int:
    start = datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    rows = (_db().table("orders").select("id,source,price").eq("user_id", user_id)
            .in_("status", spin._PAID_STATUSES)
            .gte("created_at", start.isoformat()).lt("created_at", end.isoformat()).execute().data or [])
    return sum(1 for r in rows if r.get("source") not in EXCLUDED_SOURCES and float(r.get("price") or 0) > 0)


def wins_today(user_id: int, d: date) -> List[dict]:
    """What this person has already won on this gift day, oldest first."""
    rows = _db().table("gift_codes").select("*").eq("used_by", user_id).eq("gift_date", d.isoformat()).execute().data or []
    return sorted(rows, key=lambda r: str(r.get("used_at") or ""))


def codes_limit(cfg: dict) -> int:
    return max(1, int(cfg.get("codes_per_person") or 1))


def _used_up_message(limit: int) -> str:
    if limit == 1:
        return "You already won a gift today. See you on the next gift day."
    return f"You already used your {limit} codes today. See you on the next gift day."


def _too_many_wrong(user_id: int) -> bool:
    now = time.time()
    ts = [t for t in _wrong.get(user_id, []) if now - t < WRONG_WINDOW_SECONDS]
    _wrong[user_id] = ts
    return len(ts) >= MAX_WRONG_TRIES


def _note_wrong(user_id: int) -> None:
    _wrong.setdefault(user_id, []).append(time.time())


def _audit(actor, action: str, detail: dict) -> None:
    try:
        _db().table("gift_day_audit").insert({"actor": actor, "action": action, "detail": detail}).execute()
    except Exception as exc:   # an audit failure never blocks a customer
        logger.error("GIFT DAY: audit insert failed: %s", exc)


# ---- payouts -------------------------------------------------------------------------------

def settle_payout(row: dict) -> bool:
    """Pay a XERA or wallet gift. Safe to call again (idempotent on 'gift-day:<id>'). Never raises. True once paid."""
    db = _db()
    ref = f"gift-day:{row['id']}"
    try:
        amount = float(row.get("reward_amount") or 0)
        if row["reward_kind"] == "XERA":
            bal = spin._rpc_value(db.rpc("gift_day_credit_xera", {"p_user_id": int(row["used_by"]),
                                                                  "p_amount": str(int(amount)), "p_reference": ref}).execute())
            if bal is None:      # XERA wallet not active yet: stays pending and is retried on the next visit
                return False
        elif row["reward_kind"] == "CEDI":
            db.rpc("customer_wallet_credit", {"p_user_id": int(row["used_by"]), "p_amount": f"{amount:.2f}",
                                              "p_reference": ref, "p_note": "Free gift day"}).execute()
        else:
            return False
        db.table("gift_codes").update({"payout": "paid"}).eq("id", row["id"]).eq("payout", "pending").execute()
        row["payout"] = "paid"
        return True
    except Exception as exc:
        logger.error("GIFT DAY: payout failed for code %s (retried on the next visit): %s", row.get("id"), exc)
        return False


def settle_pending(user_id: int) -> None:
    rows = (_db().table("gift_codes").select("*").eq("used_by", user_id).eq("payout", "pending").limit(5).execute().data or [])
    for r in rows:
        settle_payout(r)


def _pending_data(user_id: int) -> Optional[dict]:
    rows = (_db().table("gift_codes").select("*").eq("used_by", user_id).eq("payout", "pick_number")
            .order("used_at", desc=True).limit(1).execute().data or [])
    if not rows:
        return None
    r = rows[0]
    if _now() - spin._parse_dt(r["used_at"]) > timedelta(days=CLAIM_WINDOW_DAYS):
        _db().table("gift_codes").update({"payout": "expired"}).eq("id", r["id"]).eq("payout", "pick_number").execute()
        return None
    gb = int(float(r["reward_amount"]))
    return {"code_id": r["id"], "gb": gb, "networks": spin.available_networks(gb)}


def _won_view(r: dict) -> dict:
    return {"kind": r["reward_kind"], "amount": float(r.get("reward_amount") or 0), "payout": r.get("payout")}


# ============================================================================
# API
# ============================================================================

router = APIRouter(prefix="/gift-day", tags=["gift-day"])


class RedeemBody(BaseModel):
    user_id: int
    code: str


class ClaimBody(BaseModel):
    user_id: int
    code_id: int
    phone: str
    network: str


_pub = {"at": 0.0, "val": {"active": False}}


@router.get("/public")
@limiter.limit("300/minute")
def public_status(request: Request):
    """Signed-out safe: 'is there a free gift day with codes today' + how many purchases it takes (for the Hub tab and guests). No codes, no counts."""
    now = time.time()
    if now - _pub["at"] > 20:
        try:
            st = day_status()
            _pub["val"] = {"active": bool(st["active"] and st["totals"]["open"] > 0), "date": st["date"],
                            "needed": int(st["cfg"].get("min_purchases", 2))}
            _pub["at"] = now
        except Exception as exc:
            # A failed look-up must NOT turn the tab off for everyone: keep the last good answer and retry in 5s.
            logger.error("GIFT DAY: public status failed, keeping the last answer: %s", exc)
            _pub["at"] = now - 15
    return _pub["val"]


@router.get("/status")
def status(request: Request, user_id: int):
    _main().require_user(request, user_id)
    st = day_status()
    settle_pending(user_id)
    won = wins_today(user_id, today())
    limit = codes_limit(st["cfg"])
    left = max(0, limit - len(won))
    need = int(st["cfg"].get("min_purchases", 2))
    have = count_purchases(user_id, today()) if st["active"] else 0
    totals = st["totals"]
    return {
        "status": "ok",
        "active": st["active"],                       # the bell shows only when this is true
        "date": st["date"],
        "purchases": have, "needed": need,
        "qualified": have >= need,
        # set only once no codes are left, so the screens keep offering the code box until then
        "won_today": _won_view(won[-1]) if won and not left else None,
        "codes_per_person": limit, "codes_left": left,
        "gifts_finished": bool(st["active"] and totals["open"] == 0),
        "pending_data": _pending_data(user_id),
    }


@router.post("/redeem")
def redeem(request: Request, body: RedeemBody):
    m = _main()
    user_id = m.require_user(request, body.user_id)
    db = _db()
    if _too_many_wrong(user_id):
        raise HTTPException(429, "Too many wrong codes. Wait a few minutes and try again.")

    st = day_status()
    if not st["active"]:
        raise HTTPException(400, "There is no free gift today.")
    d = today()

    code = clean_code(body.code)
    rows = db.table("gift_codes").select("*").eq("code", code).limit(1).execute().data if code else []
    if not rows or rows[0]["gift_date"] != d.isoformat() or rows[0]["status"] == "void":
        _note_wrong(user_id)
        raise HTTPException(404, "That code is not valid today. Check it and try again.")
    row = rows[0]
    if row["status"] == "used":
        raise HTTPException(409, "That code was already used.")

    limit = codes_limit(st["cfg"])
    if len(wins_today(user_id, d)) >= limit:
        raise HTTPException(409, _used_up_message(limit))

    need = int(st["cfg"].get("min_purchases", 2))
    have = count_purchases(user_id, d)
    if have < need:
        raise HTTPException(403, f"Buy data {purchases_needed(have, need)} more time(s) today to use this code. "
                                 f"You have made {have} of {need} purchases.")

    totals = day_totals(d)
    cfg_now = st["cfg"]
    try:
        b = budget_info(cfg_now, d)
        if b["mode"] != "fixed":
            cfg_now = {**cfg_now, "budget_cap_cedi": b["pool"]}
    except Exception as exc:       # never block a winner because the profit look-up failed: use the fixed budget
        logger.error("GIFT DAY: budget look-up failed, using the fixed budget: %s", exc)
    gift = pick_reward(cfg_now, spent_cedi(totals, cfg_now), totals["given_xera"])
    if gift is None:
        raise HTTPException(409, "Today's gifts are finished. Your code was not used.")

    payout = {"DATA": "pick_number"}.get(gift["kind"], "pending")
    upd, mine = None, []
    # A clash on the slot means another request by the same person got it first: look again and take the next one.
    for _ in range(limit):
        mine = wins_today(user_id, d)
        if len(mine) >= limit:
            raise HTTPException(409, _used_up_message(limit))
        win = {"status": "used", "used_by": user_id, "used_at": _now().isoformat(),
               "reward_kind": gift["kind"], "reward_amount": gift["amount"], "payout": payout}
        if limit > 1:
            taken = {int(r.get("win_no") or 1) for r in mine}
            win["win_no"] = next(n for n in range(1, limit + 1) if n not in taken)
        try:
            # Atomic: only the request whose update changes the row wins the code.
            upd = db.table("gift_codes").update(win).eq("id", row["id"]).eq("status", "open").execute()
            break
        except Exception as exc:
            logger.warning("GIFT DAY: could not save win for user %s: %s", user_id, exc)
    if upd is None:
        raise HTTPException(409, "Could not save your gift. Try the code again.")
    if not upd.data:
        raise HTTPException(409, "That code was already used.")

    won = upd.data[0]
    if gift["kind"] in ("XERA", "CEDI"):
        settle_payout(won)
    return {"status": "won", **_won_view(won), "code_id": won["id"], "codes_left": max(0, limit - len(mine) - 1),
            "needs_number": gift["kind"] == "DATA",
            "networks": spin.available_networks(int(gift["amount"])) if gift["kind"] == "DATA" else None}


@router.post("/claim-data")
def claim_data(request: Request, body: ClaimBody):
    m = _main()
    user_id = m.require_user(request, body.user_id)
    db = _db()

    network = body.network.strip().upper()
    if network in ("VODAFONE", "VODA"):
        network = "TELECEL"
    if network not in spin.NETWORKS:
        raise HTTPException(400, "Choose MTN, AirtelTigo or Telecel")
    phone = m.normalise_phone(body.phone)

    rows = db.table("gift_codes").select("*").eq("id", body.code_id).eq("used_by", user_id).limit(1).execute().data
    if not rows:
        raise HTTPException(404, "Gift not found")
    row = rows[0]
    if row["payout"] == "claimed":
        raise HTTPException(409, "This gift was already sent")
    if row["reward_kind"] != "DATA" or row["payout"] != "pick_number":
        raise HTTPException(400, "Nothing to send")
    if _now() - spin._parse_dt(row["used_at"]) > timedelta(days=CLAIM_WINDOW_DAYS):
        db.table("gift_codes").update({"payout": "expired"}).eq("id", row["id"]).execute()
        raise HTTPException(410, "This gift has expired")

    gb = int(float(row["reward_amount"]))
    if not spin.network_rule_ok(network, gb):
        raise HTTPException(400, f"Telecel/Vodafone starts at {spin.TELECEL_MIN_PRIZE_GB}GB. Pick MTN or AirtelTigo for this gift.")
    bundle_row = spin._find_bundle(network, gb)
    if not bundle_row:
        raise HTTPException(400, f"{gb}GB is not available on that network right now. Pick another network.")

    claim = (db.table("gift_codes")
             .update({"payout": "claimed", "claim_phone": phone, "claim_network": network, "claimed_at": _now().isoformat()})
             .eq("id", row["id"]).eq("payout", "pick_number").execute())
    if not claim.data:
        raise HTTPException(409, "This gift was already sent")

    evos_ref = f"EVOS-{uuid.uuid4().hex[:8].upper()}"
    paystack_ref = f"EVOS-GIFT-{row['id']}-{uuid.uuid4().hex[:6].upper()}"
    try:
        order = db.table("orders").insert({
            "user_id": user_id, "guest_email": None, "network": network, "bundle": bundle_row["bundle"],
            "price": 0, "phone_number": phone, "paystack_ref": paystack_ref, "evosdata_ref": evos_ref,
            "status": "processing", "source": "gift_day",
        }).execute().data[0]
    except Exception as exc:
        logger.error("GIFT DAY: order insert failed for code %s: %s", row["id"], exc)
        db.table("gift_codes").update({"payout": "pick_number", "claim_phone": None, "claim_network": None,
                                       "claimed_at": None}).eq("id", row["id"]).execute()
        raise HTTPException(500, "Could not create your gift order. Please try again.")

    db.table("gift_codes").update({"order_id": order["id"]}).eq("id", row["id"]).execute()

    delivery = "queued"
    try:
        db.table("orders").update(spin._dispatch(order)).eq("id", order["id"]).execute()
        delivery = "sent"
    except Exception as exc:
        # Left 'processing' with no provider reference: retry_stuck_orders() picks it up, so the win is never lost.
        logger.error("GIFT DAY: first dispatch of order %s failed (%s) - retry job will handle it", order["id"], exc)

    return {"status": "claimed", "delivery": delivery, "gb": gb, "network": network, "phone": phone, "reference": evos_ref}


def install(app) -> None:
    app.include_router(router)
    logger.info("GIFT DAY: mounted at /gift-day")
