"""Scheduled free data drop: the owner announces it to everyone ("place 3 orders between 00:00 and 18:00, codes drop
at 20:00 in the channel"). It only announces and counts orders. Codes are still posted by the owner in the channel
(the Updates feed), and the normal free data claim is untouched."""
from datetime import datetime, timedelta, timezone

LIVE_MINUTES = 180            # how long a drop shows as LIVE after the drop time
COLS = "id,title,prize,announce_at,window_start,window_end,orders_needed,drop_at,channel_url,note,active,created_at"


class DropError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status, self.msg = status, msg


def now() -> datetime:
    return datetime.now(timezone.utc)


def parse(v) -> datetime:
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except Exception:
        raise DropError(400, "One of the times is not valid.")
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def phase(d: dict, at: datetime = None) -> str:
    """hidden | soon | open | waiting | live | ended"""
    at = at or now()
    if not d.get("active"):
        return "ended"
    if parse(d["announce_at"]) > at:
        return "hidden"
    if at > parse(d["drop_at"]) + timedelta(minutes=LIVE_MINUTES):
        return "ended"
    if at >= parse(d["drop_at"]):
        return "live"
    if at > parse(d["window_end"]):
        return "waiting"
    if at >= parse(d["window_start"]):
        return "open"
    return "soon"


def current(db):
    """The newest active drop that is announced and not over, or None."""
    rows = db.table("free_data_drops").select(COLS).eq("active", True).order("id", desc=True).limit(5).execute().data or []
    for r in rows:
        if phase(r) not in ("hidden", "ended"):
            return r
    return None


def shape(d: dict) -> dict:
    return {"id": d["id"], "title": d["title"], "prize": d.get("prize") or "", "note": d.get("note") or "",
            "window_start": d["window_start"], "window_end": d["window_end"], "drop_at": d["drop_at"],
            "orders_needed": int(d["orders_needed"]), "channel_url": d.get("channel_url") or "",
            "phase": phase(d), "server_time": now().isoformat()}


def qualifying_orders(db, paid, excluded, d: dict, user_id: int = None) -> dict:
    """{user_id: paid orders placed inside the window}. One user when user_id is given."""
    q = (db.table("orders").select("user_id,source").in_("status", list(paid))
         .gte("created_at", d["window_start"]).lte("created_at", d["window_end"]))
    if user_id:
        q = q.eq("user_id", user_id)
    out = {}
    for o in q.limit(20000).execute().data or []:
        if o.get("user_id") is None or o.get("source") in set(excluded):
            continue
        out[int(o["user_id"])] = out.get(int(o["user_id"]), 0) + 1
    return out


def progress(db, paid, excluded, d: dict, user_id: int) -> dict:
    n = qualifying_orders(db, paid, excluded, d, user_id).get(int(user_id), 0)
    need = int(d["orders_needed"])
    return {"orders": n, "needed": need, "qualified": n >= need}


def create(db, by: str, f: dict) -> dict:
    title = str(f.get("title") or "").strip()
    if not title:
        raise DropError(400, "Give the drop a title.")
    t = {k: parse(f[k]) for k in ("window_start", "window_end", "drop_at")}
    ann = parse(f["announce_at"]) if f.get("announce_at") else now()
    if t["window_end"] <= t["window_start"]:
        raise DropError(400, "The order window must end after it starts.")
    if t["drop_at"] <= t["window_start"]:
        raise DropError(400, "The drop time must come after the window opens.")
    need = int(f.get("orders_needed") or 0)
    if not 1 <= need <= 50:
        raise DropError(400, "Orders needed must be between 1 and 50.")
    db.table("free_data_drops").update({"active": False}).eq("active", True).execute()     # one live drop at a time
    row = {"title": title[:80], "prize": str(f.get("prize") or "")[:120], "note": str(f.get("note") or "")[:300],
           "announce_at": ann.isoformat(), "window_start": t["window_start"].isoformat(),
           "window_end": t["window_end"].isoformat(), "orders_needed": need, "drop_at": t["drop_at"].isoformat(),
           "channel_url": str(f.get("channel_url") or "https://whatsapp.com/channel/0029VaTrnsZEgGfFXkIcjt1M")[:200], "active": True, "created_by": by}
    return (db.table("free_data_drops").insert(row).execute().data or [row])[0]


def end(db, drop_id: int) -> None:
    db.table("free_data_drops").update({"active": False}).eq("id", drop_id).execute()
