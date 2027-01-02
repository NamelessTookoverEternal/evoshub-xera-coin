"""Gift day: the rules that must never break (pure logic, no database)."""
import os
from datetime import date

os.environ.setdefault("SUPABASE_URL", "http://x")
os.environ.setdefault("SUPABASE_SERVICE_ROLE_KEY", "x")

import pytest
from services.evosdata import gift_day as gd

CFG = {"enabled": True, "default_weekday": 5, "min_purchases": 2, "budget_cap_cedi": 300, "data_gift_cost_cedi": 5,
       "xera_cap": 2000,
       "pool": [{"kind": "DATA", "amount": 1, "pct": 40}, {"kind": "XERA", "amount": 20, "pct": 35},
                {"kind": "CEDI", "amount": 1, "pct": 18}, {"kind": "CEDI", "amount": 5, "pct": 7}]}


def test_code_shape_and_alphabet():
    for _ in range(200):
        c = gd.make_code()
        assert len(c) == 7 and all(ch in gd.ALPHABET for ch in c)
    assert not set("0O1IL") & set(gd.ALPHABET)


def test_clean_code():
    assert gd.clean_code(" k7m-2qxa ") == "K7M2QXA"
    assert gd.clean_code("K7M2QX") == ""            # too short
    assert gd.clean_code("K7M2QX0") == ""           # 0 is not in the alphabet
    assert gd.clean_code(None) == ""


def test_default_saturday_and_extra_day_do_not_change_it():
    sat, sun, wed = date(2026, 12, 26), date(2026, 12, 27), date(2026, 12, 30)
    assert gd.is_gift_day(sat, CFG, None) and not gd.is_gift_day(sun, CFG, None)
    assert gd.is_gift_day(wed, CFG, "extra")
    assert gd.is_gift_day(sat, CFG, None)           # still Saturday after adding Wednesday
    assert not gd.is_gift_day(sat, CFG, "off")      # owner switched this Saturday off
    assert not gd.is_gift_day(sat, {**CFG, "enabled": False}, None)


def test_pool_must_add_to_100_and_be_sane():
    assert gd.validate_pool(CFG["pool"])
    with pytest.raises(ValueError):
        gd.validate_pool([{"kind": "DATA", "amount": 1, "pct": 50}])
    with pytest.raises(ValueError):
        gd.validate_pool([{"kind": "GOLD", "amount": 1, "pct": 100}])
    with pytest.raises(ValueError):
        gd.validate_pool([{"kind": "CEDI", "amount": 500, "pct": 100}])
    with pytest.raises(ValueError):
        gd.validate_pool([{"kind": "DATA", "amount": 1.5, "pct": 100}])


def test_pick_follows_chances():
    assert gd.pick_reward(CFG, 0, 0, roll=0.0)["kind"] == "DATA"
    assert gd.pick_reward(CFG, 0, 0, roll=0.5)["kind"] == "XERA"
    assert gd.pick_reward(CFG, 0, 0, roll=0.80)["amount"] == 1
    assert gd.pick_reward(CFG, 0, 0, roll=0.99)["amount"] == 5


def test_limits_stop_gifts_that_do_not_fit():
    # 298 cedis used: 5-cedi gift and a 1GB (counted 5) no longer fit, 1 cedi does
    g = gd.pick_reward(CFG, 298, 0, roll=0.99)
    assert g == {"kind": "CEDI", "amount": 1, "pct": 18} or g["kind"] in ("XERA", "CEDI")
    for roll in (0.0, 0.3, 0.6, 0.9, 0.999):
        g = gd.pick_reward(CFG, 298, 0, roll=roll)
        assert g["kind"] == "XERA" or (g["kind"] == "CEDI" and g["amount"] == 1)
    # XERA cap reached: no XERA gift
    for roll in (0.0, 0.5, 0.99):
        assert gd.pick_reward(CFG, 0, 1990, roll=roll)["kind"] != "XERA"
    # nothing fits at all
    assert gd.pick_reward({**CFG, "budget_cap_cedi": 0, "xera_cap": 0}, 0, 0, roll=0.3) is None


def test_chances_are_respected_over_many_picks():
    n, hits = 20000, {"DATA": 0, "XERA": 0, "CEDI": 0}
    for _ in range(n):
        hits[gd.pick_reward(CFG, 0, 0)["kind"]] += 1
    assert abs(hits["DATA"] / n - 0.40) < 0.03 and abs(hits["XERA"] / n - 0.35) < 0.03 and abs(hits["CEDI"] / n - 0.25) < 0.03


def test_purchases_needed():
    assert gd.purchases_needed(0, 2) == 2 and gd.purchases_needed(1, 2) == 1 and gd.purchases_needed(5, 2) == 0


def test_free_orders_never_count():
    assert "spin" in gd.EXCLUDED_SOURCES and "gift_day" in gd.EXCLUDED_SOURCES


