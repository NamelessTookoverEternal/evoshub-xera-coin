"""Blocked changes are recorded, escalate to a warning, then a temporary lock. Skipped unless XERA_TEST_PG_DB is set."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.test_exchange_sql import DB, sql  # noqa: F401
from tests.test_defensecore import PgSupabase

pytestmark = pytest.mark.skipif(not DB, reason="XERA_TEST_PG_DB not set")
OWNER, PHASE, DASH = 1, 2, 3
PHASE_URL, DASH_URL = "/api/admin/updates", "/api/evosdata/admin/dashxera/x"


@pytest.fixture
def client(monkeypatch):
    from xera import admin_guard, exchange
    import main
    fake = PgSupabase()
    monkeypatch.setattr(exchange, "supabase", fake)
    monkeypatch.setattr(main, "supabase", fake)
    monkeypatch.setattr(admin_guard, "verify_admin_token", lambda t: int(t) if t else (_ for _ in ()).throw(admin_guard.AdminTokenInvalid("x")))
    sql("ALTER TABLE security_events DISABLE TRIGGER USER")
    sql("TRUNCATE security_events RESTART IDENTITY")
    sql("ALTER TABLE security_events ENABLE TRIGGER USER")
    sql("TRUNCATE admin_user_roles, admin_user_access, admin_agents; "
        "INSERT INTO users (id, username) VALUES (3,'dash') ON CONFLICT DO NOTHING; "
        f"SELECT admin_bootstrap_owner({OWNER})")
    for name, role in (("b", "legacy_admin"), ("dash", "dashxera_admin")):
        assert '"ok": true' in sql(f"SELECT admin_assign({OWNER}, '{name}', '{role}')")
    app = FastAPI()
    app.middleware("http")(admin_guard.admin_guard)
    for url in (PHASE_URL, DASH_URL):
        app.add_api_route(url, lambda: {"ok": True}, methods=["GET", "POST"])
    return TestClient(app)


def h(uid):
    return {"Authorization": f"Bearer {uid}"}


def events(name):
    return int(sql(f"SELECT count(*) FROM security_events WHERE event = '{name}'"))


def test_refused_change_is_recorded_but_reads_and_allowed_changes_are_not(client):
    assert client.post(DASH_URL, headers=h(DASH)).status_code == 200
    assert client.get(PHASE_URL, headers=h(DASH)).status_code == 200   # viewing is allowed
    assert events("Blocked change attempt") == 0
    r = client.post(PHASE_URL, headers=h(DASH))
    assert r.status_code == 403 and events("Blocked change attempt") == 1
    row = sql("SELECT level || '|' || area || '|' || actor_user_id || '|' || detail FROM security_events")
    assert row.startswith("warning|admin_activity|3|hub_admin: POST /api/admin/updates")


def test_five_warns_ten_lock_and_the_lock_covers_everything(client):
    for _ in range(4):
        assert client.post(PHASE_URL, headers=h(DASH)).status_code == 403
    assert events("Repeated blocked changes") == 0
    assert client.post(PHASE_URL, headers=h(DASH)).status_code == 403
    assert events("Repeated blocked changes") == 1
    for _ in range(4):
        assert client.post(PHASE_URL, headers=h(DASH)).status_code == 403
    r = client.post(PHASE_URL, headers=h(DASH))   # the tenth
    assert r.status_code == 423 and "Temporarily locked" in r.json()["detail"]
    assert events("Temporary access lock") == 1
    # locked everywhere for this person, even where they are allowed, and nothing more is logged
    assert client.post(DASH_URL, headers=h(DASH)).status_code == 423
    assert client.get(DASH_URL, headers=h(DASH)).status_code == 423
    assert client.post(PHASE_URL, headers=h(DASH)).status_code == 423
    assert events("Blocked change attempt") == 10 and events("Temporary access lock") == 1
    # other people and the owner are untouched
    assert client.post(PHASE_URL, headers=h(PHASE)).status_code == 200
    assert client.post(DASH_URL, headers=h(OWNER)).status_code == 200


def test_lock_ends_after_fifteen_minutes(client):
    for _ in range(10):
        client.post(PHASE_URL, headers=h(DASH))
    assert client.post(DASH_URL, headers=h(DASH)).status_code == 423
    sql("ALTER TABLE security_events DISABLE TRIGGER USER")
    sql("UPDATE security_events SET at = now() - interval '16 minutes' WHERE true")
    sql("ALTER TABLE security_events ENABLE TRIGGER USER")
    assert client.post(DASH_URL, headers=h(DASH)).status_code == 200


def test_if_the_log_is_down_the_normal_checks_still_decide(client, monkeypatch):
    from xera import admin_guard
    monkeypatch.setattr(admin_guard, "_count", lambda *a: (_ for _ in ()).throw(RuntimeError("db down")))
    assert client.post(PHASE_URL, headers=h(DASH)).status_code == 403
    assert client.post(DASH_URL, headers=h(DASH)).status_code == 200
