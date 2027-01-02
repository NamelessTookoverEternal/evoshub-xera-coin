"""Hub Chat rules. Pure logic with an injected `db`, so it can be tested without Supabase.

Rooms: 'general' (everyone) and 'friends:<owner id>' (the referrer plus everyone who joined with their code).
Membership is never stored: it is worked out from users.referred_by and the XERA referral table.
"""
import re
import time
from datetime import datetime, timedelta, timezone
from typing import List, Optional

MAX_LEN = 500
GAP_SECONDS = 2
PAGE = 60
_LINK = re.compile(r"(https?://|www\.|[a-z0-9-]+\.(com|net|org|xyz|gh|io|me|co|app|link|ly)\b)", re.I)


# Small in-memory cache for things that rarely change (who is whose friend, usernames, room settings). Every poll used
# to cost about eight database round trips; with this it costs two. A cached answer is at most a few seconds old.
_cache: dict = {}


def _cached(db, key, ttl, fn):
    k = (id(db), key)
    hit = _cache.get(k)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    val = fn()
    if len(_cache) > 5000:
        _cache.clear()
    _cache[k] = (time.monotonic() + ttl, val)
    return val


def drop_cache(db=None, key=None) -> None:
    """Forget cached answers (after a change we made ourselves). No arguments forgets everything."""
    for k in [k for k in _cache if (db is None or k[0] == id(db)) and (key is None or k[1] == key)]:
        _cache.pop(k, None)


class ChatError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def now() -> datetime:
    return datetime.now(timezone.utc)


def has_link(text: str) -> bool:
    return bool(_LINK.search(text or ""))


def clean(text: str) -> str:
    return re.sub(r"[ \t]+", " ", re.sub(r"[\x00-\x08\x0b-\x1f]", "", str(text or ""))).strip()


def _like(code: str) -> str:
    return code.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _user(db, uid: int) -> Optional[dict]:
    return _cached(db, ("user", uid), 60, lambda: _user_now(db, uid))


def _user_now(db, uid: int) -> Optional[dict]:
    r = db.table("users").select("id,username,referral_code,referred_by").eq("id", uid).limit(1).execute().data or []
    return r[0] if r else None


def owner_of(db, uid: int) -> Optional[int]:
    """The referrer whose friends room this person belongs to, or None."""
    return _cached(db, ("owner", uid), 60, lambda: _owner_of_now(db, uid))


def _owner_of_now(db, uid: int) -> Optional[int]:
    me = _user(db, uid)
    if not me:
        return None
    code = str(me.get("referred_by") or "").strip()
    if code:
        rows = db.table("users").select("id").ilike("referral_code", _like(code)).neq("id", uid).limit(1).execute().data or []
        if rows:
            return int(rows[0]["id"])
    x = db.table("xera_referrals").select("referrer_user_id").eq("referred_user_id", uid).limit(1).execute().data or []
    return int(x[0]["referrer_user_id"]) if x and int(x[0]["referrer_user_id"]) != uid else None


def member_count(db, owner_id: int) -> int:
    return _cached(db, ("members", owner_id), 60, lambda: _member_count_now(db, owner_id))


def _member_count_now(db, owner_id: int) -> int:
    owner = _user(db, owner_id)
    ids = set()
    code = str((owner or {}).get("referral_code") or "").strip()
    if code:
        for r in db.table("users").select("id").ilike("referred_by", _like(code)).neq("id", owner_id).limit(1000).execute().data or []:
            ids.add(int(r["id"]))
    for r in db.table("xera_referrals").select("referred_user_id").eq("referrer_user_id", owner_id).limit(1000).execute().data or []:
        if int(r["referred_user_id"]) != owner_id:
            ids.add(int(r["referred_user_id"]))
    return len(ids) + 1


def _room(db, room_id: str) -> dict:
    return _cached(db, ("room", room_id), 8, lambda: _room_now(db, room_id))


def _room_now(db, room_id: str) -> dict:
    r = db.table("chat_rooms").select("*").eq("id", room_id).limit(1).execute().data or []
    if r:
        return r[0]
    if room_id.startswith("friends:") and room_id[8:].isdigit():
        row = {"id": room_id, "kind": "friends", "owner_id": int(room_id[8:]), "pinned": "", "links_allowed": False, "frozen": False}
        db.table("chat_rooms").insert(row).execute()
        return row
    raise ChatError(404, "Room not found.")


def access(db, uid: int, room_id: str) -> dict:
    """The room, if this person may be in it."""
    if room_id == "general":
        return _room(db, "general")
    if not room_id.startswith("friends:") or not room_id[8:].isdigit():
        raise ChatError(404, "Room not found.")
    owner = int(room_id[8:])
    if uid != owner and owner_of(db, uid) != owner:
        raise ChatError(403, "You are not in this room.")
    return _room(db, room_id)


