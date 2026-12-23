"""Central admin permissions, approvals and audit, in real SQL. Skipped unless XERA_TEST_PG_DB is set."""
import json

import pytest

from tests.test_exchange_sql import DB, sql  # noqa: F401

pytestmark = pytest.mark.skipif(not DB, reason="XERA_TEST_PG_DB not set")
OWNER, DATA, SCHOOL, REV, INV = 100, 101, 102, 103, 104


def j(q):
    return json.loads(sql(q))


@pytest.fixture(autouse=True)
def fresh():
    sql("ALTER TABLE admin_audit_log DISABLE TRIGGER USER")
    sql("TRUNCATE admin_audit_log, admin_approval_requests, admin_user_roles, admin_user_access, developer_reviews, developer_submissions, xera_exchange_permissions RESTART IDENTITY CASCADE")
    sql("ALTER TABLE admin_audit_log ENABLE TRIGGER USER")
    sql("INSERT INTO users (id, username) SELECT g, 'u' || g FROM generate_series(100,104) g ON CONFLICT DO NOTHING")
    j(f"SELECT admin_bootstrap_owner({OWNER})")


def grant(target, role):
    return j(f"SELECT admin_grant_role({OWNER}, {target}, '{role}')")


def has(u, p):
    return sql(f"SELECT admin_has_permission({u}, '{p}')") == "t"


def level(u, prod):
    return sql(f"SELECT admin_access_level({u}, '{prod}')")


def test_only_one_owner_and_owner_not_grantable():
    assert j("SELECT admin_bootstrap_owner(999)")["error"] == "owner_exists"
    assert grant(DATA, "owner")["error"] == "invalid_role"


def test_only_owner_can_grant_or_set_access():
    grant(DATA, "legacy_admin")
    assert j(f"SELECT admin_grant_role({DATA}, {SCHOOL}, 'admin')")["error"] == "permission_denied"
    assert j(f"SELECT admin_set_access({DATA}, {DATA}, 'xera', 'manage')")["error"] == "permission_denied"
    assert j(f"SELECT admin_grant_role({OWNER}, {OWNER}, 'admin')")["error"] == "self_grant"


def test_evosdata_admin_manages_evosdata_views_xera_cannot_modify():
    j(f"SELECT admin_set_access({OWNER}, {DATA}, 'evosdata', 'manage')")
    j(f"SELECT admin_set_access({OWNER}, {DATA}, 'xera', 'view')")
    j(f"SELECT admin_set_access({OWNER}, {DATA}, 'school', 'view')")
    assert level(DATA, "evosdata") == "manage" and level(DATA, "xera") == "view" and level(DATA, "school") == "view"
    assert level(DATA, "developers") == "none"
    assert has(DATA, "xera:dashboard:view") and not has(DATA, "xera:exchange:manage")
    assert not has(DATA, "xera:treasury:manage") and not has(DATA, "school:courses:manage")
    assert has(DATA, "evosdata:agents:manage")


def test_manage_level_never_grants_critical_permissions():
    j(f"SELECT admin_set_access({OWNER}, {DATA}, 'xera', 'manage')")
    assert has(DATA, "xera:exchange:manage") and not has(DATA, "xera:treasury:manage")
    j(f"SELECT admin_set_access({OWNER}, {DATA}, 'developers', 'manage')")
    assert not has(DATA, "developers:approve")


def test_investor_is_read_only_and_sees_no_contacts():
    grant(INV, "investor")
    assert has(INV, "reports:summary:view")
    for p in ["developers:contacts:view", "developers:submissions:view", "admin:roles:assign", "xera:exchange:manage",
              "xera:treasury:view", "evosdata:orders:reprocess", "admin:approvals:decide"]:
        assert not has(INV, p), p
    assert all(level(INV, p) in ("none", "view") for p in ["xera", "evosdata", "developers", "central"])


def test_revoke_takes_effect_at_once_and_history_stays():
    grant(SCHOOL, "support")
    assert has(SCHOOL, "support:tickets:manage")
    assert j(f"SELECT admin_revoke_role({OWNER}, {SCHOOL}, 'support')")["ok"]
    assert not has(SCHOOL, "support:tickets:manage")
    assert sql("SELECT count(*) FROM admin_user_roles WHERE user_id = %d" % SCHOOL) == "1"
    assert int(sql("SELECT count(*) FROM admin_audit_log")) >= 3


def test_audit_log_is_append_only():
    for q in ["UPDATE admin_audit_log SET action = 'x'", "DELETE FROM admin_audit_log", "TRUNCATE admin_audit_log"]:
        with pytest.raises(AssertionError):
            sql(q)


