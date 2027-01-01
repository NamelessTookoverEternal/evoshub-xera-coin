"""Hub profile: who the person is and which EVOS products they actually use.

GET /api/hub/profile (mounted in main.py). Same EVOS session token as XERA. Each 'used' flag is a cheap
existence check on that product's own data; a failed check reads as "not used" and never breaks the page.
"""
import logging

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from utils.xera_supabase import supabase
from xera import hub_referrals as hr
from xera import hub_avatar as av
from xera.hub_chat import last_active as hc_last_active
from xera.referrals import mask_username
from xera.user_auth import verify_user_token, XeraTokenInvalid

logger = logging.getLogger(__name__)
router = APIRouter()


def _any_row(table: str, column: str, user_id: int) -> bool:
    try:
        rows = supabase.table(table).select(column).eq("user_id", user_id).limit(1).execute().data
        return bool(rows)
    except Exception as exc:       # noqa: BLE001 - a missing table or column must not break the profile
        logger.warning("HUB PROFILE: %s check failed: %s", table, exc)
        return False


def products_used(user_id: int) -> dict:
    return {
        "evosdata": _any_row("orders", "id", user_id),
        "xera":     _any_row("xera_mining_sessions", "id", user_id),
        "evosgpt":  _any_row("evosgpt_daily_chats", "id", user_id) or _any_row("evosgpt_purchases", "id", user_id),
    }


@router.get("/profile")
def hub_profile(authorization: str = Header(default="")):
    token = authorization.removeprefix("Bearer ").strip()
    try:
        user_id = verify_user_token(token)
    except XeraTokenInvalid:
        raise HTTPException(status_code=401, detail="Invalid or expired session. Please log in again.")
    rows = (supabase.table("users").select("full_name,username,created_at,referral_code")
            .eq("id", user_id).limit(1).execute().data or [])
    if not rows:
        raise HTTPException(status_code=404, detail="Account not found.")
    u = rows[0]
    return {
        "status": "ok",
        "name": u.get("full_name") or u.get("username") or "",
        "username": u.get("username") or "",
        "member_since": (u.get("created_at") or "")[:10],
        "referral_code": u.get("referral_code") or "",
        "id": int(user_id),
        "avatar_v": av.versions(supabase, [user_id]).get(int(user_id)),
        "products": products_used(user_id),
    }


# ---------------------------------------------------------------------------------------------- Friends rewards
def _user_id(authorization: str) -> int:
    try:
        return int(verify_user_token(authorization.removeprefix("Bearer ").strip()))
    except XeraTokenInvalid:
        raise HTTPException(status_code=401, detail="Invalid or expired session. Please log in again.")


def _me(user_id: int) -> dict:
    rows = supabase.table("users").select("id,username,referral_code").eq("id", user_id).limit(1).execute().data or []
    if not rows:
        raise HTTPException(status_code=404, detail="Account not found.")
    me = rows[0]
    if not me.get("referral_code"):          # accounts from before referrals existed have no code yet
        me["referral_code"] = _ensure_code(user_id, me.get("username") or "")
    return me


def _ensure_code(user_id: int, username: str) -> str:
    from xera.referrals import _candidate_code
    for _ in range(6):
        code = _candidate_code(username)
        if not (supabase.table("users").select("id").eq("referral_code", code).limit(1).execute().data):
            break
    supabase.table("users").update({"referral_code": code}).eq("id", user_id).is_("referral_code", "null").execute()
    fresh = supabase.table("users").select("referral_code").eq("id", user_id).limit(1).execute().data or []
    return (fresh[0].get("referral_code") if fresh else None) or code      # another request may have won the race


def _order_rules():
    from services.evosdata import gift_day, spin       # lazy: these import the EVOS Data core
    return spin._PAID_STATUSES, gift_day.EXCLUDED_SOURCES


def _add_activity(uid: int, items: list) -> None:
    """Days each friend has been quiet, and whether a nudge is allowed right now. Never breaks the list."""
    from datetime import datetime, timedelta, timezone
    try:
        ids = [f["friend_id"] for f in items]
        active = hc_last_active(supabase, ids)
        off = {int(r["user_id"]) for r in (supabase.table("chat_nudge_optout").select("user_id").in_("user_id", ids[:300]).execute().data or [])} if ids else set()
        since = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        recent = {int(r["to_user"]) for r in (supabase.table("chat_nudges").select("to_user").eq("from_user", uid).gte("at", since).execute().data or [])}
        now = datetime.now(timezone.utc)
        for f in items:
            t = active.get(f["friend_id"]) or f.get("joined") or ""
            try:
                dt = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                f["quiet_days"] = max(0, (now - dt).days)
            except ValueError:
                f["quiet_days"] = 0
            f["can_nudge"] = f["friend_id"] not in off and f["friend_id"] not in recent
            f["nudged"] = f["friend_id"] in recent
    except Exception:  # noqa: BLE001
        pass