# ---------------------------------------------------------------- redeem flow against a small fake database
from datetime import datetime, timezone
from fastapi import HTTPException


class _Res:
    def __init__(self, data): self.data = data


class _Q:
    def __init__(self, db, t): self.db, self.t, self.f, self.op, self.p, self.lim = db, t, [], "select", None, None
    def select(self, *a, **k): return self
    def eq(self, c, v): self.f.append(lambda r: r.get(c) == v); return self
    def in_(self, c, vs): self.f.append(lambda r: r.get(c) in vs); return self
    def gte(self, c, v): self.f.append(lambda r: str(r.get(c) or "") >= str(v)); return self
    def lt(self, c, v): self.f.append(lambda r: str(r.get(c) or "") < str(v)); return self
    def order(self, *a, **k): return self
    def limit(self, n): self.lim = n; return self
    def update(self, p): self.op, self.p = "update", p; return self
    def insert(self, p): self.op, self.p = "insert", p; return self
    def execute(self):
        rows = self.db.t[self.t]
        if self.op == "insert":
            row = {"id": len(rows) + 1, **self.p}; rows.append(row); return _Res([row])
        hit = [r for r in rows if all(f(r) for f in self.f)]
        if self.op == "update":
            if self.t == "gift_codes" and "used_by" in self.p:      # the unique index: one win per person per day
                slot = self.p.get("win_no", 1)
                if hit and any(r["used_by"] == self.p["used_by"] and r["gift_date"] == hit[0]["gift_date"]
                               and r.get("win_no", 1) == slot for r in rows if r.get("used_by")):
                    raise RuntimeError("duplicate key gift_codes_win_slot")
            for r in hit: r.update(self.p)
            return _Res([dict(r) for r in hit])
        return _Res([dict(r) for r in (hit[: self.lim] if self.lim else hit)])


class _DB:
    def __init__(self):
        self.t = {"gift_codes": [], "gift_days": [], "gift_day_config": [dict(CFG, id=1)], "orders": [], "gift_day_audit": []}
        self.paid = []
    def table(self, n): return _Q(self, n)
    def rpc(self, name, params):
        db = self
        class R:
            def execute(s):
                db.paid.append((name, params)); return _Res(1)
        return R()


@pytest.fixture
def world(monkeypatch):
    db = _DB()
    class M:
        @staticmethod
        def require_user(request, uid): return uid
    monkeypatch.setattr(gd, "_db", lambda: db)
    monkeypatch.setattr(gd, "_main", lambda: M)
    sat = date(2026, 12, 26)
    monkeypatch.setattr(gd, "today", lambda: sat)
    monkeypatch.setattr(gd.spin, "available_networks", lambda gb: {"MTN": {"available": True}})
    gd._wrong.clear()
    for c in ("AAAAAAA", "BBBBBBB", "CCCCCCC"):
        db.t["gift_codes"].append({"id": len(db.t["gift_codes"]) + 1, "gift_date": "2026-12-26", "code": c, "status": "open",
                                   "used_by": None, "used_at": None, "reward_kind": None, "reward_amount": None, "payout": None})
    return db


def _buy(db, uid, n, source=None, price=5):
    for _ in range(n):
        db.t["orders"].append({"id": len(db.t["orders"]) + 1, "user_id": uid, "status": "delivered", "price": price,
                               "source": source, "created_at": "2026-12-26T10:00:00+00:00"})


def _redeem(uid, code):
    return gd.redeem(None, gd.RedeemBody(user_id=uid, code=code))


def test_needs_two_purchases(world):
    _buy(world, 7, 1)
    with pytest.raises(HTTPException) as e:
        _redeem(7, "AAAAAAA")
    assert e.value.status_code == 403 and "1 more" in e.value.detail
    assert world.t["gift_codes"][0]["status"] == "open"      # code not used up


def test_free_orders_do_not_count(world):
    _buy(world, 7, 1); _buy(world, 7, 3, source="spin", price=0); _buy(world, 7, 1, source="gift_day", price=0)
    with pytest.raises(HTTPException) as e:
        _redeem(7, "AAAAAAA")
    assert e.value.status_code == 403


def test_win_once_per_person_per_day_and_one_person_per_code(world):
    _buy(world, 7, 2); _buy(world, 8, 2)
    r = _redeem(7, "aaa-aaaa")
    assert r["status"] == "won" and r["kind"] in ("DATA", "XERA", "CEDI")
    with pytest.raises(HTTPException) as e:      # same person, second code
        _redeem(7, "BBBBBBB")
    assert e.value.status_code == 409
    with pytest.raises(HTTPException) as e:      # another person, a used code
        _redeem(8, "AAAAAAA")
    assert e.value.status_code == 409 and "already used" in e.value.detail


def test_wrong_code_and_rate_limit(world):
    _buy(world, 7, 2)
    for _ in range(gd.MAX_WRONG_TRIES):
        with pytest.raises(HTTPException) as e:
            _redeem(7, "ZZZZZZZ")
        assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        _redeem(7, "AAAAAAA")                    # even the right code is refused while locked
    assert e.value.status_code == 429


