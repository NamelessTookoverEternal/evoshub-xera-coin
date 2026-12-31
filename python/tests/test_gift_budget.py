"""Gift budget that follows profit: profit maths, window, share, min/max, override."""
from datetime import date

from services.evosdata import gift_budget as gb

TODAY = date(2026, 12, 31)
PAID = ["paid", "delivered"]


class _Q:
    def __init__(self, tables, name): self.t, self.name, self.f = tables, name, []; self.lo = 0; self.hi = None
    def select(self, *_a): return self
    def in_(self, k, v): self.f.append(lambda r: r.get(k) in v); return self
    def gte(self, k, v): self.f.append(lambda r: str(r.get(k)) >= v); return self
    def lt(self, k, v): self.f.append(lambda r: str(r.get(k)) < v); return self
    def range(self, a, b): self.lo, self.hi = a, b; return self
    def execute(self):
        rows = [r for r in self.t.get(self.name, []) if all(f(r) for f in self.f)]
        if self.hi is not None: rows = rows[self.lo:self.hi + 1]
        return type("R", (), {"data": rows})()


class _DB:
    def __init__(self, tables): self.tables = tables
    def table(self, n): return _Q(self.tables, n)


def _o(day, price, base=None, net="MTN", bundle="1GB", status="paid", source="web"):
    return {"id": 1, "created_at": f"{day}T10:00:00+00:00", "price": price, "base_price": base, "network": net,
            "bundle": bundle, "status": status, "source": source}


BASE = [{"network": "MTN", "bundle": "1GB", "cost_price": 4.0}, {"network": "MTN", "bundle": "5GB", "cost_price": 19.0}]


def test_profit_uses_recorded_cost_then_base_prices_then_unknown():
    costs = gb.cost_lookup(_DB({"base_prices": BASE}))
    assert gb.order_profit(_o("2026-12-31", 5.0, base=4.5), costs) == 0.5
    assert gb.order_profit(_o("2026-12-31", 5.0), costs) == 1.0            # falls back to base_prices
    assert gb.order_profit(_o("2026-12-31", 5.0, bundle="9GB"), costs) is None


def test_collect_counts_only_paid_non_gift_orders_in_the_window():
    orders = [_o("2026-12-31", 5.0), _o("2026-12-30", 6.0, base=4.0), _o("2026-12-29", 21.0, bundle="5GB"),
              _o("2026-12-28", 5.0),                         # outside a 3-day window
              _o("2026-12-31", 5.0, status="failed"),         # not paid
              _o("2026-12-31", 5.0, source="gift_day"),       # free order
              _o("2026-12-31", 5.0, bundle="9GB")]            # cost unknown -> 0 profit, reported
    s = gb.collect(_DB({"base_prices": BASE, "orders": orders}), TODAY, 3, PAID, ("spin", "gift_day"))
    assert s["profit"] == 1.0 + 2.0 + 2.0 and s["unpriced"] == 1
    assert [d["day"] for d in s["days"]] == ["2026-12-31", "2026-12-30", "2026-12-29"]
    assert s["days"][0]["orders"] == 2


def test_pool_share_min_max():
    cfg = {"budget_mode": "auto", "profit_pct": 30, "pool_min": 20, "pool_max": 300, "data_gift_cost_cedi": 5}
    assert gb.pool_from(cfg, 412.5, "2026-12-31")["pool"] == 123.75
    assert gb.pool_from(cfg, 412.5, "2026-12-31")["gb"] == 24
    assert gb.pool_from(cfg, 10, "2026-12-31")["pool"] == 20             # floor
    assert gb.pool_from(cfg, 5000, "2026-12-31")["pool"] == 300          # cap
    assert gb.pool_from({**cfg, "pool_max": 0}, 5000, "2026-12-31")["pool"] == 1500   # 0 = no maximum


def test_fixed_mode_and_override_only_for_today():
    cfg = {"budget_mode": "fixed", "budget_cap_cedi": 80, "data_gift_cost_cedi": 5}
    assert gb.pool_from(cfg, 999, "2026-12-31") == {"mode": "fixed", "pool": 80.0, "share": 299.7, "pct": 30.0, "gb": 16}
    ov = {**cfg, "pool_override": 50, "pool_override_date": "2026-12-31"}
    assert gb.pool_from(ov, 0, "2026-12-31")["mode"] == "override" and gb.pool_from(ov, 0, "2026-12-31")["pool"] == 50
    assert gb.pool_from(ov, 0, "2027-01-01")["mode"] == "fixed"          # yesterday's override is ignored


def test_effective_budget_skips_the_order_scan_when_fixed():
    class Boom:
        def table(self, n): raise AssertionError("must not query")
    r = gb.effective_budget(Boom(), {"budget_mode": "fixed", "budget_cap_cedi": 10}, TODAY, PAID, ())
    assert r["mode"] == "fixed" and r["pool"] == 10.0 and r["profit"] is None


def test_effective_budget_auto_end_to_end():
    db = _DB({"base_prices": BASE, "orders": [_o("2026-12-31", 14.0, bundle="1GB", base=4.0)] * 10})
    r = gb.effective_budget(db, {"budget_mode": "auto", "profit_pct": 30, "profit_days": 3, "data_gift_cost_cedi": 5}, TODAY, PAID, ())
    assert r["profit"] == 100.0 and r["pool"] == 30.0 and r["gb"] == 6
