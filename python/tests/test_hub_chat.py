import re
import pytest
from datetime import datetime, timedelta, timezone
from xera import hub_chat as hc


class Q:
    def __init__(self, db, n):
        self.db, self.n, self.f, self.mode, self.payload, self.desc, self.lim = db, n, [], "select", None, False, None
    def select(self, *_): return self
    def eq(self, k, v): self.f.append(lambda r: r.get(k) == v); return self
    def neq(self, k, v): self.f.append(lambda r: r.get(k) != v); return self
    def gt(self, k, v): self.f.append(lambda r: r.get(k) > v); return self
    def gte(self, k, v): self.f.append(lambda r: str(r.get(k)) >= v); return self
    def lte(self, k, v): self.f.append(lambda r: str(r.get(k)) <= v); return self
    def in_(self, k, v): self.f.append(lambda r: r.get(k) in v); return self
    def ilike(self, k, pat):
        rx = re.compile("^" + re.escape(pat.replace("\\_", "\x00").replace("\\%", "\x01")).replace("\x00", "_").replace("\x01", "%") + "$", re.I)
        self.f.append(lambda r: bool(rx.match(str(r.get(k) or "")))); return self
    def order(self, k, desc=False): self.key, self.desc = k, desc; return self
    def limit(self, n): self.lim = n; return self
    def insert(self, row): self.mode, self.payload = "insert", row; return self
    def update(self, row): self.mode, self.payload = "update", row; return self
    def delete(self): self.mode = "delete"; return self
    def upsert(self, row, on_conflict=None): self.mode, self.payload = "upsert", row; return self
    def execute(self):
        t = self.db.t.setdefault(self.n, [])
        hit = lambda r: all(f(r) for f in self.f)
        if self.mode == "insert":
            row = dict(self.payload); row.setdefault("id", len(t) + 1); row.setdefault("created_at", datetime.now(timezone.utc).isoformat())
            row.setdefault("deleted", False); t.append(row); return type("R", (), {"data": [row]})()
        if self.mode == "update":
            for r in t:
                if hit(r): r.update(self.payload)
            return type("R", (), {"data": []})()
        if self.mode == "delete":
            t[:] = [r for r in t if not hit(r)]; return type("R", (), {"data": []})()
        if self.mode == "upsert":
            key = ("room_id", "user_id") if self.n == "chat_mutes" else ("message_id", "reporter_id")
            for r in t:
                if all(r.get(k) == self.payload.get(k) for k in key): r.update(self.payload); break
            else: t.append(dict(self.payload))
            return type("R", (), {"data": []})()
        rows = [r for r in t if hit(r)]
        if getattr(self, "key", None): rows.sort(key=lambda r: r[self.key], reverse=self.desc)
        return type("R", (), {"data": rows[: self.lim] if self.lim else rows})()


class DB:
    def __init__(self, t): self.t = t
    def table(self, n): return Q(self, n)


def world():
    hc.drop_cache()
    return DB({
        "users": [
            {"id": 1, "username": "rebirth", "referral_code": "rebirth_1", "referred_by": None},
            {"id": 2, "username": "kofi", "referral_code": "kofi_2", "referred_by": "REBIRTH_1"},
            {"id": 3, "username": "ama", "referral_code": "ama_3", "referred_by": "rebirth_1"},
            {"id": 4, "username": "stranger", "referral_code": "s_4", "referred_by": None},
        ],
        "xera_referrals": [], "chat_rooms": [{"id": "general", "kind": "general", "owner_id": None, "pinned": "", "links_allowed": False, "frozen": False}],
        "chat_messages": [], "chat_mutes": [], "chat_reports": [],
    })


def back(db, uid):  # let the 2 second gap pass
    for m in db.t["chat_messages"]:
        if m["user_id"] == uid: m["created_at"] = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()


def test_rooms_for_referrer_friend_and_stranger():
    db = world()
    assert [r["id"] for r in hc.rooms_for(db, 1)] == ["general", "friends:1"]
    assert [r["id"] for r in hc.rooms_for(db, 2)] == ["general", "friends:1"]
    assert [r["id"] for r in hc.rooms_for(db, 4)] == ["general"]


def test_access_rules():
    db = world()
    hc.access(db, 2, "friends:1"); hc.access(db, 1, "friends:1")
    with pytest.raises(hc.ChatError) as e: hc.access(db, 4, "friends:1")
    assert e.value.status == 403
    with pytest.raises(hc.ChatError): hc.access(db, 1, "friends:abc")


def test_post_and_read():
    db = world()
    hc.post(db, 2, "friends:1", "  hello   there ")
    out = hc.messages(db, 1, "friends:1")
    assert out["messages"][0]["body"] == "hello there" and out["messages"][0]["who"] == "kofi"
    assert out["room"]["can_moderate"] is True
    assert hc.messages(db, 2, "friends:1")["room"]["can_moderate"] is False
    assert hc.messages(db, 1, "friends:1", after=1)["messages"] == []


