#!/usr/bin/env bash
# DISPOSABLE database for python/tests/test_exchange_sql.py. NEVER point at a real project.
set -euo pipefail
DB="${1:-xera_exchange_test}"
HERE="$(cd "$(dirname "$0")" && pwd)"
bash "$HERE/setup_xera_test_db.sh" "$DB"
for f in 20261116_xera_p2p_v1 20261118_xera_p2p_fee_flags_v2 20261118_xera_p2p_verified_fee_v3 \
         20261119_xera_p2p_autolock_v4 20261124_xera_name_change_v1 20261125_xera_account_deletion_v1 \
         20261222_xera_exchange_v1 20261223_xera_exchange_engine_admin_v1 20261224_developer_waitlist_v1 20261225_central_admin_v1 20261226_admin_roles_split_v1 20261228_defensecore_v1 20261229_defensecore_all_admins_v1; do
  # the real admin_agents table pre-dates these migrations; stand in for it here
  psql -q -d "$DB" -c "CREATE TABLE IF NOT EXISTS admin_agents (user_id BIGINT PRIMARY KEY, display_name TEXT, is_active BOOLEAN DEFAULT true)" >/dev/null
  echo "applying $f"
  psql -v ON_ERROR_STOP=1 -q -d "$DB" -f "$HERE/../migrations/$f.sql" >/dev/null
done
