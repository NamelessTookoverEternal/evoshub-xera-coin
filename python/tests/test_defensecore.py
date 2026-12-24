"""DefenseCore: the security log and the owner-only endpoint. Skipped unless XERA_TEST_PG_DB is set."""
import json
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.test_exchange_sql import DB, sql  # noqa: F401
from tests.test_exchange_api import Query as _Query, PgSupabase as _Pg, lit

pytestmark = pytest.mark.skipif(not DB, reason="XERA_TEST_PG_DB not set")
OWNER, ADM, INV = 100, 101, 104


class Query(_Query):
    def __init__(self, table):
        super().__init__(table)
        self.row = None

    def gte(self, k, v):
        self.where += f" AND {k} >= {lit(v)}"
        return self

    def insert(self, row):
        self.row = row
        return self

    def execute(self):
        if self.row is not None:
            cols = ", ".join(self.row)
            vals = ", ".join(lit(json.dumps(v)) + "::jsonb" if isinstance(v, dict) else lit(v) for v in self.row.values())
            sql(f"INSERT INTO {self.table} ({cols}) VALUES ({vals})")
            return types.SimpleNamespace(data=[])
        return super().execute()


class PgSupabase(_Pg):
    table = staticmethod(Query)


def hdr(uid):
    return {"Authorization": f"Bearer {uid}"}


@pytest.fixture
def api(monkeypatch):
    from xera import central_authz, routes_central_admin as central, security_log
    import xera.exchange as ex
    import main  # noqa: F401  (security_log imports supabase from main)
    fake = PgSupabase()
    for m in (central_authz, central, ex):
        monkeypatch.setattr(m, "supabase", fake)
    monkeypatch.setattr(main, "supabase", fake)
    monkeypatch.setattr(central_authz, "require_active_admin", lambda _s, a: int(a.removeprefix("Bearer ")))
    sql("ALTER TABLE admin_audit_log DISABLE TRIGGER USER")
    sql("ALTER TABLE security_events DISABLE TRIGGER USER")
    sql("TRUNCATE admin_audit_log, security_events, admin_user_roles, admin_user_access, xera_exchange_permissions RESTART IDENTITY CASCADE")
    sql("ALTER TABLE admin_audit_log ENABLE TRIGGER USER")
    sql("ALTER TABLE security_events ENABLE TRIGGER USER")
    sql("INSERT INTO users (id, username) SELECT g, 'u' || g FROM generate_series(100,104) g ON CONFLICT DO NOTHING")
    sql(f"SELECT admin_bootstrap_owner({OWNER})")
    app = FastAPI()
    app.include_router(central.router, prefix="/api/admin/central")
    return TestClient(app)


def test_every_admin_role_reads_the_log_but_the_investor_does_not(api):
    assert api.get("/api/admin/central/security", headers=hdr(OWNER)).status_code == 200
    roles = [r.strip() for r in sql("SELECT id FROM admin_roles WHERE id NOT IN ('owner', 'investor') ORDER BY id").splitlines() if r.strip()]
    assert {"legacy_admin", "dashxera_admin", "support", "finance", "admin"} <= set(roles)
    for role in roles:
        sql("ALTER TABLE admin_audit_log DISABLE TRIGGER USER")
        sql(f"SELECT admin_grant_role({OWNER}, {ADM}, '{role}')")
        sql("ALTER TABLE admin_audit_log ENABLE TRIGGER USER")
        assert api.get("/api/admin/central/security", headers=hdr(ADM)).status_code == 200, role
        sql(f"SELECT admin_revoke_role({OWNER}, {ADM}, '{role}')")
    sql(f"SELECT admin_grant_role({OWNER}, {INV}, 'investor')")
    assert api.get("/api/admin/central/security", headers=hdr(INV)).status_code == 403


def test_viewing_is_read_only_and_a_non_admin_is_refused(api):
    sql(f"SELECT admin_grant_role({OWNER}, {ADM}, 'legacy_admin')")
    me = api.get("/api/admin/central/me", headers=hdr(ADM)).json()
    assert "security:events:view" in me["permissions"] and me["access"]["defensecore"] == "view"
    assert api.post("/api/admin/central/assign", json={"username": "u102", "role": "support"}, headers=hdr(ADM)).status_code == 403
    assert api.get("/api/admin/central/security", headers=hdr(99999)).status_code == 403   # an id with no admin role


