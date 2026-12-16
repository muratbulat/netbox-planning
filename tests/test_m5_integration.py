"""
M5 integration: the overdue alert on object pages, the dismiss view, the menu entries (My work, Calendar feeds)
and the calendar's Subscribe link.
"""

import datetime

from core.models import ObjectType
from dcim.models import Site
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from users.models import ObjectPermission, User
from utilities.testing import TestCase

from netbox_planning.models import Board, Task, TaskObject, TaskOverdueDismissal
from netbox_planning.services import calendar

DISMISS = "plugins:netbox_planning:task_dismiss_overdue"
DAY = datetime.timedelta(days=1)


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class IntegrationBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="NOC", slug="noc")
        cls.hidden_board = Board.objects.create(name="Hidden", slug="hidden")
        cls.site = Site.objects.create(name="Site 1", slug="site-1")
        cls.other_site = Site.objects.create(name="Site 2", slug="site-2")

    def setUp(self):
        super().setUp()
        self.today = calendar.local_now(self.user).date()

        def task(title, board=None, due=None, assignees=(self.user,), link=True, **fields):
            board = board or self.board
            item = Task.objects.create(
                board=board, status=board.statuses.get(name="To do"), title=title, due_date=due, **fields
            )
            item.assignees.set(assignees)
            if link:
                TaskObject.objects.create(task=item, object=self.site)
            return item

        self.task = task
        self.overdue = task("Overdue task", due=self.today - 3 * DAY)
        self.grant(Board, ["view"], {"slug": "noc"})  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view"], {"board__slug": "noc"})
        self.grant(TaskObject, ["view"])
        self.grant(Site, ["view"])

    def grant(self, model, actions, constraints=None, user=None):
        perm = ObjectPermission.objects.create(
            name=f"{model._meta.label_lower} {'/'.join(actions)} {constraints}",
            actions=list(actions),
            constraints=constraints,
        )
        perm.object_types.add(ObjectType.objects.get_for_model(model))
        perm.users.add(user or self.user)
        return perm

    def site_page(self, site=None):
        response = self.client.get((site or self.site).get_absolute_url())
        self.assertEqual(response.status_code, 200)
        return response


class OverdueAlertTest(IntegrationBase):
    def test_alert_lists_own_overdue_work_with_dismiss(self):
        response = self.site_page()
        self.assertContains(response, 'data-testid="overdue-alert"')
        self.assertContains(response, f'data-testid="overdue-alert-row" data-pk="{self.overdue.pk}"')
        self.assertContains(response, "Overdue task")
        self.assertContains(response, "3 days overdue")
        self.assertContains(response, 'data-testid="overdue-dismiss"')
        self.assertContains(response, reverse(DISMISS, args=[self.overdue.pk]))
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

    def test_no_alert_for_other_objects_others_work_hidden_or_future_tasks(self):
        self.assertNotContains(self.site_page(self.other_site), "overdue-alert")
        Task.objects.filter(pk=self.overdue.pk).delete()
        bob = User.objects.create_user(username="bob")
        self.task("Bob's work", due=self.today - DAY, assignees=[bob])
        self.task("Hidden board", board=self.hidden_board, due=self.today - DAY)
        self.task("Future", due=self.today + DAY)
        self.task("Undated")
        self.assertNotContains(self.site_page(), "overdue-alert")

    def test_hidden_link_is_not_used(self):
        TaskObject.objects.filter(task=self.overdue).delete()
        TaskObject.objects.create(task=self.overdue, object=self.other_site)
        ObjectPermission.objects.filter(name__startswith="netbox_planning.taskobject").delete()
        self.grant(TaskObject, ["view"], {"object_id": self.site.pk})
        self.assertNotContains(self.site_page(self.other_site), "overdue-alert")

    def test_dismissed_until_rescheduled(self):
        TaskOverdueDismissal.objects.create(user=self.user, task=self.overdue, due_key=self.overdue.due_key)
        self.assertNotContains(self.site_page(), "overdue-alert")
        Task.objects.filter(pk=self.overdue.pk).update(due_date=self.today - DAY)
        self.assertContains(self.site_page(), 'data-testid="overdue-alert"')

    def test_no_alert_without_task_permission_and_no_queries_for_it(self):
        ObjectPermission.objects.filter(name__startswith="netbox_planning.task ").delete()
        self.assertNotContains(self.site_page(), "overdue-alert")
        from netbox_planning.template_content import OverdueAlert

        request = self.client.get("/").wsgi_request
        request.user = User.objects.get(pk=self.user.pk)
        request.user.has_perm("dcim.view_site")  # load the permission cache first
        extension = OverdueAlert({"object": self.site, "request": request})
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(extension.alerts(), "")
        self.assertEqual(len(queries), 0)

    def test_alert_query_count_is_bounded(self):
        self.site_page()
        with CaptureQueriesContext(connection) as one:
            self.site_page()
        for n in range(8):
            self.task(f"More {n}", due=self.today - DAY)
        with CaptureQueriesContext(connection) as many:
            response = self.site_page()
        self.assertContains(response, "more in My work")
        self.assertLessEqual(len(many), len(one) + 1)

    def test_alert_loads_only_the_tasks_it_shows(self):
        from netbox_planning.services import my_work
        from netbox_planning.template_content import ALERT_LIMIT

        for n in range(12):
            self.task(f"Many {n}", due=self.today - DAY)
        tasks, total = my_work.overdue_page(self.user, self.site, limit=ALERT_LIMIT)
        self.assertEqual((len(tasks), total), (ALERT_LIMIT, 13))
        response = self.site_page()
        self.assertEqual(response.content.decode().count('data-testid="overdue-alert-row"'), ALERT_LIMIT)
        self.assertContains(response, "more in My work")


