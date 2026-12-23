"""Central admin API over the real SQL functions. Skipped unless XERA_TEST_PG_DB is set."""
import json
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.test_exchange_sql import DB, sql  # noqa: F401
from tests.test_exchange_api import Query as _Query, PgSupabase as _Pg, lit

pytestmark = pytest.mark.skipif(not DB, reason="XERA_TEST_PG_DB not set")
OWNER, DATA, REV, INV = 100, 101, 103, 104


class Query(_Query):
    def in_(self, k, vals):
        self.where += f" AND {k} IN ({', '.join(lit(v) for v in vals) or 'NULL'})"
        return self

    def is_(self, k, v):
        self.where += f" AND {k} IS NULL"
        return self


class PgSupabase(_Pg):
    table = staticmethod(Query)


def hdr(uid):
    return {"Authorization": f"Bearer {uid}"}


@pytest.fixture
def api(monkeypatch):
    from xera import central_authz, routes_central_admin as central, routes_developers as dev
    fake = PgSupabase()
    for m in (central_authz, central, dev):
        monkeypatch.setattr(m, "supabase", fake)
    import xera.exchange as ex
    monkeypatch.setattr(ex, "supabase", fake)
    monkeypatch.setattr(central_authz, "require_active_admin", lambda _s, a: int(a.removeprefix("Bearer ")))
    sql("ALTER TABLE admin_audit_log DISABLE TRIGGER USER")
    sql("TRUNCATE admin_audit_log, admin_approval_requests, admin_user_roles, admin_user_access, developer_reviews, developer_submissions, xera_exchange_permissions RESTART IDENTITY CASCADE")
    sql("ALTER TABLE admin_audit_log ENABLE TRIGGER USER")
    sql("INSERT INTO users (id, username) SELECT g, 'u' || g FROM generate_series(100,104) g ON CONFLICT DO NOTHING")
    sql(f"SELECT admin_bootstrap_owner({OWNER})")
    app = FastAPI()
    app.include_router(central.router, prefix="/api/admin/central")
    app.include_router(dev.admin_router, prefix="/api/admin/developers")
    return TestClient(app)


def test_me_lists_only_real_permissions(api):
    sql(f"SELECT admin_grant_role({OWNER}, {INV}, 'investor')")
    me = api.get("/api/admin/central/me", headers=hdr(INV)).json()
    assert me["owner"] is False and me["permissions"] == ["reports:summary:view"]
    assert api.get("/api/admin/central/me", headers=hdr(OWNER)).json()["owner"] is True


def test_only_owner_grants_through_the_api(api):
    sql(f"SELECT admin_grant_role({OWNER}, {DATA}, 'legacy_admin')")
    assert api.post("/api/admin/central/roles/grant", json={"user_id": REV, "role": "admin"}, headers=hdr(DATA)).status_code == 403
    assert api.post("/api/admin/central/access", json={"user_id": DATA, "product": "xera", "level": "manage"}, headers=hdr(DATA)).status_code == 403
    ok = api.post("/api/admin/central/roles/grant", json={"user_id": REV, "role": "developer_reviewer"}, headers=hdr(OWNER))
    assert ok.status_code == 200
    assert api.post("/api/admin/central/roles/grant", json={"user_id": REV, "role": "owner"}, headers=hdr(OWNER)).status_code == 400


def test_investor_cannot_read_users_audit_or_developers(api):
    sql(f"SELECT admin_grant_role({OWNER}, {INV}, 'investor')")
    for url in ["/users", "/audit", "/approvals", "/roles"]:
        assert api.get("/api/admin/central" + url, headers=hdr(INV)).status_code == 403
    assert api.get("/api/admin/developers", headers=hdr(INV)).status_code == 403
    for url, body in [("/roles/grant", {"user_id": 1, "role": "admin"}), ("/requests", {"action_type": "developers.approve", "payload": {"submission_id": 1}})]:
        assert api.post("/api/admin/central" + url, json=body, headers=hdr(INV)).status_code in (400, 403)


