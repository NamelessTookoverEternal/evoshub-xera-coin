"""Exchange API + pricing engine + admin, over the real SQL functions. Skipped unless XERA_TEST_PG_DB is set."""
import hashlib
import hmac
import json
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.test_exchange_sql import DB, sql, fresh  # noqa: F401  (fresh: autouse reset)

pytestmark = pytest.mark.skipif(not DB, reason="XERA_TEST_PG_DB not set")


def lit(v):
    if v is None:
        return "NULL"
    if isinstance(v, (dict, list)):
        v = json.dumps(v)
    return "'" + str(v).replace("'", "''") + "'"


class Query:
    def __init__(self, table):
        self.table, self.where, self.tail = table, "true", ""

    def select(self, *_):
        return self

    def eq(self, k, v):
        self.where += f" AND {k} = {lit(v)}"
        return self

    def ilike(self, k, v):
        self.where += f" AND {k} ILIKE {lit(v)}"
        return self

    def in_(self, k, values):
        self.where += f" AND {k} IN ({', '.join(lit(v) for v in values) or 'NULL'})"
        return self

    def is_(self, k, _null):
        self.where += f" AND {k} IS NULL"
        return self

    def order(self, col, desc=False):
        self.tail += f" ORDER BY {col} {'DESC' if desc else ''}"
        return self

    def limit(self, n):
        self.tail += f" LIMIT {int(n)}"
        return self

    def execute(self):
        out = sql(f"SELECT COALESCE(json_agg(q), '[]') FROM (SELECT * FROM {self.table} WHERE {self.where}{self.tail}) q")
        return types.SimpleNamespace(data=json.loads(out))


class _Session:
    """Mimics the REST call the app makes (POST rpc/<function>) and answers from the real test database."""
    def post(self, path, json=None):  # noqa: A002
        fn = path.removeprefix("rpc/")
        args = ", ".join(f"{k} => {lit(v)}" for k, v in (json or {}).items())
        if fn in ("admin_auto_approve_due", "admin_claim_approved"):  # set-returning: PostgREST answers with an array
            out = sql(f"SELECT COALESCE(jsonb_agg(to_jsonb(t)), '[]') FROM {fn}({args}) t")
        elif fn == "admin_finish_request":  # void: PostgREST answers with null
            sql(f"SELECT {fn}({args})")
            out = "null"
        else:
            out = sql(f"SELECT to_jsonb({fn}({args}))")
        data = globals()["json"].loads(out)
        return types.SimpleNamespace(is_success=True, status_code=200, text="", json=lambda: data)


class PgSupabase:
    table = staticmethod(Query)
    postgrest = types.SimpleNamespace(session=_Session())

    def rpc(self, fn, params):
        args = ", ".join(f"{k} => {lit(v)}" for k, v in params.items())
        data = json.loads(sql(f"SELECT {fn}({args})"))
        return types.SimpleNamespace(execute=lambda: types.SimpleNamespace(data=data))


@pytest.fixture
def api(monkeypatch):
    from xera import exchange, routes_admin_exchange as admin
    for module in (exchange, admin):
        monkeypatch.setattr(module, "supabase", PgSupabase())
    def fake_token(t):
        if not t:
            raise exchange.XeraTokenInvalid("missing")
        return int(t)

    monkeypatch.setattr(exchange, "verify_user_token", fake_token)
    monkeypatch.setattr(admin, "require_active_admin", lambda _s, a: int(a.removeprefix("Bearer ")))
    sql("TRUNCATE xera_admin_actions, xera_exchange_permissions; "
        "UPDATE xera_exchange_config SET current_price_ghs=0.01, price_changed_at=NULL, test_provider='simulated', "
        "cooldown_seconds=300, price_min_traders=3, price_min_volume=500, max_move_pct=1")
    app = FastAPI()
    app.include_router(exchange.router, prefix="/api/xera")
    app.include_router(admin.router, prefix="/api/admin/xera/exchange")
    return TestClient(app)


def auth(uid=1):
    return {"Authorization": f"Bearer {uid}"}


def trade(api, side, amount, key, uid=1):
    return api.post(f"/api/xera/exchange/{side}", json={"xera_amount": amount, "idempotency_key": key}, headers=auth(uid))


def price():
    return float(sql("SELECT current_price_ghs FROM xera_exchange_config"))


def test_buy_status_trades_and_candles(api):
    assert trade(api, "buy", 500, "api-key-0001").json()["simulated"] is True
    assert trade(api, "buy", 500, "api-key-0001").json()["duplicate"] is True
    status = api.get("/api/xera/exchange/status", headers=auth()).json()
    assert status["status"] == "open" and status["daily"]["used_xera"] == 500
    mine = api.get("/api/xera/exchange/trades", headers=auth()).json()["trades"]
    assert [(t["type"], t["status"]) for t in mine] == [("buy", "completed")]
    candles = api.get("/api/xera/exchange/candles?tf=1h", headers=auth()).json()
    assert candles["trades_count"] == 1 and len(candles["candles"]) == 1 and candles["candles"][0]["v"] == 500


def test_public_sees_no_test_data(api):
    trade(api, "buy", 500, "api-key-0002")
    assert api.get("/api/xera/exchange/status").json()["status"] == "closed"
    assert api.get("/api/xera/exchange/candles?tf=1d").json()["candles"] == []
    assert api.get("/api/xera/exchange/trades").status_code == 401