def test_limits_links_and_gap():
    db = world()
    with pytest.raises(hc.ChatError): hc.post(db, 2, "friends:1", "   ")
    with pytest.raises(hc.ChatError): hc.post(db, 2, "friends:1", "x" * 501)
    with pytest.raises(hc.ChatError) as e: hc.post(db, 2, "friends:1", "visit scam.xyz now")
    assert "Links" in e.value.message
    hc.post(db, 2, "friends:1", "first")
    with pytest.raises(hc.ChatError) as e: hc.post(db, 2, "friends:1", "second")
    assert e.value.status == 429
    back(db, 2)
    hc.set_links(db, 1, "friends:1", True)
    hc.post(db, 2, "friends:1", "see https://evoshub.xyz")


def test_mute_delete_pin():
    db = world()
    hc.post(db, 2, "friends:1", "hi"); back(db, 2)
    with pytest.raises(hc.ChatError): hc.mute(db, 2, "friends:1", 3, 24)           # a member cannot mute
    hc.mute(db, 1, "friends:1", 2, 24)
    with pytest.raises(hc.ChatError) as e: hc.post(db, 2, "friends:1", "again")
    assert e.value.status == 403
    hc.mute(db, 1, "friends:1", 2, 0); hc.post(db, 2, "friends:1", "back")
    with pytest.raises(hc.ChatError): hc.delete_message(db, 3, 1)                   # another member cannot delete
    hc.delete_message(db, 1, 1)                                                     # the owner can
    assert [m["body"] for m in hc.messages(db, 1, "friends:1")["messages"]] == ["back"]
    assert hc.set_pin(db, 1, "friends:1", "Free data Saturday") == "Free data Saturday"
    with pytest.raises(hc.ChatError): hc.set_pin(db, 2, "friends:1", "mine")


def test_report_and_admin_and_freeze():
    db = world()
    hc.post(db, 2, "general", "bad one")
    with pytest.raises(hc.ChatError): hc.report(db, 2, 1, "me")
    hc.report(db, 3, 1, "spam"); hc.report(db, 3, 1, "spam again")
    assert len(db.t["chat_reports"]) == 1
    hc.delete_message(db, 99, 1, is_admin=True)
    assert hc.messages(db, 3, "general")["messages"] == []
    db.t["chat_rooms"][0]["frozen"] = True
    with pytest.raises(hc.ChatError) as e: hc.post(db, 3, "general", "hi")
    assert e.value.status == 423


def test_unread_counts_only_my_rooms_and_others_messages():
    db = world()
    hc.post(db, 2, "friends:1", "a"); back(db, 2); hc.post(db, 2, "friends:1", "b"); hc.post(db, 3, "general", "g")
    hc.post(db, 1, "friends:1", "mine")
    out = hc.unread(db, 1, {"friends:1": 0, "general": 0, "friends:99": 0})
    assert {k: v["n"] for k, v in out.items()} == {"friends:1": 2, "general": 1}     # own message not counted, other rooms ignored
    assert out["friends:1"]["latest"] == 4
    assert hc.unread(db, 1, {"friends:1": 3}) == {"friends:1": {"n": 0, "latest": 4}}


def test_nudge_rules():
    db = world()
    with pytest.raises(hc.ChatError): hc.nudge(db, 1, 1)
    with pytest.raises(hc.ChatError) as e: hc.nudge(db, 1, 4)                     # not a friend of 1
    assert e.value.status == 403
    hc.nudge(db, 1, 2)
    with pytest.raises(hc.ChatError) as e: hc.nudge(db, 1, 2)                     # once per 3 days
    assert e.value.status == 429
    hc.set_nudges(db, 3, False)
    with pytest.raises(hc.ChatError) as e: hc.nudge(db, 1, 3)
    assert e.value.status == 409
    hc.set_nudges(db, 3, True); hc.nudge(db, 1, 3)
    with pytest.raises(hc.ChatError): hc.nudge(db, 2, 1)                          # a friend cannot nudge the referrer


def test_polling_is_cheap_after_the_first_look():
    """Every poll used to cost about eight database round trips. Repeat polls must hit the cache."""
    db = world()
    calls = []
    real = Q.execute
    Q.execute = lambda self: (calls.append(self.n), real(self))[1]
    try:
        hc.post(db, 2, "friends:1", "hello")
        hc.messages(db, 2, "friends:1")
        first = len(calls); calls.clear()
        hc.messages(db, 2, "friends:1", after=0)
        assert len(calls) <= 3 and len(calls) < first
    finally:
        Q.execute = real


def test_pin_change_shows_straight_away_despite_cache():
    db = world()
    assert hc.messages(db, 2, "friends:1")["room"]["pinned"] == ""
    hc.set_pin(db, 1, "friends:1", "Meet at 8")
    assert hc.messages(db, 2, "friends:1")["room"]["pinned"] == "Meet at 8"
