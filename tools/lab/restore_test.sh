#!/bin/bash
# Restore a backup's database dump into a throwaway database, compare every table's row count with the live
# database, then drop it:   tools/lab/restore_test.sh <backup dir>      Exit 1 if pg_restore fails or a count differs.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
lab_require_netbox_lab
bk=${1:?backup dir}
psql_() { sudo -n -u postgres psql -XAt "$@"; }
for db in $(psql_ -c "select datname from pg_database where datname like 'netbox_restorecheck_%'"); do
  sudo -n -u postgres dropdb "$db" && echo "dropped leftover $db"
done
chk=netbox_restorecheck_$$
trap 'sudo -n -u postgres dropdb --if-exists "$chk"; echo "restore test database dropped"' EXIT
sudo -n -u postgres createdb "$chk"
sudo -n -u postgres pg_restore -d "$chk" --no-owner --exit-on-error < "$bk/netbox.pgdump"
echo "pg_restore: OK"
diffs=0
tables=$(psql_ -d netbox -c "select tablename from pg_tables where schemaname='public' order by 1")
for t in $tables; do
  a=$(psql_ -d "$chk" -c "select count(*) from \"$t\"")
  b=$(psql_ -d netbox -c "select count(*) from \"$t\"")
  [[ $a == "$b" ]] || { echo "  DIFF $t restored=$a live=$b"; diffs=$((diffs + 1)); }
done
echo "tables compared: $(wc -w <<< "$tables"), differing: $diffs"
[[ $diffs -eq 0 ]] || exit 1
