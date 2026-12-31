"""Owner stock switches (datamart_stock.owner_* / set_owner_switch / _decide)."""
import pytest
from services.evosdata import datamart_stock as ds


class _Q:
    def __init__(self, store, name):
        self.store, self.name, self.op, self.filters = store, name, None, {}
        self.payload = None
    def select(self, *_a): self.op = "select"; return self
    def upsert(self, row, on_conflict=None): self.op, self.payload = "upsert", row; return self
    def delete(self): self.op = "delete"; return self
    def eq(self, k, v): self.filters[k] = v; return self
    def execute(self):
        rows = self.store.setdefault(self.name, [])
        if self.op == "select":
            return type("R", (), {"data": [r for r in rows if all(r.get(k) == v for k, v in self.filters.items())]})()
        if self.op == "upsert":
            rows[:] = [r for r in rows if (r["network"], r["bundle"]) != (self.payload["network"], self.payload["bundle"])]
            rows.append(dict(self.payload))
        if self.op == "delete":
            rows[:] = [r for r in rows if not all(r.get(k) == v for k, v in self.filters.items())]
        return type("R", (), {"data": []})()


class _DB:
    def __init__(self): self.store = {}
    def table(self, name): return _Q(self.store, name)


@pytest.fixture()
def sw(monkeypatch):
    db = _DB()
    monkeypatch.setattr(ds, "_db", lambda: db)
    monkeypatch.setattr(ds, "reference_prices", lambda: {("MTN", "1gb"): 5.0, ("MTN", "5gb"): 20.0, ("TELECEL", "1gb"): 6.0})
    ds._owner_cache.update({"ts": 0.0, "set": frozenset()})
    yield db
    ds._owner_cache.update({"ts": 0.0, "set": frozenset()})


def test_default_nothing_off(sw):
    assert ds.owner_out("MTN", "1GB") is False


def test_bundle_off_then_on(sw):
    ds.set_owner_switch("mtn", "5GB", True, actor="owner")
    assert ds.owner_out("MTN", "5gb") is True
    assert ds.owner_out("MTN", "1gb") is False
    ds.set_owner_switch("MTN", "5gb", False)
    assert ds.owner_out("MTN", "5gb") is False


def test_whole_network_off(sw):
    ds.set_owner_switch("MTN", "", True)
    assert ds.owner_out("MTN", "1gb") and ds.owner_out("MTN", "5gb")
    assert not ds.owner_out("TELECEL", "1gb")


def test_decide_reports_owner_switch(sw):
    ds.set_owner_switch("MTN", "1gb", True)
    assert ds._decide("MTN", "1gb", None, {}, {}) == (ds.STATUS_OUT, "owner_switch")


def test_unknown_network_and_bundle(sw):
    with pytest.raises(ValueError):
        ds.set_owner_switch("NOPE", "", True)
    with pytest.raises(ValueError):
        ds.set_owner_switch("MTN", "99gb", True)


def test_clear_all(sw):
    ds.set_owner_switch("MTN", "", True)
    ds.set_owner_switch("TELECEL", "1gb", True)
    assert ds.clear_owner_switches() == 2
    assert not ds.owner_out("MTN", "1gb") and not ds.owner_out("TELECEL", "1gb")


def test_fails_open_and_keeps_last_good(sw, monkeypatch):
    ds.set_owner_switch("MTN", "", True)
    assert ds.owner_out("MTN", "1gb")
    ds._owner_cache["ts"] = 0.0
    def boom(): raise RuntimeError("db down")
    monkeypatch.setattr(ds, "_db", boom)
    assert ds.owner_out("MTN", "1gb") is True      # last good answer kept