@router.get("/friends")
def hub_friends(authorization: str = Header(default="")):
    uid = _user_id(authorization)
    me, cfg = _me(uid), hr.load_config(supabase)
    paid, excluded = _order_rules()
    items = hr.friends(supabase, uid, me.get("referral_code") or "", cfg, paid, excluded, mask_username)
    _add_activity(uid, items)
    try:
        vs = av.versions(supabase, [f["friend_id"] for f in items])
        for f in items:
            f["avatar_v"] = vs.get(int(f["friend_id"]))
    except Exception as exc:
        logger.warning("friends avatars failed: %s", exc)
    return {"status": "ok", "enabled": bool(cfg["enabled"]), "code": me.get("referral_code") or "",
            "nudges_on": not (supabase.table("chat_nudge_optout").select("user_id").eq("user_id", uid).limit(1).execute().data or []),
            "link": f"https://evoshub.xyz/xera/invite?ref={me.get('referral_code') or ''}",
            "friends": items, "claimable": sum(1 for f in items if f["state"] == "claimable"),
            "min_order_cedi": cfg["min_order_cedi"],
            "reel": [hr.label(p) for p in cfg["prizes"]]}


class ClaimBody(BaseModel):
    friend_id: int


@router.post("/friends/claim")
def hub_friends_claim(body: ClaimBody, authorization: str = Header(default="")):
    uid = _user_id(authorization)
    me, cfg = _me(uid), hr.load_config(supabase)
    if not cfg["enabled"]:
        raise HTTPException(status_code=403, detail="Friend rewards are paused right now.")
    paid, excluded = _order_rules()
    mine = {f["friend_id"]: f for f in hr.friends(supabase, uid, me.get("referral_code") or "", cfg, paid, excluded, mask_username)}
    friend = mine.get(int(body.friend_id))
    if not friend:
        raise HTTPException(status_code=404, detail="That friend was not found.")
    if friend["state"] == "claimed":
        raise HTTPException(status_code=409, detail="You already claimed this friend.")
    if friend["state"] != "claimable":
        raise HTTPException(status_code=400, detail="Your friend needs to make a first paid order before you can claim.")
    try:
        res = hr.claim(supabase, uid, friend, cfg)
    except Exception as exc:                          # the payout rolled back: nothing was claimed
        logger.error("HUB FRIENDS: claim failed for user %s friend %s: %s", uid, friend["friend_id"], exc)
        raise HTTPException(status_code=502, detail="We could not pay the reward just now. Nothing was used, please try again.")
    if not res["ok"]:
        msg = {"cap": "You have reached this month's claim limit. It resets next month.",
               "already": "You already claimed this friend."}.get(res["reason"], "We could not pay the reward just now.")
        raise HTTPException(status_code=409 if res["reason"] in ("cap", "already") else 502, detail=msg)
    return {"status": "ok", "prize": res["prize"], "reel": [hr.label(p) for p in cfg["prizes"]]}


@router.get("/rewards")
def hub_rewards(authorization: str = Header(default="")):
    uid = _user_id(authorization)
    return {"status": "ok", **hr.rewards_summary(supabase, uid)}


# ---------------------------------------------------------------------------------------------- Profile picture
class AvatarBody(BaseModel):
    image: str


@router.post("/avatar")
def hub_avatar_save(body: AvatarBody, authorization: str = Header(default="")):
    uid = _user_id(authorization)
    try:
        v = av.save(supabase, uid, body.image)
    except av.AvatarError as e:
        raise HTTPException(status_code=e.status, detail=e.msg)
    return {"status": "ok", "avatar_v": v}


@router.delete("/avatar")
def hub_avatar_remove(authorization: str = Header(default="")):
    av.remove(supabase, _user_id(authorization))
    return {"status": "ok"}


@router.get("/avatar/{user_id}")
def hub_avatar_get(user_id: int):
    jpg = av.fetch(supabase, user_id)
    if not jpg:
        raise HTTPException(status_code=404, detail="No picture")
    return Response(content=jpg, media_type="image/jpeg",
                    headers={"Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff"})
