from datetime import datetime, timedelta, timezone
import pytest
from tests.test_hub_chat import DB
from xera import free_drop as fd

N = datetime.now(timezone.utc)
iso = lambda h: (N + timedelta(hours=h)).isoformat()


def mk(db, **kw):
    f = dict(title="Friday drop", prize="1GB x40", window_start=iso(-2), window_end=iso(4), orders_needed=3, drop_at=iso(6))
    f.update(kw)
    return fd.create(db, "1", f)


def test_phases():
    base = dict(active=True, announce_at=iso(-10), window_start=iso(1), window_end=iso(5), drop_at=iso(7))
    at = lambda h: N + timedelta(hours=h)
    assert fd.phase({**base, "announce_at": iso(2)}) == "hidden"
    assert fd.phase(base) == "soon"
    assert fd.phase(base, at(2)) == "open"
    assert fd.phase(base, at(6)) == "waiting"
    assert fd.phase(base, at(7.5)) == "live"
    assert fd.phase(base, at(11)) == "ended"
    assert fd.phase({**base, "active": False}) == "ended"


def test_validation():
    db = DB({"free_data_drops": []})
    for bad in ({"title": " "}, {"window_end": iso(-5)}, {"drop_at": iso(-3)}, {"orders_needed": 0}, {"window_start": "nonsense"}):
        with pytest.raises(fd.DropError):
            mk(db, **bad)


def test_one_active_drop_and_current():
    db = DB({"free_data_drops": []})
    a = mk(db); b = mk(db, title="Second")
    assert [r["active"] for r in db.t["free_data_drops"]] == [False, True]
    assert fd.current(db)["title"] == "Second"
    fd.end(db, b["id"])
    assert fd.current(db) is None


def test_future_announcement_is_not_shown_yet():
    db = DB({"free_data_drops": []})
    mk(db, announce_at=iso(3))
    assert fd.current(db) is None


def test_progress_counts_only_paid_orders_inside_window():
    db = DB({"free_data_drops": [], "orders": [
        {"user_id": 5, "status": "paid", "source": "web", "created_at": iso(0)},
        {"user_id": 5, "status": "delivered", "source": "web", "created_at": iso(1)},
        {"user_id": 5, "status": "pending_payment", "source": "web", "created_at": iso(1)},
        {"user_id": 5, "status": "paid", "source": "gift", "created_at": iso(1)},
        {"user_id": 5, "status": "paid", "source": "web", "created_at": iso(-20)},
        {"user_id": 6, "status": "paid", "source": "web", "created_at": iso(0)},
    ]})
    d = mk(db)
    p = fd.progress(db, ["paid", "delivered"], ["gift"], d, 5)
    assert p == {"orders": 2, "needed": 3, "qualified": False}
    assert fd.qualifying_orders(db, ["paid", "delivered"], ["gift"], d) == {5: 2, 6: 1}