def rooms_for(db, uid: int) -> List[dict]:
    out = [{"id": "general", "title": "General", "kind": "general", "subtitle": "Everyone in EVOXERA"}]
    mine = member_count(db, uid)
    if mine > 1:
        out.append({"id": f"friends:{uid}", "title": "My friends", "kind": "friends", "subtitle": f"{mine} members", "mine": True})
    owner = owner_of(db, uid)
    if owner:
        o = _user(db, owner) or {}
        out.append({"id": f"friends:{owner}", "title": f"{o.get('username') or 'Your referrer'}'s friends", "kind": "friends",
                    "subtitle": f"{member_count(db, owner)} members"})
    return out


def is_muted(db, room_id: str, uid: int) -> bool:
    return _cached(db, ("muted", room_id, uid), 10, lambda: _is_muted_now(db, room_id, uid))


def _is_muted_now(db, room_id: str, uid: int) -> bool:
    r = db.table("chat_mutes").select("until").eq("room_id", room_id).eq("user_id", uid).limit(1).execute().data or []
    return bool(r) and str(r[0]["until"]) > now().isoformat()


def post(db, uid: int, room_id: str, text: str, *, is_admin: bool = False) -> dict:
    room = access(db, uid, room_id)
    if room.get("frozen") and not is_admin:
        raise ChatError(423, "This room is paused.")
    body = clean(text)
    if not body:
        raise ChatError(400, "Write something first.")
    if len(body) > MAX_LEN:
        raise ChatError(400, f"Keep it under {MAX_LEN} characters.")
    if is_muted(db, room_id, uid):
        raise ChatError(403, "You are muted in this room for now.")
    if not room.get("links_allowed") and not is_admin and has_link(body):
        raise ChatError(400, "Links are turned off in this room.")
    last = db.table("chat_messages").select("created_at").eq("user_id", uid).order("id", desc=True).limit(1).execute().data or []
    if last:
        try:
            t = datetime.fromisoformat(str(last[0]["created_at"]).replace("Z", "+00:00"))
            if (now() - t).total_seconds() < GAP_SECONDS:
                raise ChatError(429, "Slow down a little.")
        except ValueError:
            pass
    row = db.table("chat_messages").insert({"room_id": room_id, "user_id": uid, "body": body}).execute().data
    return row[0] if row else {}


def messages(db, uid: int, room_id: str, after: int = 0) -> dict:
    room = access(db, uid, room_id)
    q = db.table("chat_messages").select("id,user_id,body,created_at").eq("room_id", room_id).eq("deleted", False)
    rows = (q.gt("id", after).order("id").limit(PAGE).execute().data if after else q.order("id", desc=True).limit(PAGE).execute().data) or []
    rows = sorted(rows, key=lambda r: int(r["id"]))
    ids = sorted({int(r["user_id"]) for r in rows})
    names = {i: _cache[(id(db), ("name", i))][1] for i in ids
             if (id(db), ("name", i)) in _cache and _cache[(id(db), ("name", i))][0] > time.monotonic()}
    missing = [i for i in ids if i not in names]
    if missing:
        for u in db.table("users").select("id,username").in_("id", missing).execute().data or []:
            names[int(u["id"])] = u.get("username") or "user"
            _cache[(id(db), ("name", int(u["id"])))] = (time.monotonic() + 600, names[int(u["id"])])
    try:
        from xera import hub_avatar as _av
        avs = _av.versions(db, ids) if ids else {}
    except Exception:
        avs = {}
    owner = room.get("owner_id")
    can_moderate = bool(owner) and int(owner) == uid
    return {
        "room": {"id": room_id, "pinned": room.get("pinned") or "", "links_allowed": bool(room.get("links_allowed")),
                 "frozen": bool(room.get("frozen")), "can_moderate": can_moderate, "muted": is_muted(db, room_id, uid)},
        "messages": [{"id": int(r["id"]), "who": names.get(int(r["user_id"]), "user"), "user_id": int(r["user_id"]),
                      "mine": int(r["user_id"]) == uid, "body": r["body"], "at": r["created_at"],
                      "avatar_v": avs.get(int(r["user_id"]))} for r in rows],
    }


def moderator(db, uid: int, room_id: str, is_admin: bool) -> dict:
    room = access(db, uid, room_id) if not is_admin else _room(db, room_id)
    if not is_admin and int(room.get("owner_id") or 0) != uid:
        raise ChatError(403, "Only the room owner can do that.")
    return room


def delete_message(db, uid: int, message_id: int, is_admin: bool = False) -> None:
    m = (db.table("chat_messages").select("id,room_id,user_id").eq("id", message_id).limit(1).execute().data or [None])[0]
    if not m:
        raise ChatError(404, "Message not found.")
    if int(m["user_id"]) != uid:
        moderator(db, uid, m["room_id"], is_admin)
    db.table("chat_messages").update({"deleted": True, "deleted_by": uid}).eq("id", message_id).execute()


