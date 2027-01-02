"""Hub Chat API. Members use /api/hub/chat/*; the owner moderates through /api/admin/chat/*."""
import logging

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from utils.xera_supabase import supabase
from xera import hub_chat as hc
from xera import central_authz as authz
from xera.routes_profile import _user_id

logger = logging.getLogger(__name__)
router = APIRouter()
admin_router = APIRouter(include_in_schema=False)


def _run(fn, *a, **k):
    try:
        return fn(supabase, *a, **k)
    except hc.ChatError as e:
        raise HTTPException(status_code=e.status, detail=e.message)


class Say(BaseModel):
    text: str = Field(max_length=2000)


class Pin(BaseModel):
    text: str = Field(default="", max_length=600)


class Links(BaseModel):
    allowed: bool


class Mute(BaseModel):
    user_id: int
    hours: int = 24


class Report(BaseModel):
    reason: str = Field(default="", max_length=400)


@router.get("/rooms")
def rooms(authorization: str = Header(default="")):
    return {"rooms": _run(hc.rooms_for, _user_id(authorization))}


@router.get("/unread")
def unread(seen: str = "", authorization: str = Header(default="")):
    """seen = 'general:12,friends:5:30' style is awkward, so use room=id pairs: general=12;friends:5=30"""
    pairs = {}
    for part in seen.split(";")[:6]:
        if "=" in part:
            k, v = part.rsplit("=", 1)
            if v.isdigit():
                pairs[k[:40]] = int(v)
    return {"unread": hc.unread(supabase, _user_id(authorization), pairs)}


class NudgeBody(BaseModel):
    friend_id: int


class NudgeSettings(BaseModel):
    allow: bool


@router.post("/nudge")
def nudge(body: NudgeBody, authorization: str = Header(default="")):
    uid = _user_id(authorization)
    _run(hc.nudge, uid, body.friend_id)
    me = (supabase.table("users").select("username").eq("id", uid).limit(1).execute().data or [{}])[0].get("username") or "A friend"
    from xera.notifications import notify
    notify(body.friend_id, "chat", f"{me} says hi", "Your friends group is quiet. Come and say something!", "/hub/chat.html#friends")
    return {"status": "ok"}


@router.post("/nudge-settings")
def nudge_settings(body: NudgeSettings, authorization: str = Header(default="")):
    _run(hc.set_nudges, _user_id(authorization), body.allow)
    return {"status": "ok"}


@router.get("/rooms/{room_id}/messages")
def room_messages(room_id: str, after: int = 0, authorization: str = Header(default="")):
    return _run(hc.messages, _user_id(authorization), room_id, max(0, after))


@router.post("/rooms/{room_id}/messages")
def say(room_id: str, body: Say, authorization: str = Header(default="")):
    _run(hc.post, _user_id(authorization), room_id, body.text)
    return {"status": "ok"}


@router.post("/rooms/{room_id}/pin")
def pin(room_id: str, body: Pin, authorization: str = Header(default="")):
    return {"pinned": _run(hc.set_pin, _user_id(authorization), room_id, body.text)}


@router.post("/rooms/{room_id}/links")
def links(room_id: str, body: Links, authorization: str = Header(default="")):
    _run(hc.set_links, _user_id(authorization), room_id, body.allowed)
    return {"status": "ok"}


@router.post("/rooms/{room_id}/mute")
def mute(room_id: str, body: Mute, authorization: str = Header(default="")):
    _run(hc.mute, _user_id(authorization), room_id, body.user_id, body.hours)
    return {"status": "ok"}


@router.delete("/messages/{message_id}")
def delete(message_id: int, authorization: str = Header(default="")):
    _run(hc.delete_message, _user_id(authorization), message_id)
    return {"status": "ok"}


@router.post("/messages/{message_id}/report")
def report(message_id: int, body: Report, authorization: str = Header(default="")):
    _run(hc.report, _user_id(authorization), message_id, body.reason)
    return {"status": "ok"}


