-- Every admin role may read DefenseCore. Read only: nothing here lets anyone change anything.
-- Left out on purpose: owner (already has everything) and investor (sees summary totals only, not who signs in or what changed).
-- Safe to run again. Roles created later are not included automatically; the owner adds them the same way.
BEGIN;
INSERT INTO admin_role_permissions (role_id, permission_id)
SELECT r.id, 'security:events:view'
  FROM admin_roles r
 WHERE r.id NOT IN ('owner', 'investor')
ON CONFLICT DO NOTHING;
COMMIT;
