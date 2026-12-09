#!/bin/bash
# Pre-deployment check and recoverable backup of the LIVE NetBox-Lab install. Read-only towards NetBox.
#   tools/lab/backup.sh <installed commit> <label>      e.g. tools/lab/backup.sh 3b28b72 pre-upgrade-m6
# Refuses unless the installed plugin files match the release wheel of <installed commit> (RECORD hashes). Then:
# pg_dump (custom format) and globals, configuration and service files, a rollback copy of the installed plugin and
# its wheel, pip freeze, migrations, row counts of every model, RESTORE.md, SHA256SUMS (verified) and a restore test
# into a throwaway database (tools/lab/restore_test.sh). Prints BACKUP_DIR <path> last.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
lab_require_netbox_lab
installed=${1:?installed commit}
label=${2:?backup label}
wheel=$(ls "$(lab_release_dir "$installed")"/*.whl)
echo "installed wheel: $wheel ($(sha256sum "$wheel" | cut -c1-16)…)"
"$NB/venv/bin/python" - "$wheel" <<'P'
import base64, csv, glob, hashlib, io, pathlib, sys, zipfile
site = pathlib.Path(glob.glob("/opt/netbox/venv/lib/python3*/site-packages")[0])
z = zipfile.ZipFile(sys.argv[1])
record = next(n for n in z.namelist() if n.endswith("RECORD"))
bad = []
for path, digest, _ in csv.reader(io.StringIO(z.read(record).decode())):
    if not digest or path.endswith(".pyc"):
        continue
    algo, value = digest.split("=", 1)
    target = site / path
    got = base64.urlsafe_b64encode(hashlib.new(algo, target.read_bytes()).digest()).rstrip(b"=").decode() if target.exists() else None
    if got != value:
        bad.append(path)
print("installed files match the wheel:", not bad, f"({len(bad)} differ)")
sys.exit(1 if bad else 0)
P
echo "== services: $(systemctl is-active netbox netbox-rq nginx redis-server postgresql@18-main | tr '\n' ' ')"
"$NB/venv/bin/pip" show netbox-planning netbox-vulnerabilities 2>/dev/null | grep -E '^(Name|Version)'

ts=$(date -u +%Y%m%dT%H%M%SZ)
bk=$LAB_BACKUPS/$ts-$label
umask 077
mkdir -p "$bk"
chmod 700 "$LAB_BACKUPS" "$bk"
echo "== database dump"
sudo -n -u postgres pg_dump -Fc netbox > "$bk/netbox.pgdump"
sudo -n -u postgres pg_dumpall --globals-only > "$bk/globals.sql"
echo "tables with data: $(pg_restore --list "$bk/netbox.pgdump" | grep -c ' TABLE DATA ')"
echo "== configuration and service files"
mkdir -p "$bk/config"
sudo -n cp -p "$NB/netbox/netbox/configuration.py" "$bk/config/"
for f in "$NB/gunicorn.py" /etc/systemd/system/netbox.service /etc/systemd/system/netbox-rq.service; do
  [[ -f $f ]] && sudo -n cp -p "$f" "$bk/config/"
done
sudo -n cp -rp /etc/nginx/sites-enabled "$bk/config/nginx-sites-enabled" 2>/dev/null || true
sudo -n chown -R "$(id -un)" "$bk/config"
chmod -R go-rwx "$bk/config"
echo "== installed plugin (rollback copy)"
site=$(ls -d "$NB"/venv/lib/python3*/site-packages)
# The glob is expanded inside the site-packages directory (tar -C does not expand it; the shell would use the cwd).
distinfo=$(cd "$site" && ls -d netbox_planning-*.dist-info)
tar -C "$site" -czf "$bk/netbox_planning-installed.tgz" netbox_planning $distinfo
cp -p "$wheel" "$bk/installed-wheel.whl"
echo "== package, migration and count records"
"$NB/venv/bin/pip" freeze > "$bk/pip-freeze.txt"
"${LIVE_MANAGE[@]}" showmigrations > "$bk/showmigrations.txt" 2>&1
"${LIVE_MANAGE[@]}" showmigrations netbox_planning netbox_vulnerabilities > "$bk/showmigrations-plugins.txt" 2>&1
"${LIVE_MANAGE[@]}" shell < "$LAB_REPO/tools/lab/live_counts.py" 2>/dev/null | sed -n 's/^COUNTS //p' > "$bk/counts.json"
python3 -c "import json, sys; print('models counted:', len(json.load(open(sys.argv[1]))))" "$bk/counts.json"
cat > "$bk/RESTORE.md" <<R
# Roll back netbox-planning (NetBox-Lab, backup taken $ts)

Scope: netbox-planning only. The installation is shared with other plugins and their deployments: never install
packages from pip-freeze.txt, never copy config/configuration.py over the live file, never run a plain collectstatic
(other plugins' static files), never restore the whole database without the agreement of the other plugins' owners.

0. Coordinate (docs/development.md, "Shared NetBox-Lab"), then compare with this backup:
   diff <(grep -v -i '^netbox[-_]planning' pip-freeze.txt) <($NB/venv/bin/pip freeze | grep -v -i '^netbox[-_]planning')
   (differences = other deployments since this backup: steps 1-4 stay valid, step 5 is not allowed)
1. Schema: if the installed netbox-planning has newer migrations than showmigrations-plugins.txt lists, run with
   the installed (newer) package first:  sudo -u netbox $NB/venv/bin/python $NB/netbox/manage.py migrate netbox_planning <last migration listed>
2. Plugin code only: $NB/venv/bin/pip install --no-deps --no-index --force-reinstall installed-wheel.whl
   (or: tar -C $site -xzf netbox_planning-installed.tgz after removing $site/netbox_planning*)
3. Static files of netbox-planning only:
   sudo -u netbox rsync -r --checksum --delete --exclude='.*' $site/netbox_planning/static/netbox_planning/ $NB/netbox/static/netbox_planning/
4. Restart netbox and every active NetBox RQ worker:
   sudo systemctl restart netbox \$(systemctl list-units --type=service --state=active --no-legend 'netbox-rq*' | awk '{print \$1}')
   then tools/lab/verify_live.sh $bk
5. Last resort, whole database (rewinds every app and plugin, also other plugins' data): only when step 0 shows no
   difference and the owners agree. Stop netbox and all netbox-rq* workers, then
   sudo -u postgres dropdb netbox && sudo -u postgres createdb -O netbox netbox
   sudo -u postgres pg_restore -d netbox --no-owner --role=netbox netbox.pgdump
   Configuration: compare config/configuration.py with the live file; restore only netbox_planning's PLUGINS and
   PLUGINS_CONFIG entries.
R
(cd "$bk" && sha256sum netbox.pgdump globals.sql netbox_planning-installed.tgz installed-wheel.whl pip-freeze.txt \
  counts.json showmigrations.txt > SHA256SUMS && sha256sum -c --quiet SHA256SUMS && echo "checksums verified")
bash "$LAB_REPO/tools/lab/restore_test.sh" "$bk"
echo "BACKUP_DIR $bk"
