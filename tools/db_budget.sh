#!/usr/bin/env bash
# PostgreSQL connection budget for test runs that share a server with a live NetBox (tests/e2e/README.md).
#
#   db_budget.sh provision <role> <limit> <database> <password-file>
#       Create (or re-limit) a dedicated LOGIN role: no superuser, createdb, createrole or replication, with
#       CONNECTION LIMIT <limit>, and a database owned by it. The password is random, written to <password-file>
#       (mode 0600, never printed) and sent to the server only as a SCRAM-SHA-256 verifier. Other roles are not
#       touched.
#   db_budget.sh preflight <role> [margin]
#       Refuse (exit 1) unless the server has room for the role's whole connection limit plus <margin> (default 20)
#       free slots, and the role has no connections left over from an earlier run.
#   db_budget.sh wait-closed <role> [seconds]
#       Wait until the role has no connections (default 20 s). Exit 1, listing them, if some remain.
#   db_budget.sh watch <role> <logfile> [live-url]
#       Sample every DB_BUDGET_INTERVAL seconds (default 2) until killed: client connections in total and of the role, and the live NetBox's
#       response (HTTP code and time of an unauthenticated GET of its login page, which writes nothing).
#   db_budget.sh run <role> -- <command...>
#       preflight, then the command with a watch running, then wait-closed and the summary; exits with the
#       command's status (or 1 if connections of the role stay open).
#   db_budget.sh summary <logfile>
#       Peak connections, lowest free slots and the live NetBox's worst response from a watch log.
#
# DB_BUDGET_DB=<database>: several runs may share one role (parallel agents, each with its own database). The
# role's CONNECTION LIMIT stays the global cap for all of them; preflight, wait-closed and the role counts in
# watch then look only at that database's connections of the role, so one run never waits for another.
#
# Needs `sudo -n -u postgres`. Never raises max_connections and never terminates a connection.
set -euo pipefail

[[ -z ${DB_BUDGET_DB:-} || ${DB_BUDGET_DB} =~ ^[a-z][a-z0-9_]{2,62}$ ]] || { echo "db_budget: invalid DB_BUDGET_DB" >&2; exit 1; }
psql_su() { sudo -n -u postgres psql -X -At -v ON_ERROR_STOP=1 "$@"; }
die() { echo "db_budget: $*" >&2; exit 1; }
valid_name() { [[ $1 =~ ^[a-z][a-z0-9_]{2,62}$ ]] || die "invalid name '$1'"; }

server_slots() {
  # usable slots = max_connections - superuser_reserved_connections - reserved_connections (PostgreSQL 16+)
  psql_su -c "select current_setting('max_connections')::int
                     - current_setting('superuser_reserved_connections')::int
                     - coalesce(nullif(current_setting('reserved_connections', true), '')::int, 0)"
}
client_count() { psql_su -c "select count(*) from pg_stat_activity where backend_type = 'client backend'"; }
role_count() {
  # The role's connections, to DB_BUDGET_DB only when set (checked at the top of this script).
  local only=""; [[ -n ${DB_BUDGET_DB:-} ]] && only=" and datname = '$DB_BUDGET_DB'"
  psql_su -c "select count(*) from pg_stat_activity where usename = '$1'$only"
}
role_total() { psql_su -c "select count(*) from pg_stat_activity where usename = '$1'"; }
role_limit() { psql_su -c "select rolconnlimit from pg_roles where rolname = '$1'"; }

scram_verifier() {
  # SCRAM-SHA-256$<iterations>:<salt>$<StoredKey>:<ServerKey> (RFC 5802/7677), computed locally.
  python3 - "$1" <<'PY'
import base64, hashlib, hmac, os, sys
password = open(sys.argv[1], encoding="utf-8").read().strip().encode()
salt, iterations = os.urandom(16), 4096
salted = hashlib.pbkdf2_hmac("sha256", password, salt, iterations)
client_key = hmac.new(salted, b"Client Key", "sha256").digest()
stored_key = hashlib.sha256(client_key).digest()
server_key = hmac.new(salted, b"Server Key", "sha256").digest()
b64 = lambda b: base64.b64encode(b).decode()
print(f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}")
PY
}