# ---------------------------------------------------------------- owner
def _owner(authorization: str) -> int:
    uid = authz.admin_id(authorization)
    if not authz.is_owner(uid):
        raise HTTPException(status_code=403, detail="Only the Owner can manage chat.")
    return uid


@admin_router.get("/overview")
def admin_overview(authorization: str = Header(default="")):
    _owner(authorization)
    reports = supabase.table("chat_reports").select("id,message_id,room_id,reporter_id,reason,created_at").eq("status", "open").order("id", desc=True).limit(100).execute().data or []
    msgs = {}
    ids = [int(r["message_id"]) for r in reports]
    if ids:
        for m in supabase.table("chat_messages").select("id,user_id,body,deleted").in_("id", ids).execute().data or []:
            msgs[int(m["id"])] = m
    uids = sorted({int(m["user_id"]) for m in msgs.values()})
    names = {}
    if uids:
        for u in supabase.table("users").select("id,username").in_("id", uids).execute().data or []:
            names[int(u["id"])] = u.get("username")
    general = hc._room(supabase, "general")
    frozen = supabase.table("chat_rooms").select("id").eq("frozen", True).limit(50).execute().data or []
    total = len(supabase.table("chat_messages").select("id").eq("deleted", False).order("id", desc=True).limit(1000).execute().data or [])
    return {
        "general": {"pinned": general.get("pinned") or "", "links_allowed": bool(general.get("links_allowed")), "frozen": bool(general.get("frozen"))},
        "frozen_rooms": [r["id"] for r in frozen], "recent_messages": total,
        "reports": [{"id": r["id"], "message_id": r["message_id"], "room_id": r["room_id"], "reason": r.get("reason") or "", "at": r["created_at"],
                     "body": (msgs.get(int(r["message_id"])) or {}).get("body", ""), "deleted": bool((msgs.get(int(r["message_id"])) or {}).get("deleted")),
                     "author_id": (msgs.get(int(r["message_id"])) or {}).get("user_id"),
                     "author": names.get((msgs.get(int(r["message_id"])) or {}).get("user_id"))} for r in reports],
    }


@admin_router.post("/reports/{report_id}/close")
def admin_close(report_id: int, authorization: str = Header(default="")):
    _owner(authorization)
    supabase.table("chat_reports").update({"status": "closed"}).eq("id", report_id).execute()
    return {"status": "ok"}


@admin_router.delete("/messages/{message_id}")
def admin_delete(message_id: int, authorization: str = Header(default="")):
    uid = _owner(authorization)
    _run(hc.delete_message, uid, message_id, True)
    supabase.table("chat_reports").update({"status": "closed"}).eq("message_id", message_id).execute()
    return {"status": "ok"}


@admin_router.post("/rooms/{room_id}/pin")
def admin_pin(room_id: str, body: Pin, authorization: str = Header(default="")):
    uid = _owner(authorization)
    return {"pinned": _run(hc.set_pin, uid, room_id, body.text, True)}


@admin_router.post("/rooms/{room_id}/links")
def admin_links(room_id: str, body: Links, authorization: str = Header(default="")):
    uid = _owner(authorization)
    _run(hc.set_links, uid, room_id, body.allowed, True)
    return {"status": "ok"}


@admin_router.post("/rooms/{room_id}/freeze")
def admin_freeze(room_id: str, body: Links, authorization: str = Header(default="")):
    _owner(authorization)
    hc._room(supabase, room_id)
    supabase.table("chat_rooms").update({"frozen": body.allowed}).eq("id", room_id).execute()
    hc.drop_cache(supabase, ("room", room_id))
    return {"status": "ok"}


@admin_router.post("/rooms/{room_id}/mute")
def admin_mute(room_id: str, body: Mute, authorization: str = Header(default="")):
    uid = _owner(authorization)
    _run(hc.mute, uid, room_id, body.user_id, body.hours, True)
    return {"status": "ok"}
