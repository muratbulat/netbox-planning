"""
M5 user interface: the My work page, the "My tasks" dashboard widget and the calendar feed token pages
(UI_UX_SPECIFICATION 2 and 10, SECURITY_AND_PERMISSIONS T7). Permission and disclosure: hidden tasks, boards,
statuses, people and other users' tokens are never rendered; the feed secret is shown once.
"""

import datetime
import re
from unittest import mock

from core.models import ObjectType
from django.test import Client, RequestFactory
from django.urls import reverse
from extras.models import Dashboard
from netbox.registry import registry
from users.models import Group, ObjectPermission, User
from utilities.testing import TestCase

from netbox_planning import my_work_views
from netbox_planning.forms_m5 import FeedTokenForm
from netbox_planning.models import Board, CalendarFeedToken, Task, TaskStatus
from netbox_planning.services import calendar, feeds, my_work
from netbox_planning.widgets import MyTasksWidget

WIDGET_ID = "3f2b8c1e-4d5a-4b6c-9e7f-0a1b2c3d4e5f"
MY_WORK = "plugins:netbox_planning:my_work"
TOKENS = "plugins:netbox_planning:feedtoken_list"
TOKEN_ADD = "plugins:netbox_planning:feedtoken_add"
TOKEN_REVOKE = "plugins:netbox_planning:feedtoken_revoke"


def grant(user, model, actions=("view",), constraints=None):
    perm = ObjectPermission.objects.create(
        name=f"{model._meta.label_lower} {user.username} {ObjectPermission.objects.count()}",
        actions=list(actions),
        constraints=constraints,
    )
    perm.object_types.add(ObjectType.objects.get_for_model(model))
    perm.users.add(user)
    user.__dict__.pop("_object_perm_cache", None)
    return perm


def rows(content, testid="my-work-row"):
    return [int(pk) for pk in re.findall(rf'data-testid="{testid}" data-pk="(\d+)"', content)]


def bucket_html(content, key):
    match = re.search(rf'data-bucket="{key}".*?</section>', content, re.S)
    return match.group(0) if match else ""


class WorkFixture:
    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="Ops board", slug="ops")
        cls.hidden_board = Board.objects.create(name="Vault board", slug="vault")
        cls.todo = cls.board.statuses.get(name="To do")
        cls.done = cls.board.statuses.get(name="Done")
        cls.vault_todo = cls.hidden_board.statuses.get(name="To do")
        cls.vault_todo.name = "Vaultstatus"
        cls.vault_todo.save()
        cls.team = Group.objects.create(name="NOC team")
        cls.other = User.objects.create_user(username="other-person", first_name="Zelda", last_name="Hiddenname")

    def setUp(self):
        super().setUp()
        self.today = calendar.local_now(self.user).date()

    def task(self, title, board=None, status=None, assign=True, **kw):
        board = board or self.board
        status = status or (self.todo if board == self.board else self.vault_todo)
        task = Task.objects.create(board=board, status=status, title=title, **kw)
        if assign:
            task.assignees.add(self.user)
        return task

    def days(self, n):
        return self.today + datetime.timedelta(days=n)

    def viewer(self, *, tasks_constraints=None):
        grant(self.user, Task, constraints=tasks_constraints)
        grant(self.user, Board, constraints={"slug": "ops"})
        grant(self.user, TaskStatus, constraints={"board__slug": "ops"})


