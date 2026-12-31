from datetime import datetime, timedelta, timezone
from services.evosgpt import trials

NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)


class _Q:
    def __init__(self, s, n): self.s, self.n, self.f, self.op, self.upd = s, n, {}, "select", None
    def select(self, *_): return self
    def update(self, v): self.op, self.upd = "update", v; return self
    def delete(self): self.op = "delete"; return self
    def eq(self, k, v): self.f[k] = v; return self
    def limit(self, *_): return self
    def execute(self):
        rows = [r for r in self.s[self.n] if all(r.get(k) == v for k, v in self.f.items())]
        if self.op == "update": [r.update(self.upd) for r in rows]
        if self.op == "delete": self.s[self.n][:] = [r for r in self.s[self.n] if r not in rows]
        return type("R", (), {"data": rows})()


class _DB:
    def __init__(self, s): self.s = s
    def table(self, n): return _Q(self.s, n)


def _state(tier="Pro", expires=NOW - timedelta(hours=1)):
    return {"users": [{"id": 1, "evosgpt_tier": tier}],
            "evosgpt_trials": [{"user_id": 1, "tier": "Pro", "previous_tier": "Basic", "expires_at": expires.isoformat()}]}


def test_running_trial_is_left_alone():
    s = _state(expires=NOW + timedelta(days=2))
    u = trials.settle(_DB(s), {"id": 1, "evosgpt_tier": "Pro"}, NOW)
    assert u["evosgpt_tier"] == "Pro" and s["evosgpt_trials"]


def test_finished_trial_goes_back_to_basic():
    s = _state()
    u = trials.settle(_DB(s), dict(s["users"][0]), NOW)
    assert u["evosgpt_tier"] == "Basic" and s["users"][0]["evosgpt_tier"] == "Basic" and not s["evosgpt_trials"]


def test_plan_bought_during_trial_is_kept():
    s = _state(tier="Core")                       # they bought Core while on the Pro trial
    u = trials.settle(_DB(s), dict(s["users"][0]), NOW)
    assert u["evosgpt_tier"] == "Core" and s["users"][0]["evosgpt_tier"] == "Core" and not s["evosgpt_trials"]


def test_basic_users_cost_no_lookup():
    class Boom:
        def table(self, n): raise AssertionError("no query")
    assert trials.settle(Boom(), {"id": 1, "evosgpt_tier": "Basic"}, NOW)["evosgpt_tier"] == "Basic"