case ${1:-} in
  provision)
    role=${2:?role}; limit=${3:?limit}; db=${4:?database}; pwfile=${5:?password file}
    valid_name "$role"; valid_name "$db"
    [[ $limit =~ ^[0-9]+$ && $limit -ge 2 && $limit -le 30 ]] || die "limit must be 2-30 (got '$limit')"
    for protected in netbox postgres; do
      [[ $role != "$protected" && $db != "$protected" ]] || die "refusing to provision '$protected'"
    done
    if [[ ! -s $pwfile ]]; then
      (umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > "$pwfile")
    fi
    chmod 600 "$pwfile"
    verifier=$(scram_verifier "$pwfile")
    if [[ $(psql_su -c "select count(*) from pg_roles where rolname = '$role'") == 0 ]]; then
      psql_su -c "create role $role login nosuperuser nocreatedb nocreaterole noinherit noreplication connection limit $limit" >/dev/null
      echo "created role $role (connection limit $limit)"
    else
      [[ $(psql_su -c "select rolsuper from pg_roles where rolname = '$role'") == f ]] || die "$role is a superuser"
      psql_su -c "alter role $role connection limit $limit" >/dev/null
      echo "role $role exists; connection limit set to $limit"
    fi
    # The verifier (not the password) goes over stdin, so it appears neither in argv nor in a statement log.
    printf "alter role %s password '%s'\n" "$role" "$verifier" | psql_su >/dev/null
    owner=$(psql_su -c "select pg_get_userbyid(datdba) from pg_database where datname = '$db'")
    if [[ -z $owner ]]; then
      sudo -n -u postgres createdb -O "$role" "$db"
      echo "created database $db owned by $role"
    elif [[ $owner != "$role" ]]; then
      die "database $db exists but is owned by $owner; drop it (it is a test database) and provision again"
    else
      echo "database $db owned by $role"
    fi
    ;;
  preflight)
    role=${2:?role}; margin=${3:-20}
    limit=$(role_limit "$role"); [[ -n $limit ]] || die "role $role does not exist (provision it first)"
    [[ $limit -ge 0 ]] || die "role $role has no connection limit"
    slots=$(server_slots); used=$(client_count); mine=$(role_count "$role"); total=$(role_total "$role")
    free=$((slots - used))
    # Room for what the role may still open (its limit less what other runs of it already hold) plus the margin.
    need=$((limit - total + margin))
    echo "preflight: server slots $slots, in use $used, free $free; $role limit $limit, open $total (${DB_BUDGET_DB:-all databases}: $mine), margin $margin"
    [[ $mine -eq 0 ]] || die "$role still has $mine connection(s) from an earlier run${DB_BUDGET_DB:+ on $DB_BUDGET_DB}; stop it first (nothing is terminated)"
    [[ $free -ge $need ]] || die "not enough free connection slots ($free < $need); not starting"
    ;;
  wait-closed)
    role=${2:?role}; seconds=${3:-20}
    for _ in $(seq 1 "$seconds"); do [[ $(role_count "$role") -eq 0 ]] && { echo "$role: all connections closed"; exit 0; }; sleep 1; done
    echo "$role: connections still open after ${seconds}s:" >&2
    psql_su -c "select pid, datname, state, backend_start from pg_stat_activity where usename = '$role'" >&2
    exit 1
    ;;
  watch)
    role=${2:?role}; log=${3:?log}; url=${4:-http://127.0.0.1:8000/login/}
    slots=$(server_slots)
    while true; do
      live=$(curl -s -m 10 -o /dev/null -w 'live_code=%{http_code} live_s=%{time_total}' "$url" 2>/dev/null || echo "live_code=000 live_s=10")
      echo "$(date -u +%H:%M:%S) slots=$slots total=$(client_count) role_$role=$(role_total "$role") $live" >> "$log"
      sleep "${DB_BUDGET_INTERVAL:-2}"
    done
    ;;
  summary)
    log=${2:?log}
    [[ -s $log ]] || { echo "no samples"; exit 0; }
    awk '{
        for (i = 2; i <= NF; i++) { split($i, kv, "="); v[kv[1]] = kv[2] }
        n++; if (v["total"] + 0 > maxtotal) maxtotal = v["total"] + 0
        for (k in v) if (k ~ /^role_/) { if (v[k] + 0 > maxrole) maxrole = v[k] + 0; role = substr(k, 6) }
        free = v["slots"] - v["total"]; if (n == 1 || free < minfree) minfree = free
        t = v["live_s"] + 0; if (t > maxt) maxt = t; if (v["live_code"] != "200") bad++
      } END {
        printf "samples %d; peak client connections %d; peak %s connections %d; lowest free slots %d; ", n, maxtotal, role, maxrole, minfree
        printf "live NetBox non-200 answers %d, slowest %.2f s\n", bad, maxt
      }' "$log"
    ;;
  run)
    role=${2:?role}; shift 2; [[ ${1:-} == -- ]] && shift
    bash "$0" preflight "$role"
    log=$(mktemp /tmp/db_budget.XXXXXX)
    setsid bash "$0" watch "$role" "$log" < /dev/null > /dev/null 2>&1 &
    watcher=$!
    set +e; "$@"; rc=$?; set -e
    kill -- "-$watcher" 2>/dev/null || kill "$watcher" 2>/dev/null || true
    bash "$0" wait-closed "$role" 20 || rc=${rc/#0/1}
    echo "connections during the run: $(bash "$0" summary "$log")"
    rm -f "$log"
    exit "$rc"
    ;;
  *) sed -n '2,25p' "$0"; exit 2 ;;
esac
