"""
Delivery lanes — a small public read-out shown above the network picker on EVOS Data.

  EVOS lane      orders delivered by the first-choice provider (provider_priority 1)
  Standard lane  orders that had to be moved on to the next provider (provider_priority > 1)

GET /lanes returns, per lane: how long the latest delivery took, a masked reference and the delivery time,
plus a state (ok / slow / idle) and how many orders were recently moved to the Standard lane.

Nothing here moves an order. Moving is done by core.retry_stuck_orders and only for orders no provider has
accepted yet (no provider reference), so an order can never be delivered twice.
"""

import logging
import sys
import time
import importlib
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Request

from utils.rate_limit import limiter

logger = logging.getLogger("lanes")
router = APIRouter(tags=["lanes"])

LOOKBACK_HOURS = 6
SLOW_AFTER_SECONDS = 300          # an order still processing after this long makes its lane "slow"
SLOW_DELIVERY_SECONDS = 600       # a delivery that took longer than this also makes its lane "slow"
MOVED_WINDOW_HOURS = 2
CACHE_SECONDS = 30
_DELIVERED = ("successful", "success", "delivered")

_cache = {"at": 0.0, "data": None}


def _db():
    mod = sys.modules.get("services.evosdata.core") or importlib.import_module("services.evosdata.core")
    return mod.supabase


def _ts(v):
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _mask(row: dict) -> str:
    """First two characters + dots + last character, e.g. EV•••••7."""
    ref = str(row.get("evosdata_ref") or row.get("paystack_ref") or row.get("id") or "").strip().upper()
    if len(ref) <= 3:
        return ref[:1] + "•••"
    return ref[:2] + "•••••" + ref[-1]


def _lane_of(row: dict) -> str:
    try:
        return "standard" if int(row.get("provider_priority") or 1) > 1 else "evos"
    except Exception:
        return "evos"


def compute(rows: list, now: datetime) -> dict:
    lanes = {k: {"state": "idle", "seconds": None, "ref": None, "delivered_at": None, "delayed": 0, "_t": None}
             for k in ("evos", "standard")}
    moved = 0
    moved_floor = now - timedelta(hours=MOVED_WINDOW_HOURS)
    for r in rows:
        lane = _lane_of(r)
        created = _ts(r.get("created_at"))
        if lane == "standard" and created and created >= moved_floor:
            moved += 1
        status = str(r.get("status") or "").lower()
        if status in _DELIVERED:
            done = _ts(r.get("delivered_at"))
            if not (created and done) or done < created:
                continue
            cur = lanes[lane]
            if cur["_t"] is None or done > cur["_t"]:
                cur.update(_t=done, seconds=int((done - created).total_seconds()), ref=_mask(r),
                           delivered_at=done.isoformat())
        elif status == "processing" and created and (now - created).total_seconds() > SLOW_AFTER_SECONDS:
            lanes[lane]["delayed"] += 1
    for cur in lanes.values():
        cur.pop("_t", None)
        if cur["delayed"] > 0 or (cur["seconds"] or 0) > SLOW_DELIVERY_SECONDS:
            cur["state"] = "slow"
        elif cur["seconds"] is not None:
            cur["state"] = "ok"
    return {"status": "ok", "evos": lanes["evos"], "standard": lanes["standard"], "moved": moved,
            "checked_at": now.isoformat()}


@router.get("/lanes")
@limiter.limit("60/minute")
def get_lanes(request: Request):
    now = datetime.now(timezone.utc)
    if _cache["data"] and time.monotonic() - _cache["at"] < CACHE_SECONDS:
        return _cache["data"]
    try:
        floor = (now - timedelta(hours=LOOKBACK_HOURS)).isoformat()
        rows = _db().table("orders").select("*").gte("created_at", floor) \
            .order("created_at", desc=True).limit(600).execute().data or []
        out = compute(rows, now)
    except Exception as exc:                       # the strip is cosmetic: never an error page
        logger.warning("lanes: unavailable (%s)", exc)
        return _cache["data"] or {"status": "unavailable"}
    _cache.update(at=time.monotonic(), data=out)
    return out


def install(app) -> None:
    app.include_router(router)
    logger.info("LANES: mounted at /lanes")
