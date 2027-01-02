"""
Owner console: Weekend gifts (free gift day). Mounted in main.py at /api/admin/gift-day.

OWNER ONLY, every call (reads show who won, so they are owner-only too). The Owner id always comes from the verified
admin token. Nothing here is automatic: the Owner picks the day, the gifts, and generates the codes by hand.

  GET    /overview                 config, today, extra days, totals
  PUT    /config                   gifts + chances, limits, default weekday, min purchases, on/off
  POST   /days                     {date, kind: extra|off}   add an extra gift day (or switch a default day off)
  DELETE /days/{date}              remove it
  GET    /codes?date=              the codes of a day with their status and winner id
  POST   /codes                    {date, count}             generate codes (the full list is returned once, to copy)
  POST   /codes/void               {date}                    cancel the unused codes of a day
"""
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from main import limiter
from xera import central_authz as authz

logger = logging.getLogger(__name__)
router = APIRouter(include_in_schema=False)


def _owner(authorization: str) -> int:
    uid = authz.admin_id(authorization)
    if not authz.is_owner(uid):
        raise HTTPException(status_code=403, detail="Only the Owner can manage gift days.")
    return uid


def _gd():
    from services.evosdata import gift_day
    return gift_day


def _parse(d: str) -> date:
    try:
        return date.fromisoformat(d)
    except Exception:
        raise HTTPException(status_code=400, detail="That date is not valid.")


class ConfigBody(BaseModel):
    enabled: Optional[bool] = None
    default_weekday: Optional[int] = Field(default=None, ge=0, le=6)
    min_purchases: Optional[int] = Field(default=None, ge=1, le=20)
    codes_per_person: Optional[int] = Field(default=None, ge=1, le=20)
    pool: Optional[list] = None
    budget_cap_cedi: Optional[float] = Field(default=None, ge=0, le=100000)
    data_gift_cost_cedi: Optional[float] = Field(default=None, ge=0, le=1000)
    xera_cap: Optional[float] = Field(default=None, ge=0, le=1000000)
    budget_mode: Optional[str] = Field(default=None, pattern="^(fixed|auto)$")
    profit_pct: Optional[float] = Field(default=None, ge=0, le=100)
    profit_days: Optional[int] = Field(default=None, ge=1, le=30)
    pool_min: Optional[float] = Field(default=None, ge=0, le=100000)
    pool_max: Optional[float] = Field(default=None, ge=0, le=100000)
    pool_override: Optional[float] = Field(default=None, ge=0, le=100000)   # for today only
    clear_override: Optional[bool] = None


class DayBody(BaseModel):
    date: str
    kind: str = Field(pattern="^(extra|off)$")


class CodesBody(BaseModel):
    date: str
    count: int = Field(ge=1, le=500)


class VoidBody(BaseModel):
    date: str


@router.get("/overview")
@limiter.limit("60/minute")
def overview(request: Request, authorization: str = Header(default="")):
    _owner(authorization)
    gd = _gd()
    db = gd._db()
    cfg = gd.load_config()
    d = gd.today()
    days = db.table("gift_days").select("*").gte("gift_date", (d - timedelta(days=1)).isoformat()).order("gift_date").limit(60).execute().data or []
    totals = gd.day_totals(d)
    is_day = gd.is_gift_day(d, cfg, gd.override_for(d))
    try:
        budget = gd.budget_info(cfg, d)
    except Exception as exc:
        budget = {"mode": "fixed", "pool": float(cfg.get("budget_cap_cedi") or 0), "error": "Could not read the orders just now."}
        logger.error("GIFT DAY: overview budget look-up failed: %s", exc)
    return {
        "config": cfg, "today": d.isoformat(), "today_is_gift_day": is_day, "totals": totals,
        "spent_cedi": gd.spent_cedi(totals, cfg), "days": days, "budget": budget,
    }


@router.put("/config")
@limiter.limit("20/minute")
def set_config(request: Request, body: ConfigBody, authorization: str = Header(default="")):
    uid = _owner(authorization)
    gd = _gd()
    changes = {k: v for k, v in body.model_dump().items() if v is not None}
    if changes.pop("clear_override", False):
        changes["pool_override"], changes["pool_override_date"] = None, None
    if "pool_override" in changes and changes["pool_override"] is not None:
        changes["pool_override_date"] = gd.today().isoformat()
    if changes.get("pool_min") is not None and changes.get("pool_max") and changes["pool_max"] < changes["pool_min"]:
        raise HTTPException(status_code=400, detail="The maximum pool cannot be lower than the minimum.")
    if "pool" in changes:
        try:
            changes["pool"] = gd.validate_pool(changes["pool"])
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    if not changes:
        raise HTTPException(status_code=400, detail="Nothing to change.")
    changes["updated_by"] = uid
    gd._db().table("gift_day_config").update(changes).eq("id", 1).execute()
    gd._audit(uid, "config", {k: v for k, v in changes.items() if k != "updated_by"})
    return {"ok": True, "config": gd.load_config()}


