from types import SimpleNamespace as NS
from services.evosdata import paid_sweeper as ps


class Q:
    def __init__(self, db): self.db, self.f, self.mode, self.neg, self.lim = db, [], "select", False, None
    def select(self, *_): return self
    def update(self, row): self.mode, self.payload = "update", row; return self
    def eq(self, k, v): self.f.append(lambda r: r.get(k) == v); return self
    def is_(self, k, v):
        neg, self.neg = self.neg, False
        self.f.append(lambda r: (r.get(k) is not None) if neg else (r.get(k) is None)); return self
    @property
    def not_(self): self.neg = True; return self
    def order(self, *_a, **_k): return self
    def limit(self, n): self.lim = n; return self
    def execute(self):
        rows = [r for r in self.db.orders if all(f(r) for f in self.f)]
        if self.mode == "update":
            for r in rows: r.update(self.payload)
        return NS(data=[dict(r) for r in rows][: self.lim] if self.lim else [dict(r) for r in rows])


class DB:
    def __init__(self, orders): self.orders = orders
    def table(self, _): return Q(self)


def setup_function(_): ps._first_seen.clear()


def mk():
    return DB([
        {"id": 1, "status": "paid", "paystack_ref": "REF-1", "datamart_ref": None},
        {"id": 2, "status": "paid", "paystack_ref": "EVOS-WLT-9-AAA", "datamart_ref": None},
        {"id": 3, "status": "paid", "paystack_ref": "REF-3-R77", "datamart_ref": None},
        {"id": 4, "status": "paid", "paystack_ref": "REF-4", "datamart_ref": "DM-1"},
        {"id": 5, "status": "processing", "paystack_ref": "REF-5", "datamart_ref": None},
    ])


def status(db, i): return next(o["status"] for o in db.orders if o["id"] == i)


def test_candidate_refs_reopened_order_keeps_older_paid_ref():
    assert ps.candidate_refs("REF-3-R77") == ["REF-3-R77", "REF-3"]


def test_waits_before_touching_then_moves_confirmed_orders():
    db = mk(); paid = {"REF-1", "REF-3"}
    first = ps.sweep(db, lambda r: r in paid, now=1000)
    assert first["moved"] == 0 and first["waiting"] == 3 and status(db, 1) == "paid"
    second = ps.sweep(db, lambda r: r in paid, now=1000 + ps.SETTLE_SECONDS + 1)
    assert second["moved"] == 3                       # normal, re-opened (paid on the older ref) and wallet order
    assert [status(db, i) for i in (1, 2, 3)] == ["processing"] * 3
    assert status(db, 4) == "paid" and status(db, 5) == "processing"    # has a provider ref: never touched


def test_unconfirmed_payment_is_left_alone():
    db = mk()
    ps.sweep(db, lambda r: False, now=0)
    out = ps.sweep(db, lambda r: False, now=ps.SETTLE_SECONDS + 1)
    assert out["moved"] == 1 and out["unpaid"] == 2     # only the wallet order (paid by construction) moves
    assert status(db, 1) == "paid" and status(db, 3) == "paid" and status(db, 2) == "processing"


def test_order_that_leaves_paid_by_itself_is_forgotten():
    db = mk()
    ps.sweep(db, lambda r: True, now=0)
    assert 1 in ps._first_seen
    db.orders[0]["status"] = "processing"               # the normal dispatch finished meanwhile
    ps.sweep(db, lambda r: True, now=1)
    assert 1 not in ps._first_seen


def test_only_still_paid_rows_move():
    db = mk()
    ps.sweep(db, lambda r: True, now=0)
    db.orders[0]["datamart_ref"] = "DM-9"               # dispatched by someone else right before we moved it
    out = ps.sweep(db, lambda r: True, now=ps.SETTLE_SECONDS + 1)
    assert status(db, 1) == "paid" and out["moved"] == 2
