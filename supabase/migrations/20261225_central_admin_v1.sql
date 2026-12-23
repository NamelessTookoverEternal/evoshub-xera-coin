-- EVOXERA central administration: roles, permissions, product access, approvals, audit. Additive.
-- Nothing here removes admin_agents (it stays the "may sign in" switch) or any existing table.
BEGIN;

-- ---------- registry ----------
CREATE TABLE IF NOT EXISTS admin_products (
    id TEXT PRIMARY KEY, name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS admin_permissions (
    id          TEXT PRIMARY KEY,
    product     TEXT NOT NULL REFERENCES admin_products(id),
    kind        TEXT NOT NULL CHECK (kind IN ('view','manage')),
    critical    BOOLEAN NOT NULL DEFAULT false,   -- never given by a product access level; only by a role (owner decisions, private data)
    description TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS admin_roles (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', is_system BOOLEAN NOT NULL DEFAULT true
);
CREATE TABLE IF NOT EXISTS admin_role_permissions (
    role_id TEXT NOT NULL REFERENCES admin_roles(id), permission_id TEXT NOT NULL REFERENCES admin_permissions(id),
    PRIMARY KEY (role_id, permission_id)
);
CREATE TABLE IF NOT EXISTS admin_user_roles (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL, role_id TEXT NOT NULL REFERENCES admin_roles(id),
    granted_by BIGINT, granted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_by BIGINT, revoked_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS admin_user_roles_active ON admin_user_roles (user_id, role_id) WHERE revoked_at IS NULL;
-- Three-level access per product: manage | view. No row means no access.
CREATE TABLE IF NOT EXISTS admin_user_access (
    user_id BIGINT NOT NULL, product TEXT NOT NULL REFERENCES admin_products(id),
    level TEXT NOT NULL CHECK (level IN ('manage','view')),
    granted_by BIGINT, updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, product)
);
-- Management titles are kept apart from permissions: a title grants nothing by itself.
CREATE TABLE IF NOT EXISTS admin_appointments (
    id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL, title TEXT NOT NULL, scope TEXT,
    appointed_by BIGINT, appointed_at TIMESTAMPTZ NOT NULL DEFAULT now(), ended_at TIMESTAMPTZ
);

-- ---------- audit (append only) ----------
CREATE TABLE IF NOT EXISTS admin_audit_log (
    id BIGSERIAL PRIMARY KEY, at TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor BIGINT, action TEXT NOT NULL, product TEXT, target TEXT,
    previous JSONB, new JSONB, context JSONB
);
CREATE OR REPLACE FUNCTION admin_audit_immutable() RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'admin_audit_log is append only'; END $$;
DROP TRIGGER IF EXISTS admin_audit_no_change ON admin_audit_log;
CREATE TRIGGER admin_audit_no_change BEFORE UPDATE OR DELETE ON admin_audit_log FOR EACH ROW EXECUTE FUNCTION admin_audit_immutable();
DROP TRIGGER IF EXISTS admin_audit_no_truncate ON admin_audit_log;
CREATE TRIGGER admin_audit_no_truncate BEFORE TRUNCATE ON admin_audit_log FOR EACH STATEMENT EXECUTE FUNCTION admin_audit_immutable();

-- ---------- approvals ----------
CREATE TABLE IF NOT EXISTS admin_action_types (
    action_type TEXT PRIMARY KEY, product TEXT NOT NULL REFERENCES admin_products(id),
    required_permission TEXT NOT NULL REFERENCES admin_permissions(id),
    class TEXT NOT NULL CHECK (class IN ('critical','routine')),
    auto_minutes INTEGER CHECK (auto_minutes IS NULL OR auto_minutes > 0),   -- routine only
    description TEXT NOT NULL DEFAULT '',
    CHECK ((class = 'routine') = (auto_minutes IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS admin_approval_requests (
    id BIGSERIAL PRIMARY KEY,
    action_type TEXT NOT NULL REFERENCES admin_action_types(action_type),
    product TEXT NOT NULL, payload JSONB NOT NULL DEFAULT '{}',
    class TEXT NOT NULL,
    submitted_by BIGINT NOT NULL, submitted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    auto_approve_at TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','approved','auto_approved','rejected','cancelled','running','executed','failed')),
    decided_by BIGINT, decided_at TIMESTAMPTZ, decision_note TEXT,
    executed_at TIMESTAMPTZ, result JSONB
);
CREATE INDEX IF NOT EXISTS admin_approval_status_idx ON admin_approval_requests (status, auto_approve_at);

CREATE TABLE IF NOT EXISTS developer_reviews (
    id BIGSERIAL PRIMARY KEY, submission_id BIGINT NOT NULL REFERENCES developer_submissions(id),
    reviewer BIGINT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('recommend_approve','recommend_reject','request_changes','note')),
    note TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------- seed: products ----------
INSERT INTO admin_products (id, name) VALUES
 ('central','Central administration'),('hub_admin','Original Admin Console (AdminAgents)'),('evosdata','Evosdata (DashXERA)'),
 ('xera','XERA'),('evosgpt','EVOSGPT'),('school','Evox School'),('developers','Developer Integrations'),
 ('support','Customer Care'),('finance','Finance and Reports'),('reports','Investor reports')
ON CONFLICT DO NOTHING;

-- ---------- seed: permissions ----------
INSERT INTO admin_permissions (id, product, kind, critical, description) VALUES
 ('admin:dashboard:view','central','view',false,'Open the central admin portal'),
 ('admin:users:view','central','view',false,'See admins and their access'),
 ('admin:users:manage','central','manage',true,'Create admins (owner only)'),
 ('admin:roles:assign','central','manage',true,'Grant and revoke roles (owner only)'),
 ('admin:audit:view','central','view',false,'Read the audit log'),
 ('admin:approvals:view','central','view',false,'See approval requests'),
 ('admin:approvals:decide','central','manage',true,'Approve or reject requests (owner only)'),
 ('hub:dashboard:view','hub_admin','view',false,'View the original admin console'),
 ('hub:console:manage','hub_admin','manage',false,'Use the original admin console'),
 ('evosdata:dashboard:view','evosdata','view',false,'View DashXERA'),
 ('evosdata:reports:view','evosdata','view',false,'Evosdata reports'),
 ('evosdata:agents:manage','evosdata','manage',false,'Manage agents'),
 ('evosdata:orders:reprocess','evosdata','manage',false,'Request a reprocess (owner reviews first)'),
 ('evosdata:settings:manage','evosdata','manage',false,'Evosdata settings'),
 ('xera:dashboard:view','xera','view',false,'View XERA administration'),
 ('xera:transactions:view','xera','view',false,'XERA transactions'),
 ('xera:exchange:view','xera','view',false,'View exchange'),
 ('xera:exchange:manage','xera','manage',false,'Change exchange settings'),
 ('xera:treasury:view','xera','view',false,'View treasury'),
 ('xera:treasury:manage','xera','manage',true,'Treasury operations'),
 ('xera:settings:manage','xera','manage',false,'XERA settings'),
 ('evosgpt:dashboard:view','evosgpt','view',false,'View EVOSGPT administration'),
 ('evosgpt:settings:manage','evosgpt','manage',false,'EVOSGPT settings'),
 ('school:dashboard:view','school','view',false,'View Evox School administration'),
 ('school:courses:manage','school','manage',false,'Manage courses'),
 ('school:students:manage','school','manage',false,'Manage students'),
 ('school:certificates:issue','school','manage',true,'Issue certificates'),
 ('developers:submissions:view','developers','view',false,'See developer submissions'),
 ('developers:contacts:view','developers','view',true,'See private developer contact details'),
 ('developers:submissions:review','developers','manage',false,'Review and recommend on projects'),
 ('developers:approve','developers','manage',true,'Final approval of a project (owner)'),
 ('developers:reject','developers','manage',true,'Final rejection (owner)'),
 ('developers:suspend','developers','manage',true,'Suspend an integration (owner)'),
 ('developers:revoke','developers','manage',true,'Revoke an integration (owner)'),
 ('support:dashboard:view','support','view',false,'View customer care'),
 ('support:tickets:manage','support','manage',false,'Handle tickets'),
 ('finance:dashboard:view','finance','view',false,'View finance'),
 ('finance:reports:view','finance','view',false,'Finance reports'),
 ('finance:reconciliation:manage','finance','manage',false,'Reconcile transactions'),
 ('reports:summary:view','reports','view',false,'Aggregated business reports (no personal data)')
ON CONFLICT DO NOTHING;

-- ---------- seed: roles ----------
INSERT INTO admin_roles (id, name, description) VALUES
 ('owner','Owner / Founder','Everything, including approvals and granting access'),
 ('admin','Admin','Only what is granted to them'),
 ('director','Director','Management position; access comes from the scopes granted'),
 ('product_manager','Product Manager','Manage one product via a product access level'),
 ('department_manager','Department Manager','Manage one department via an access level'),
 ('developer_reviewer','Developer Reviewer','Review developer projects and recommend; owner decides'),
 ('support','Support','Customer care tools'),
 ('finance','Finance','Finance reports and reconciliation'),
 ('investor','Investor (read only)','Aggregated reports only'),
 ('legacy_admin','Legacy Admin','What every active admin could do before roles existed; reduce per person'),
 ('xera_exchange_admin','XERA exchange admin','Exchange settings (migrated)'),
 ('xera_treasury_admin','XERA treasury admin','Treasury operations (migrated)')
ON CONFLICT DO NOTHING;

INSERT INTO admin_role_permissions (role_id, permission_id)
SELECT 'owner', id FROM admin_permissions ON CONFLICT DO NOTHING;
INSERT INTO admin_role_permissions (role_id, permission_id) VALUES
 ('admin','admin:dashboard:view'),
 ('director','admin:dashboard:view'),('director','admin:approvals:view'),
 ('product_manager','admin:dashboard:view'),('department_manager','admin:dashboard:view'),
 ('developer_reviewer','admin:dashboard:view'),('developer_reviewer','developers:submissions:view'),
 ('developer_reviewer','developers:contacts:view'),('developer_reviewer','developers:submissions:review'),
 ('support','admin:dashboard:view'),('support','support:dashboard:view'),('support','support:tickets:manage'),
 ('finance','admin:dashboard:view'),('finance','finance:dashboard:view'),('finance','finance:reports:view'),('finance','finance:reconciliation:manage'),
 ('investor','reports:summary:view'),
 ('xera_exchange_admin','admin:dashboard:view'),('xera_exchange_admin','xera:dashboard:view'),('xera_exchange_admin','xera:exchange:view'),('xera_exchange_admin','xera:exchange:manage'),
 ('xera_treasury_admin','admin:dashboard:view'),('xera_treasury_admin','xera:dashboard:view'),('xera_treasury_admin','xera:treasury:view'),('xera_treasury_admin','xera:treasury:manage')
ON CONFLICT DO NOTHING;
-- Legacy admin: everything that worked for any admin before, minus central powers and owner-only decisions.
INSERT INTO admin_role_permissions (role_id, permission_id)
SELECT 'legacy_admin', id FROM admin_permissions
 WHERE product NOT IN ('central','reports') AND NOT critical
    OR id IN ('admin:dashboard:view','admin:approvals:view')
ON CONFLICT DO NOTHING;

-- ---------- seed: actions that need approval ----------
INSERT INTO admin_action_types (action_type, product, required_permission, class, auto_minutes, description) VALUES
 ('evosdata.reprocess','evosdata','evosdata:orders:reprocess','routine',60,'Reprocess Evosdata orders. Owner reviews; runs by itself after 1 hour if not rejected'),
 ('developers.approve','developers','developers:submissions:review','critical',NULL,'Final approval of a developer project'),
 ('developers.reject','developers','developers:submissions:review','critical',NULL,'Final rejection of a developer project'),
 ('developers.suspend','developers','developers:submissions:review','critical',NULL,'Suspend an integration'),
 ('developers.revoke','developers','developers:submissions:review','critical',NULL,'Revoke an integration')
ON CONFLICT DO NOTHING;

-- ---------- functions ----------
CREATE OR REPLACE FUNCTION admin_is_owner(p_user BIGINT) RETURNS BOOLEAN
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT EXISTS (SELECT 1 FROM admin_user_roles WHERE user_id = p_user AND role_id = 'owner' AND revoked_at IS NULL)
$$;

CREATE OR REPLACE FUNCTION admin_has_permission(p_user BIGINT, p_permission TEXT) RETURNS BOOLEAN
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT p_user IS NOT NULL AND (
        admin_is_owner(p_user)
        OR EXISTS (SELECT 1 FROM admin_user_roles ur JOIN admin_role_permissions rp ON rp.role_id = ur.role_id
                    WHERE ur.user_id = p_user AND ur.revoked_at IS NULL AND rp.permission_id = p_permission)
        OR EXISTS (SELECT 1 FROM admin_user_access ua JOIN admin_permissions p ON p.product = ua.product
                    WHERE ua.user_id = p_user AND p.id = p_permission AND NOT p.critical
                      AND (ua.level = 'manage' OR (ua.level = 'view' AND p.kind = 'view')))
    )
$$;

CREATE OR REPLACE FUNCTION admin_access_level(p_user BIGINT, p_product TEXT) RETURNS TEXT
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT CASE
      WHEN EXISTS (SELECT 1 FROM admin_permissions p WHERE p.product = p_product AND p.kind = 'manage' AND admin_has_permission(p_user, p.id)) THEN 'manage'
      WHEN EXISTS (SELECT 1 FROM admin_permissions p WHERE p.product = p_product AND p.kind = 'view'   AND admin_has_permission(p_user, p.id)) THEN 'view'
      ELSE 'none' END
$$;

CREATE OR REPLACE FUNCTION admin_my_permissions(p_user BIGINT) RETURNS JSONB
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT jsonb_build_object(
      'owner', admin_is_owner(p_user),
      'roles', COALESCE((SELECT jsonb_agg(role_id ORDER BY role_id) FROM admin_user_roles WHERE user_id = p_user AND revoked_at IS NULL), '[]'::jsonb),
      'permissions', COALESCE((SELECT jsonb_agg(id ORDER BY id) FROM admin_permissions WHERE admin_has_permission(p_user, id)), '[]'::jsonb),
      'access', COALESCE((SELECT jsonb_object_agg(id, admin_access_level(p_user, id)) FROM admin_products), '{}'::jsonb))
$$;

CREATE OR REPLACE FUNCTION admin_log(p_actor BIGINT, p_action TEXT, p_product TEXT, p_target TEXT, p_prev JSONB, p_new JSONB, p_ctx JSONB)
RETURNS VOID LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
    INSERT INTO admin_audit_log (actor, action, product, target, previous, new, context) VALUES (p_actor, p_action, p_product, p_target, p_prev, p_new, p_ctx)
$$;

-- Keeps the exchange's own permission table (read by its SQL functions) in step with the central system.
CREATE OR REPLACE FUNCTION admin_sync_exchange_permissions() RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    IF to_regclass('public.xera_exchange_permissions') IS NULL THEN RETURN; END IF;
    DELETE FROM xera_exchange_permissions;
    INSERT INTO xera_exchange_permissions (admin_id, permission)
    SELECT DISTINCT u, 'manage' FROM (SELECT user_id u FROM admin_user_roles WHERE revoked_at IS NULL UNION SELECT user_id FROM admin_user_access) s
     WHERE admin_has_permission(u, 'xera:exchange:manage');
    INSERT INTO xera_exchange_permissions (admin_id, permission)
    SELECT DISTINCT u, 'treasury' FROM (SELECT user_id u FROM admin_user_roles WHERE revoked_at IS NULL UNION SELECT user_id FROM admin_user_access) s
     WHERE admin_has_permission(u, 'xera:treasury:manage');
END $$;

-- Only the owner may grant. Nobody may grant the owner role through this function.
CREATE OR REPLACE FUNCTION admin_grant_role(p_actor BIGINT, p_target BIGINT, p_role TEXT) RETURNS JSONB
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    IF NOT admin_is_owner(p_actor) THEN RETURN jsonb_build_object('ok', false, 'error', 'permission_denied'); END IF;
    IF p_actor = p_target THEN RETURN jsonb_build_object('ok', false, 'error', 'self_grant'); END IF;
    IF p_role = 'owner' OR NOT EXISTS (SELECT 1 FROM admin_roles WHERE id = p_role) THEN RETURN jsonb_build_object('ok', false, 'error', 'invalid_role'); END IF;
    INSERT INTO admin_user_roles (user_id, role_id, granted_by) VALUES (p_target, p_role, p_actor) ON CONFLICT DO NOTHING;
    PERFORM admin_log(p_actor, 'role_granted', 'central', p_target::text, NULL, jsonb_build_object('role', p_role), NULL);
    PERFORM admin_sync_exchange_permissions();
    RETURN jsonb_build_object('ok', true);
END $$;

CREATE OR REPLACE FUNCTION admin_revoke_role(p_actor BIGINT, p_target BIGINT, p_role TEXT) RETURNS JSONB
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE n INTEGER;
BEGIN
    IF NOT admin_is_owner(p_actor) THEN RETURN jsonb_build_object('ok', false, 'error', 'permission_denied'); END IF;
    IF p_role = 'owner' THEN RETURN jsonb_build_object('ok', false, 'error', 'invalid_role'); END IF;
    UPDATE admin_user_roles SET revoked_at = now(), revoked_by = p_actor
     WHERE user_id = p_target AND role_id = p_role AND revoked_at IS NULL;
    GET DIAGNOSTICS n = ROW_COUNT;
    IF n = 0 THEN RETURN jsonb_build_object('ok', false, 'error', 'not_found'); END IF;
    PERFORM admin_log(p_actor, 'role_revoked', 'central', p_target::text, jsonb_build_object('role', p_role), NULL, NULL);
    PERFORM admin_sync_exchange_permissions();
    RETURN jsonb_build_object('ok', true);
END $$;

CREATE OR REPLACE FUNCTION admin_set_access(p_actor BIGINT, p_target BIGINT, p_product TEXT, p_level TEXT) RETURNS JSONB
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE old TEXT;
BEGIN
    IF NOT admin_is_owner(p_actor) THEN RETURN jsonb_build_object('ok', false, 'error', 'permission_denied'); END IF;
    IF p_actor = p_target THEN RETURN jsonb_build_object('ok', false, 'error', 'self_grant'); END IF;
    IF p_level NOT IN ('manage','view','none') OR NOT EXISTS (SELECT 1 FROM admin_products WHERE id = p_product) THEN
        RETURN jsonb_build_object('ok', false, 'error', 'invalid'); END IF;
    SELECT level INTO old FROM admin_user_access WHERE user_id = p_target AND product = p_product;
    IF p_level = 'none' THEN DELETE FROM admin_user_access WHERE user_id = p_target AND product = p_product;
    ELSE INSERT INTO admin_user_access (user_id, product, level, granted_by) VALUES (p_target, p_product, p_level, p_actor)
         ON CONFLICT (user_id, product) DO UPDATE SET level = EXCLUDED.level, granted_by = EXCLUDED.granted_by, updated_at = now();
    END IF;
    PERFORM admin_log(p_actor, 'access_changed', p_product, p_target::text, jsonb_build_object('level', COALESCE(old,'none')), jsonb_build_object('level', p_level), NULL);
    PERFORM admin_sync_exchange_permissions();
    RETURN jsonb_build_object('ok', true);
END $$;

-- One-time: makes the first owner. Refuses if an owner already exists. Run from the SQL editor only.
CREATE OR REPLACE FUNCTION admin_bootstrap_owner(p_user BIGINT) RETURNS JSONB
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM admin_user_roles WHERE role_id = 'owner' AND revoked_at IS NULL) THEN
        RETURN jsonb_build_object('ok', false, 'error', 'owner_exists'); END IF;
    INSERT INTO admin_user_roles (user_id, role_id, granted_by) VALUES (p_user, 'owner', p_user);
    PERFORM admin_log(p_user, 'owner_bootstrapped', 'central', p_user::text, NULL, NULL, NULL);
    PERFORM admin_sync_exchange_permissions();
    RETURN jsonb_build_object('ok', true);
END $$;

-- ---------- approvals ----------
-- Submitting never runs anything. The owner's own submissions are decided by the owner straight away.
CREATE OR REPLACE FUNCTION admin_submit_request(p_actor BIGINT, p_type TEXT, p_payload JSONB) RETURNS JSONB
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE t admin_action_types; r admin_approval_requests;
BEGIN
    SELECT * INTO t FROM admin_action_types WHERE action_type = p_type;
    IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'error', 'unknown_action'); END IF;
    IF NOT admin_has_permission(p_actor, t.required_permission) THEN RETURN jsonb_build_object('ok', false, 'error', 'permission_denied'); END IF;
    INSERT INTO admin_approval_requests (action_type, product, payload, class, submitted_by, auto_approve_at)
    VALUES (p_type, t.product, COALESCE(p_payload,'{}'), t.class, p_actor,
            CASE WHEN t.class = 'routine' THEN now() + make_interval(mins => t.auto_minutes) END)
    RETURNING * INTO r;
    PERFORM admin_log(p_actor, 'request_submitted', t.product, r.id::text, NULL, jsonb_build_object('type', p_type, 'class', t.class), p_payload);
    RETURN jsonb_build_object('ok', true, 'request', to_jsonb(r));
END $$;

CREATE OR REPLACE FUNCTION _admin_apply_developer(r admin_approval_requests, p_actor BIGINT, p_note TEXT) RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE new_status TEXT; old_status TEXT; sid BIGINT := (r.payload->>'submission_id')::bigint;
BEGIN
    new_status := CASE r.action_type WHEN 'developers.approve' THEN 'approved' WHEN 'developers.reject' THEN 'rejected'
                  WHEN 'developers.suspend' THEN 'suspended' WHEN 'developers.revoke' THEN 'revoked' END;
    IF new_status IS NULL THEN RETURN; END IF;
    SELECT status INTO old_status FROM developer_submissions WHERE id = sid FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'submission not found'; END IF;
    UPDATE developer_submissions SET status = new_status, reviewed_by = p_actor, reviewed_at = now(), review_note = p_note WHERE id = sid;
    PERFORM admin_log(p_actor, 'developer_' || new_status, 'developers', sid::text, jsonb_build_object('status', old_status), jsonb_build_object('status', new_status), jsonb_build_object('request', r.id));
END $$;

CREATE OR REPLACE FUNCTION admin_decide_request(p_actor BIGINT, p_id BIGINT, p_approve BOOLEAN, p_note TEXT) RETURNS JSONB
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE r admin_approval_requests;
BEGIN
    IF NOT admin_is_owner(p_actor) THEN RETURN jsonb_build_object('ok', false, 'error', 'permission_denied'); END IF;
    SELECT * INTO r FROM admin_approval_requests WHERE id = p_id FOR UPDATE;
    IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'error', 'not_found'); END IF;
    IF r.status <> 'pending' THEN RETURN jsonb_build_object('ok', false, 'error', 'already_decided'); END IF;
    IF p_approve THEN
        UPDATE admin_approval_requests SET status = 'approved', decided_by = p_actor, decided_at = now(), decision_note = p_note WHERE id = p_id RETURNING * INTO r;
        PERFORM _admin_apply_developer(r, p_actor, p_note);
        IF r.action_type LIKE 'developers.%' THEN
            UPDATE admin_approval_requests SET status = 'executed', executed_at = now() WHERE id = p_id RETURNING * INTO r;
        END IF;
    ELSE
        UPDATE admin_approval_requests SET status = 'rejected', decided_by = p_actor, decided_at = now(), decision_note = p_note WHERE id = p_id RETURNING * INTO r;
    END IF;
    PERFORM admin_log(p_actor, CASE WHEN p_approve THEN 'request_approved' ELSE 'request_rejected' END, r.product, p_id::text, NULL, jsonb_build_object('status', r.status), jsonb_build_object('note', p_note));
    RETURN jsonb_build_object('ok', true, 'request', to_jsonb(r));
END $$;

-- Called by the backend timer. Routine requests whose time is up become auto_approved, unless the submitter has lost the permission.
CREATE OR REPLACE FUNCTION admin_auto_approve_due() RETURNS SETOF admin_approval_requests
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE r admin_approval_requests; need TEXT;
BEGIN
    FOR r IN SELECT * FROM admin_approval_requests WHERE status = 'pending' AND class = 'routine' AND auto_approve_at <= now()
             ORDER BY id FOR UPDATE SKIP LOCKED LOOP
        SELECT required_permission INTO need FROM admin_action_types WHERE action_type = r.action_type;
        IF admin_has_permission(r.submitted_by, need) THEN
            UPDATE admin_approval_requests SET status = 'auto_approved', decided_at = now(), decision_note = 'No decision within the review window' WHERE id = r.id RETURNING * INTO r;
            PERFORM admin_log(NULL, 'request_auto_approved', r.product, r.id::text, NULL, jsonb_build_object('status', 'auto_approved'), NULL);
        ELSE
            UPDATE admin_approval_requests SET status = 'cancelled', decided_at = now(), decision_note = 'Submitter no longer has access' WHERE id = r.id RETURNING * INTO r;
            PERFORM admin_log(NULL, 'request_cancelled', r.product, r.id::text, NULL, jsonb_build_object('status', 'cancelled'), NULL);
        END IF;
        RETURN NEXT r;
    END LOOP;
END $$;

-- Backend takes approved requests one at a time to run them.
CREATE OR REPLACE FUNCTION admin_claim_approved() RETURNS SETOF admin_approval_requests
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE r admin_approval_requests;
BEGIN
    FOR r IN SELECT * FROM admin_approval_requests WHERE status IN ('approved','auto_approved') ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 20 LOOP
        UPDATE admin_approval_requests SET status = 'running' WHERE id = r.id RETURNING * INTO r;
        RETURN NEXT r;
    END LOOP;
END $$;

CREATE OR REPLACE FUNCTION admin_finish_request(p_id BIGINT, p_ok BOOLEAN, p_result JSONB) RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE r admin_approval_requests;
BEGIN
    UPDATE admin_approval_requests SET status = CASE WHEN p_ok THEN 'executed' ELSE 'failed' END, executed_at = now(), result = p_result
     WHERE id = p_id AND status = 'running' RETURNING * INTO r;
    IF FOUND THEN PERFORM admin_log(NULL, CASE WHEN p_ok THEN 'request_executed' ELSE 'request_failed' END, r.product, p_id::text, NULL, NULL, p_result); END IF;
END $$;

CREATE OR REPLACE FUNCTION admin_developer_review(p_actor BIGINT, p_submission BIGINT, p_decision TEXT, p_note TEXT) RETURNS JSONB
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    IF NOT admin_has_permission(p_actor, 'developers:submissions:review') THEN RETURN jsonb_build_object('ok', false, 'error', 'permission_denied'); END IF;
    IF p_decision NOT IN ('recommend_approve','recommend_reject','request_changes','note') THEN RETURN jsonb_build_object('ok', false, 'error', 'invalid'); END IF;
    IF NOT EXISTS (SELECT 1 FROM developer_submissions WHERE id = p_submission) THEN RETURN jsonb_build_object('ok', false, 'error', 'not_found'); END IF;
    INSERT INTO developer_reviews (submission_id, reviewer, decision, note) VALUES (p_submission, p_actor, p_decision, p_note);
    PERFORM admin_log(p_actor, 'developer_' || p_decision, 'developers', p_submission::text, NULL, NULL, jsonb_build_object('note', p_note));
    RETURN jsonb_build_object('ok', true);
END $$;

-- ---------- lock everything to the backend ----------
DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['admin_products','admin_permissions','admin_roles','admin_role_permissions','admin_user_roles','admin_user_access',
        'admin_appointments','admin_audit_log','admin_action_types','admin_approval_requests','developer_reviews'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('REVOKE ALL ON %I FROM anon, authenticated', t);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO service_role', t);
    END LOOP;
END $$;
REVOKE UPDATE, DELETE, TRUNCATE ON admin_audit_log FROM service_role;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO service_role;
DO $$
DECLARE f TEXT;
BEGIN
    FOREACH f IN ARRAY ARRAY['admin_is_owner(bigint)','admin_has_permission(bigint,text)','admin_access_level(bigint,text)','admin_my_permissions(bigint)',
        'admin_log(bigint,text,text,text,jsonb,jsonb,jsonb)','admin_sync_exchange_permissions()','admin_grant_role(bigint,bigint,text)',
        'admin_revoke_role(bigint,bigint,text)','admin_set_access(bigint,bigint,text,text)','admin_bootstrap_owner(bigint)',
        'admin_submit_request(bigint,text,jsonb)','_admin_apply_developer(admin_approval_requests,bigint,text)','admin_decide_request(bigint,bigint,boolean,text)',
        'admin_auto_approve_due()','admin_claim_approved()','admin_finish_request(bigint,boolean,jsonb)','admin_developer_review(bigint,bigint,text,text)'] LOOP
        EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC, anon, authenticated', f);
        EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO service_role', f);
    END LOOP;
END $$;

-- ---------- move today's admins and exchange rights across ----------
DO $$
BEGIN
    IF to_regclass('public.admin_agents') IS NOT NULL THEN
        BEGIN
            INSERT INTO admin_user_roles (user_id, role_id, granted_by)
            SELECT a.user_id::text::bigint, 'legacy_admin', NULL FROM admin_agents a WHERE a.is_active
            ON CONFLICT DO NOTHING;
        EXCEPTION WHEN invalid_text_representation THEN
            RAISE NOTICE 'admin_agents.user_id is not numeric here; legacy admins not copied';
        END;
    END IF;
    IF to_regclass('public.xera_exchange_permissions') IS NOT NULL THEN
        INSERT INTO admin_user_roles (user_id, role_id) SELECT admin_id, 'xera_exchange_admin' FROM xera_exchange_permissions WHERE permission = 'manage' ON CONFLICT DO NOTHING;
        INSERT INTO admin_user_roles (user_id, role_id) SELECT admin_id, 'xera_treasury_admin' FROM xera_exchange_permissions WHERE permission = 'treasury' ON CONFLICT DO NOTHING;
    END IF;
END $$;
COMMIT;
-- Afterwards, once: SELECT admin_bootstrap_owner(<your user id>);
-- The exchange keeps reading xera_exchange_permissions, which is now rebuilt from the central tables after every change.
-- Legacy admins keep the xera:exchange:manage right only if they held it: legacy_admin does not include it (not an exchange role).
