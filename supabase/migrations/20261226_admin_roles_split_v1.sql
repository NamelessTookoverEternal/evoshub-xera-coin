-- PhasePage admin edits only PhasePage, DashXERA admin edits only DashXERA, both view the rest.
-- The owner assigns roles by username from the admin portal. Safe to run again.
BEGIN;
UPDATE admin_roles SET name = 'Admin (PhasePage)', description = 'Edits PhasePage only; views the other dashboards'
 WHERE id = 'legacy_admin';
INSERT INTO admin_roles (id, name, description) VALUES
 ('dashxera_admin', 'DashXERA admin', 'Edits DashXERA only; views the other dashboards') ON CONFLICT DO NOTHING;

DELETE FROM admin_role_permissions WHERE role_id IN ('legacy_admin', 'dashxera_admin');
INSERT INTO admin_role_permissions (role_id, permission_id)
SELECT r.role_id, p.id
  FROM (VALUES ('legacy_admin', 'hub_admin'), ('dashxera_admin', 'evosdata')) AS r(role_id, own)
  JOIN admin_permissions p
    ON (p.product = r.own AND NOT p.critical)
    OR (p.kind = 'view' AND NOT p.critical AND p.product NOT IN ('central', 'reports'))
    OR p.id IN ('admin:dashboard:view', 'admin:approvals:view');

CREATE OR REPLACE FUNCTION admin_assign(p_actor BIGINT, p_username TEXT, p_role TEXT) RETURNS JSONB
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v_id BIGINT; v_name TEXT; v_count INTEGER; v_old JSONB;
BEGIN
    IF NOT admin_is_owner(p_actor) THEN RETURN jsonb_build_object('ok', false, 'error', 'permission_denied'); END IF;
    IF p_role = 'owner' OR (p_role <> 'none' AND NOT EXISTS (SELECT 1 FROM admin_roles WHERE id = p_role)) THEN
        RETURN jsonb_build_object('ok', false, 'error', 'invalid_role'); END IF;
    SELECT count(*), min(id), min(username) INTO v_count, v_id, v_name FROM users WHERE lower(username) = lower(trim(p_username));
    IF v_count <> 1 THEN RETURN jsonb_build_object('ok', false, 'error', 'not_found'); END IF;
    IF v_id = p_actor OR admin_is_owner(v_id) THEN RETURN jsonb_build_object('ok', false, 'error', 'self_grant'); END IF;

    SELECT jsonb_build_object('roles', COALESCE((SELECT jsonb_agg(role_id) FROM admin_user_roles WHERE user_id = v_id AND revoked_at IS NULL), '[]'::jsonb),
                              'access', COALESCE((SELECT jsonb_object_agg(product, level) FROM admin_user_access WHERE user_id = v_id), '{}'::jsonb))
      INTO v_old;
    -- One role at a time: the new one replaces every earlier role and per-area access.
    UPDATE admin_user_roles SET revoked_at = now(), revoked_by = p_actor WHERE user_id = v_id AND revoked_at IS NULL;
    DELETE FROM admin_user_access WHERE user_id = v_id;
    IF p_role = 'none' THEN
        UPDATE admin_agents SET is_active = false WHERE user_id = v_id;
    ELSE
        INSERT INTO admin_agents (user_id, display_name, is_active) VALUES (v_id, v_name, true)
        ON CONFLICT (user_id) DO UPDATE SET is_active = true;
        INSERT INTO admin_user_roles (user_id, role_id, granted_by) VALUES (v_id, p_role, p_actor);
    END IF;
    PERFORM admin_log(p_actor, 'role_assigned', 'central', v_id::text, v_old, jsonb_build_object('role', p_role), NULL);
    PERFORM admin_sync_exchange_permissions();
    RETURN jsonb_build_object('ok', true, 'user_id', v_id, 'username', v_name, 'role', p_role);
END $$;

-- Totals only: no names, emails or balances of individuals.
CREATE OR REPLACE FUNCTION admin_summary() RETURNS JSONB
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT jsonb_build_object(
        'users', (SELECT count(*) FROM users),
        'xera_wallets', (SELECT count(*) FROM xera_wallets),
        'developer_submissions', (SELECT count(*) FROM developer_submissions),
        'approved_developer_projects', (SELECT count(*) FROM developer_submissions WHERE status = 'approved'),
        'live_exchange_trades', (SELECT count(*) FROM xera_exchange_trades WHERE mode = 'live' AND status = 'COMPLETED'))
$$;
REVOKE ALL ON FUNCTION admin_assign(bigint,text,text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION admin_summary() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION admin_assign(bigint,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION admin_summary() TO service_role;
SELECT admin_sync_exchange_permissions();
COMMIT;