@router.post("/days")
@limiter.limit("20/minute")
def add_day(request: Request, body: DayBody, authorization: str = Header(default="")):
    uid = _owner(authorization)
    gd = _gd()
    d = _parse(body.date)
    if d < gd.today():
        raise HTTPException(status_code=400, detail="Pick today or a day in the future.")
    if d > gd.today() + timedelta(days=60):
        raise HTTPException(status_code=400, detail="Pick a day within the next 60 days.")
    gd._db().table("gift_days").upsert({"gift_date": d.isoformat(), "kind": body.kind, "created_by": uid}).execute()
    gd._audit(uid, "day_" + body.kind, {"date": d.isoformat()})
    return {"ok": True}


@router.delete("/days/{day}")
@limiter.limit("20/minute")
def remove_day(request: Request, day: str, authorization: str = Header(default="")):
    uid = _owner(authorization)
    gd = _gd()
    d = _parse(day)
    gd._db().table("gift_days").delete().eq("gift_date", d.isoformat()).execute()
    gd._audit(uid, "day_removed", {"date": d.isoformat()})
    return {"ok": True}


@router.get("/codes")
@limiter.limit("60/minute")
def list_codes(request: Request, date: str, authorization: str = Header(default="")):
    _owner(authorization)
    gd = _gd()
    d = _parse(date)
    rows = gd._db().table("gift_codes").select(
        "id,code,status,used_by,used_at,reward_kind,reward_amount,payout").eq("gift_date", d.isoformat()).order("id").limit(600).execute().data or []
    return {"date": d.isoformat(), "codes": rows, "totals": gd.day_totals(d)}


@router.post("/codes")
@limiter.limit("10/minute")
def make_codes(request: Request, body: CodesBody, authorization: str = Header(default="")):
    uid = _owner(authorization)
    gd = _gd()
    db = gd._db()
    d = _parse(body.date)
    if d < gd.today():
        raise HTTPException(status_code=400, detail="You cannot make codes for a day that has passed.")
    if not gd.is_gift_day(d, gd.load_config(), gd.override_for(d)):
        raise HTTPException(status_code=400, detail="That day is not a gift day. Add it as an extra day first.")
    have = gd.day_totals(d)["codes"]
    if have + body.count > gd.MAX_CODES_PER_DAY:
        raise HTTPException(status_code=400, detail=f"A gift day can have at most {gd.MAX_CODES_PER_DAY} codes ({have} already made).")
    made, tries = [], 0
    while len(made) < body.count and tries < body.count * 5:
        tries += 1
        c = gd.make_code()
        try:
            db.table("gift_codes").insert({"gift_date": d.isoformat(), "code": c, "created_by": uid}).execute()
            made.append(c)
        except Exception:      # a repeated code (unique) is simply skipped and another one made
            continue
    gd._audit(uid, "codes_made", {"date": d.isoformat(), "count": len(made)})
    return {"ok": True, "date": d.isoformat(), "codes": made}


@router.post("/codes/void")
@limiter.limit("10/minute")
def void_codes(request: Request, body: VoidBody, authorization: str = Header(default="")):
    uid = _owner(authorization)
    gd = _gd()
    d = _parse(body.date)
    res = gd._db().table("gift_codes").update({"status": "void"}).eq("gift_date", d.isoformat()).eq("status", "open").execute()
    n = len(res.data or [])
    gd._audit(uid, "codes_void", {"date": d.isoformat(), "count": n})
    return {"ok": True, "voided": n}


# ---------------------------------------------------------------------------- Friends rewards (prize list)
class ReferralConfigBody(BaseModel):
    enabled: Optional[bool] = None
    monthly_cap: Optional[int] = Field(default=None, ge=1, le=500)
    min_order_cedi: Optional[float] = Field(default=None, ge=0, le=1000)
    prizes: Optional[list] = None


@router.get("/referral-config")
def referral_config(authorization: str = Header(default="")):
    _owner(authorization)
    from xera import hub_referrals as hr
    cfg = hr.load_config(_gd()._db())
    return {"config": {**cfg, "prize_labels": [hr.label(p) for p in cfg["prizes"]]}}


@router.put("/referral-config")
def referral_config_save(body: ReferralConfigBody, authorization: str = Header(default="")):
    _owner(authorization)
    from xera import hub_referrals as hr
    changes = {k: v for k, v in body.model_dump().items() if v is not None}
    if "prizes" in changes:
        try:
            changes["prizes"] = hr.validate_prizes(changes["prizes"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    if changes:
        _gd()._db().table("hub_referral_config").update({**changes, "updated_at": datetime.now(timezone.utc).isoformat()}).eq("id", 1).execute()
    cfg = hr.load_config(_gd()._db())
    return {"ok": True, "config": {**cfg, "prize_labels": [hr.label(p) for p in cfg["prizes"]]}}
