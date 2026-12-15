#!/bin/bash
# Run native Playwright suites against the isolated test server.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
suites=("$@")
for suite in "${suites[@]}"; do
  [[ $suite =~ ^(e2e_)?(m1|calendar|maintenance|m2|m3|m5|m6|m7|mail|rc2)(\.py)?$ ]] || { echo "Unknown suite: $suite" >&2; exit 2; }
done
[[ ${#suites[@]} -gt 0 ]] || suites=(m1 calendar maintenance m2 m3 m5 m6 m7 mail rc2)
py=${NBP_PW_PYTHON:-$HOME/pw/bin/python}
export PYTHONUTF8=1 NBP_E2E_OUT=${NBP_E2E_OUT:-$here/output}
mkdir -p "$NBP_E2E_OUT"
e2e=$here/e2e.sh
bash "$e2e" start
trap 'bash "$e2e" stop || failed+=(stop)' EXIT
failed=()
for s in "${suites[@]}"; do
  s=${s#e2e_}; s=${s%.py}
  start=$(date +%s)
  if "$py" "$here/e2e_$s.py" > "$NBP_E2E_OUT/e2e_$s.log" 2>&1; then rc=0; else rc=$?; failed+=("$s"); fi
  echo "=== e2e_$s exit $rc $(( $(date +%s) - start ))s: $(grep -E 'passed;' "$NBP_E2E_OUT/e2e_$s.log" | tail -1)"
  grep -E '^FAIL|WaitTimeout|Error:' "$NBP_E2E_OUT/e2e_$s.log" | head -5 || true
done
trap - EXIT
bash "$e2e" stop || failed+=(stop)
[[ ${#failed[@]} -eq 0 ]] || { echo "E2E FAILED: ${failed[*]}"; exit 1; }
echo "E2E OK: ${suites[*]}"
