"""Market prices: cache, stale fallback and shaping. No network: the provider call is replaced."""
import xera.markets as m


def _reset():
    m._cache.update(at=0.0, coins=None)


def _rows():
    return [{"symbol": "BTC", "name": "Bitcoin", "price": 100.0, "change_24h": 1.5, "spark": [1, 2, 3]}]


def test_downsample_keeps_ends_and_length():
    out = m._downsample(list(range(168)))
    assert len(out) == m.SPARK_POINTS and out[0] == 0 and out[-1] == 167
    assert m._downsample([1, 2, 3]) == [1.0, 2.0, 3.0]
    assert m._downsample(None) == []


def test_fresh_cache_is_reused(monkeypatch):
    _reset()
    calls = []
    monkeypatch.setattr(m, "_fetch", lambda: calls.append(1) or _rows())
    a = m.get_markets(now=1000)
    b = m.get_markets(now=1030)
    assert a["status"] == "ok" and not b["stale"] and len(calls) == 1


def test_refetch_after_a_minute(monkeypatch):
    _reset()
    calls = []
    monkeypatch.setattr(m, "_fetch", lambda: calls.append(1) or _rows())
    m.get_markets(now=1000)
    m.get_markets(now=1061)
    assert len(calls) == 2


def test_provider_down_serves_stale_then_unavailable(monkeypatch):
    _reset()
    monkeypatch.setattr(m, "_fetch", lambda: _rows())
    m.get_markets(now=1000)

    def boom():
        raise RuntimeError("down")
    monkeypatch.setattr(m, "_fetch", boom)
    stale = m.get_markets(now=1100)
    assert stale["status"] == "ok" and stale["stale"] is True
    gone = m.get_markets(now=1000 + m.STALE_SECONDS + 5)
    assert gone == {"status": "unavailable", "coins": []}


def test_nothing_cached_and_provider_down_is_unavailable(monkeypatch):
    _reset()

    def boom():
        raise RuntimeError("down")
    monkeypatch.setattr(m, "_fetch", boom)
    assert m.get_markets(now=5)["status"] == "unavailable"
