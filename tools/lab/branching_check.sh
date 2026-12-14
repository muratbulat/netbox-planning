#!/bin/bash
# netbox-planning next to netbox-branching on an isolated *_e2e database with synthetic data (never the live
# installation; the NetBox venv is not changed: both plugins are used unpacked on PYTHONPATH):
#   tools/lab/branching_check.sh <netbox-planning wheel> <netbox-branching wheel>
# netbox-branching is licensed for internal use within a NetBox installation (NetBox Limited Use License 1.0);
# this check runs it locally only and does not redistribute it. Its schemas are created by the e2e role, which
# owns the isolated database (no PostgreSQL privilege is changed). Checks: tools/lab/branching_probe.py.
# Exit 1 unless "BRANCHING OK". The database and state directory are removed at the end.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
lab_require_netbox_lab
nbp_whl=${1:?netbox-planning wheel}; br_whl=${2:?netbox-branching wheel}
export NBP_E2E_DB=netbox_planning_br_e2e NBP_E2E_PORT=8014 NBP_E2E_STATE=$HOME/.cache/nbp-e2e-br
export NBP_E2E_REDIS_DB=${NBP_BR_REDIS_DB:-14}   # the default e2e instance's pair: never run both at once
export NBP_E2E_PWFILE=${NBP_E2E_PWFILE:-$HOME/.cache/netbox-planning-e2e/db_password}
work=$LAB_DEV/branching-check; rm -rf "$work"; mkdir -p "$work"
"$NB/venv/bin/python" -m zipfile -e "$nbp_whl" "$work/planning"
"$NB/venv/bin/python" -m zipfile -e "$br_whl" "$work/branching"
cleanup() { sudo -n -u postgres dropdb --if-exists "$NBP_E2E_DB" && rm -rf "$NBP_E2E_STATE" "$work" && echo "removed $NBP_E2E_DB"; }
trap cleanup EXIT

sudo -n -u postgres dropdb --if-exists "$NBP_E2E_DB"
NBP_PKG=$work/planning bash "$LAB_REPO/tests/e2e/e2e.sh" setup | tail -1
cat > "$NBP_E2E_STATE/conf/nbp_branching_configuration.py" <<'CONF'
from netbox_branching.utilities import DynamicSchemaDict
import netbox_planning_e2e_configuration as _e2e
from netbox_planning_e2e_configuration import *  # noqa: F403

globals().pop("DATABASE", None)
DATABASES = DynamicSchemaDict({"default": getattr(_e2e, "DATABASES", {}).get("default") or _e2e.DATABASE})
DATABASE_ROUTERS = ["netbox_branching.database.BranchAwareRouter"]
PLUGINS = ["netbox_planning", "netbox_branching"]
CONF
manage() {
  ( cd "$NB/netbox" && DJANGO_SETTINGS_MODULE=netbox.settings NETBOX_CONFIGURATION=nbp_branching_configuration \
      PYTHONPATH="$NBP_E2E_STATE/conf:$work/planning:$work/branching:$NB/netbox" "$NB/venv/bin/python" manage.py "$@" )
}
manage migrate --no-input -v 0
manage check --fail-level ERROR > /dev/null
NBP_E2E_SEED_DIR=$LAB_REPO/tests/e2e manage shell < "$LAB_REPO/tests/e2e/seed.py" 2>/dev/null | grep -c '^SEED ' > /dev/null
manage shell < "$LAB_REPO/tools/lab/branching_probe.py" 2> "$work/probe.err" | tee "$work/probe.out" | grep -E '^(CHECK|BRANCHING) '
grep -q '^BRANCHING OK' "$work/probe.out" || { tail -15 "$work/probe.err"; exit 1; }
