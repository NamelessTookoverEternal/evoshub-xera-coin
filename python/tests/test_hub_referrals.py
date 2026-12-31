import random
import pytest
from xera import hub_referrals as hr

PAID = ["paid", "delivered"]
CFG = {"min_order_cedi": 3, "monthly_cap": 20, "prizes": hr.DEFAULT_PRIZES, "starts_at": "2026-01-01"}


class _Q:
    def __init__(self, t, n): self.t, self.n, self.f = t, n, []
    def select(self, *_): return self
    def eq(self, k, v): self.f.append(lambda r: r.get(k) == v); return self
    def ilike(self, k, pat):
        import re
        rx = re.compile('^' + re.escape(pat.replace('\\_', '\x00')).replace('\x00', '_') + '$', re.I)
        self.f.append(lambda r: bool(rx.match(str(r.get(k) or '')))); return self
    def neq(self, k, v): self.f.append(lambda r: r.get(k) != v); return self
    def in_(self, k, v): self.f.append(lambda r: r.get(k) in v); return self
    def gte(self, k, v): self.f.append(lambda r: str(r.get(k)) >= v); return self
    def order(self, *_a, **_k): return self
    def limit(self, *_): return self
    def execute(self): return type("R", (), {"data": [r for r in self.t.get(self.n, []) if all(f(r) for f in self.f)]})()


class _DB:
    def __init__(self, t, rpc=None): self.t, self._rpc, self.calls = t, rpc, []
    def table(self, n): return _Q(self.t, n)
    def rpc(self, name, args):
        self.calls.append((name, args))
        out = self._rpc(args)
        class E:
            def execute(s):
                if isinstance(out, Exception): raise out
                return type("R", (), {"data": out})()
        return E()


mask = lambda u: (u or "")[:2] + "***"


def test_validate_prizes():
    assert len(hr.validate_prizes(hr.DEFAULT_PRIZES)) == 6
    for bad in ([], [{"kind": "GPT", "tier": "Basic", "days": 3, "weight": 1}], [{"kind": "WALLET", "amount": 0, "weight": 1}],
                [{"kind": "GPT", "tier": "Pro", "days": 3, "weight": 1}], [{"kind": "NOPE", "amount": 1, "weight": 1}]):
        with pytest.raises(ValueError):
            hr.validate_prizes(bad)


def test_pick_prize_weights_and_exclusion():
    rng = random.Random(1)
    hits = [hr.pick_prize(hr.DEFAULT_PRIZES, rng)["kind"] for _ in range(4000)]
    assert 0.4 < hits.count("WALLET") / 4000 < 0.85 and "GPT" in hits
    assert all(hr.pick_prize(hr.DEFAULT_PRIZES, rng, ("GPT",))["kind"] != "GPT" for _ in range(300))


def test_friend_states_old_and_new():
    t = {"users": [{"id": 2, "username": "kofi", "created_at": "2026-12-01", "referred_by": "me_1"},
                   {"id": 3, "username": "akua", "created_at": "2026-12-02", "referred_by": "ME_1"},
                   {"id": 4, "username": "yaw", "created_at": "2026-12-03", "referred_by": "me_1"},
                   {"id": 5, "username": "old", "created_at": "2025-01-01", "referred_by": "me_1"},      # joined before the rewards: still listed
                   {"id": 6, "username": "other", "created_at": "2026-12-03", "referred_by": "zz"},
                   {"id": 7, "username": "xonly", "created_at": "2025-03-01", "referred_by": None},       # only in the XERA referral table
                   {"id": 8, "username": "newm", "created_at": "2026-12-05", "referred_by": "mexx1"},      # wildcard must not match
                   {"id": 9, "username": "xnew", "created_at": "2026-12-06", "referred_by": "me_1"}],
         "orders": [{"user_id": 2, "price": 5, "status": "paid", "source": "web"},
                    {"user_id": 3, "price": 5, "status": "paid", "source": "web"},
                    {"user_id": 4, "price": 1, "status": "paid", "source": "web"},                     # below the minimum
                    {"user_id": 4, "price": 9, "status": "paid", "source": "gift_day"}],               # a free order
         "xera_referrals": [{"referrer_user_id": 1, "referred_user_id": 7, "status": "QUALIFIED"},
                            {"referrer_user_id": 1, "referred_user_id": 5, "status": "QUALIFIED"},
                            {"referrer_user_id": 1, "referred_user_id": 9, "status": "QUALIFIED"}],
         "hub_referral_claims": [{"friend_id": 3, "label": "GH\u20b51 wallet"}]}
    out = {f["friend_id"]: f for f in hr.friends(_DB(t), 1, "me_1", CFG, PAID, ("spin", "gift_day"), mask)}
    assert set(out) == {2, 3, 4, 5, 7, 9}
    assert out[2]["state"] == "claimable" and out[3]["state"] == "claimed" and out[3]["prize"] == "GH\u20b51 wallet"
    assert out[4]["state"] == "waiting" and out[2]["name"] == "ko***"
    assert out[5]["state"] == "claimable" and out[7]["state"] == "claimable"      # old friends XERA had already qualified
    assert out[9]["state"] == "waiting"                                           # joined after the start: needs a paid order


def test_claim_ok_cap_already_and_fallbacks():
    friend = {"friend_id": 2}
    db = _DB({}, rpc=lambda a: {"ok": True})
    r = hr.claim(db, 1, friend, CFG, random.Random(3))
    assert r["ok"] and r["prize"]["label"] and db.calls[0][0] == "hub_referral_grant" and db.calls[0][1]["p_friend"] == 2
    assert hr.claim(_DB({}, rpc=lambda a: {"ok": False, "reason": "cap"}), 1, friend, CFG)["reason"] == "cap"
    assert hr.claim(_DB({}, rpc=lambda a: {"ok": False, "reason": "already"}), 1, friend, CFG)["reason"] == "already"
    seq = iter([Exception("gpt_not_applicable"), {"ok": True}])
    cfg = {**CFG, "prizes": [{"kind": "GPT", "tier": "Pro", "days": 3, "weight": 1000}, {"kind": "WALLET", "amount": 1, "weight": 1}]}
    d2 = _DB({}, rpc=lambda a: next(seq))
    res = hr.claim(d2, 1, friend, cfg, random.Random(0))
    assert res["ok"] and res["prize"]["kind"] == "WALLET" and len(d2.calls) == 2


def test_rewards_summary():
    t = {"hub_referral_claims": [{"referrer_id": 1, "kind": "WALLET", "amount": 0.5, "label": "a", "created_at": "2026-12-30"},
                                 {"referrer_id": 1, "kind": "WALLET", "amount": 1, "label": "b", "created_at": "2026-12-31"},
                                 {"referrer_id": 1, "kind": "XERA", "amount": 50, "label": "c", "created_at": "2026-12-31"},
                                 {"referrer_id": 1, "kind": "GPT", "label": "EVOSGPT Pro", "created_at": "2026-12-31"}]}
    s = hr.rewards_summary(_DB(t), 1)
    assert s["wallet"] == 1.5 and s["xera"] == 50 and s["gpt_trials"] == ["EVOSGPT Pro"] and s["claims"] == 4