def test_log_merges_sources_and_counts_by_level(api):
    from xera.security_log import log_event
    log_event("info", "identity", "Admin sign-in", "Admin session started", actor=OWNER, ip="1.2.3.4")
    log_event("warning", "identity", "Failed admin sign-in", "Wrong password", actor=ADM, ip="1.2.3.4")
    log_event("high", "identity", "Sign-in blocked after repeated failures", "Five failed attempts in 15 minutes", actor=ADM, ip="1.2.3.4")
    sql(f"SELECT admin_grant_role({OWNER}, {ADM}, 'legacy_admin')")      # writes a row to the admin audit trail
    r = api.get("/api/admin/central/security", headers=hdr(OWNER)).json()
    assert r["stats"]["high"] == 1 and r["stats"]["warning"] == 1 and r["stats"]["info"] >= 1
    areas = {e["area"] for e in r["events"]}
    assert {"identity", "admin_activity"} <= areas
    assert any(e["who"] == "@u101" for e in r["events"])
    only = api.get("/api/admin/central/security?level=high", headers=hdr(OWNER)).json()
    assert [e["title"] for e in only["events"]] == ["Sign-in blocked after repeated failures"]
    assert api.get("/api/admin/central/security?area=admin_activity", headers=hdr(OWNER)).json()["events"]


def test_nothing_private_leaves_the_server(api):
    from xera.security_log import log_event
    log_event("warning", "identity", "Failed admin sign-in", "Wrong password", actor=ADM, ip="9.9.9.9")
    text = api.get("/api/admin/central/security", headers=hdr(OWNER)).text
    assert "9.9.9.9" not in text and "ip_hash" not in text and "meta" not in text
    stored = sql("SELECT ip_hash FROM security_events LIMIT 1")
    assert stored and "9.9.9.9" not in stored and len(stored.strip()) == 12


def test_logging_never_breaks_the_caller(api, monkeypatch):
    import main
    from xera.security_log import log_event
    monkeypatch.setattr(main, "supabase", types.SimpleNamespace(table=lambda _t: (_ for _ in ()).throw(RuntimeError("database down"))))
    log_event("info", "identity", "Admin sign-in", "x")          # must not raise
    log_event("nonsense", "identity", "bad level")              # ignored, must not raise


def test_security_log_is_append_only(api):
    from xera.security_log import log_event
    log_event("info", "identity", "Admin sign-in", "Admin session started", actor=OWNER)
    with pytest.raises(Exception):
        sql("UPDATE security_events SET level = 'info' WHERE id > 0")
    with pytest.raises(Exception):
        sql("DELETE FROM security_events WHERE id > 0")


def test_window_and_limit_are_bounded(api):
    from xera.security_log import log_event
    for i in range(5):
        log_event("info", "identity", f"Admin sign-in {i}", "x", actor=OWNER)
    assert len(api.get("/api/admin/central/security?limit=2", headers=hdr(OWNER)).json()["events"]) == 2
    assert api.get("/api/admin/central/security?hours=100000&limit=100000", headers=hdr(OWNER)).json()["hours"] == 168


def test_admin_sign_in_handler_records_events(api, monkeypatch):
    import asyncio
    from routes import admin as login_mod
    from utils.admin_auth import pwd_context

    users = {"owner": {"id": OWNER, "username": "owner", "password": pwd_context.hash("right-password")},
             "plain": {"id": 102, "username": "plain", "password": pwd_context.hash("right-password")}}

    async def get_user(identifier):
        return users.get(identifier)

    async def get_agent(uid):
        return {"is_active": True} if uid == OWNER else None

    monkeypatch.setattr(login_mod, "get_public_user_by_identifier", get_user)
    monkeypatch.setattr(login_mod, "get_admin_agent", get_agent)
    monkeypatch.setenv("ADMIN_TOKEN_SECRET", "test-secret")
    monkeypatch.setattr(login_mod, "is_locked", lambda _k: (False, 0))
    req = types.SimpleNamespace(client=types.SimpleNamespace(host="5.6.7.8"), headers={}, state=types.SimpleNamespace())
    monkeypatch.setattr(login_mod, "get_client_ip", lambda _r: "5.6.7.8")
    call = lambda ident, pw: asyncio.run(login_mod.admin_login.__wrapped__(req, login_mod.AdminLoginRequest(identifier=ident, password=pw))) if hasattr(login_mod.admin_login, "__wrapped__") else None
    if call("owner", "x") is None:
        pytest.skip("rate-limit decorator hides the handler in this version")
    assert call("owner", "wrong")["status"] == "invalid_credentials"
    assert call("plain", "right-password")["status"] == "not_authorized"
    assert call("owner", "right-password")["status"] == "ok"
    titles = [e["title"] for e in api.get("/api/admin/central/security?hours=1", headers=hdr(OWNER)).json()["events"]]
    assert "Failed admin sign-in" in titles and "Sign-in refused: not an admin" in titles and "Admin sign-in" in titles
    assert "wrong" not in api.get("/api/admin/central/security", headers=hdr(OWNER)).text


def test_admin_activity_names_the_account_not_a_number(api):
    sql(f"SELECT admin_grant_role({OWNER}, {ADM}, 'legacy_admin')")
    events = api.get("/api/admin/central/security?area=admin_activity", headers=hdr(OWNER)).json()["events"]
    assert any(e["detail"] == "Account @u101" for e in events)
