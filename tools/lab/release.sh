#!/bin/bash
# Build the release from exactly one commit and verify it:
#   tools/lab/release.sh <commit>
# git archive <commit> -> wheel + sdist in ~/netbox-planning-dev/release/<commit>/ (with COMMIT and SHA256SUMS);
# versions and package contents (tools/verify_release.py), twine check --strict, no tests/ in the wheel, no
# external URLs in templates/JS/CSS, the wheel unpacked to ~/netbox-planning-dev/site (for `gates.sh wheel` and
# `e2e_suites.sh --wheel`), and an offline install into a fresh venv checked from /tmp in isolated mode.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
lab_require_netbox_lab
commit=$(git -C "$LAB_REPO" rev-parse --verify "${1:?commit}^{commit}")
out=$(lab_release_dir "$commit")
src=$(mktemp -d)
venv=$(mktemp -d)
trap 'rm -rf "$src" "$venv"' EXIT
git -C "$LAB_REPO" archive "$commit" | tar -x -C "$src"
rm -rf "$out" && mkdir -p "$out"
(cd "$src" && "$LAB_DEV/buildenv/bin/python" -m build -q --outdir "$out" . 2>&1 | tail -1)
cd "$out"
"$LAB_DEV/buildenv/bin/python" "$src/tools/verify_release.py" versions
"$LAB_DEV/buildenv/bin/python" "$src/tools/verify_release.py" package ./*.whl ./*.tar.gz
"$LAB_DEV/buildenv/bin/python" -m twine check --strict ./*.whl ./*.tar.gz
echo "$commit" > COMMIT
sha256sum ./*.whl ./*.tar.gz | tee SHA256SUMS
[[ $(unzip -l ./*.whl | grep -c ' tests/' || true) -eq 0 ]] || { echo "FAIL: the wheel contains tests/"; exit 1; }
rm -rf "$LAB_DEV/site" && mkdir -p "$LAB_DEV/site" && unzip -q ./*.whl -d "$LAB_DEV/site"
urls=$(grep -rEho "https?://[a-zA-Z0-9.-]+" "$LAB_DEV/site/netbox_planning/templates" \
  "$LAB_DEV/site/netbox_planning/static/netbox_planning/js" "$LAB_DEV/site/netbox_planning/static/netbox_planning/css" \
  | sort -u || true)
[[ -z $urls ]] || { echo "FAIL: external URLs in templates/JS/CSS (air-gapped operation):"; echo "$urls"; exit 1; }
echo "no external URLs in templates/JS/CSS"
python3 -m venv "$venv/v"
"$venv/v/bin/pip" install -q --no-index --no-deps "$out"/*.whl
pkgdir=$(cd /tmp && "$venv/v/bin/python" -I -c "import importlib.util as u, os; print(os.path.dirname(u.find_spec('netbox_planning').origin))")
[[ $pkgdir == "$venv"/* ]] || { echo "FAIL: offline install not isolated ($pkgdir)"; exit 1; }
for f in static/netbox_planning/vendor/sortablejs/Sortable.min.js static/netbox_planning/js/board.js \
  static/netbox_planning/js/drawer.js templates/netbox_planning/board_kanban.html locale/tr/LC_MESSAGES/django.mo; do
  [[ -f $pkgdir/$f ]] || { echo "FAIL: offline install misses $f"; exit 1; }
done
echo "offline install ok (isolated venv)"
echo "RELEASE OK $out"