def set_pin(db, uid: int, room_id: str, text: str, is_admin: bool = False) -> str:
    moderator(db, uid, room_id, is_admin)
    t = clean(text)[:300]
    db.table("chat_rooms").update({"pinned": t}).eq("id", room_id).execute()
    drop_cache(db, ("room", room_id))
    return t


def set_links(db, uid: int, room_id: str, allowed: bool, is_admin: bool = False) -> None:
    moderator(db, uid, room_id, is_admin)
    db.table("chat_rooms").update({"links_allowed": bool(allowed)}).eq("id", room_id).execute()
    drop_cache(db, ("room", room_id))


def mute(db, uid: int, room_id: str, target: int, hours: int, is_admin: bool = False) -> None:
    moderator(db, uid, room_id, is_admin)
    if target == uid:
        raise ChatError(400, "You cannot mute yourself.")
    hours = max(0, min(int(hours), 24 * 30))
    drop_cache(db, ("muted", room_id, target))
    if hours == 0:
        db.table("chat_mutes").delete().eq("room_id", room_id).eq("user_id", target).execute()
        return
    db.table("chat_mutes").upsert({"room_id": room_id, "user_id": target, "until": (now() + timedelta(hours=hours)).isoformat(), "by_user": uid}).execute()


def report(db, uid: int, message_id: int, reason: str) -> None:
    m = (db.table("chat_messages").select("id,room_id,user_id").eq("id", message_id).limit(1).execute().data or [None])[0]
    if not m:
        raise ChatError(404, "Message not found.")
    access(db, uid, m["room_id"])
    if int(m["user_id"]) == uid:
        raise ChatError(400, "You cannot report your own message.")
    db.table("chat_reports").upsert({"message_id": message_id, "room_id": m["room_id"], "reporter_id": uid, "reason": clean(reason)[:200]},
                                    on_conflict="message_id,reporter_id").execute()


# ---------------------------------------------------------------- unread counts
def unread(db, uid: int, seen: dict) -> dict:
    """New messages per room since the last message id the phone has seen, plus the newest id so a phone that
    has never opened a room can start counting from now. Only rooms this person may be in."""
    allowed = {r["id"] for r in rooms_for(db, uid)}
    out = {}
    for room_id, last in (seen or {}).items():
        if room_id not in allowed:
            continue
        last = max(0, int(last))
        rows = (db.table("chat_messages").select("id,user_id").eq("room_id", room_id).eq("deleted", False)
                .gt("id", last).order("id", desc=True).limit(100).execute().data or [])
        out[room_id] = {"n": sum(1 for r in rows if int(r["user_id"]) != uid), "latest": int(rows[0]["id"]) if rows else last}
    return out


# ---------------------------------------------------------------- nudges
NUDGE_DAYS = 3


def nudge(db, uid: int, friend_id: int) -> None:
    """Say hi to a friend who has gone quiet. Only between people in the same referral group, once per 3 days."""
    if friend_id == uid:
        raise ChatError(400, "You cannot nudge yourself.")
    if owner_of(db, friend_id) != uid:
        raise ChatError(403, "You can only nudge friends who joined with your code.")
    if (db.table("chat_nudge_optout").select("user_id").eq("user_id", friend_id).limit(1).execute().data or []):
        raise ChatError(409, "This friend has turned nudges off.")
    since = (now() - timedelta(days=NUDGE_DAYS)).isoformat()
    if (db.table("chat_nudges").select("id").eq("from_user", uid).eq("to_user", friend_id).gte("at", since).limit(1).execute().data or []):
        raise ChatError(429, f"You already nudged them in the last {NUDGE_DAYS} days.")
    db.table("chat_nudges").insert({"from_user": uid, "to_user": friend_id}).execute()


def set_nudges(db, uid: int, allow: bool) -> None:
    if allow:
        db.table("chat_nudge_optout").delete().eq("user_id", uid).execute()
    else:
        db.table("chat_nudge_optout").upsert({"user_id": uid}).execute()


def last_active(db, ids: List[int]) -> dict:
    """Most recent sign of life per friend: a chat message or an order (joining counts too, from the caller)."""
    out = {}
    if not ids:
        return out
    ids = ids[:300]
    for r in db.table("chat_messages").select("user_id,created_at").in_("user_id", ids).order("id", desc=True).limit(1500).execute().data or []:
        out.setdefault(int(r["user_id"]), str(r["created_at"]))
    for r in db.table("orders").select("user_id,created_at").in_("user_id", ids).order("created_at", desc=True).limit(1500).execute().data or []:
        u, t = int(r["user_id"]), str(r["created_at"])
        if u not in out or t > out[u]:
            out[u] = t
    return out
