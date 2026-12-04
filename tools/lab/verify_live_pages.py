# Read-only page verification on the LIVE install (tools/lab/verify_live.sh feeds it to manage.py shell).
# Renders pages as an existing superuser through Django's test client. Nothing can persist:
# cookie-only sessions, last_login update disconnected, and everything runs in a transaction that is rolled back.
from django.contrib.auth import user_logged_in
from django.contrib.auth.models import update_last_login
from django.db import transaction
from django.test import Client
from django.test.utils import override_settings
from django.urls import NoReverseMatch, reverse
from users.models import User

from netbox_planning.models import Board, Milestone, Task

user_logged_in.disconnect(update_last_login)
user = User.objects.filter(is_superuser=True, is_active=True).order_by("pk").first()
print("VERIFY as superuser pk", user.pk)

paths = [
    "/plugins/planning/calendar/",
    "/plugins/planning/calendar/?view=timeGridWeek&date=2026-12-07",
    "/plugins/planning/maintenance-windows/",
    "/plugins/planning/maintenance-windows/add/",
    "/plugins/planning/maintenance-impacts/",
    "/plugins/planning/tasks/",
    "/plugins/planning/boards/",
    "/plugins/planning/milestones/",
    "/api/plugins/planning/calendar/?start=2026-12-01&end=2027-01-01",
    "/api/plugins/planning/maintenance-windows/",
    "/api/plugins/planning/tasks/",
]
paths += [obj.get_absolute_url() for model in (Board, Milestone, Task) for obj in model.objects.all()[:3]]
for name in ("plugins:netbox_vulnerabilities:vulnerability_list", "plugins:netbox_vulnerabilities:feedsource_list"):
    try:
        paths.append(reverse(name))
    except NoReverseMatch:
        pass
paths.append("/")

# Upcoming maintenance panel: registered for the configured models, template compiles, object pages render.
import json

from django.apps import apps
from django.template.loader import get_template
from netbox.plugins import get_plugin_config
from netbox.registry import registry

get_template("netbox_planning/inc/upcoming_maintenance.html")
print("VERIFY panel template compiles")
panel_models = list(get_plugin_config("netbox_planning", "object_tab_models") or [])
extensions = registry["plugins"]["template_extensions"]
for label in panel_models:
    names = [type(e).__name__ if not isinstance(e, type) else e.__name__ for e in extensions.get(label, [])]
    print(f"VERIFY panel registered {label}: {'UpcomingMaintenancePanel' in names}")
    model = apps.get_model(label)
    obj = model.objects.order_by("pk").first()
    if obj is not None:
        paths.append(("panel", obj.get_absolute_url()))
        paths.append(("tab", obj.get_absolute_url() + "planning-tasks/"))
        paths.append(("tab", obj.get_absolute_url() + "planning-tasks/?state=all"))
        ct = __import__("django.contrib.contenttypes.models", fromlist=["ContentType"]).ContentType
        paths.append(
            (
                "addtask",
                f"/plugins/planning/tasks/add/?link_object_type={ct.objects.get_for_model(obj).pk}&link_object_id={obj.pk}",
            )
        )
    else:
        print(f"VERIFY no {label} object to render (tab not exercised)")
get_template("netbox_planning/object_tasks.html")
get_template("netbox_planning/inc/add_task_button.html")
print("VERIFY M2 templates compile")
paths.append(("page", "/plugins/planning/task-objects/add/"))
paths.append(("page", "/api/plugins/planning/tasks/?object_type=dcim.device&object_id=1"))
paths.append(("page", "/api/plugins/planning/tasks/?reference=CVE-0000-0000"))
paths.append(("schema", "/api/schema/?format=json"))

# M3: kanban tab, column page, card and drawer fragments, board/task navigation, calendar board link and drawer.
for board in Board.objects.all()[:3]:
    paths.append(("kanban", f"/plugins/planning/boards/{board.pk}/kanban/"))
    paths.append(("boardpage", board.get_absolute_url()))
    paths.append(("calboard", f"/plugins/planning/calendar/?board_id={board.pk}"))
    status = board.statuses.order_by("weight").first()
    if status is not None:
        paths.append(("column", f"/plugins/planning/boards/{board.pk}/kanban/column/{status.pk}/?offset=0"))
for task in Task.objects.all()[:3]:
    paths.append(("card", f"/plugins/planning/tasks/{task.pk}/card/"))
    paths.append(("drawer", f"/plugins/planning/tasks/{task.pk}/drawer/"))
    paths.append(("taskpage", task.get_absolute_url()))
    paths.append(("kanbantask", f"/plugins/planning/boards/{task.board_id}/kanban/?task={task.pk}"))
for name in (
    "board_kanban.html",
    "inc/kanban_card.html",
    "inc/kanban_cards.html",
    "inc/task_drawer.html",
    "inc/task_drawer_shell.html",
):
    get_template("netbox_planning/" + name)
