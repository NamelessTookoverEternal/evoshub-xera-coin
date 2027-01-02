"""
Delivery lanes: a small public read-out above the network picker on EVOS Data, visible to everyone (guests too).

Two cards, one order each, so nothing can pile up. The lanes are worked out by replaying the latest orders in the
order they happened (placed / delivered), so every visitor and every server sees the same thing:

  * A new order takes the EVOS lane. The order that was on EVOS moves to the Standard lane.
  * If BOTH lanes are still processing, nothing moves: the new order waits until one of them is delivered, then takes the
    free lane. (If several wait, the newest one is shown.)
  * Every card says "processing" until its order is delivered, then shows its real time.
  * An order still processing after 4 hr turns its card red ("Delayed") and no longer blocks the lane.
  * Footer data: when the lanes were last checked and the masked reference of the last delivered order.

Display only: nothing is resent, cancelled or created. No status words to configure: anything that is not delivered and
not failed/unpaid counts as processing.
"""

import importlib
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Request

from utils.rate_limit import limiter

from services.evosdata.express import is_express, is_mashup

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


FETCH_SIZE = _int_env("LANES_FETCH_SIZE", 40)                                # newest rows replayed to work out what each lane holds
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
    """-> dict(created, finished|None, row) or None if the row should be ignored."""
    status = str(r.get("status") or "").lower()
    created = _ts(r.get("created_at"))
    if not created or status in _NOT_PAID:
        return None
    if status in _DELIVERED:
        finished = _ts(r.get("delivered_at")) or _ts(r.get("updated_at"))   # older rows may lack delivered_at
        if not finished or finished < created or finished > now:
            return None
        return {"created": created, "finished": finished, "row": r}
    if (now - created).total_seconds() > IGNORE_AFTER_SECONDS:
        return None
    return {"created": created, "finished": None, "row": r}


def _lane(o, now: datetime) -> dict:
    if not o:
        return dict(IDLE)
    created, finished = o["created"], o["finished"]
    base = {"ref": _mask(o["row"]), "placed_at": created.isoformat()}
    if finished:
        secs = int((finished - created).total_seconds())
        return {**base, "seconds": secs, "state": "slow" if secs > SLOW_DELIVERY_SECONDS else "ok",
                "delivered_at": finished.isoformat(), "note": None}
    secs = int((now - created).total_seconds())
    late = secs >= DELAYED_AFTER_SECONDS
    return {**base, "seconds": secs, "state": "delayed" if late else "processing", "delivered_at": None,
            "note": "Delayed, still processing" if late else None}


def _free(o, t: datetime) -> bool:
    """A lane can take a new order when its order is delivered (or has been stuck so long it is flagged delayed)."""
    if o["finished"] is not None and o["finished"] <= t:
        return True
    return (t - o["created"]).total_seconds() >= DELAYED_AFTER_SECONDS


def compute(rows: list, now: datetime) -> dict:
    items = [c for c in (_classify(r, now) for r in rows) if c]
    items.sort(key=lambda c: c["created"])

    # timeline of what happened, oldest first: (time, order, kind)  kind: 0 = delivered / went late, 1 = placed
    events = []
    for it in items:
        events.append((it["created"], 1, id(it), it, "place"))
        late_at = it["created"] + timedelta(seconds=DELAYED_AFTER_SECONDS)
        if it["finished"] is not None:
            events.append((it["finished"], 0, id(it), it, "deliver"))
        elif late_at <= now:
            events.append((late_at, 0, id(it), it, "late"))
    events.sort(key=lambda e: (e[0], e[1]))

    state = {"evos": None, "std": None}
    waiting = []

    def settle(t):
        while waiting:
            w = waiting[-1]                                   # the newest waiting order is the one shown
            if state["evos"] is None:
                state["evos"] = w
            elif state["std"] is None:
                state["std"], state["evos"] = state["evos"], w
            else:
                ef, sf = _free(state["evos"], t), _free(state["std"], t)
                if not ef and not sf:
                    return                                    # both still processing: they must deliver first
                if ef and not sf:
                    state["evos"] = w
                else:
                    state["std"], state["evos"] = state["evos"], w
            waiting.clear()

    for t, _, _, it, kind in events:
        if kind == "place":
            waiting.append(it)
        settle(t)
    settle(now)

    delivered = [i for i in items if i["finished"] is not None]
    last = max(delivered, key=lambda i: i["finished"]) if delivered else None
    delayed = [i for i in items if i["finished"] is None and (now - i["created"]).total_seconds() >= DELAYED_AFTER_SECONDS]
    return {"status": "ok", "evos": _lane(state["evos"], now), "standard": _lane(state["std"], now),
            "waiting": len(waiting),
            "last_delivered": {"ref": _mask(last["row"]), "delivered_at": last["finished"].isoformat()} if last else None,
            "delayed_count": len(delayed), "checked_at": now.isoformat()}


def _alert_delayed(rows: list, now: datetime) -> None:
    """Log each delayed order once, so it shows up in the Render logs. No resend, no cancel."""
    for r in rows:
        c = _classify(r, now)
        if not c or c["finished"] is not None or (now - c["created"]).total_seconds() < DELAYED_AFTER_SECONDS:
            continue
        key = r.get("id") or r.get("evosdata_ref")
        if key not in _alerted:
            _alerted.add(key)
            logger.warning("lanes: DELAYED order %s processing for %d min, check it by hand", _mask(r), int((now - c["created"]).total_seconds() // 60))


@router.get("/lanes")
@limiter.limit("120/minute")
def get_lanes(request: Request):
    now = datetime.now(timezone.utc)
    if _cache["data"] and time.monotonic() - _cache["at"] < CACHE_SECONDS:
        return _cache["data"]
    try:
        rows = _db().table("orders").select("*").order("created_at", desc=True).limit(FETCH_SIZE * 2).execute().data or []
        fast = [r for r in rows if is_express(r.get("network"))]
        mash = [r for r in rows if is_mashup(r.get("network"))]
        rows = [r for r in rows if not (is_express(r.get("network")) or is_mashup(r.get("network")))][:FETCH_SIZE]
        _alert_delayed(rows, now)
        out = compute(rows, now)
        out["mashup"] = compute(mash, now)["evos"]          # the Mashup lane: MashUp orders only
        out["express"] = compute(fast, now)["evos"]        # the Evos lane: MTN Express orders only, one card
    except Exception as exc:                       # the strip is cosmetic: never an error page
        logger.warning("lanes: unavailable (%s)", exc)
        return _cache["data"] or {"status": "unavailable"}
    _cache.update(at=time.monotonic(), data=out)
    return out


def install(app) -> None:
    app.include_router(router)
    logger.info("LANES: mounted at /lanes")
