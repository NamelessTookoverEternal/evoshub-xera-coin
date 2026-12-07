"""
Delivery lanes: a small public read-out above the network picker on EVOS Data, visible to everyone (guests too).

Out of the latest deliveries across the whole platform, the EVOS lane shows the fastest one and the Standard lane
the slowest: how long it took, a masked reference and when it was delivered. Read-only, nothing is moved here.
(Stuck orders are moved on by core.retry_stuck_orders, only when no provider has accepted them, so no double delivery.)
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

SAMPLE_SIZE = 30                  # how many of the latest deliveries (all customers, all networks) are compared
SLOW_DELIVERY_SECONDS = 600       # a delivery that took longer than this also makes its lane "slow"
CACHE_SECONDS = 30
_DELIVERED = ("successful", "success", "delivered", "completed")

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


def compute(rows: list, now: datetime) -> dict:
    """
    rows: the most recent delivered orders, any network, any customer.
    EVOS lane     = the fastest of them (shortest order-to-delivery time)
    Standard lane = the slowest of them (longest time)
    So the strip always describes real recent deliveries, wherever they came from.
    """
    done = []
    for r in rows:
        if str(r.get("status") or "").lower() not in _DELIVERED:
            continue
        created, finished = _ts(r.get("created_at")), _ts(r.get("delivered_at"))
        if not (created and finished) or finished < created:
            continue
        done.append((int((finished - created).total_seconds()), finished, r, created))

    def lane(item):
        if not item:
            return {"state": "idle", "seconds": None, "ref": None, "placed_at": None, "delivered_at": None}
        secs, finished, r, created = item
        return {"state": "slow" if secs > SLOW_DELIVERY_SECONDS else "ok", "seconds": secs,
                "ref": _mask(r), "placed_at": created.isoformat(), "delivered_at": finished.isoformat()}

    fastest = min(done, key=lambda x: x[0]) if done else None
    slowest = max(done, key=lambda x: x[0]) if done else None
    return {"status": "ok", "evos": lane(fastest), "standard": lane(slowest),
            "sample": len(done), "checked_at": now.isoformat()}


@router.get("/lanes")
@limiter.limit("60/minute")
def get_lanes(request: Request):
    now = datetime.now(timezone.utc)
    if _cache["data"] and time.monotonic() - _cache["at"] < CACHE_SECONDS:
        return _cache["data"]
    try:
        rows = _db().table("orders").select("*").in_("status", list(_DELIVERED)) \
            .not_.is_("delivered_at", "null").order("delivered_at", desc=True).limit(SAMPLE_SIZE).execute().data or []
        out = compute(rows, now)
    except Exception as exc:                       # the strip is cosmetic: never an error page
        logger.warning("lanes: unavailable (%s)", exc)
        return _cache["data"] or {"status": "unavailable"}
    _cache.update(at=time.monotonic(), data=out)
    return out


def install(app) -> None:
    app.include_router(router)
    logger.info("LANES: mounted at /lanes")
