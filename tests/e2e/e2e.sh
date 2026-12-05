#!/usr/bin/env bash
# Isolated NetBox for the netbox-planning browser suites (see tests/e2e/README.md).
#
#   e2e.sh setup       create the dedicated role and the isolated database (if missing) and migrate it
#   e2e.sh seed        reset and load the synthetic fixtures; prints "SEED {json}"
#   e2e.sh start|stop  run / stop the isolated server on 127.0.0.1:$NBP_E2E_PORT (background); start checks the
#                      connection budget first and samples the live NetBox while it runs; stop waits until every
#                      connection of the role is closed and prints the summary
#   e2e.sh serve       run the server in the foreground
#   e2e.sh status      show what would be used and whether the server is up
#   e2e.sh rqworker    process the queued background jobs once (RQ burst mode: low, default) and exit
#   e2e.sh shell       manage.py shell on the isolated database (code on stdin)
#   e2e.sh sessions    print the browser session file (isolated users only)
#   e2e.sh teardown    stop the server, drop the database, remove the state directory
#
# Everything runs with tests/e2e/e2e_configuration.py, which refuses any database whose name does not end in
# "_e2e" or equals the base installation's, and moves Redis, cookies and the secret key away from it.
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
NETBOX_ROOT=${NETBOX_ROOT:-/opt/netbox}
PY=${NETBOX_PYTHON:-$NETBOX_ROOT/venv/bin/python}
export NBP_E2E_DB=${NBP_E2E_DB:-netbox_planning_e2e}
export NBP_E2E_PORT=${NBP_E2E_PORT:-8010}
export NBP_E2E_STATE=${NBP_E2E_STATE:-$HOME/.cache/netbox-planning-e2e}
export NBP_E2E_DB_USER=${NBP_E2E_DB_USER:-netbox_planning_e2e}
# The role's connection limit: the most connection slots the isolated server can ever hold (PostgreSQL refuses
# more). runserver opens one per request thread and closes it at the end of the request (CONN_MAX_AGE = 0).
NBP_E2E_DB_CONN_LIMIT=${NBP_E2E_DB_CONN_LIMIT:-20}
# Several instances (parallel agents) share the role, its password file and its connection limit; each has its
# own database, port, state directory and Redis databases (NBP_E2E_REDIS_DB, the cache uses the next one).
export NBP_E2E_PWFILE=${NBP_E2E_PWFILE:-$HOME/.cache/netbox-planning-e2e/db_password}
export DB_BUDGET_DB=$NBP_E2E_DB
LIVE_URL=${NBP_E2E_LIVE_URL:-http://127.0.0.1:8000/login/}
PKG=${NBP_PKG:-$REPO}

die() { echo "e2e.sh: $*" >&2; exit 2; }
[[ $NBP_E2E_DB =~ ^[a-z0-9_]+_e2e$ ]] || die "database name must end in _e2e (got '$NBP_E2E_DB')"
[[ $NBP_E2E_DB_USER =~ ^[a-z0-9_]+_e2e$ ]] || die "role name must end in _e2e (got '$NBP_E2E_DB_USER')"
[[ $NBP_E2E_PORT =~ ^[0-9]+$ && $NBP_E2E_PORT != 8000 && $NBP_E2E_PORT != 80 && $NBP_E2E_PORT != 443 ]] \
  || die "refusing port '$NBP_E2E_PORT' (the live NetBox uses 8000/80/443)"
[[ -x $PY && -f $NETBOX_ROOT/netbox/manage.py ]] || die "NetBox not found at $NETBOX_ROOT (set NETBOX_ROOT)"

umask 077
mkdir -p "$NBP_E2E_STATE/conf"
chmod 700 "$NBP_E2E_STATE"
install -m 0600 "$HERE/e2e_configuration.py" "$NBP_E2E_STATE/conf/netbox_planning_e2e_configuration.py"
export DJANGO_SETTINGS_MODULE=netbox.settings NETBOX_CONFIGURATION=netbox_planning_e2e_configuration
export PYTHONPATH="$NBP_E2E_STATE/conf:$PKG:$NETBOX_ROOT/netbox"
PIDFILE=$NBP_E2E_STATE/server.pid
LOG=$NBP_E2E_STATE/server.log
WATCH_PID=$NBP_E2E_STATE/watch.pid
WATCH_LOG=$NBP_E2E_STATE/connections.log
BUDGET="$REPO/tools/db_budget.sh"
[[ -f $BUDGET ]] || BUDGET="$HERE/../../tools/db_budget.sh"
cd "$NETBOX_ROOT/netbox"

manage() { "$PY" manage.py "$@"; }
up() { curl -s -m 5 -o /dev/null -w '%{http_code}' "http://127.0.0.1:$NBP_E2E_PORT/login/" 2>/dev/null | grep -q 200; }

case ${1:-} in
  setup)
    # Dedicated role with a connection limit, owning the isolated database; the installation's role is not used.
    mkdir -p "$(dirname "$NBP_E2E_PWFILE")"
    bash "$BUDGET" provision "$NBP_E2E_DB_USER" "$NBP_E2E_DB_CONN_LIMIT" "$NBP_E2E_DB" "$NBP_E2E_PWFILE"
    manage migrate --no-input -v 0
    echo "ready: database $NBP_E2E_DB, package $PKG"
    ;;
  seed) NBP_E2E_SEED_DIR=$HERE manage shell < "$HERE/seed.py" 2>/dev/null | grep -E '^SEED ' ;;
  shell) manage shell 2>/dev/null ;;
  rqworker) manage rqworker --burst low high default 2>&1 ;;
  sessions) cat "$NBP_E2E_STATE/sessions.json" ;;
  serve) exec "$PY" manage.py runserver --noreload --insecure "127.0.0.1:$NBP_E2E_PORT" ;;
  start)
    up && die "something already answers on port $NBP_E2E_PORT"
    bash "$BUDGET" preflight "$NBP_E2E_DB_USER" || die "connection budget check failed; not starting"
    setsid nohup "$PY" manage.py runserver --noreload --insecure "127.0.0.1:$NBP_E2E_PORT" < /dev/null > "$LOG" 2>&1 &
    echo $! > "$PIDFILE"
    : > "$WATCH_LOG"
    setsid nohup bash "$BUDGET" watch "$NBP_E2E_DB_USER" "$WATCH_LOG" "$LIVE_URL" < /dev/null > /dev/null 2>&1 &
    echo $! > "$WATCH_PID"
    for _ in $(seq 1 60); do up && break; sleep 1; done
    up || { tail -20 "$LOG"; die "server did not start"; }
    echo "serving http://127.0.0.1:$NBP_E2E_PORT (pid $(cat "$PIDFILE"), package $PKG)"
    ;;
  stop)
    # The server and the sampler run in their own sessions (setsid): stop each whole process group.
    if [[ -f $PIDFILE ]]; then kill -- "-$(cat "$PIDFILE")" 2>/dev/null || kill "$(cat "$PIDFILE")" 2>/dev/null || true; rm -f "$PIDFILE"; fi
    rc=0
    bash "$BUDGET" wait-closed "$NBP_E2E_DB_USER" 20 || { echo "e2e.sh: connections of $NBP_E2E_DB_USER remain (listed above)" >&2; rc=1; }
    if [[ -f $WATCH_PID ]]; then
      kill -- "-$(cat "$WATCH_PID")" 2>/dev/null || kill "$(cat "$WATCH_PID")" 2>/dev/null || true; rm -f "$WATCH_PID"
      echo "connections during the run: $(bash "$BUDGET" summary "$WATCH_LOG")"
    fi
    echo "stopped"
    exit "$rc"
    ;;
  status)
    echo "database $NBP_E2E_DB  port $NBP_E2E_PORT  state $NBP_E2E_STATE  package $PKG"
    up && echo "server: up" || echo "server: down"
    sudo -n -u postgres psql -X -At -c "select 'role ' || rolname || ' connection limit ' || rolconnlimit from pg_roles where rolname = '$NBP_E2E_DB_USER'"
    ;;
  teardown)
    "$0" stop
    sudo -n -u postgres dropdb --if-exists "$NBP_E2E_DB"
    rm -rf "$NBP_E2E_STATE"
    echo "dropped $NBP_E2E_DB and removed $NBP_E2E_STATE (the role $NBP_E2E_DB_USER is kept; drop it with dropuser)"
    ;;
  *) sed -n '2,16p' "$0"; exit 2 ;;
esac
