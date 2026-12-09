#!/bin/bash
# Deploy a verified release to the LIVE NetBox-Lab install (the lead only, after tools/lab/backup.sh):
#   tools/lab/deploy.sh <commit> <backup dir>
# Refuses unless: the commit is on main; the release was built from it (COMMIT) and its SHA256SUMS verify; the backup
# holds a dump and its SHA256SUMS verify; and unless no other package or other app's migration changed since the backup
# (another deployment happened: take a new backup first). Then: pip install --no-deps --no-index (stops if anything but
# netbox-planning changed meanwhile), migrate netbox_planning, copy the netbox_planning static namespace only (never a
# plain collectstatic: other plugins' files belong to their deployments), restart netbox and its RQ workers, checks, and
# removal of NetBox's cached OpenAPI schema (new endpoints). Run tools/lab/verify_live.sh <backup dir> afterwards.
# Shared installation: coordinate with other plugin deployments (docs/development.md, "Shared NetBox-Lab").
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

echo "== preflight: no other deployment since the backup (other packages and other apps' migrations unchanged)"
others=$(diff <(grep -v -i '^netbox[-_]planning' "$bk/pip-freeze.txt") <(lab_other_packages) | grep -E '^[<>]' || true)
[[ -z $others ]] || { echo "refusing: other packages changed since the backup (take a new backup):"; echo "$others"; exit 1; }
migs=$(diff <(lab_other_migrations < "$bk/showmigrations.txt") <("${LIVE_MANAGE[@]}" showmigrations 2>&1 | lab_other_migrations) \
  | grep -E '^[<>]' || true)
[[ -z $migs ]] || { echo "refusing: other apps' migrations changed since the backup (take a new backup):"; echo "$migs"; exit 1; }
echo "unchanged"

echo "== preflight: no pending migrations of other apps (only netbox-planning may change)"
foreign=$("${LIVE_MANAGE[@]}" migrate --plan 2>&1 | grep -E '^[a-z_]+\.[0-9]{4}_' | grep -v '^netbox_planning\.' || true)
[[ -z $foreign ]] || { echo "refusing: other apps have unapplied migrations:"; echo "$foreign"; exit 1; }
echo "none"
echo "== install the wheel (no dependency changes)"
"$NB/venv/bin/pip" install -q --no-deps --no-index --force-reinstall "$rel"/*.whl
"$NB/venv/bin/pip" show netbox-planning | grep -E '^(Version|Location)'
changed=$(diff <(grep -v -i '^netbox[-_]planning' "$bk/pip-freeze.txt") <(lab_other_packages) | grep -E '^[<>]' || true)
[[ -z $changed ]] || { echo "stopping: other packages changed during this deployment (concurrent deployment?):"; \
  echo "$changed"; echo "netbox-planning is installed but nothing was restarted; coordinate, then rerun"; exit 1; }
echo "pip freeze: only netbox-planning changed"
echo "== migrate netbox_planning"
"${LIVE_MANAGE[@]}" migrate netbox_planning --no-input 2>&1 | tail -6
echo "== static files (netbox_planning namespace only)"
lab_sync_planning_static
echo "== restart application services only"
# Every active NetBox RQ worker loads the plugin (e.g. netbox-rq-extra serving the same queues): restart them too,
# or they keep running the old plugin code for planning jobs.
workers=$(systemctl list-units --type=service --state=active --no-legend 'netbox-rq*' | awk '{print $1}' | tr '\n' ' ')
echo "restarting netbox $workers"
sudo -n systemctl restart netbox $workers
for _ in $(seq 1 30); do
  [[ $(curl -s -o /dev/null -w "%{http_code}" "$LIVE_URL/login/") == 200 ]] && break
  sleep 1
done
systemctl is-active netbox $workers nginx redis-server postgresql@18-main | tr '\n' ' '; echo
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
