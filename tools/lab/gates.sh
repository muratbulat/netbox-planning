#!/bin/bash
# Acceptance gates on the lead slot: makemigrations --check, OpenAPI (spectacular --validate --fail-on-warn) and the
# full unit suite, for the checkout (`source`) or the unpacked release wheel (`wheel`, from tools/lab/release.sh).
#   tools/lab/gates.sh source|wheel        NBP_SKIP_TESTS=1 runs only the migration and schema checks.
# Exit 0 only when every gate passed ("GATES OK"); otherwise "GATES FAILED: <names>" and exit 1.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
lab_require_netbox_lab
mode=${1:?source|wheel}
case $mode in source) pkg=$LAB_REPO ;; wheel) pkg=$LAB_DEV/site ;; *) echo "gates: source|wheel" >&2; exit 2 ;; esac
failed=()
export DJANGO_SETTINGS_MODULE=netbox.settings NETBOX_CONFIGURATION=planning_test_configuration
export NBP_TEST_DB=test_netbox_planning NBP_TEST_REDIS=4 DB_BUDGET_DB=test_netbox_planning
schema_checks() {
  cd "$NB/netbox"
  local py=$NB/venv/bin/python rc=0
  echo "== plugin from $(PYTHONPATH=$LAB_DEV/conf:$pkg:$NB/netbox $py -c 'import netbox_planning; print(netbox_planning.__path__[0])')"
  export PYTHONPATH=$LAB_DEV/conf:$pkg:$NB/netbox
  echo "== makemigrations --check"; $py manage.py makemigrations netbox_planning --check --dry-run || rc=1
  echo "== migrate the test database"; $py manage.py migrate --no-input -v 0 || rc=1
  echo "== spectacular --validate --fail-on-warn"
  $py manage.py spectacular --validate --fail-on-warn --file /dev/null || rc=1
  return $rc
}
export -f schema_checks
export LAB_DEV NB pkg
bash "$LAB_REPO/tools/db_budget.sh" run netbox_planning_test -- bash -c schema_checks || failed+=(schema)
if [[ -z ${NBP_SKIP_TESTS:-} ]]; then
  echo "== full unit suite ($mode)"
  if [[ $mode == wheel ]]; then NBP_PKG=$pkg bash "$LAB_REPO/tools/lab_test.sh" lead tests || failed+=(tests)
  else bash "$LAB_REPO/tools/lab_test.sh" lead tests || failed+=(tests); fi
fi
[[ ${#failed[@]} -eq 0 ]] || { echo "GATES FAILED: ${failed[*]}"; exit 1; }
echo "GATES OK"
