#!/bin/bash
# Run browser suites natively against an isolated e2e server (tests/e2e/README.md), then stop it:
#   tools/lab/e2e_suites.sh [--wheel] [suite...]      e.g. tools/lab/e2e_suites.sh --wheel m3 m5
# Suites default to all of them. --wheel serves the unpacked release (~/netbox-planning-dev/site). The NBP_E2E_*
# variables select the instance (database, port, state, Redis pair); NBP_PW_PYTHON the Playwright interpreter
# (default ~/pw/bin/python). Output in $NBP_E2E_OUT (default ~/netbox-planning-dev/e2e-out). Exit 0 only when every
# suite passed and `e2e.sh stop` found no connections left.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
lab_require_netbox_lab
if [[ ${1:-} == --wheel ]]; then export NBP_PKG=$LAB_DEV/site; shift; fi
suites=("$@")
[[ ${#suites[@]} -gt 0 ]] || suites=(m1 calendar maintenance m2 m3 m5 m6 m7 mail rc2)
py=${NBP_PW_PYTHON:-$HOME/pw/bin/python}
export PYTHONUTF8=1 NBP_E2E_OUT=${NBP_E2E_OUT:-$LAB_DEV/e2e-out}
mkdir -p "$NBP_E2E_OUT"
e2e=$LAB_REPO/tests/e2e/e2e.sh
bash "$e2e" start
trap 'bash "$e2e" stop || failed+=(stop)' EXIT
failed=()
for s in "${suites[@]}"; do
  s=${s#e2e_}; s=${s%.py}
  start=$(date +%s)
  if "$py" "$LAB_REPO/tests/e2e/e2e_$s.py" > "$NBP_E2E_OUT/e2e_$s.log" 2>&1; then rc=0; else rc=$?; failed+=("$s"); fi
  echo "=== e2e_$s exit $rc $(( $(date +%s) - start ))s: $(grep -E 'passed;' "$NBP_E2E_OUT/e2e_$s.log" | tail -1)"
  grep -E '^FAIL|WaitTimeout|Error:' "$NBP_E2E_OUT/e2e_$s.log" | head -5 || true
done
trap - EXIT
bash "$e2e" stop || failed+=(stop)
[[ ${#failed[@]} -eq 0 ]] || { echo "E2E FAILED: ${failed[*]}"; exit 1; }
echo "E2E OK: ${suites[*]}"
