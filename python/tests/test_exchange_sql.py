"""Exchange SQL functions against a REAL, disposable Postgres. Skipped unless XERA_TEST_PG_DB is set.
Setup: supabase/tests/setup_exchange_test_db.sh <dbname>. Never point this at a real project."""
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

DB = os.getenv("XERA_TEST_PG_DB")
pytestmark = pytest.mark.skipif(not DB, reason="XERA_TEST_PG_DB not set")


def sql(q):
    r = subprocess.run(["psql", "-v", "ON_ERROR_STOP=1", "-qtA", "-d", DB, "-c", q], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def call(fn, args):
    return json.loads(sql(f"SELECT xera_exchange_{fn}({args})"))


def buy(amount, key, uid=1):
    return call("create_buy", f"{uid}, {amount}, '{key}'")


def settle(res, minor=None, cur="GHS"):
    t = res["trade"]
    minor = round(float(t["ghs_amount"]) * 100) if minor is None else minor
    return call("settle_buy", f"'{t['payment_reference']}', {minor}, '{cur}'")


def balance():
    return float(sql("SELECT cached_balance FROM xera_wallets WHERE user_id = 1"))


@pytest.fixture(autouse=True)
def fresh():
    sql("TRUNCATE xera_admin_actions, xera_exchange_price_history, xera_exchange_trades, xera_exchange_rejections, "
        "xera_transactions, xera_wallets, xera_money_locks, xera_exchange_testers CASCADE; "
        "DELETE FROM users; INSERT INTO users (id, username) VALUES (1,'a'),(2,'b'); "
        "INSERT INTO xera_exchange_testers (user_id) VALUES (1); "
        "UPDATE xera_config SET system_enabled = true; "
        "UPDATE xera_exchange_config SET status='open', buy_enabled=true, sell_enabled=true, emergency_suspend=false, payment_mode='test'; "
        "UPDATE xera_exchange_treasury SET xera_inventory=100000, ghs_reserve=100, withdrawal_liabilities_ghs=0")


def test_buy_credits_once_and_sell_debits():
    first = buy(500, "key-buy-0001")
    assert first["ok"] and float(first["trade"]["ghs_amount"]) == 5
    assert settle(first)["ok"] and settle(first)["duplicate"]
    assert balance() == 500
    sold = call("sell", "1, 200, 'key-sell-001'")
    assert sold["ok"] and float(sold["trade"]["ghs_amount"]) == 1.96
    assert call("sell", "1, 200, 'key-sell-001'")["duplicate"]
    assert balance() == 300
    assert sql("SELECT count(*) FROM xera_reconciliation_report") == "0"


def test_concurrent_buys_cannot_pass_daily_limit():
    with ThreadPoolExecutor(2) as pool:
        out = list(pool.map(lambda k: buy(600, k), ["key-race-001", "key-race-002"]))
    assert sorted(r["ok"] for r in out) == [False, True]
    assert [r["error"] for r in out if not r["ok"]] == ["daily_limit_reached"]


def test_duplicate_key_and_conflict():
    a = buy(500, "key-dup-0001")
    assert buy(500, "key-dup-0001")["trade"]["id"] == a["trade"]["id"]
    assert buy(400, "key-dup-0001")["error"] == "idempotency_conflict"


@pytest.mark.parametrize("change,error", [
    ("status='closed'", "exchange_closed"), ("status='maintenance'", "exchange_maintenance"),
    ("emergency_suspend=true", "exchange_suspended"), ("buy_enabled=false", "side_disabled"),
    ("payment_mode='live'", "live_settlement_disabled"),
])
def test_switches(change, error):
    sql(f"UPDATE xera_exchange_config SET {change}")
    assert buy(500, "key-switch-1")["error"] == error


def test_refusals():
    assert buy(500, "key-other-01", uid=2)["error"] == "not_a_tester"
    assert call("sell", "1, 100, 'key-nobal-01'")["error"] == "insufficient_balance"
    sql("UPDATE xera_exchange_treasury SET xera_inventory=0")
    assert buy(500, "key-noliq-01")["error"] == "insufficient_liquidity"
    sql("INSERT INTO xera_money_locks (user_id) VALUES (1)")
    assert buy(500, "key-lock-001")["error"] == "account_locked"


def test_wrong_payment_amount_credits_nothing():
    res = buy(500, "key-short-01")
    assert settle(res, minor=1)["error"] == "payment_mismatch"
    assert sql("SELECT count(*) FROM xera_transactions") == "0"


def test_switch_off_after_payment_marks_refund():
    res = buy(500, "key-late-001")
    sql("UPDATE xera_exchange_config SET status='closed'")
    assert settle(res)["trade"]["status"] == "NEEDS_REFUND"


def test_functions_are_not_public():
    assert sql("SELECT has_function_privilege('anon', 'xera_exchange_sell(bigint,numeric,text)', 'EXECUTE')") == "f"
