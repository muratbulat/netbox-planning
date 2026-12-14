#!/bin/bash
# Read-only verification of the LIVE install after a deployment:   tools/lab/verify_live.sh <backup dir>
# HTTP through nginx/gunicorn (unauthenticated) and static files; authenticated page, API, feed, widget and GraphQL
# rendering in-process as an existing superuser inside a rolled-back transaction with signed-cookie sessions
# (tools/lab/verify_live_pages.py: nothing persists); row counts of every model compared with the backup; errors
# logged by netbox/netbox-rq in the last 10 minutes.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
lab_require_netbox_lab
bk=${1:?backup dir}
echo "== HTTP through nginx/gunicorn (unauthenticated)"
for p in /login/ /plugins/planning/boards/ /plugins/planning/calendar/ /plugins/planning/maintenance-windows/ \
  /plugins/planning/my-work/ "/api/plugins/planning/calendar/?start=2026-12-01&end=2026-12-31"; do
  curl -s -o /dev/null -w "%{http_code} $p -> %{redirect_url}\n" "$LIVE_URL$p"
done
for s in js/board.js js/drawer.js js/calendar.js js/my_work.js css/board.css css/drawer.css css/calendar.css \
  css/my_work.css vendor/sortablejs/Sortable.min.js vendor/fullcalendar/index.global.min.js; do
  curl -s -o /dev/null -w "%{http_code} /static/netbox_planning/$s\n" "$LIVE_URL/static/netbox_planning/$s"
done
echo "== authenticated rendering (in-process, rolled back)"
pages=$(mktemp)
"${LIVE_MANAGE[@]}" shell < "$LAB_REPO/tools/lab/verify_live_pages.py" > "$pages" 2>&1 || true
grep -E '^VERIFY|Error|Traceback' "$pages" | sort | uniq -c | sort -k2 | sed 's/^ *//'
# A server error, a traceback, a missing marker (NO-/NOT-), a leak or a failed M6/Kanban marker fails the check.
bad=$(grep -E '^VERIFY 5[0-9][0-9] |Traceback|NO-[A-Z]|NOT-[A-Z]|leak:True|(pc-[a-z-]+|kanban-index):False' "$pages" || true)
rm -f "$pages"
if [ -n "$bad" ]; then
  echo "FAIL: live page verification:"; echo "$bad"
  failed=1
fi
echo "== counts vs backup"
after=$(mktemp)
"${LIVE_MANAGE[@]}" shell < "$LAB_REPO/tools/lab/live_counts.py" 2>/dev/null | sed -n 's/^COUNTS //p' > "$after"
python3 - "$bk/counts.json" "$after" <<'P'
import json, sys
before, after = (json.load(open(p)) for p in sys.argv[1:3])
print(f"models unchanged: {sum(before[k] == after.get(k) for k in before)}/{len(before)}")
for k in sorted(set(before) | set(after)):
    if before.get(k) != after.get(k):
        print(f"  {k}: {before.get(k)} -> {after.get(k)}")
P
rm -f "$after"
echo "== errors logged in the last 10 minutes"
journalctl -u netbox -u netbox-rq --since "-10 min" --no-pager -p err 2>/dev/null | tail -5 || true
[ -z "${failed:-}" ] || exit 1
echo "verify_live: OK"