def test_exchange_table_follows_central_roles():
    grant(DATA, "xera_exchange_admin")
    assert sql(f"SELECT permission FROM xera_exchange_permissions WHERE admin_id = {DATA}") == "manage"
    grant(SCHOOL, "xera_treasury_admin")
    assert sql(f"SELECT permission FROM xera_exchange_permissions WHERE admin_id = {SCHOOL}") == "treasury"
    j(f"SELECT admin_revoke_role({OWNER}, {DATA}, 'xera_exchange_admin')")
    assert sql(f"SELECT count(*) FROM xera_exchange_permissions WHERE admin_id = {DATA}") == "0"


def test_reprocess_needs_owner_or_waits_one_hour():
    grant(DATA, "dashxera_admin")
    r = j(f"SELECT admin_submit_request({DATA}, 'evosdata.reprocess', '{{\"order_ids\":[1]}}')")
    assert r["ok"] and r["request"]["status"] == "pending" and r["request"]["auto_approve_at"]
    rid = r["request"]["id"]
    assert sql("SELECT count(*) FROM admin_auto_approve_due()") == "0"      # not yet due
    assert j(f"SELECT admin_decide_request({DATA}, {rid}, true, 'me')")["error"] == "permission_denied"
    sql(f"UPDATE admin_approval_requests SET auto_approve_at = now() - interval '1 minute' WHERE id = {rid}")
    assert sql("SELECT status FROM admin_auto_approve_due()") == "auto_approved"
    assert sql("SELECT count(*) FROM admin_claim_approved()") == "1"


def test_owner_can_reject_a_reprocess_before_it_runs():
    grant(DATA, "dashxera_admin")
    rid = j(f"SELECT admin_submit_request({DATA}, 'evosdata.reprocess', '{{}}')")["request"]["id"]
    assert j(f"SELECT admin_decide_request({OWNER}, {rid}, false, 'no')")["request"]["status"] == "rejected"
    sql(f"UPDATE admin_approval_requests SET auto_approve_at = now() - interval '1 minute' WHERE id = {rid}")
    assert sql("SELECT count(*) FROM admin_auto_approve_due()") == "0"


def test_auto_approval_is_cancelled_if_submitter_lost_access():
    grant(DATA, "dashxera_admin")
    rid = j(f"SELECT admin_submit_request({DATA}, 'evosdata.reprocess', '{{}}')")["request"]["id"]
    j(f"SELECT admin_revoke_role({OWNER}, {DATA}, 'dashxera_admin')")
    sql(f"UPDATE admin_approval_requests SET auto_approve_at = now() - interval '1 minute' WHERE id = {rid}")
    assert sql("SELECT status FROM admin_auto_approve_due()") == "cancelled"


def test_submitter_without_permission_is_refused():
    grant(SCHOOL, "support")
    assert j(f"SELECT admin_submit_request({SCHOOL}, 'evosdata.reprocess', '{{}}')")["error"] == "permission_denied"


def _submission():
    sql("INSERT INTO developer_submissions (user_id, developer_name, contact_email, project_name, description, website_url, domain) "
        "VALUES (7,'Ama','a@b.com','ShopPay','a small shop wanting payments','https://x.com','x.com')")
    return int(sql("SELECT max(id) FROM developer_submissions"))


def test_developer_final_decision_is_owner_only_and_never_automatic():
    grant(REV, "developer_reviewer")
    sid = _submission()
    assert j(f"SELECT admin_developer_review({REV}, {sid}, 'recommend_approve', 'looks fine')")["ok"]
    r = j(f"SELECT admin_submit_request({REV}, 'developers.approve', '{{\"submission_id\":{sid}}}')")["request"]
    assert r["class"] == "critical" and r["auto_approve_at"] is None
    assert j(f"SELECT admin_decide_request({REV}, {r['id']}, true, '')")["error"] == "permission_denied"
    assert sql("SELECT count(*) FROM admin_auto_approve_due()") == "0"
    assert sql(f"SELECT status FROM developer_submissions WHERE id = {sid}") == "pending_review"
    done = j(f"SELECT admin_decide_request({OWNER}, {r['id']}, true, 'ok')")["request"]
    assert done["status"] == "executed"
    assert sql(f"SELECT status FROM developer_submissions WHERE id = {sid}") == "approved"


def test_approving_one_project_does_not_approve_the_developers_other_project():
    grant(REV, "developer_reviewer")
    a, b = _submission(), _submission()
    r = j(f"SELECT admin_submit_request({REV}, 'developers.approve', '{{\"submission_id\":{a}}}')")["request"]
    j(f"SELECT admin_decide_request({OWNER}, {r['id']}, true, '')")
    assert sql(f"SELECT status FROM developer_submissions WHERE id = {b}") == "pending_review"


def test_reviewer_cannot_grant_roles_or_reach_treasury():
    grant(REV, "developer_reviewer")
    assert j(f"SELECT admin_grant_role({REV}, {INV}, 'investor')")["error"] == "permission_denied"
    assert not has(REV, "xera:treasury:manage") and not has(REV, "admin:roles:assign")
