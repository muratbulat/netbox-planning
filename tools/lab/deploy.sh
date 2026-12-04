#!/bin/bash
# Deploy a verified release to the LIVE NetBox-Lab install (the lead only, after tools/lab/backup.sh):
#   tools/lab/deploy.sh <commit> <backup dir>
# Refuses unless: the commit is on main; the release was built from it (COMMIT) and its SHA256SUMS verify; the backup
# holds a dump and its SHA256SUMS verify. Then: pip install --no-deps --no-index (pip freeze compared with the backup:
# only netbox-planning may change), migrate, collectstatic, restart netbox and netbox-rq only, checks, and removal of
# NetBox's cached OpenAPI schema (new endpoints). Run tools/lab/verify_live.sh <backup dir> afterwards.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
lab_require_netbox_lab
commit=$(git -C "$LAB_REPO" rev-parse --verify "${1:?commit}^{commit}")
bk=${2:?backup dir}
rel=$(lab_release_dir "$commit")
git -C "$LAB_REPO" merge-base --is-ancestor "$commit" main || { echo "refusing: $commit is not on main"; exit 1; }
[[ $(cat "$rel/COMMIT") == "$commit" ]] || { echo "refusing: $rel was not built from $commit"; exit 1; }
(cd "$rel" && sha256sum -c --quiet SHA256SUMS) || { echo "refusing: release checksums do not verify"; exit 1; }
[[ -s $bk/netbox.pgdump ]] || { echo "refusing: no database dump in $bk"; exit 1; }
(cd "$bk" && sha256sum -c --quiet SHA256SUMS) || { echo "refusing: backup checksums do not verify"; exit 1; }
echo "release $rel and backup $bk verified"

echo "== install the wheel (no dependency changes)"
"$NB/venv/bin/pip" install -q --no-deps --no-index --force-reinstall "$rel"/*.whl
"$NB/venv/bin/pip" show netbox-planning | grep -E '^(Version|Location)'
after=$(mktemp)
"$NB/venv/bin/pip" freeze > "$after"
changed=$(diff "$bk/pip-freeze.txt" "$after" | grep -E '^[<>]' | grep -v 'netbox-planning' || true)
rm -f "$after"
[[ -z $changed ]] && echo "pip freeze: only netbox-planning changed" || { echo "WARNING: other packages changed:"; echo "$changed"; }
echo "== migrate"
"${LIVE_MANAGE[@]}" migrate --no-input 2>&1 | tail -6
echo "== collectstatic"
"${LIVE_MANAGE[@]}" collectstatic --no-input 2>&1 | tail -1
echo "== restart application services only"
sudo -n systemctl restart netbox netbox-rq
for _ in $(seq 1 30); do
  [[ $(curl -s -o /dev/null -w "%{http_code}" "$LIVE_URL/login/") == 200 ]] && break
  sleep 1
done
systemctl is-active netbox netbox-rq nginx redis-server postgresql@18-main | tr '\n' ' '; echo
echo "== checks"
"${LIVE_MANAGE[@]}" check 2>&1 | tail -1
"${LIVE_MANAGE[@]}" showmigrations netbox_planning netbox_vulnerabilities
"${LIVE_MANAGE[@]}" migrate --check > /dev/null 2>&1 && echo "no unapplied migrations" || { echo "FAIL: unapplied migrations"; exit 1; }
"${LIVE_MANAGE[@]}" makemigrations --check --dry-run netbox_planning 2>&1 | tail -1
echo "== cached OpenAPI schema"
"${LIVE_MANAGE[@]}" shell -c "
from django.core.cache import cache
print('cached schema keys removed:', cache.delete_pattern('*api_schema_*'))
" 2>&1 | grep -E 'removed|Error'
echo "DEPLOYED $commit"