print("VERIFY M3 templates compile")

# M5: My work, feed token pages, calendar Subscribe link, overdue alert template, widget, iCalendar feed.
for scope in ("mine", "assigned", "team"):
    paths.append(("mywork", f"/plugins/planning/my-work/?scope={scope}"))
paths.append(("feedtokens", "/plugins/planning/feed-tokens/"))
paths.append(("feedtokens", "/plugins/planning/feed-tokens/add/"))
paths.append(("subscribe", "/plugins/planning/calendar/"))
paths.append(("page", "/api/plugins/planning/feed-tokens/"))
paths.append(("page", "/api/plugins/planning/tasks/?assignee=me&is_open=true"))
paths.append(("page", "/api/plugins/planning/tasks/?overdue=true"))
paths.append(("page", "/api/plugins/planning/tasks/overdue/"))
for name in (
    "my_work.html",
    "feed_tokens.html",
    "feed_token_add.html",
    "feed_token_created.html",
    "widgets/my_tasks.html",
    "inc/overdue_alert.html",
):
    get_template("netbox_planning/" + name)
print("VERIFY M5 templates compile")

# Kanban menu entry (chooser or last board) and M6 planned changes: list, REST, map, object tab, plan page.
paths.append(("kanbanindex", "/plugins/planning/kanban/"))
paths.append(("pclist", "/plugins/planning/planned-changes/"))
paths.append(("page", "/api/plugins/planning/planned-changes/?with_checks=1"))
paths.append(("page", "/api/plugins/planning/planned-changes/map/"))
paths.append(("page", "/plugins/planning/calendar/"))
_site_model = apps.get_model("dcim.site")
_site = _site_model.objects.order_by("pk").first()
if _site is not None:
    from netbox_planning.change_views import plan_change_url

    paths.append(("pctab", _site.get_absolute_url() + "planned-changes/"))
    paths.append(("pcplan", plan_change_url(_site)))
else:
    print("VERIFY no dcim.site object to render (planned-change tab not exercised)")
for name in (
    "kanban_index.html",
    "plannedchange.html",
    "plannedchange_edit.html",
    "plannedchange_confirm.html",
    "plannedchange_plan.html",
    "object_planned_changes.html",
    "inc/plan_change_button.html",
    "inc/planned_changes_alert.html",
):
    get_template("netbox_planning/" + name)
print("VERIFY M6 templates compile")