def test_candles_ohlcv_without_filling_gaps(api):
    for i, (p, hours) in enumerate([(0.01, 5), (0.012, 5), (0.009, 5), (0.011, 1)]):
        sql("INSERT INTO xera_exchange_trades (user_id, side, mode, xera_amount, ghs_amount, applied_price, status, "
            f"idempotency_key, settled_at) VALUES (1,'buy','test',100,1,{p},'COMPLETED','candle-{i}', "
            f"date_trunc('hour', now()) - interval '{hours} hours' + interval '{i} minutes')")
    got = api.get("/api/xera/exchange/candles?tf=1h", headers=auth()).json()["candles"]
    assert [(c["o"], c["h"], c["l"], c["c"], c["v"]) for c in got] == [(0.01, 0.012, 0.009, 0.009, 300), (0.011,) * 4 + (100,)]


def test_one_account_cannot_move_price(api):
    for i in range(2):
        trade(api, "buy", 500, f"api-solo-000{i}")
    assert price() == 0.01


def test_price_moves_within_cap_and_cooldown(api):
    sql("UPDATE xera_exchange_config SET price_min_traders=1; UPDATE xera_exchange_treasury SET xera_inventory=50000")
    trade(api, "buy", 500, "api-move-0001")
    first = price()
    assert 0.01 < first <= 0.0101
    trade(api, "buy", 400, "api-move-0002")
    assert price() == first  # cooldown
    assert sql("SELECT count(*) FROM xera_exchange_price_history WHERE reason='engine' AND inputs ? 'imbalance'") == "1"


def test_api_errors(api):
    assert trade(api, "sell", 100, "api-err-0001").status_code == 400
    assert trade(api, "buy", 1001, "api-err-0002").status_code == 429
    sql("UPDATE xera_exchange_config SET status='closed'")
    assert trade(api, "buy", 500, "api-err-0003").status_code == 403


def test_mining_still_credits_while_closed(api):
    sql("UPDATE xera_exchange_config SET status='closed'")
    sql("INSERT INTO xera_wallets (user_id, cached_balance) VALUES (1, 10); "
        "INSERT INTO xera_transactions (wallet_id, user_id, type, amount, direction, reference_id) "
        "SELECT id, 1, 'MINING_REWARD', 10, 'CREDIT', 'mine-1' FROM xera_wallets WHERE user_id=1")
    assert sql("SELECT count(*) FROM xera_reconciliation_report") == "0"


def test_admin_permissions_and_audit(api):
    body = {"changes": {"status": "maintenance"}, "reason": "upgrade"}
    url = "/api/admin/xera/exchange"
    assert api.post(f"{url}/config", json=body, headers=auth(2)).status_code == 403
    sql("INSERT INTO xera_exchange_permissions VALUES (2, 'manage')")
    assert api.post(f"{url}/config", json=body, headers=auth(2)).status_code == 200
    bad = {"changes": {"payment_mode": "live"}, "reason": "nope"}
    assert api.post(f"{url}/config", json=bad, headers=auth(2)).status_code == 400
    money = {"mode": "test", "ghs_delta": 5, "reason": "fund"}
    assert api.post(f"{url}/treasury", json=money, headers=auth(2)).status_code == 403
    sql("INSERT INTO xera_exchange_permissions VALUES (2, 'treasury')")
    assert api.post(f"{url}/treasury", json=money, headers=auth(2)).status_code == 200
    assert sql("SELECT count(*) FROM xera_admin_actions WHERE action LIKE 'EXCHANGE_%' AND admin_id=2") == "2"


def test_rates_never_invented(api, monkeypatch):
    from services.evosgpt import currency
    monkeypatch.setattr(currency, "_load_rates", lambda: None)
    got = api.get("/api/xera/exchange/rates", headers={"cf-ipcountry": "US"}).json()
    assert got["rates"] == {} and got["suggested"] == "GHS"


def test_webhook_signature_verification_and_duplicate(api, monkeypatch):
    from xera import exchange
    from xera.payments.paystack_provider import PaystackHashrateProvider
    from fastapi import HTTPException
    monkeypatch.setenv("XERA_PAYSTACK_SECRET_KEY", "sk_test_unit")
    t = sql("SELECT xera_exchange_create_buy(1, 500, 'hook-key-001')")
    ref = json.loads(t)["trade"]["payment_reference"]
    payload = {"data": {"reference": ref}}
    raw = json.dumps(payload).encode()
    sig = hmac.new(b"sk_test_unit", raw, hashlib.sha512).hexdigest()
    with pytest.raises(HTTPException) as bad:
        exchange.handle_paystack_webhook(raw, "wrong", payload)
    assert bad.value.status_code == 401
    monkeypatch.setattr(PaystackHashrateProvider, "verify", lambda self, reference: {"confirmed": False})
    assert exchange.handle_paystack_webhook(raw, sig, payload) == {"handled": False}
    monkeypatch.setattr(PaystackHashrateProvider, "verify",
                        lambda self, reference: {"confirmed": True, "amount_minor": 500, "currency": "GHS"})
    assert exchange.handle_paystack_webhook(raw, sig, payload) == {"handled": True}
    assert exchange.handle_paystack_webhook(raw, sig, payload) == {"handled": True}
    assert sql("SELECT cached_balance FROM xera_wallets WHERE user_id=1") == "500.0000"
