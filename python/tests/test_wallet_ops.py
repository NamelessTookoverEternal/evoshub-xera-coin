"""Agent wallet changes are one safe step: no double spend, no lost refund, never below zero."""
import threading
import pytest

from services.evosdata import wallet_ops
from services.evosdata.wallet_ops import adjust_agent_wallet, InsufficientWallet


class _Res:
    def __init__(self, data): self.data = data


class FakeDB:
    """In-memory agent_wallets. rpc_mode: 'missing' (function not installed) or 'ok' (locked + atomic like the SQL)."""
    def __init__(self, balance=None, rpc_mode="missing", slow=False):
        self.lock = threading.Lock()
        self.rows = {} if balance is None else {1: balance}
        self.rpc_mode = rpc_mode
        self.slow = slow

    # --- rpc
    def rpc(self, name, params):
        db = self
        class Q:
            def execute(_s):
                if db.rpc_mode == "missing":
                    raise Exception("{'code': 'PGRST202', 'message': 'Could not find the function public.agent_wallet_adjust'}")
                with db.lock:
                    aid, d = params["p_agent_id"], float(params["p_delta"])
                    bal = db.rows.get(aid)
                    if bal is None:
                        if d < 0 and not params["p_allow_negative"]: raise Exception("insufficient_balance P0010")
                        db.rows[aid] = d; return _Res(d)
                    if bal + d < 0 and not params["p_allow_negative"]: raise Exception("insufficient_balance P0010")
                    db.rows[aid] = round(bal + d, 2); return _Res(db.rows[aid])
        return Q()

    # --- table
    def table(self, name):
        assert name == "agent_wallets"
        return _T(self)


class _T:
    def __init__(self, db): self.db = db; self.f = {}; self.op = None; self.payload = None
    def select(self, *_): self.op = "select"; return self
    def update(self, p): self.op = "update"; self.payload = p; return self
    def insert(self, p): self.op = "insert"; self.payload = p; return self
    def eq(self, k, v): self.f[k] = v; return self
    def limit(self, *_): return self
    def execute(self):
        db = self.db
        if self.op == "select":
            if db.slow: threading.Event().wait(0.002)       # widen the race window
            aid = self.f["agent_id"]
            return _Res([{"balance": db.rows[aid]}] if aid in db.rows else [])
        with db.lock:
            if self.op == "insert":
                aid = self.payload["agent_id"]
                if aid in db.rows: raise Exception("duplicate key")
                db.rows[aid] = self.payload["balance"]; return _Res([self.payload])
            aid = self.f["agent_id"]
            if aid not in db.rows or ("balance" in self.f and db.rows[aid] != self.f["balance"]): return _Res([])
            db.rows[aid] = self.payload["balance"]; return _Res([self.payload])


@pytest.fixture(autouse=True)
def _reset():
    wallet_ops._rpc_missing_until = 0.0
    yield


@pytest.mark.parametrize("mode", ["missing", "ok"])
def test_debit_credit_and_insufficient(mode):
    db = FakeDB(10.0, mode)
    assert adjust_agent_wallet(db, 1, -4.0) == 6.0
    assert adjust_agent_wallet(db, 1, 2.5) == 8.5
    with pytest.raises(InsufficientWallet):
        adjust_agent_wallet(db, 1, -9.0)
    assert db.rows[1] == 8.5                         # a refused debit changes nothing


@pytest.mark.parametrize("mode", ["missing", "ok"])
def test_missing_wallet_is_created_on_credit_and_refuses_debit(mode):
    db = FakeDB(None, mode)
    with pytest.raises(InsufficientWallet):
        adjust_agent_wallet(db, 1, -1.0)
    assert adjust_agent_wallet(db, 1, 3.0) == 3.0
    assert db.rows[1] == 3.0


@pytest.mark.parametrize("mode", ["missing", "ok"])
def test_many_simultaneous_purchases_cannot_overspend(mode):
    db = FakeDB(20.0, mode, slow=True)
    wins, fails = [], []
    def buy():
        try: adjust_agent_wallet(db, 1, -5.0); wins.append(1)
        except InsufficientWallet: fails.append(1)
    ts = [threading.Thread(target=buy) for _ in range(12)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(wins) == 4 and len(fails) == 8        # 20 / 5 = exactly 4 succeed
    assert db.rows[1] == 0.0


def test_simultaneous_refunds_are_not_lost():
    db = FakeDB(0.0, "missing", slow=True)
    ts = [threading.Thread(target=lambda: adjust_agent_wallet(db, 1, 1.0)) for _ in range(15)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert db.rows[1] == 15.0


def test_other_database_errors_are_not_swallowed():
    class Boom(FakeDB):
        def rpc(self, *a, **k):
            class Q:
                def execute(_s): raise Exception("connection reset")
            return Q()
    with pytest.raises(Exception, match="connection reset"):
        adjust_agent_wallet(Boom(5.0), 1, -1.0)


def test_core_has_no_read_then_write_wallet_updates_left():
    import re, pathlib
    src = pathlib.Path(wallet_ops.__file__).with_name("core.py").read_text(encoding="utf-8")
    assert not re.search(r'agent_wallets"\)\s*\\?\s*\.update', src)
    assert not re.search(r'agent_wallets"\)\s*\\?\s*\.insert', src)
