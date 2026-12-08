"""
Evoxera Technology notifications: an in-app bell plus web push, for Hub users.

What notifies (all sent by one background watcher, so no existing code path had to change):
    order   - an EVOS Data order was delivered, or could not be delivered (the only EVOS Data alert)
    claim   - an on-chain XERA claim was confirmed
    mining  - a 24h mining session finished (time to claim)
    update  - a new post in the Updates channel
    tip     - one short tip a day (use hashrate, use XERA for discounts ...)

Every event has a dedupe key, so restarts or retries never notify twice.
Web push needs VAPID keys (env VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY, VAPID_SUBJECT) and the `pywebpush`
package. Without them the bell still works; push is simply skipped.

Endpoints (Bearer XERA token), mounted at /api/xera/notify:
    GET  /config          public key for the browser
    POST /subscribe       {endpoint, keys:{p256dh, auth}}
    POST /unsubscribe     {endpoint}
    GET  /list            latest 30 + unread count
    POST /read            mark everything read
    POST /delete          {id}   remove one notification from the bell
    POST /clear           remove all of them

Deleting is a "soft" delete (deleted_at): the row stays so the watcher's dedupe key still blocks the same event from
coming back after the user removed it. Needs supabase/migrations/20261208_notifications_delete_v2.sql.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from main import supabase
from xera.user_auth import verify_user_token, XeraTokenInvalid

logger = logging.getLogger("notifications")
router = APIRouter()

VAPID_PUBLIC = os.getenv("VAPID_PUBLIC_KEY", "")
VAPID_PRIVATE = os.getenv("VAPID_PRIVATE_KEY", "")
VAPID_SUBJECT = os.getenv("VAPID_SUBJECT", "mailto:support@evoshub.xyz")
LOOP_SECONDS = 60
TIP_HOUR_UTC = 9          # Ghana is UTC, so 09:00 local

TIPS = [
    ("Mine more XERA", "Use hashrate to mine more XERA every 24 hours. Open the XERA app to boost your rate."),
    ("Boost your hashrate", "More hashrate means more XERA from every 24-hour session. Check the hashrate options in the XERA app."),
    ("Your mining is waiting", "Start today's 24-hour mining session in the XERA app and keep your streak going."),
    ("Daily reward", "Claim your daily XERA reward in the XERA app before the day ends."),
    ("Invite and earn", "Share your XERA invite link. You both earn when a friend starts mining."),
]


def _uid(authorization: str) -> int:
    try:
        return verify_user_token(authorization.removeprefix("Bearer ").strip())
    except XeraTokenInvalid:
        raise HTTPException(status_code=401, detail="Invalid or expired session. Please log in again.")


def _push_one(sub: dict, payload: dict) -> None:
    if not (VAPID_PUBLIC and VAPID_PRIVATE):
        return
    try:
        from pywebpush import webpush, WebPushException
    except ImportError:
        return
    try:
        webpush(
            subscription_info={"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}},
            data=json.dumps(payload),
            vapid_private_key=VAPID_PRIVATE,
            vapid_claims={"sub": VAPID_SUBJECT},
            ttl=86400,
        )
    except WebPushException as e:
        code = getattr(getattr(e, "response", None), "status_code", None)
        if code in (404, 410):      # the browser unsubscribed: forget it
            supabase.table("push_subscriptions").delete().eq("endpoint", sub["endpoint"]).execute()
        else:
            logger.warning("push failed: %s", e)
    except Exception as e:
        logger.warning("push failed: %s", e)


def notify(user_id: int, kind: str, title: str, body: str = "", url: str = "/hub/", dedupe: str | None = None) -> bool:
    """Store a notification and push it. Returns False if this event was already notified."""
    row = {"user_id": user_id, "kind": kind, "title": title[:120], "body": body[:400], "url": url, "dedupe_key": dedupe}
    try:
        supabase.table("notifications").insert(row).execute()
    except Exception as e:
        if "duplicate" in str(e).lower() or "23505" in str(e):
            return False
        logger.warning("notify insert failed: %s", e)
        return False
    try:
        subs = supabase.table("push_subscriptions").select("*").eq("user_id", user_id).execute().data or []
        for s in subs:
            _push_one(s, {"title": title, "body": body, "url": url, "kind": kind})
    except Exception as e:
        logger.warning("notify push lookup failed: %s", e)
    try:
        from xera.routes_telegram import send_to_user      # linked Telegram chat gets the same message
        send_to_user(user_id, title, body, url)
    except Exception as e:
        logger.warning("notify telegram failed: %s", e)
    return True


# ------------------------------------------------------------------ endpoints
@router.get("/config")
def config():
    return {"status": "ok", "public_key": VAPID_PUBLIC, "push": bool(VAPID_PUBLIC and VAPID_PRIVATE)}


class SubKeys(BaseModel):
    p256dh: str = Field(max_length=300)
    auth: str = Field(max_length=100)


class SubBody(BaseModel):
    endpoint: str = Field(max_length=800)
    keys: SubKeys


@router.post("/subscribe")
def subscribe(data: SubBody, authorization: str = Header(default="")):
    uid = _uid(authorization)
    if not data.endpoint.startswith("https://"):
        raise HTTPException(status_code=400, detail="Invalid subscription.")
    supabase.table("push_subscriptions").upsert(
        {"user_id": uid, "endpoint": data.endpoint, "p256dh": data.keys.p256dh, "auth": data.keys.auth},
        on_conflict="endpoint",
    ).execute()
    return {"status": "ok"}


class UnsubBody(BaseModel):
    endpoint: str = Field(max_length=800)


@router.post("/unsubscribe")
def unsubscribe(data: UnsubBody, authorization: str = Header(default="")):
    uid = _uid(authorization)
    supabase.table("push_subscriptions").delete().eq("endpoint", data.endpoint).eq("user_id", uid).execute()
    return {"status": "ok"}


@router.get("/list")
def list_notifications(authorization: str = Header(default="")):
    uid = _uid(authorization)

    def _q(with_filter: bool):
        q = supabase.table("notifications").select("id,kind,title,body,url,created_at,read_at").eq("user_id", uid)
        c = supabase.table("notifications").select("id", count="exact").eq("user_id", uid).is_("read_at", "null")
        if with_filter:
            q, c = q.is_("deleted_at", "null"), c.is_("deleted_at", "null")
        return q.order("id", desc=True).limit(30).execute().data or [], c.execute().count or 0

    try:
        rows, unread = _q(True)
    except Exception:          # deleted_at column not added yet: the bell keeps working, delete just waits for the SQL
        rows, unread = _q(False)
    return {"status": "ok", "items": rows, "unread": unread}


@router.post("/read")
def mark_read(authorization: str = Header(default="")):
    uid = _uid(authorization)
    supabase.table("notifications").update({"read_at": datetime.now(timezone.utc).isoformat()}) \
        .eq("user_id", uid).is_("read_at", "null").execute()
    return {"status": "ok"}


class DeleteBody(BaseModel):
    id: int


def _soft_delete(uid: int, nid: int | None) -> None:
    now = datetime.now(timezone.utc).isoformat()
    q = supabase.table("notifications").update({"deleted_at": now, "read_at": now}).eq("user_id", uid).is_("deleted_at", "null")
    if nid is not None:
        q = q.eq("id", nid)
    try:
        q.execute()
    except Exception as e:
        logger.warning("notification delete failed: %s", e)
        raise HTTPException(status_code=500, detail="Could not delete right now. Please try again.")


@router.post("/delete")
def delete_one(data: DeleteBody, authorization: str = Header(default="")):
    _soft_delete(_uid(authorization), data.id)
    return {"status": "ok"}


@router.post("/clear")
def clear_all(authorization: str = Header(default="")):
    _soft_delete(_uid(authorization), None)
    return {"status": "ok"}


# ------------------------------------------------------------------ watcher
def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _scan_orders(now: datetime) -> None:  # last 6 hours only, so the first run never floods old events
    """EVOS Data orders: tell the Hub user whether the bundle was delivered or not. Nothing else from EVOS Data."""
    rows = supabase.table("orders").select("id,user_id,network,bundle,phone_number,status,created_at") \
        .in_("status", ["successful", "failed"]).not_.is_("user_id", "null") \
        .gte("created_at", _iso(now - timedelta(hours=6))).order("created_at", desc=True).limit(200).execute().data or []
    for r in rows:
        what = f"{r.get('network','')} {r.get('bundle','')}".strip()
        if r["status"] == "successful":
            notify(int(r["user_id"]), "order", "Data delivered", f"{what} reached {r.get('phone_number','')}.",
                   "/evosdata/orders", f"order-{r['id']}")
        else:
            notify(int(r["user_id"]), "order", "Data not delivered",
                   f"{what} to {r.get('phone_number','')} could not be delivered. Open EVOS Data orders for details.",
                   "/evosdata/orders", f"order-{r['id']}-failed")


def _scan_claims(now: datetime) -> None:
    rows = supabase.table("xera_onchain_claims").select("reference_id,user_id,claimed_amount,status,created_at") \
        .eq("status", "CONFIRMED").gte("created_at", _iso(now - timedelta(hours=6))) \
        .order("created_at", desc=True).limit(200).execute().data or []
    for r in rows:
        notify(int(r["user_id"]), "claim", "XERA claim confirmed",
               f"{r.get('claimed_amount','')} XERA is now in your wallet.", "/xera", f"claim-{r['reference_id']}")


def _scan_mining(now: datetime) -> None:
    rows = supabase.table("xera_mining_sessions").select("id,user_id,expires_at,status") \
        .eq("status", "ACTIVE").lte("expires_at", _iso(now)).gte("expires_at", _iso(now - timedelta(days=2))) \
        .limit(500).execute().data or []
    for r in rows:
        notify(int(r["user_id"]), "mining", "Mining complete",
               "Your 24-hour mining session has finished. Open XERA to claim.", "/xera", f"mining-{r['id']}")


def _scan_updates(now: datetime) -> None:
    posts = supabase.table("app_updates").select("id,body,created_at") \
        .gte("created_at", _iso(now - timedelta(days=1))).order("id", desc=True).limit(5).execute().data or []
    if not posts:
        return
    subs = supabase.table("push_subscriptions").select("user_id").execute().data or []
    users = sorted({int(s["user_id"]) for s in subs})
    for p in posts:
        text = " ".join((p.get("body") or "").split())[:120] or "Open the Updates page to see what's new."
        for u in users:
            notify(u, "update", "New update from Evoxera Technology", text, "/updates.html", f"update-{p['id']}")


def _scan_tip(now: datetime) -> None:
    if now.hour < TIP_HOUR_UTC:
        return
    subs = supabase.table("push_subscriptions").select("user_id").execute().data or []
    tip = TIPS[now.timetuple().tm_yday % len(TIPS)]
    for u in sorted({int(s["user_id"]) for s in subs}):
        notify(u, "tip", tip[0], tip[1], "/xera", f"tip-{now:%Y-%m-%d}")


def run_once() -> None:
    now = datetime.now(timezone.utc)
    for fn in (_scan_orders, _scan_claims, _scan_mining, _scan_updates, _scan_tip):
        try:
            fn(now)
        except Exception as e:
            logger.warning("notification scan %s failed: %s", fn.__name__, e)


async def watcher_loop():
    await asyncio.sleep(20)
    while True:
        try:
            await asyncio.to_thread(run_once)
        except Exception:
            logger.exception("notification watcher crashed; continuing")
        await asyncio.sleep(LOOP_SECONDS)
