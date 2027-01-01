from datetime import datetime, timedelta, timezone

from services.evosdata import datamart_link as dl

NOW = datetime.now(timezone.utc)


class Q:
    def __init__(self, rows):
        self.rows, self.patch = rows, None

    def select(self, *a):
        return self

    def update(self, patch):
        self.patch = patch
        return self

    def in_(self, c, v):
        self.rows = [r for r in self.rows if r.get(c) in v]
        return self

    def gte(self, c, v):
        self.rows = [r for r in self.rows if r.get(c) >= v]
        return self

    def eq(self, c, v):
        self.rows = [r for r in self.rows if r.get(c) == v]
        return self

    def is_(self, c, v):
        self.rows = [r for r in self.rows if r.get(c) is v]
        return self

    def limit(self, n):
        return self

    def execute(self):
        if self.patch:
            for r in self.rows:
                r.update(self.patch)
        return type("R", (), {"data": [dict(r) for r in self.rows]})


class DB:
    def __init__(self, *rows):
        self.rows = list(rows)

    def table(self, name):
        return Q(self.rows)


def order(i, **kw):
    return {"id": i, "status": "processing", "datamart_ref": None, "phone_number": "233551234567",
            "network": "MTN", "bundle": "5GB", "created_at": (NOW - timedelta(hours=1)).isoformat(), **kw}


HOOK = {"orderReference": "GN-1", "orderId": "abc", "phone": "0551234567", "network": "YELLO",
        "capacity": 5, "createdAt": NOW.isoformat()}


def test_links_the_only_match_once():
    db = DB(order(1, datamart_ref="UNCONFIRMED-1"))
    assert dl.link_from_webhook(db, HOOK, "successful")["id"] == 1
    assert (db.rows[0]["datamart_ref"], db.rows[0]["status"]) == ("GN-1", "successful")
    # a second purchase for the same order finds nothing to attach to
    assert dl.link_from_webhook(db, {**HOOK, "orderReference": "GN-2"}, "successful") is None


def test_two_candidates_are_left_alone():
    db = DB(order(1), order(2))
    assert dl.link_from_webhook(db, HOOK, "successful") is None
    assert db.rows[0]["datamart_ref"] is None


def test_wrong_details_or_unpaid_do_not_match():
    for bad in (order(1, status="failed"), order(1, status="pending_payment"), order(1, bundle="3GB"),
                order(1, phone_number="0240000000"), order(1, network="TELECEL"),
                order(1, datamart_ref="GN-OLD"), order(1, created_at=(NOW + timedelta(hours=1)).isoformat())):
        assert dl.find_unlinked_order(DB(bad), HOOK) is None
