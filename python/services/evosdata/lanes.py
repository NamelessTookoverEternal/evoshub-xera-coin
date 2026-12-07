"""
Delivery lanes: a small public read-out above the network picker on EVOS Data, visible to everyone (guests too).

Each lane card shows ONE order, so nothing can pile up in a lane.

  EVOS lane     = the fastest delivery among the latest delivered orders (any customer, any network).
  Standard lane = normally the next one after it (second fastest, so a bit slower than EVOS).
                  If an order has been "processing" for MOVE_AFTER_SECONDS (20 min, set LANES_MOVE_AFTER_MINUTES) or more, the oldest such
                  order is shown here as "moved to Standard lane for fast validation" instead.
                  Still processing after DELAYED_AFTER_SECONDS (4 hr) -> the card turns red: "delayed".

This is a DISPLAY move only. Nothing is resent, cancelled or re-created, so it can never produce a duplicate order.
(Orders no provider has accepted are still retried by core.retry_stuck_orders, which is a separate, existing job.)
"""

import importlib
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Request

from utils.rate_limit import limiter

logger = logging.getLogger("lanes")
router = APIRouter(tags=["lanes"])


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except Exception:
        return default


SAMPLE_SIZE = _int_env("LANES_SAMPLE_SIZE", 10)                       # latest delivered orders that are compared
MOVE_AFTER_SECONDS = _int_env("LANES_MOVE_AFTER_MINUTES", 20) * 60    # processing this long -> Standard lane
DELAYED_AFTER_SECONDS = _int_env("LANES_DELAYED_AFTER_MINUTES", 240) * 60   # processing this long -> red "delayed"
IGNORE_AFTER_SECONDS = _int_env("LANES_IGNORE_AFTER_HOURS", 48) * 3600      # older than this is a manual case
SLOW_DELIVERY_SECONDS = 600       # a delivered order that took longer than this shows amber "slow"
CACHE_SECONDS = 30

_DELIVERED = ("successful", "success", "delivered", "completed")
# Statuses that mean "paid and still on its way". Set LANES_PROCESSING_STATUSES on Render if yours differ.
_PROCESSING = tuple(s.strip().lower() for s in os.getenv(
    "LANES_PROCESSING_STATUSES", "processing,pending_delivery,queued,in_progress").split(",") if s.strip())

_cache = {"at": 0.0, "data": None}
_alerted: set = set()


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


IDLE = {"state": "idle", "seconds": None, "ref": None, "placed_at": None, "delivered_at": None, "note": None}


def _delivered_lane(item) -> dict:
    if not item:
        return dict(IDLE)
    secs, finished, r, created = item
    return {"state": "slow" if secs > SLOW_DELIVERY_SECONDS else "ok", "seconds": secs, "ref": _mask(r),
            "placed_at": created.isoformat(), "delivered_at": finished.isoformat(), "note": None}


def compute(delivered_rows: list, processing_rows: list, now: datetime) -> dict:
    # 1) delivered orders, ranked by how long they took
    done = []
    for r in delivered_rows:
        if str(r.get("status") or "").lower() not in _DELIVERED:
            continue
        created, finished = _ts(r.get("created_at")), _ts(r.get("delivered_at"))
        if not (created and finished) or finished < created:
            continue
        done.append((int((finished - created).total_seconds()), finished, r, created))
    done.sort(key=lambda x: x[0])
    evos = _delivered_lane(done[0] if done else None)
    standard = _delivered_lane(done[1] if len(done) > 1 else None)      # the one after EVOS: a bit slower

    # 2) orders still processing past the limit: the oldest one takes the Standard card (one card, never a queue)
    stuck = []
    for r in processing_rows:
        if str(r.get("status") or "").lower() not in _PROCESSING:
            continue
        created = _ts(r.get("created_at"))
        if not created:
            continue
        age = int((now - created).total_seconds())
        if MOVE_AFTER_SECONDS <= age <= IGNORE_AFTER_SECONDS:
            stuck.append((age, created, r))
    stuck.sort(key=lambda x: -x[0])
    delayed = [s for s in stuck if s[0] >= DELAYED_AFTER_SECONDS]

    if stuck:
        age, created, r = stuck[0]
        is_delayed = age >= DELAYED_AFTER_SECONDS
        standard = {"state": "delayed" if is_delayed else "moved", "seconds": age, "ref": _mask(r),
                    "placed_at": created.isoformat(), "delivered_at": None,
                    "note": "Delayed, still processing" if is_delayed else "Moved to Standard lane for fast validation"}
    return {"status": "ok", "evos": evos, "standard": standard, "sample": len(done),
            "moved_count": len(stuck), "delayed_count": len(delayed), "checked_at": now.isoformat()}


def _alert_delayed(processing_rows: list, now: datetime) -> None:
    """Log each delayed order once, so it shows up in the Render logs. No resend, no cancel."""
    for r in processing_rows:
        created = _ts(r.get("created_at"))
        if not created or str(r.get("status") or "").lower() not in _PROCESSING:
            continue
        age = (now - created).total_seconds()
        key = r.get("id") or r.get("evosdata_ref")
        if DELAYED_AFTER_SECONDS <= age <= IGNORE_AFTER_SECONDS and key not in _alerted:
            _alerted.add(key)
            logger.warning("lanes: DELAYED order %s processing for %d min, check it by hand", _mask(r), int(age // 60))


@router.get("/lanes")
@limiter.limit("60/minute")
def get_lanes(request: Request):
    now = datetime.now(timezone.utc)
    if _cache["data"] and time.monotonic() - _cache["at"] < CACHE_SECONDS:
        return _cache["data"]
    try:
        db = _db()
        delivered = db.table("orders").select("*").in_("status", list(_DELIVERED)) \
            .not_.is_("delivered_at", "null").order("delivered_at", desc=True).limit(SAMPLE_SIZE).execute().data or []
        since = (now - timedelta(seconds=IGNORE_AFTER_SECONDS)).isoformat()
        before = (now - timedelta(seconds=MOVE_AFTER_SECONDS)).isoformat()
        processing = db.table("orders").select("*").in_("status", list(_PROCESSING)) \
            .gte("created_at", since).lte("created_at", before).order("created_at").limit(50).execute().data or []
        _alert_delayed(processing, now)
        out = compute(delivered, processing, now)
    except Exception as exc:                       # the strip is cosmetic: never an error page
        logger.warning("lanes: unavailable (%s)", exc)
        return _cache["data"] or {"status": "unavailable"}
    _cache.update(at=time.monotonic(), data=out)
    return out


def install(app) -> None:
    app.include_router(router)
    logger.info("LANES: mounted at /lanes")