class MyWorkPageTest(WorkFixture, TestCase):
    def test_anonymous_is_sent_to_login(self):
        self.client.logout()
        response = self.client.get(reverse(MY_WORK))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])

    def test_without_view_task_shows_the_empty_state(self):
        self.task("Mine but invisible", due_date=self.days(-1))
        with mock.patch.object(my_work, "collect", wraps=my_work.collect) as collect:
            response = self.client.get(reverse(MY_WORK))
        self.assertEqual(response.status_code, 200)
        collect.assert_not_called()
        content = response.content.decode()
        self.assertIn('data-testid="my-work-empty"', content)
        self.assertIn("You have no assigned tasks.", content)
        self.assertNotIn("Mine but invisible", content)
        self.assertNotIn('data-testid="my-work-calendar-link"', content)  # the calendar needs view_task
        self.assertIn('data-testid="my-work-feeds-link"', content)
        self.assertIn('data-testid="my-work-preferences-link"', content)
        self.assertNotIn('data-testid="task-drawer"', content)

    def test_empty_state_with_permission(self):
        self.viewer()
        content = self.client.get(reverse(MY_WORK)).content.decode()
        self.assertIn('data-testid="my-work-empty"', content)
        self.assertIn('data-testid="my-work-calendar-link"', content)
        self.assertIn(f'href="{reverse("plugins:netbox_planning:calendar")}"', content)
        self.assertIn(f'href="{reverse(TOKENS)}"', content)
        self.assertIn('href="/user/preferences/"', content)

    def test_five_buckets_with_totals_and_rows(self):
        self.viewer()
        tasks = {
            "overdue": self.task("Late one", due_date=self.days(-2)),
            "today": self.task("Today one", due_date=self.today),
            "upcoming": self.task("Soon one", due_date=self.days(2)),
            "later": self.task("Later one", due_date=self.days(40)),
            "undated": self.task("Undated one"),
        }
        self.task("Closed one", status=self.done, due_date=self.days(-1))
        content = self.client.get(reverse(MY_WORK)).content.decode()
        self.assertIn('data-testid="my-work"', content)
        self.assertNotIn('data-testid="my-work-empty"', content)
        self.assertNotIn("Closed one", content)
        for key, task in tasks.items():
            html = bucket_html(content, key)
            self.assertTrue(html, key)
            self.assertIn('<span data-testid="my-work-count">1</span>', html)
            self.assertEqual(rows(html), [task.pk], key)
            self.assertIn('<h2 class="card-title', html)
        self.assertIn('class="nbp-my-work-title fw-medium" data-nbp-open="', content)
        self.assertIn('data-testid="task-drawer"', content)
        self.assertIn('id="nbp-drawer-config"', content)
        self.assertIn("5 open tasks", content)

    def test_hidden_tasks_are_neither_listed_nor_counted(self):
        self.viewer(tasks_constraints={"board__slug": "ops"})
        visible = self.task("Visible late", due_date=self.days(-1))
        self.task("Vault late", board=self.hidden_board, due_date=self.days(-1))
        content = self.client.get(reverse(MY_WORK)).content.decode()
        self.assertEqual(rows(bucket_html(content, "overdue")), [visible.pk])
        self.assertIn('<span data-testid="my-work-count">1</span>', bucket_html(content, "overdue"))
        self.assertNotIn("Vault late", content)

    def test_hidden_status_and_people_are_not_rendered_and_hidden_boards_not_listed(self):
        grant(self.user, Task)  # every task, but the vault board, statuses and other users stay hidden
        grant(self.user, Board, constraints={"slug": "ops"})
        task = self.task("Ops work", due_date=self.days(1), team=self.team)
        task.assignees.add(self.other)
        vault = self.task("Vault work", board=self.hidden_board, due_date=self.days(1), team=self.team)
        vault.assignees.add(self.other)
        content = self.client.get(reverse(MY_WORK)).content.decode()
        # Parent visibility (SECURITY_AND_PERMISSIONS 1.4): the vault task is not listed, nor its board or status.
        self.assertEqual(rows(content), [task.pk])
        self.assertIn("Ops board", content)  # the board of the listed task is viewable
        self.assertNotIn("Vault", content)
        self.assertNotIn("Vaultstatus", content)
        self.assertNotIn('nbp-my-work-status"', content)  # no TaskStatus permission
        self.assertNotIn("Hiddenname", content)
        self.assertNotIn("other-person", content)
        self.assertNotIn("NOC team", content)  # users.view_group missing
        self.assertIn("Assigned to you", content)

    def test_visible_board_status_team_and_people_are_rendered(self):
        self.viewer()
        grant(self.user, User)
        grant(self.user, Group)
        task = self.task("Shared work", due_date=self.days(1), team=self.team, priority="urgent")
        task.assignees.add(self.other)
        content = self.client.get(reverse(MY_WORK)).content.decode()
        self.assertIn("Ops board", content)
        self.assertIn('nbp-my-work-status"', content)
        self.assertIn("To do", content)
        self.assertIn("NOC team", content)
        self.assertIn("Zelda Hiddenname", content)
        self.assertIn('data-priority="urgent"', content)

    def test_scopes(self):
        self.viewer()
        self.user.groups.add(self.team)
        assigned = self.task("Assigned", due_date=self.days(1))
        queued = self.task("Queued", assign=False, team=self.team, due_date=self.days(1))
        teammate = self.task("Teammate's", assign=False, team=self.team, due_date=self.days(1))
        teammate.assignees.add(self.other)
        expected = {
            "mine": {assigned.pk, queued.pk},
            "assigned": {assigned.pk},
            "team": {queued.pk, teammate.pk},
        }
        for scope, pks in expected.items():
            content = self.client.get(reverse(MY_WORK), {"scope": scope}).content.decode()
            self.assertEqual(set(rows(content)), pks, scope)
            self.assertRegex(content, rf'data-scope="{scope}" aria-current="page"')
            scope_tabs = re.search(r'data-testid="my-work-scope".*?</ul>', content, re.S).group(0)
            self.assertEqual(scope_tabs.count('aria-current="page"'), 1)  # the workspace links carry their own
        content = self.client.get(reverse(MY_WORK), {"scope": "everyone"}).content.decode()
        self.assertEqual(set(rows(content)), expected["mine"])
        self.assertRegex(content, r'data-scope="mine" aria-current="page"')

    def test_more_link_points_at_the_filtered_task_list(self):
        self.viewer()
        for n in range(3):
            self.task(f"Late {n}", due_date=self.days(-1 - n))
        original = my_work.collect
        with mock.patch.object(my_work, "collect", lambda user, scope, **kw: original(user, scope, limit=2, **kw)):
            content = self.client.get(reverse(MY_WORK)).content.decode()
        html = bucket_html(content, "overdue")
        self.assertEqual(len(rows(html)), 2)
        self.assertIn('<span data-testid="my-work-count">3</span>', html)
        link = re.search(r'<a href="([^"]+)" data-testid="my-work-more">', html).group(1)
        self.assertTrue(link.startswith(reverse("plugins:netbox_planning:task_list") + "?"))
        for part in ("assignee=me", "is_open=true", "overdue=true"):
            self.assertIn(part, link)
        self.assertIn("Show 1 more in the task list", html)
        self.assertNotIn("my-work-more", bucket_html(content, "today"))

    def test_more_url_per_bucket_and_scope(self):
        today = datetime.date(2026, 3, 10)
        url = my_work_views.more_url(self.user, "mine", "upcoming", today, 7)
        self.assertIn("due_after=2026-03-11", url)
        self.assertIn("due_before=2026-03-17", url)
        self.assertIn("due_after=2026-03-18", my_work_views.more_url(self.user, "mine", "later", today, 7))
        self.assertIn("has_due_date=false", my_work_views.more_url(self.user, "mine", "undated", today, 7))
        self.assertIn(f"assignee_id={self.user.pk}", my_work_views.more_url(self.user, "assigned", "today", today, 7))
        self.user.groups.add(self.team)
        self.assertIn(f"team_id={self.team.pk}", my_work_views.more_url(self.user, "team", "today", today, 7))

    def test_task_deep_link(self):
        self.viewer()
        task = self.task("Deep", due_date=self.days(1))
        content = self.client.get(reverse(MY_WORK), {"task": task.pk}).content.decode()
        self.assertIn(f'"openTask": "{task.pk}"', content)
        content = self.client.get(reverse(MY_WORK), {"task": "x<script>"}).content.decode()
        self.assertIn('"openTask": ""', content)


