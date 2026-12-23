import asyncio
import types

import httpx
import pytest

from utils.transient_retry import TransientRetryMiddleware
from xera import exchange


class _Flaky:
    def __init__(self, fails):
        self.fails, self.calls = fails, 0

    def post(self, path, json=None):  # noqa: A002
        self.calls += 1
        if self.calls <= self.fails:
            raise httpx.RemoteProtocolError("Server disconnected")
        return types.SimpleNamespace(is_success=True, json=lambda: {"ok": True})


def _use(monkeypatch, fails):
    s = _Flaky(fails)
    monkeypatch.setattr(exchange, "supabase", types.SimpleNamespace(postgrest=types.SimpleNamespace(session=s)))
    return s


def test_safe_function_recovers_from_two_dropped_connections(monkeypatch):
    s = _use(monkeypatch, 2)
    assert exchange.rpc_json("admin_assign", {}) == {"ok": True} and s.calls == 3


def test_trades_are_never_retried(monkeypatch):
    s = _use(monkeypatch, 1)
    with pytest.raises(httpx.RemoteProtocolError):
        exchange.rpc_json("xera_exchange_buy", {})
    assert s.calls == 1


def test_other_errors_are_not_retried(monkeypatch):
    s = _use(monkeypatch, 0)
    s.post = lambda *a, **k: (_ for _ in ()).throw(ValueError("bad"))
    with pytest.raises(ValueError):
        exchange.rpc_json("admin_assign", {})


def test_get_is_retried_up_to_twice_and_post_never():
    async def run(method, fails):
        calls = {"n": 0}

        async def app(scope, receive, send):
            calls["n"] += 1
            if calls["n"] <= fails:
                raise httpx.RemoteProtocolError("Server disconnected")
            await send({"type": "http.response.start", "status": 200, "headers": []})
        sent = []

        async def send(m):
            sent.append(m)
        try:
            await TransientRetryMiddleware(app)({"type": "http", "method": method, "path": "/x"}, None, send)
            return calls["n"], bool(sent)
        except httpx.RemoteProtocolError:
            return calls["n"], False
    assert asyncio.run(run("GET", 2)) == (3, True)
    assert asyncio.run(run("GET", 3)) == (3, False)
    assert asyncio.run(run("POST", 1)) == (1, False)
