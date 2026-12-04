#!/bin/bash
# Run Django test labels in NetBox-Lab from this checkout (the main tree or an agent's git worktree):
#
#   tools/lab_test.sh <slot> <label>...      e.g. tools/lab_test.sh backend tests.test_m3_kanban
#
# Each slot (lead, backend, frontend, integration, qa) has its own isolated test database (owned by the dedicated
# role netbox_planning_test, never the live database) and its own Redis database pair, so parallel agents never
# share mutable state. At most two runs execute at once (a global semaphore); the role's CONNECTION LIMIT (24) is
# the hard cap for all of them together. Every run goes through tools/db_budget.sh: preflight, a watch of the
# server and of the live NetBox, and a check that all connections closed.
# Exit status: 0 only if tests ran and passed; 1 on failures; 5 if the labels matched no tests (tools/run_tests.py).
# Needs ~/netbox-planning-dev/conf/planning_test_configuration.py (docs/development.md) and `sudo -n -u postgres`.
set -euo pipefail
slot=${1:?slot: lead|backend|frontend|integration|qa}; shift
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
DEV=$HOME/netbox-planning-dev
case $slot in
  lead) db=test_netbox_planning; redis=4 ;;
  backend) db=test_nbp_backend; redis=2 ;;
  integration) db=test_nbp_integration; redis=6 ;;
  qa) db=test_nbp_qa; redis=8 ;;
  frontend) db=test_nbp_frontend; redis=10 ;;
  *) echo "lab_test: unknown slot '$slot'" >&2; exit 2 ;;
esac
if [[ -z $(sudo -n -u postgres psql -XAtc "select 1 from pg_database where datname = '$db'") ]]; then
  # A new slot starts from the lead's migrated test database (no connections may be open to it while copying).
  sudo -n -u postgres createdb -T test_netbox_planning -O netbox_planning_test "$db"
  echo "lab_test: created $db from test_netbox_planning"
fi
export NBP_TEST_DB=$db NBP_TEST_REDIS=$redis DB_BUDGET_DB=$db
export DJANGO_SETTINGS_MODULE=netbox.settings NETBOX_CONFIGURATION=planning_test_configuration
# NBP_PKG=<dir> tests an unpacked wheel (tools/lab/release.sh puts it in ~/netbox-planning-dev/site) with this
# checkout's tests; django.setup() imports the plugin from NBP_PKG before the checkout joins sys.path.
export PYTHONPATH=$DEV/conf:${NBP_PKG:-$REPO}:/opt/netbox/netbox

# Global semaphore: two slots. Waits (polling) until one is free.
announced=
while true; do
  for n in 1 2; do
    exec 9>"/tmp/nbp-unit-slot-$n.lock"
    if flock -n 9; then break 2; fi
    exec 9>&-
  done
  [[ -n $announced ]] || { echo "lab_test: two runs in progress; waiting for a slot"; announced=1; }
  sleep 5
done

cd /opt/netbox/netbox
bash "$REPO/tools/db_budget.sh" run netbox_planning_test -- /opt/netbox/venv/bin/python -W ignore::DeprecationWarning -c '
import sys, django
django.setup()
import netbox_planning
print("lab_test: plugin from", netbox_planning.__path__[0], flush=True)
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[1] + "/tools")
from run_tests import run
sys.exit(run(sys.argv[2:], sys.argv[1], keepdb=True))
' "$REPO" "$@"
