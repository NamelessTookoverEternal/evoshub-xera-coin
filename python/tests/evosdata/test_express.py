"""MTN Express (Evos lane): prices, number check, payload, answers, lane split."""
import sys, types
from datetime import datetime, timedelta, timezone
from unittest import mock

core_stub = types.ModuleType("services.evosdata.core")
core_stub.DATAMART_API_KEY = "k"
core_stub.DATAMART_BASE = "https://dm.test"
core_stub.PAYSTACK_SECRET = "ps"
_prev = sys.modules.get("services.evosdata.core")
sys.modules["services.evosdata.core"] = core_stub      # express reads key/base from core; the stub avoids needing Supabase

from services.evosdata import express, lanes   # noqa: E402

if _prev is None:
    sys.modules.pop("services.evosdata.core", None)   # never leave the stub behind for other test files
else:
    sys.modules["services.evosdata.core"] = _prev


class Q:
    def __init__(s, db, t): s.db, s.t, s.f, s.op, s.pl = db, t, {}, "select", None
    def select(s, *a): return s
    def eq(s, k, v): s.f[k] = v; return s
    def insert(s, r): s.op, s.pl = "insert", r; return s
    def update(s, r): s.op, s.pl = "update", r; return s
    def delete(s): s.op = "delete"; return s
    def execute(s):
        rows = s.db.rows
        m = [r for r in rows if all(r.get(k) == v for k, v in s.f.items())]
        if s.op == "insert": rows.append(dict(s.pl))
        elif s.op == "update": [r.update(s.pl) for r in m]
        elif s.op == "delete": [rows.remove(r) for r in m]
        return types.SimpleNamespace(data=[dict(r) for r in m])


class DB:
    def __init__(s, rows): s.rows = rows
    def table(s, t): return Q(s, t)


import pytest


@pytest.fixture(autouse=True)
def _core():
    with mock.patch.dict(sys.modules, {"services.evosdata.core": core_stub}):
        yield


def test_is_express():
    assert express.is_express("MTN_EXPRESS") and express.is_express("mtn express") and express.is_express("MTN-Express")
    assert not express.is_express("MTN") and not express.is_express(None)


def test_payload_is_express_with_our_ref():
    p = express.purchase_payload({"id": 77, "phone_number": "0241234567", "bundle": "5GB"})
    assert p["express"] is True and p["network"] == "YELLO" and p["capacity"] == "5" and p["ref"] == "EXP77"


def test_sync_prices_adds_updates_removes():
    db = DB([{"network": "MTN_EXPRESS", "bundle": "1GB", "price": 1.0}, {"network": "MTN_EXPRESS", "bundle": "9GB", "price": 9.0},
             {"network": "MTN", "bundle": "1GB", "price": 5.0}])
    body = {"data": {"enabled": True, "prices": {"1": 5.5, "5": 27.5}}}
    with mock.patch.object(express.requests, "get", return_value=mock.Mock(json=lambda: body)):
        express.sync_price_rows(db)
    ex = {r["bundle"]: r["price"] for r in db.rows if r["network"] == "MTN_EXPRESS"}
    assert ex == {"1GB": express.sell_price(5.5), "5GB": express.sell_price(27.5)}
    assert any(r["network"] == "MTN" and r["price"] == 5.0 for r in db.rows)     # normal MTN untouched


def test_sync_disabled_removes_all():
    db = DB([{"network": "MTN_EXPRESS", "bundle": "1GB", "price": 1.0}])
    with mock.patch.object(express.requests, "get", return_value=mock.Mock(json=lambda: {"data": {"enabled": False, "prices": {"1": 5}}})):
        express.sync_price_rows(db)
    assert db.rows == []


def test_interpret():
    ok = express.interpret({"status": "success", "data": {"orderReference": "EXP1", "orderId": 9}})
    assert ok["ok"] and ok["ref"] == "EXP1"
    dup = express.interpret({"status": "error", "code": "DUPLICATE_REFERENCE", "data": {}})
    assert dup["ok"]                                   # already placed: never buy twice
    no = express.interpret({"status": "error", "code": "EXPRESS_NOT_ELIGIBLE"})
    assert not no["ok"] and not no["retry"]
    assert express.interpret({"status": "error", "code": "EXPRESS_CHECK_FAILED"})["retry"]


def test_check_number_states_and_cache():
    express._checks.clear()
    yes = mock.Mock(status_code=200, json=lambda: {"status": "success", "data": {"eligible": True}})
    with mock.patch.object(express.requests, "post", return_value=yes) as p:
        assert express.check_number("0241234567", "5GB")["eligible"] is True
        assert express.check_number("0241234567", "5GB")["eligible"] is True
        assert p.call_count == 1                       # approved numbers are cached
    busy = mock.Mock(status_code=502, json=lambda: {"status": "error", "message": "busy"})
    with mock.patch.object(express.requests, "post", return_value=busy):
        assert express.check_number("0249999999", "5GB")["eligible"] is None
    no = mock.Mock(status_code=200, json=lambda: {"status": "success", "data": {"eligible": False, "reason": "beneficiary_not_approved"}})
    with mock.patch.object(express.requests, "post", return_value=no):
        assert express.check_number("0248888888", "5GB")["eligible"] is False


def test_paystack_refund_skips_wallet_refs():
    with mock.patch.object(express.requests, "post") as p:
        assert express.refund_paystack("EVOS-WLT-1-ABC") is False
        p.assert_not_called()
    with mock.patch.object(express.requests, "post", return_value=mock.Mock(json=lambda: {"status": True})) as p:
        assert express.refund_paystack("EVD-123") is True and p.call_args.kwargs["json"] == {"transaction": "EVD-123"}


def test_lane_express_separate():
    now = datetime.now(timezone.utc)
    row = lambda i, net, m, st="processing": {"id": i, "network": net, "status": st, "created_at": (now - timedelta(minutes=m)).isoformat(),
                                               "paystack_ref": f"R{i}"}
    fast = [row(1, "MTN_EXPRESS", 3)]
    assert lanes.compute(fast, now)["evos"]["state"] == "processing"
    assert lanes.compute([], now)["evos"]["state"] == "idle"