def test_developer_list_hides_contacts_without_permission(api):
    sql("INSERT INTO developer_submissions (user_id, developer_name, contact_email, project_name, description, website_url, domain) "
        "VALUES (7,'Ama','a@b.com','ShopPay','a small shop wanting payments','https://x.com','x.com')")
    sql(f"SELECT admin_grant_role({OWNER}, {REV}, 'developer_reviewer')")
    sql(f"SELECT admin_set_access({OWNER}, {DATA}, 'developers', 'view')")
    seen = api.get("/api/admin/developers", headers=hdr(REV)).json()["submissions"][0]
    assert seen["contact_email"] == "a@b.com"
    blind = api.get("/api/admin/developers", headers=hdr(DATA)).json()["submissions"][0]
    assert "contact_email" not in blind and blind["project_name"] == "ShopPay"


def test_reviewer_recommends_owner_decides_over_the_api(api):
    sql("INSERT INTO developer_submissions (user_id, developer_name, contact_email, project_name, description, website_url, domain) "
        "VALUES (7,'Ama','a@b.com','ShopPay','a small shop wanting payments','https://x.com','x.com')")
    sql(f"SELECT admin_grant_role({OWNER}, {REV}, 'developer_reviewer')")
    assert api.post("/api/admin/central/developers/1/review", json={"decision": "recommend_approve", "note": "ok"}, headers=hdr(REV)).status_code == 200
    req = api.post("/api/admin/central/requests", json={"action_type": "developers.approve", "payload": {"submission_id": 1}}, headers=hdr(REV)).json()["request"]
    assert api.post(f"/api/admin/central/approvals/{req['id']}/decide", json={"approve": True}, headers=hdr(REV)).status_code == 403
    assert sql("SELECT status FROM developer_submissions WHERE id = 1") == "pending_review"
    assert api.post(f"/api/admin/central/approvals/{req['id']}/decide", json={"approve": True}, headers=hdr(OWNER)).status_code == 200
    assert sql("SELECT status FROM developer_submissions WHERE id = 1") == "approved"


def test_approved_reprocess_runs_and_failures_are_recorded(api, monkeypatch):
    from xera import central_authz
    ran = []
    monkeypatch.setitem(central_authz.EXECUTORS, "evosdata.reprocess", lambda r: ran.append(r["payload"]) or {"ok": 1})
    sql(f"SELECT admin_grant_role({OWNER}, {DATA}, 'dashxera_admin')")
    req = api.post("/api/admin/central/requests", json={"action_type": "evosdata.reprocess", "payload": {"order_ids": [5, 6]}}, headers=hdr(DATA)).json()["request"]
    assert req["status"] == "pending" and central_authz.process_approvals() == 0 and ran == []
    api.post(f"/api/admin/central/approvals/{req['id']}/decide", json={"approve": True}, headers=hdr(OWNER))
    central_authz.process_approvals()
    assert ran and ran[0]["order_ids"] == [5, 6]
    assert sql(f"SELECT status FROM admin_approval_requests WHERE id = {req['id']}") == "executed"
    # a request that runs by itself after the window, and one whose runner fails
    r2 = api.post("/api/admin/central/requests", json={"action_type": "evosdata.reprocess", "payload": {"order_ids": [9]}}, headers=hdr(DATA)).json()["request"]
    sql(f"UPDATE admin_approval_requests SET auto_approve_at = now() - interval '1 minute' WHERE id = {r2['id']}")
    monkeypatch.setitem(central_authz.EXECUTORS, "evosdata.reprocess", lambda r: (_ for _ in ()).throw(RuntimeError("boom")))
    central_authz.process_approvals()
    assert sql(f"SELECT status FROM admin_approval_requests WHERE id = {r2['id']}") == "failed"