class DismissViewTest(IntegrationBase):
    def url(self, task):
        return reverse(DISMISS, args=[task.pk])

    def test_form_post_redirects_to_safe_return_url(self):
        response = self.client.post(self.url(self.overdue), {"return_url": self.site.get_absolute_url()})
        self.assertRedirects(response, self.site.get_absolute_url(), fetch_redirect_response=False)
        dismissal = TaskOverdueDismissal.objects.get(user=self.user, task=self.overdue)
        self.assertEqual(dismissal.due_key, self.overdue.due_key)
        self.assertNotContains(self.site_page(), "overdue-alert")

    def test_unsafe_return_url_falls_back_to_the_task(self):
        response = self.client.post(self.url(self.overdue), {"return_url": "https://evil.example/"})
        self.assertRedirects(response, self.overdue.get_absolute_url(), fetch_redirect_response=False)

    def test_json_responses(self):
        headers = {"HTTP_ACCEPT": "application/json"}
        self.assertEqual(self.client.post(self.url(self.overdue), **headers).status_code, 204)
        bob = User.objects.create_user(username="bob")
        bobs = self.task("Bob's", due=self.today - DAY, assignees=[bob])
        response = self.client.post(self.url(bobs), **headers)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "Only assignees of this task can dismiss the warning.")
        undated = self.task("Undated")
        response = self.client.post(self.url(undated), HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"], "There is no due date on this task.")
        self.assertEqual(TaskOverdueDismissal.objects.count(), 1)

    def test_form_errors_become_messages(self):
        undated = self.task("Undated")
        response = self.client.post(self.url(undated), {"return_url": self.site.get_absolute_url()}, follow=True)
        self.assertContains(response, "There is no due date on this task.")

    def test_hidden_or_unknown_task_is_404(self):
        hidden = self.task("Hidden", board=self.hidden_board, due=self.today - DAY)
        self.assertEqual(self.client.post(self.url(hidden)).status_code, 404)
        self.assertEqual(self.client.post(reverse(DISMISS, args=[999999])).status_code, 404)
        self.assertFalse(TaskOverdueDismissal.objects.exists())

    def test_get_not_allowed_and_csrf_enforced(self):
        self.assertEqual(self.client.get(self.url(self.overdue)).status_code, 405)
        self.client.logout()
        csrf_client = self.client_class(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)
        self.assertEqual(csrf_client.post(self.url(self.overdue)).status_code, 403)
        self.assertFalse(TaskOverdueDismissal.objects.exists())

    def test_anonymous_is_sent_to_login(self):
        self.client.logout()
        response = self.client.post(self.url(self.overdue))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])


class MenuAndCalendarTest(IntegrationBase):
    def test_menu_items_for_any_signed_in_user(self):
        ObjectPermission.objects.all().delete()
        home = self.client.get(reverse("home"))
        self.assertContains(home, 'href="/plugins/planning/my-work/"')
        self.assertContains(home, 'href="/plugins/planning/feed-tokens/"')
        self.assertContains(home, "My work")
        self.assertContains(home, "Calendar feeds")
        self.assertContains(home, 'href="/plugins/planning/feed-tokens/add/"')

    @override_settings(LOGIN_REQUIRED=False)
    def test_menu_items_hidden_for_anonymous(self):
        self.client.logout()
        home = self.client.get(reverse("home"))
        self.assertNotContains(home, "/plugins/planning/my-work/")
        self.assertNotContains(home, "/plugins/planning/feed-tokens/")

    def test_calendar_subscribe_link(self):
        response = self.client.get(reverse("plugins:netbox_planning:calendar"))
        self.assertContains(response, 'data-testid="calendar-subscribe"')
        self.assertContains(response, f'href="{reverse("plugins:netbox_planning:feedtoken_list")}"')
