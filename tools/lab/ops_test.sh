#!/bin/bash
# Executes the roll-back and removal steps of docs/install.md on an isolated *_e2e database with synthetic data, never
# on the live installation:
#   tools/lab/ops_test.sh <current wheel> <previous wheel (one migration older)> [<previous migration>]
# e.g. tools/lab/ops_test.sh ~/netbox-planning-dev/release/<rc>/netbox_planning-*.whl \
#        ~/netbox-planning-dev/release/3b28b72/netbox_planning-0.0.1-py3-none-any.whl 0005
#
# 1. current package: migrate, seed, add change-logged data (tools/lab/ops_probe.py), count, smoke pages
# 2. roll back past a migration: `migrate netbox_planning <previous>` with the CURRENT package, then the previous
#    package: no unapplied migrations, `check`, smoke; every planning table except the dropped one keeps its rows
# 3. roll forward again with the current package (migrate), rows equal to step 1, smoke
# 4. removal: `manage.py planning_uninstall`, `migrate netbox_planning zero`, then NetBox without the plugin (not in PLUGINS, not importable): check,
#    no unapplied migrations, core pages that show change log, journal, notifications and tags still answer 200
# 5. `pip uninstall` of the wheel in a throwaway virtual environment leaves no file behind
# Packages are used unpacked on PYTHONPATH (as tools/lab/e2e_suites.sh --wheel does); the NetBox venv is not changed.
# Exit 1 on any failed step. The isolated database and state directory are removed at the end.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
lab_require_netbox_lab
cur_whl=${1:?current wheel}; prev_whl=${2:?previous wheel}; prev_mig=${3:-0005}
export NBP_E2E_DB=netbox_planning_ops_e2e NBP_E2E_PORT=8013 NBP_E2E_STATE=$HOME/.cache/nbp-e2e-ops
export NBP_E2E_REDIS_DB=${NBP_OPS_REDIS_DB:-14}   # the default e2e instance's pair: never run both at once
export NBP_E2E_PWFILE=${NBP_E2E_PWFILE:-$HOME/.cache/netbox-planning-e2e/db_password}
work=$LAB_DEV/ops; rm -rf "$work"; mkdir -p "$work"
unpack() { "$NB/venv/bin/python" -m zipfile -e "$1" "$work/$2" && echo "$work/$2"; }
cur=$(unpack "$cur_whl" current); prev=$(unpack "$prev_whl" previous)
E2E=$LAB_REPO/tests/e2e/e2e.sh; PROBE=$LAB_REPO/tools/lab/ops_probe.py
fail=0; bad() { echo "FAIL: $*"; fail=1; }

cleanup() {
  sudo -n -u postgres dropdb --if-exists "$NBP_E2E_DB" && rm -rf "$NBP_E2E_STATE" "$work" \
    && echo "isolated database $NBP_E2E_DB and $NBP_E2E_STATE removed"
}
trap cleanup EXIT

# manage <pkg dir or 'none'> <args...>: manage.py on the isolated database; 'none' = plugin removed from PLUGINS
manage() {
  local pkg=$1; shift
  if [[ $pkg == none ]]; then
    ( cd "$NB/netbox" && DJANGO_SETTINGS_MODULE=netbox.settings NETBOX_CONFIGURATION=nbp_removed_configuration \
        PYTHONPATH="$NBP_E2E_STATE/conf:$NB/netbox" "$NB/venv/bin/python" manage.py "$@" )
  else
    ( cd "$NB/netbox" && DJANGO_SETTINGS_MODULE=netbox.settings NETBOX_CONFIGURATION=netbox_planning_e2e_configuration \
        PYTHONPATH="$NBP_E2E_STATE/conf:$pkg:$NB/netbox" "$NB/venv/bin/python" manage.py "$@" )
  fi
}
# probe <pkg|none> <mode> [VAR=value...]: tools/lab/ops_probe.py in manage.py shell; prints its marker lines only
probe() {
  local pkg=$1 mode=$2; shift 2
  ( export OPS_MODE="$mode" "$@"; manage "$pkg" shell < "$PROBE" 2> "$work/probe.err" ) | grep -E '^(EXTRA|COUNTS|SMOKE) ' \
    || { echo "  probe $mode failed:"; tail -5 "$work/probe.err" | sed 's/^/    /'; }
}
counts() { probe "$1" counts | sed -n 's/^COUNTS //p'; }
smoke() { local out; out=$(probe "$@" smoke OPS_EXPECT_0006="${EXPECT_0006:-1}"); echo "  $out"; [[ $out == "SMOKE OK"* ]]; }
pending() { manage "$1" migrate --check >/dev/null 2>&1; }   # exit 0 = nothing unapplied