class MyTasksWidgetTest(WorkFixture, TestCase):
    def render(self, **config):
        request = RequestFactory().get("/")
        request.user = self.user
        return MyTasksWidget(config=config or None).render(request)

    def test_registered_with_plain_title_and_defaults(self):
        self.assertIs(registry["widgets"]["netbox_planning.MyTasksWidget"], MyTasksWidget)
        self.assertIs(type(MyTasksWidget.default_title), str)
        self.assertEqual(MyTasksWidget.default_config, {"max_rows": 10, "include_team": True})
        form = MyTasksWidget.ConfigForm({"max_rows": 5})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data, {"max_rows": 5, "include_team": False})
        self.assertFalse(MyTasksWidget.ConfigForm({"max_rows": 0}).is_valid())
        self.assertFalse(MyTasksWidget.ConfigForm({"max_rows": 51}).is_valid())

    def test_empty_without_permission(self):
        self.task("Invisible", due_date=self.days(-1))
        html = self.render()
        self.assertIn('data-testid="my-tasks-widget-empty"', html)
        self.assertIn("You have no assigned tasks.", html)
        self.assertNotIn("Invisible", html)

    def test_rows_sorted_like_my_work_and_limited(self):
        self.viewer()
        undated = self.task("Undated")
        later = self.task("Later", due_date=self.days(30))
        late = self.task("Late", due_date=self.days(-3))
        soon_low = self.task("Soon low", due_date=self.days(1), priority="low")
        soon_urgent = self.task("Soon urgent", due_date=self.days(1), priority="urgent")
        html = self.render()
        self.assertEqual(
            rows(html, "my-tasks-widget-row"), [late.pk, soon_urgent.pk, soon_low.pk, later.pk, undated.pk]
        )
        html = self.render(max_rows=2, include_team=True)
        self.assertEqual(rows(html, "my-tasks-widget-row"), [late.pk, soon_urgent.pk])
        self.assertIn("5 open tasks", html)
        self.assertIn(reverse(MY_WORK), html)
        self.assertIn("Ops board", html)
        self.assertIn("days overdue", html)

    def test_include_team_queued(self):
        self.viewer()
        self.user.groups.add(self.team)
        mine = self.task("Assigned", due_date=self.days(1))
        queued = self.task("Queued", assign=False, team=self.team, due_date=self.days(2))
        self.assertEqual(rows(self.render(), "my-tasks-widget-row"), [mine.pk, queued.pk])
        self.assertEqual(rows(self.render(max_rows=10, include_team=False), "my-tasks-widget-row"), [mine.pk])

    def test_hidden_status_not_rendered_and_hidden_board_not_listed(self):
        grant(self.user, Task)
        grant(self.user, Board, constraints={"slug": "ops"})
        task = self.task("Ops work", due_date=self.days(1))
        self.task("Vault work", board=self.hidden_board, due_date=self.days(1))
        html = self.render()
        # Parent visibility (SECURITY_AND_PERMISSIONS 1.4): the vault task is not listed, nor its board or status.
        self.assertEqual(rows(html, "my-tasks-widget-row"), [task.pk])
        self.assertIn("Ops board", html)
        self.assertNotIn("Vault", html)
        self.assertNotIn("Vaultstatus", html)

    def test_bad_stored_config_falls_back(self):
        self.viewer()
        self.task("One")
        html = self.render(max_rows="many")
        self.assertEqual(len(rows(html, "my-tasks-widget-row")), 1)

    def test_widget_renders_on_the_dashboard(self):
        self.viewer()
        task = self.task("Dashboard row", due_date=self.days(1))
        Dashboard.objects.update_or_create(
            user=self.user,
            defaults={
                "layout": [{"id": WIDGET_ID, "w": 6, "h": 4, "x": 0, "y": 0}],
                "config": {WIDGET_ID: {"class": "netbox_planning.MyTasksWidget", "title": "My tasks", "config": {}}},
            },
        )
        content = self.client.get("/").content.decode()
        self.assertIn('data-testid="my-tasks-widget"', content)
        self.assertIn(f'data-testid="my-tasks-widget-row" data-pk="{task.pk}"', content)


class FeedTokenPagesTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="Visible board", slug="visible")
        cls.hidden = Board.objects.create(name="Hidden board", slug="hidden")
        cls.intruder = User.objects.create_user(username="intruder")

    def setUp(self):
        super().setUp()
        grant(self.user, Board, constraints={"slug": "visible"})

    def create(self, **data):
        payload = {"name": "Phone", "scope": "chosen" if "boards" in data else "all"}
        payload.update({"include": ["tasks", "milestones"], "days": "30", **data})
        response = self.client.post(reverse(TOKEN_ADD), payload)
        if response.status_code == 302:  # M7: post/redirect/get to the one-time result page
            return self.client.get(response["Location"])
        return response

    def test_anonymous_is_sent_to_login(self):
        self.client.logout()
        token, _secret = feeds.create_token(self.intruder, name="Theirs")
        for response in (
            self.client.get(reverse(TOKENS)),
            self.client.get(reverse(TOKEN_ADD)),
            self.client.post(reverse(TOKEN_REVOKE, kwargs={"pk": token.pk})),
        ):
            self.assertEqual(response.status_code, 302)
            self.assertIn("login", response["Location"])
        self.assertTrue(CalendarFeedToken.objects.filter(pk=token.pk).exists())

    def test_list_shows_own_tokens_only(self):
        mine, _ = feeds.create_token(self.user, name="My phone", boards=[self.board])
        CalendarFeedToken.objects.filter(pk=mine.pk).update(all_boards=False)  # create_token sets it (integration)
        theirs, _ = feeds.create_token(self.intruder, name="Their laptop")
        self.user.is_superuser = True
        self.user.save()
        response = self.client.get(reverse(TOKENS))
        self.assertEqual(response.status_code, 200)
        # same-origin, not no-referrer: the revoke forms post, and browsers send "Origin: null" under no-referrer.
        self.assertEqual(response["Referrer-Policy"], "same-origin")
        content = response.content.decode()
        self.assertEqual(rows(content, "feed-token-row"), [mine.pk])
        self.assertIn("My phone", content)
        self.assertIn(mine.key_prefix, content)
        self.assertIn("Visible board", content)
        self.assertNotIn("Their laptop", content)
        self.assertIn('data-testid="feed-tokens"', content)
        self.assertIn('data-testid="feed-token-add"', content)
        self.assertIn('data-testid="feed-token-revoke"', content)

    def test_list_hides_boards_the_owner_can_no_longer_view(self):
        token, _ = feeds.create_token(self.user, name="Phone", boards=[self.board])
        CalendarFeedToken.objects.filter(pk=token.pk).update(all_boards=False)
        token.boards.add(self.hidden)
        content = self.client.get(reverse(TOKENS)).content.decode()
        self.assertNotIn("Hidden board", content)
        self.assertIn("Visible board", content)
        self.assertIn("+1 no longer visible", content)
        self.assertNotIn("All visible boards", content)
        self.assertNotIn("No visible boards", content)
        token.boards.remove(self.board)  # only the hidden board is left
        content = self.client.get(reverse(TOKENS)).content.decode()
        self.assertIn("No visible boards (the feed is empty)", content)
        self.assertNotIn("Hidden board", content)
        token.boards.clear()
        content = self.client.get(reverse(TOKENS)).content.decode()
        self.assertIn("No visible boards (the feed is empty)", content)  # a scoped token never reads as "all boards"

    def test_list_shows_all_boards(self):
        token, _ = feeds.create_token(self.user, name="Phone")
        CalendarFeedToken.objects.filter(pk=token.pk).update(all_boards=True)
        content = self.client.get(reverse(TOKENS)).content.decode()
        self.assertIn("All visible boards", content)

    def test_board_scope_choice(self):
        form = FeedTokenForm({"name": "x", "scope": "chosen", "include": ["tasks"], "days": 60}, user=self.user)
        self.assertFalse(form.is_valid())
        self.assertIn("boards", form.errors)
        form = FeedTokenForm(
            {"name": "x", "scope": "all", "boards": [self.board.pk], "include": ["tasks"], "days": 60}, user=self.user
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["boards"], [])  # "all boards" ignores a stale selection
        self.assertFalse(FeedTokenForm({"name": "x", "include": ["tasks"], "days": 60}, user=self.user).is_valid())
        self.create(boards=[self.board.pk])
        token = CalendarFeedToken.objects.get(user=self.user)
        self.assertEqual(list(token.boards.all()), [self.board])
        self.assertFalse(token.all_boards)
        CalendarFeedToken.objects.all().delete()
        self.create()
        token = CalendarFeedToken.objects.get(user=self.user)
        self.assertFalse(token.boards.exists())
        self.assertTrue(token.all_boards)

    def test_superuser_warning(self):
        warning = 'data-testid="feed-token-superuser-warning"'
        self.assertNotIn(warning, self.client.get(reverse(TOKEN_ADD)).content.decode())
        self.user.is_superuser = True
        self.user.save()
        self.assertIn(warning, self.client.get(reverse(TOKEN_ADD)).content.decode())

    def test_add_form(self):
        response = self.client.get(reverse(TOKEN_ADD))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('data-testid="feed-token-form"', content)
        self.assertEqual(response["Referrer-Policy"], "same-origin")
        # The selector loads its choices from the boards API (restricted); the field validates against this.
        form = FeedTokenForm(user=self.user)
        self.assertEqual(list(form.fields["boards"].queryset.values_list("pk", flat=True)), [self.board.pk])

    def test_secret_shown_once(self):
        response = self.create(boards=[self.board.pk])
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        content = response.content.decode()
        url = re.search(r'value="([^"]+)" readonly', content).group(1)
        self.assertTrue(url.startswith("http://testserver/plugins/planning/calendar.ics?token="))
        secret = url.split("token=", 1)[1]
        self.assertEqual(len(secret), feeds.SECRET_LENGTH)
        self.assertEqual(re.findall(r'(?:href|src|action)="(?:https?:)?//[^"]*"', content), [])  # no external links
        self.assertNotIn("<form", content)
        for testid in ("feed-token-url", "feed-token-copy", "feed-token-once-warning"):
            self.assertIn(f'data-testid="{testid}"', content)
        token = CalendarFeedToken.objects.get(user=self.user)
        self.assertEqual(token.key_hash, feeds.hash_secret(secret))
        self.assertEqual(list(token.boards.all()), [self.board])
        self.assertEqual(token.include, ["tasks", "milestones"])
        self.assertEqual(token.days, 30)
        self.assertNotIn(secret, str(self.client.session.items()))
        listing = self.client.get(reverse(TOKENS)).content.decode()
        self.assertNotIn(secret, listing)
        self.assertIn(secret[:8], listing)

    def test_hidden_board_is_refused(self):
        response = self.create(boards=[self.hidden.pk])
        self.assertEqual(response.status_code, 200)
        self.assertIn('data-testid="feed-token-form"', response.content.decode())
        self.assertIn("boards", response.context["form"].errors)
        self.assertFalse(CalendarFeedToken.objects.exists())

    def test_service_errors_are_shown_on_the_form(self):
        response = self.create(include=[], days="3")
        form = response.context["form"]
        self.assertIn("include", form.errors)
        self.assertIn("days", form.errors)
        with mock.patch.object(feeds, "MAX_TOKENS_PER_USER", 0):
            response = self.create()
        self.assertIn("You already have 0 calendar feeds", response.content.decode())
        past = (datetime.datetime.now() - datetime.timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
        response = self.create(expires=past)
        self.assertIn("expires", response.context["form"].errors)
        self.assertFalse(CalendarFeedToken.objects.exists())

    def test_revoke_own_and_404_for_others(self):
        mine, _ = feeds.create_token(self.user, name="Mine")
        theirs, _ = feeds.create_token(self.intruder, name="Theirs")
        self.user.is_superuser = True
        self.user.save()
        response = self.client.post(reverse(TOKEN_REVOKE, kwargs={"pk": theirs.pk}))
        self.assertEqual(response.status_code, 404)
        self.assertTrue(CalendarFeedToken.objects.filter(pk=theirs.pk).exists())
        self.assertEqual(self.client.post(reverse(TOKEN_REVOKE, kwargs={"pk": 999999})).status_code, 404)
        self.assertEqual(self.client.get(reverse(TOKEN_REVOKE, kwargs={"pk": mine.pk})).status_code, 405)
        response = self.client.post(reverse(TOKEN_REVOKE, kwargs={"pk": mine.pk}))
        self.assertRedirects(response, reverse(TOKENS), fetch_redirect_response=False)
        self.assertFalse(CalendarFeedToken.objects.filter(pk=mine.pk).exists())

    def test_posts_need_csrf(self):
        token, _ = feeds.create_token(self.user, name="Mine")
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        self.assertEqual(client.post(reverse(TOKEN_REVOKE, kwargs={"pk": token.pk})).status_code, 403)
        self.assertEqual(
            client.post(reverse(TOKEN_ADD), {"name": "x", "include": ["tasks"], "days": 30}).status_code, 403
        )
        self.assertEqual(CalendarFeedToken.objects.filter(user=self.user).count(), 1)
