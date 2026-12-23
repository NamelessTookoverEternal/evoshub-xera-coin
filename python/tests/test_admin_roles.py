"""PhasePage / DashXERA / investor split, over the real SQL functions. Skipped unless XERA_TEST_PG_DB is set."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.test_exchange_sql import DB, sql, fresh  # noqa: F401
from tests.test_exchange_api import PgSupabase

pytestmark = pytest.mark.skipif(not DB, reason="XERA_TEST_PG_DB not set")

OWNER, PHASE, DASH, INVESTOR = 1, 2, 3, 4
PHASE_URL, DASH_URL, XERA_URL = "/api/admin/updates", "/api/evosdata/admin/dashxera/x", "/api/admin/xera/x"


@pytest.fixture
def setup(monkeypatch):
    from xera import admin_guard, exchange
    monkeypatch.setattr(exchange, "supabase", PgSupabase())
    monkeypatch.setattr(admin_guard, "verify_admin_token", lambda t: int(t) if t else (_ for _ in ()).throw(admin_guard.AdminTokenInvalid("x")))
    sql("TRUNCATE admin_user_roles, admin_user_access, admin_agents; "
        "INSERT INTO users (id, username) VALUES (3,'dash'),(4,'inv'); "
        f"SELECT admin_bootstrap_owner({OWNER})")
    for name, role in (("b", "legacy_admin"), ("dash", "dashxera_admin"), ("inv", "investor")):
        assert f'"ok": true' in sql(f"SELECT admin_assign({OWNER}, '{name}', '{role}')")
    app = FastAPI()
    app.middleware("http")(admin_guard.admin_guard)
    for url in (PHASE_URL, DASH_URL, XERA_URL):
        app.add_api_route(url, lambda: {"ok": True}, methods=["GET", "POST"])
    return TestClient(app)


def codes(client, uid):
    h = {"Authorization": f"Bearer {uid}"}
    return [(client.get(u, headers=h).status_code, client.post(u, headers=h).status_code)
            for u in (PHASE_URL, DASH_URL, XERA_URL)]


def test_each_role_edits_only_its_own_area(setup):
    assert codes(setup, OWNER) == [(200, 200), (200, 200), (200, 200)]
    assert codes(setup, PHASE) == [(200, 200), (200, 403), (200, 403)]
    assert codes(setup, DASH) == [(200, 403), (200, 200), (200, 403)]
    assert codes(setup, INVESTOR) == [(403, 403)] * 3


def test_assign_replaces_removes_and_is_owner_only(setup):
    assert "permission_denied" in sql(f"SELECT admin_assign({PHASE}, 'inv', 'legacy_admin')")
    assert "self_grant" in sql(f"SELECT admin_assign({OWNER}, 'a', 'investor')")
    sql(f"SELECT admin_assign({OWNER}, 'DASH', 'investor')")
    assert sql(f"SELECT role_id FROM admin_user_roles WHERE user_id={DASH} AND revoked_at IS NULL") == "investor"
    sql(f"SELECT admin_assign({OWNER}, 'dash', 'none')")
    assert sql(f"SELECT is_active FROM admin_agents WHERE user_id={DASH}") == "f"
    assert codes(setup, DASH) == [(403, 403)] * 3


@pytest.mark.parametrize("path,product", [
    ("/api/evosdata/admin/dashxera/reprocess/1", "evosdata"), ("/api/admin/xera/p2p/x", "xera"),
    ("/api/admin/website-requests", "hub_admin"), ("/api/admin/login", None), ("/api/admin/central/me", None),
    ("/api/xera/exchange/status", None),
])
def test_paths(path, product):
    from xera.admin_guard import product_for
    assert product_for(path) == product


def test_owner_sees_names_and_can_search(setup, monkeypatch):
    from xera import central_authz, routes_central_admin as central
    for module in (central, central_authz):
        monkeypatch.setattr(module, "supabase", PgSupabase())
        if hasattr(module, "require_active_admin"):
            monkeypatch.setattr(module, "require_active_admin", lambda _s, a: int(a.removeprefix("Bearer ")))
    sql("UPDATE users SET full_name = 'Ama Mensah' WHERE id = 3")
    app = FastAPI()
    app.include_router(central.router, prefix="/c")
    client = TestClient(app)
    owner, other = {"Authorization": f"Bearer {OWNER}"}, {"Authorization": f"Bearer {PHASE}"}
    listed = {u["username"]: u["full_name"] for u in client.get("/c/users", headers=owner).json()["users"]}
    assert listed["dash"] == "Ama Mensah"
    assert [u["username"] for u in client.get("/c/search?q=mensah", headers=owner).json()["users"]] == ["dash"]
    assert client.get("/c/search?q=mensah", headers=other).status_code == 403