def test_no_gift_when_not_a_gift_day_or_no_codes(world, monkeypatch):
    _buy(world, 7, 2)
    monkeypatch.setattr(gd, "today", lambda: date(2026, 12, 27))     # Sunday, no extra day
    with pytest.raises(HTTPException) as e:
        _redeem(7, "AAAAAAA")
    assert e.value.status_code == 400
    world.t["gift_codes"].clear()
    monkeypatch.setattr(gd, "today", lambda: date(2026, 12, 26))
    with pytest.raises(HTTPException) as e:
        _redeem(7, "AAAAAAA")
    assert e.value.status_code == 400


def test_gifts_finished_keeps_the_code(world):
    _buy(world, 7, 2)
    world.t["gift_day_config"][0].update(budget_cap_cedi=0, xera_cap=0)
    with pytest.raises(HTTPException) as e:
        _redeem(7, "AAAAAAA")
    assert e.value.status_code == 409 and "not used" in e.value.detail
    assert world.t["gift_codes"][0]["status"] == "open"


def test_xera_and_wallet_payouts_use_the_code_reference(world, monkeypatch):
    _buy(world, 7, 2)
    monkeypatch.setattr(gd, "pick_reward", lambda *a, **k: {"kind": "XERA", "amount": 20, "pct": 100})
    r = _redeem(7, "AAAAAAA")
    assert r["kind"] == "XERA" and r["payout"] == "paid" and not r["needs_number"]
    assert world.paid[-1][0] == "gift_day_credit_xera" and world.paid[-1][1]["p_reference"] == "gift-day:1"
    _buy(world, 8, 2)
    monkeypatch.setattr(gd, "pick_reward", lambda *a, **k: {"kind": "CEDI", "amount": 5, "pct": 100})
    r = _redeem(8, "BBBBBBB")
    assert world.paid[-1][0] == "customer_wallet_credit" and world.paid[-1][1]["p_amount"] == "5.00"


def test_data_gift_waits_for_the_number(world, monkeypatch):
    _buy(world, 7, 2)
    monkeypatch.setattr(gd, "pick_reward", lambda *a, **k: {"kind": "DATA", "amount": 1, "pct": 100})
    monkeypatch.setattr(gd.spin, "available_networks", lambda gb: {"MTN": {"available": True}})
    r = _redeem(7, "AAAAAAA")
    assert r["kind"] == "DATA" and r["needs_number"] and r["payout"] == "pick_number"


def test_gift_day_with_no_codes_shows_no_announcement(world):
    assert gd.day_status()["active"] is True
    world.t["gift_codes"].clear()
    assert gd.day_status()["active"] is False      # the public announcement follows this flag


def test_owner_can_let_one_person_use_three_codes(world, monkeypatch):
    world.t["gift_day_config"][0]["codes_per_person"] = 3
    world.t["gift_codes"].append({"id": 4, "gift_date": "2026-12-26", "code": "DDDDDDD", "status": "open",
                                  "used_by": None, "used_at": None, "reward_kind": None, "reward_amount": None, "payout": None})
    monkeypatch.setattr(gd, "pick_reward", lambda *a, **k: {"kind": "CEDI", "amount": 1, "pct": 100})
    monkeypatch.setattr(gd, "settle_pending", lambda uid: None)
    monkeypatch.setattr(gd, "budget_info", lambda cfg, d=None: {"mode": "fixed", "pool": 300})
    _buy(world, 7, 2)
    assert [_redeem(7, c)["codes_left"] for c in ("AAAAAAA", "BBBBBBB", "CCCCCCC")] == [2, 1, 0]
    assert sorted(r["win_no"] for r in world.t["gift_codes"][:3]) == [1, 2, 3]
    with pytest.raises(HTTPException) as e:
        _redeem(7, "DDDDDDD")
    assert e.value.status_code == 409 and "3 codes" in e.value.detail
    assert world.t["gift_codes"][3]["status"] == "open"
    s = gd.status(None, 7)
    assert s["codes_left"] == 0 and s["won_today"] and s["codes_per_person"] == 3


def test_two_codes_sent_together_take_different_slots(world, monkeypatch):
    world.t["gift_day_config"][0]["codes_per_person"] = 3
    _buy(world, 7, 2)
    _redeem(7, "AAAAAAA")
    real, calls = gd.wins_today, {"n": 0}

    def stale(uid, d):            # the first two looks happen before the other request's win was saved
        calls["n"] += 1
        return [] if calls["n"] <= 2 else real(uid, d)
    monkeypatch.setattr(gd, "wins_today", stale)
    assert _redeem(7, "BBBBBBB")["status"] == "won"
    assert sorted(r["win_no"] for r in world.t["gift_codes"][:2]) == [1, 2]