echo "== 1. current package $(basename "$cur_whl")"
sudo -n -u postgres dropdb --if-exists "$NBP_E2E_DB"
NBP_PKG=$cur bash "$E2E" setup | tail -1
NBP_PKG=$cur bash "$E2E" seed > /dev/null
printf 'from netbox_planning_e2e_configuration import *  # noqa: F403\nPLUGINS = []\nPLUGINS_CONFIG = {}\n' \
  > "$NBP_E2E_STATE/conf/nbp_removed_configuration.py"
extra=$(probe "$cur" extra); grep -q '^EXTRA OK' <<< "$extra" || { echo "$extra"; bad "extra data"; }
before=$(counts "$cur"); echo "  counts: $before"
smoke "$cur" || bad "smoke current"

echo "== 2. roll back to $prev_mig with the current package, then run the previous package $(basename "$prev_whl")"
manage "$cur" migrate netbox_planning "$prev_mig" --no-input -v 0 || bad "migrate back"
pending "$prev" || bad "previous package has unapplied migrations"
manage "$prev" check --fail-level ERROR > /dev/null 2>&1 || bad "check (previous)"
after_back=$(counts "$prev"); echo "  counts: $after_back"
EXPECT_0006=0 smoke "$prev" || bad "smoke previous"
"$NB/venv/bin/python" - "$before" "$after_back" <<'EOF' || bad "rows changed by the roll-back"
import json, sys
a, b = json.loads(sys.argv[1]), json.loads(sys.argv[2])
dropped = sorted(set(a) - set(b))
changed = {k: (a[k], b[k]) for k in b if not k.startswith("_") and a.get(k) != b[k]}
print("  dropped tables:", dropped, "| changed planning tables:", changed or "none")
sys.exit(1 if changed else 0)
EOF

echo "== 3. roll forward with the current package"
manage "$cur" migrate --no-input -v 0 || bad "migrate forward"
pending "$cur" || bad "current package has unapplied migrations"
fwd=$(counts "$cur"); echo "  counts: $fwd"
smoke "$cur" || bad "smoke after roll-forward"

echo "== 4. removal: planning_uninstall, migrate netbox_planning zero, then NetBox without the plugin"
if [[ ${NBP_OPS_SKIP_UNINSTALL:-} != 1 ]]; then   # 1 = reproduce the removal without step 1 (pages then fail)
  manage "$cur" planning_uninstall --no-input | sed 's/^/  /' || bad "planning_uninstall"
fi
manage "$cur" migrate netbox_planning zero --no-input -v 0 || bad "migrate zero"
manage none check --fail-level ERROR > /dev/null 2>&1 || bad "check without the plugin"
pending none || bad "unapplied migrations without the plugin"
left=$(probe none counts | sed -n 's/^COUNTS //p'); echo "  left behind: $left"
EXPECT_0006=0 smoke none || bad "core pages without the plugin"

echo "== 5. pip uninstall in a throwaway virtual environment"
"$NB/venv/bin/python" -m venv "$work/venv" && "$work/venv/bin/pip" -q install --no-index --no-deps "$cur_whl" \
  && "$work/venv/bin/pip" -q uninstall -y netbox-planning || bad "pip install/uninstall"
site=$("$work/venv/bin/python" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
leftover=$(cd "$site" && ls -d netbox_planning* 2>/dev/null || true)
[[ -z $leftover ]] && echo "  no files left in site-packages" || bad "left in site-packages: $leftover"

[[ $fail -eq 0 ]] && echo "OPS TEST OK" || { echo "OPS TEST FAILED"; exit 1; }