with transaction.atomic():
    with override_settings(SESSION_ENGINE="django.contrib.sessions.backends.signed_cookies"):
        client = Client(HTTP_HOST="127.0.0.1")
        client.force_login(user)
        for path in paths:
            kind, path = path if isinstance(path, tuple) else ("page", path)
            for language in ("en", "tr") if kind != "schema" else ("en",):
                r = client.get(path, HTTP_ACCEPT_LANGUAGE=language)
                body = r.content.decode("utf-8", "replace")
                marker = ""
                if kind == "panel":
                    marker = "panel-shown" if 'data-testid="upcoming-maintenance"' in body else "no-panel(no windows)"
                if kind == "schema":
                    marker = " ".join(
                        f"{n}:{n in body}"
                        for n in (
                            '"WindowImpact"',
                            '"ImpactSpecRequest"',
                            "/api/plugins/planning/maintenance-windows/ingest/",
                        )
                    )
                    # Only this plugin's operations count: other plugins' docstrings are not ours to judge.
                    _planning = {
                        k: v
                        for k, v in json.loads(body).get("paths", {}).items()
                        if k.startswith("/api/plugins/planning/")
                    }
                    marker += " mixin-doc-leak:" + str("get_related_object_by_attrs" in json.dumps(_planning))
                    marker += " " + " ".join(
                        f"{n.split('/')[-2]}:{n in body}"
                        for n in ("/api/plugins/planning/tasks/upsert/", "/api/plugins/planning/tasks/{id}/link/")
                    )
                    marker += " " + " ".join(
                        f"{n}:{n in body}"
                        for n in (
                            "/api/plugins/planning/tasks/{id}/move/",
                            "/api/plugins/planning/tasks/quick-add/",
                            "/api/plugins/planning/feed-tokens/",
                            "/api/plugins/planning/tasks/overdue/",
                            "/api/plugins/planning/tasks/{id}/dismiss-overdue/",
                        )
                    )
                if kind == "tab":
                    marker = "tab-controls" if 'data-testid="planning-tasks-controls"' in body else "NO-CONTROLS"
                if kind == "panel":
                    marker += " tasks-tab-link:" + str("planning-tasks/" in body)
                if kind == "addtask":
                    marker = "prelinked" if 'id="id_link_object"' in body else "NOT-PRELINKED"
                if kind in ("kanban", "kanbantask"):
                    marker = " ".join(
                        f"{k}:{k in body}"
                        for k in (
                            'data-testid="kanban"',
                            "nbp-board-config",
                            'id="nbp-drawer"',
                            "sortablejs/Sortable.min.js",
                            "js/board.js",
                            "js/drawer.js",
                        )
                    )
                    marker += f" columns:{body.count('data-testid=' + chr(34) + 'kanban-column' + chr(34))}"
                if kind == "column":
                    marker = f"has-more:{r.headers.get('X-NBP-Has-More')}"
                if kind == "card":
                    marker = "card" if 'data-testid="kanban-card"' in body else "NO-CARD"
                if kind == "drawer":
                    marker = (
                        "drawer"
                        if "nbp-drawer-inner" in body and 'data-testid="drawer-full-page"' in body
                        else "NO-DRAWER"
                    )
                if kind == "boardpage":
                    marker = "kanban-button:" + str("/kanban/" in body)
                if kind == "taskpage":
                    marker = "open-on-board:" + str("/kanban/?task=" in body)
                if kind == "calboard":
                    marker = (
                        "board-button:"
                        + str('data-testid="calendar-board"' in body)
                        + " drawer:"
                        + str('id="nbp-drawer"' in body)
                    )
                if kind == "kanbanindex":
                    marker = "kanban-index:" + str(r.status_code in (200, 302))
                if kind == "pclist":
                    marker = "pc-list:" + str("<table" in body and "/plugins/planning/planned-changes/" in body)
                if kind == "pctab":
                    marker = "pc-tab-plan-button:" + str('data-testid="pc-tab-plan"' in body)
                if kind == "pcplan":
                    marker = "pc-plan-form:" + str('data-testid="pc-plan-form"' in body)
                if kind == "mywork":
                    marker = "my-work:" + str('data-testid="my-work"' in body)
                    marker += f" buckets:{body.count('data-testid=' + chr(34) + 'my-work-bucket' + chr(34))}"
                if kind == "feedtokens":
                    marker = (
                        "tokens-page:"
                        + str("feed-token" in body)
                        + " referrer:"
                        + r.headers.get("Referrer-Policy", "-")
                    )
                if kind == "subscribe":
                    marker = "subscribe:" + str('data-testid="calendar-subscribe"' in body)
                if "calendar/" in path and "api" not in path and kind == "page":
                    marker = "calendar-js" if "calendar.js" in body else "NO-JS"
                print(f"VERIFY {r.status_code} {language} {path} {marker}")
        # iCalendar feed: unknown token -> 401; a token created inside this rolled-back transaction renders the
        # superuser's feed (never committed).
        anon = Client(HTTP_HOST="127.0.0.1")
        r = anon.get("/plugins/planning/calendar.ics?token=" + "x" * 40)
        print(f"VERIFY {r.status_code} ics unknown token type:{r.headers.get('Content-Type')}")
        from netbox_planning.services import feeds as _feeds

        _token, _secret = _feeds.create_token(user, name="live verification (rolled back)")
        r = anon.get("/plugins/planning/calendar.ics?token=" + _secret)
        body = r.content.decode("utf-8", "replace")
        print(
            f"VERIFY {r.status_code} ics feed type:{r.headers.get('Content-Type')} vcalendar:{body.startswith('BEGIN:VCALENDAR')} "
            f"crlf:{chr(13) + chr(10) in body} events:{body.count('BEGIN:VEVENT')} cache:{r.headers.get('Cache-Control')}"
        )
        r = client.get("/api/plugins/planning/feed-tokens/")
        print(f"VERIFY {r.status_code} feed-token list secret-leak:{_secret in r.content.decode()}")
        from django.test import RequestFactory

        from netbox_planning.widgets import MyTasksWidget

        _req = RequestFactory().get("/")
        _req.user = user
        _html = MyTasksWidget().render(_req)
        print("VERIFY widget renders:", 'data-testid="my-tasks-widget' in _html)
        # GraphQL: schema assembled with every installed plugin; a representative read-only query.
        import json as _json

        from netbox.graphql.schema import schema as _schema

        sdl = str(_schema)
        fields = [l.strip().split("(")[0].split(":")[0] for l in sdl.splitlines() if l.strip().startswith("planning_")]
        print(f"VERIFY graphql schema assembled: planning query fields {len(fields)}")
        q = (
            "{ planning_task_list(pagination: {limit: 5}) { id title status { name } board { name } object_links { object_id } } "
            "planning_maintenance_window_list(pagination: {limit: 5}) { id name impacts { object_id } } }"
        )
        r = client.post("/graphql/", data=_json.dumps({"query": q}), content_type="application/json")
        data = r.json()
        print(
            f"VERIFY {r.status_code} graphql errors:{bool(data.get('errors'))} "
            f"tasks:{len(data['data']['planning_task_list'])} windows:{len(data['data']['planning_maintenance_window_list'])}"
        )
    transaction.set_rollback(True)
print("VERIFY rolled back")
