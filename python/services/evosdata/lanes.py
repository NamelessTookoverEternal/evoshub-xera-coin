"""
Delivery lanes: a small public read-out above the network picker on EVOS Data, visible to everyone (guests too).

Always built from the 2 LATEST paid orders on the platform (any customer, any network), so a new order shows up at once:

  1 order only            -> EVOS lane, "processing" until delivered, then its real time. Standard lane waits.
  2 orders, any processing-> older one on the EVOS lane, newer one on the Standard lane. Each says "processing" until delivered.
                             If the newer one lands first it simply stays on its lane.
  2 orders, both delivered-> the fastest is on the EVOS lane, the slowest on the Standard lane.
  Still processing 4 hr+  -> that card turns red: "Delayed, still processing" (and is logged once on Render).

One order per card, so nothing can pile up. Display only: nothing is resent, cancelled or created.
No status words to configure: anything that is not delivered and not failed/unpaid counts as processing.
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




def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except Exception:
        return default


FETCH_SIZE = _int_env("LANES_FETCH_SIZE", 25)                                # newest rows scanned to find the 2 latest paid orders
DELAYED_AFTER_SECONDS = _int_env("LANES_DELAYED_AFTER_MINUTES", 240) * 60    # processing this long -> red "delayed"
IGNORE_AFTER_SECONDS = _int_env("LANES_IGNORE_AFTER_HOURS", 48) * 3600       # older still-processing orders are a manual case
SLOW_DELIVERY_SECONDS = 600       # a delivered order that took longer than this shows amber "slow"
CACHE_SECONDS = 10

_DELIVERED = ("successful", "success", "delivered", "completed")
# Never paid / never going to be delivered: these are not "processing".
_NOT_PAID = ("pending_payment", "pending", "unpaid", "abandoned", "failed", "cancelled", "canceled",
             "expired", "refunded", "rejected", "error", "initiated")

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


def _classify(r: dict, now: datetime):
    """-> dict(kind=delivered|processing, created, finished, secs, row) or None if the row should be ignored."""
    status = str(r.get("status") or "").lower()
    created = _ts(r.get("created_at"))
    if not created or status in _NOT_PAID:
        return None
    if status in _DELIVERED:
        finished = _ts(r.get("delivered_at")) or _ts(r.get("updated_at"))   # older rows may lack delivered_at
        if not finished or finished < created:
            return None
        return {"kind": "delivered", "created": created, "finished": finished,
                "secs": int((finished - created).total_seconds()), "row": r}
    age = int((now - created).total_seconds())
    if age > IGNORE_AFTER_SECONDS:
        return None
    return {"kind": "processing", "created": created, "finished": None, "secs": age, "row": r}


def _lane(o) -> dict:
    if not o:
        return dict(IDLE)
    base = {"seconds": o["secs"], "ref": _mask(o["row"]), "placed_at": o["created"].isoformat()}
    if o["kind"] == "delivered":
        return {**base, "state": "slow" if o["secs"] > SLOW_DELIVERY_SECONDS else "ok",
                "delivered_at": o["finished"].isoformat(), "note": None}
    late = o["secs"] >= DELAYED_AFTER_SECONDS
    return {**base, "state": "delayed" if late else "processing", "delivered_at": None,
            "note": "Delayed, still processing" if late else None}


def compute(rows: list, now: datetime) -> dict:
    items = [c for c in (_classify(r, now) for r in rows) if c]
    items.sort(key=lambda c: c["created"], reverse=True)
    latest = items[:2]                       # the 2 newest paid orders
    if not latest:
        evos, standard = None, None
    elif len(latest) == 1:
        evos, standard = latest[0], None
    else:
        newer, older = latest
        if newer["kind"] == "delivered" and older["kind"] == "delivered":
            evos, standard = sorted(latest, key=lambda c: c["secs"])      # fastest -> EVOS, slowest -> Standard
        else:
            evos, standard = older, newer                                 # first order first, second order second
    delayed = [c for c in items if c["kind"] == "processing" and c["secs"] >= DELAYED_AFTER_SECONDS]
    return {"status": "ok", "evos": _lane(evos), "standard": _lane(standard),
            "delayed_count": len(delayed), "checked_at": now.isoformat()}


def _alert_delayed(rows: list, now: datetime) -> None:
    """Log each delayed order once, so it shows up in the Render logs. No resend, no cancel."""
    for r in rows:
        c = _classify(r, now)
        if not c or c["kind"] != "processing" or c["secs"] < DELAYED_AFTER_SECONDS:
            continue
        key = r.get("id") or r.get("evosdata_ref")
        if key not in _alerted:
            _alerted.add(key)
            logger.warning("lanes: DELAYED order %s processing for %d min, check it by hand", _mask(r), c["secs"] // 60)


@router.get("/lanes")
@limiter.limit("120/minute")
def get_lanes(request: Request):
    now = datetime.now(timezone.utc)
    if _cache["data"] and time.monotonic() - _cache["at"] < CACHE_SECONDS:
        return _cache["data"]
    try:
        rows = _db().table("orders").select("*").order("created_at", desc=True).limit(FETCH_SIZE).execute().data or []
        _alert_delayed(rows, now)
        out = compute(rows, now)
    except Exception as exc:                       # the strip is cosmetic: never an error page
        logger.warning("lanes: unavailable (%s)", exc)
        return _cache["data"] or {"status": "unavailable"}
    _cache.update(at=time.monotonic(), data=out)
    return out


def install(app) -> None:
    app.include_router(router)
    logger.info("LANES: mounted at /lanes")
