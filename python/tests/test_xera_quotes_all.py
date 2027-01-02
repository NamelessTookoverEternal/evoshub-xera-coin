"""quote_all (one call for every bundle) must give exactly what the single-bundle quote gives."""
from services.evosdata import xera_discount as x

TABLES = {
    "lane_prices": [],
    "prices": [{"network": "MTN", "bundle": "1GB", "price": 5.5}, {"network": "MTN", "bundle": "15GB", "price": 65},
               {"network": "TELECEL", "bundle": "10GB", "price": 120}, {"network": "MTN", "bundle": "2GB", "price": 0.1}],
    "data_bundle_costs": [{"network": "MTN", "bundle": "1GB", "cost": 4.10}, {"network": "MTN", "bundle": "15GB", "cost": 58}],
    "base_prices": [{"network": "MTN", "bundle": "1GB", "cost_price": 5.0}, {"network": "TELECEL", "bundle": "10GB", "cost_price": 100}],
    "xera_kyc": [{"user_id": 7, "status": "VERIFIED"}],
    "xera_discount_config": [{"id": 1, "enabled": True, "xera_per_ghs": 50, "discount_pct": 4, "max_pct": 12,
                              "max_discount_ghs": 8, "margin_share_pct": 50}],
}
CALLS = {"n": 0}


class _Q:
    def __init__(self, t): self.t, self.f = t, []
    def select(self, *a): return self
    def eq(self, k, v): self.f.append((k, v)); return self
    def limit(self, *a): return self
    def execute(self):
        CALLS["n"] += 1
        rows = [r for r in TABLES[self.t] if all(r.get(k) == v for k, v in self.f)]
        return type("R", (), {"data": rows})()


class _SB:
    def table(self, t): return _Q(t)
    def rpc(self, *a, **k): return type("X", (), {"execute": lambda self: type("R", (), {"data": 900})()})()


def _fresh():
    x._lookup_cache.clear(); x._batch_cache.clear()


def test_all_bundles_match_single_quotes():
    _fresh(); sb = _SB(); cfg = x.load_config(sb)
    allq = x.quote_all(sb, 7, cfg)
    _fresh()
    for r in TABLES["prices"]:
        single = x.public_quote(x.quote(sb, 7, r["price"], cfg, network=r["network"], bundle=r["bundle"], fresh=True))
        got = allq["quotes"].get(f'{r["network"]}|{r["bundle"]}')
        if single["reason"] == "no_discount":
            assert got is None
        else:
            assert got == single


def test_one_set_of_queries_however_many_bundles_and_kept_60s():
    _fresh(); sb = _SB(); cfg = x.load_config(sb)
    CALLS["n"] = 0; x.quote_all(sb, 7, cfg); first = CALLS["n"]
    CALLS["n"] = 0; x.quote_all(sb, 7, cfg)
    assert first <= 5 and CALLS["n"] == 0        # prices is two tables: prices + lane_prices


def test_orders_ask_the_database_again_but_screens_may_reuse_a_young_answer():
    _fresh(); sb = _SB(); cfg = x.load_config(sb)
    x.quote(sb, 7, 5.5, cfg, network="MTN", bundle="1GB")
    CALLS["n"] = 0
    x.quote(sb, 7, 5.5, cfg, network="MTN", bundle="1GB")                 # screen: reuses the answer
    screen_calls = CALLS["n"]
    CALLS["n"] = 0
    x.quote(sb, 7, 5.5, cfg, network="MTN", bundle="1GB", fresh=True)     # order: asks again
    assert CALLS["n"] > screen_calls
