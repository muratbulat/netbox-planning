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
# Restore (NetBox-Lab, taken $ts)

1. sudo systemctl stop netbox netbox-rq
2. sudo -u postgres dropdb netbox && sudo -u postgres createdb -O netbox netbox
   sudo -u postgres pg_restore -d netbox --no-owner --role=netbox netbox.pgdump
3. Plugin code: tar -C $site -xzf netbox_planning-installed.tgz
   (or: $NB/venv/bin/pip install --no-deps --no-index --force-reinstall installed-wheel.whl)
4. Configuration: config/configuration.py -> $NB/netbox/netbox/configuration.py (root:netbox 0640)
5. sudo -u netbox $NB/venv/bin/python $NB/netbox/manage.py collectstatic --no-input
6. sudo systemctl start netbox netbox-rq
R
(cd "$bk" && sha256sum netbox.pgdump globals.sql netbox_planning-installed.tgz installed-wheel.whl pip-freeze.txt \
  counts.json showmigrations.txt > SHA256SUMS && sha256sum -c --quiet SHA256SUMS && echo "checksums verified")
bash "$LAB_REPO/tools/lab/restore_test.sh" "$bk"
echo "BACKUP_DIR $bk"
