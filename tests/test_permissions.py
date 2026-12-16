"""
M1 permission acceptance tests (SECURITY_AND_PERMISSIONS.md).

NetBox's generic test cases cover unconstrained/constrained view, add, change and delete. These
tests cover what they do not: tenant separation through constraints, counts and exports that must
not reveal hidden objects, related-object references in forms and the REST API, bulk operations
on mixed visible/hidden selections, and links to infrastructure objects the user cannot view.
"""

from core.models import ObjectType
from dcim.models import Site
from django.contrib.contenttypes.models import ContentType
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APIClient
from tenancy.models import Tenant
from users.constants import TOKEN_PREFIX
from users.models import ObjectPermission, Token, User
from utilities.testing import TestCase

from netbox_planning.models import Board, Task, TaskObject, TaskStatus

P = "plugins:netbox_planning"
ACME = {"board__tenant__slug": "acme"}


def url(name, *args):
    return reverse(f"{P}:{name}", args=args)


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class PlanningPermissionTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        acme = Tenant.objects.create(name="Acme", slug="acme")
        globex = Tenant.objects.create(name="Globex", slug="globex")
        cls.acme_board = Board.objects.create(name="Acme NOC", slug="acme-noc", tenant=acme)
        cls.globex_board = Board.objects.create(name="Globex NOC", slug="globex-noc", tenant=globex)
        cls.acme_todo = cls.acme_board.statuses.get(name="To do")
        cls.globex_todo = cls.globex_board.statuses.get(name="To do")
        cls.acme_task = Task.objects.create(board=cls.acme_board, status=cls.acme_todo, title="acme-visible-task")
        cls.globex_task = Task.objects.create(
            board=cls.globex_board, status=cls.globex_todo, title="globex-hidden-task"
        )
        Task.objects.create(board=cls.globex_board, status=cls.globex_todo, title="globex-hidden-task-2")
        cls.site_visible = Site.objects.create(name="Visible site", slug="site-visible")
        cls.site_hidden = Site.objects.create(name="Hidden site", slug="site-hidden")
        cls.link_visible = TaskObject.objects.create(task=cls.acme_task, object=cls.site_visible)
        cls.link_hidden = TaskObject.objects.create(task=cls.acme_task, object=cls.site_hidden, note="secret-note")
        cls.other_user = User.objects.create_user(username="someone-else")

    def grant(self, model, actions, constraints=None):
        perm = ObjectPermission.objects.create(
            name=f"{model._meta.label_lower} {'/'.join(actions)} {constraints}",
            actions=list(actions),
            constraints=constraints,
        )
        perm.object_types.add(ObjectType.objects.get_for_model(model))
        perm.users.add(self.user)
        return perm

    def api(self):
        token = Token.objects.create(user=self.user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{token.key}.{token.token}")
        return client


class TenantSeparationUITest(PlanningPermissionTestBase):
    def setUp(self):
        super().setUp()
        self.grant(Task, ["view", "change", "delete"], ACME)
        self.grant(Board, ["view"])

    def test_list_shows_only_permitted_tasks(self):
        response = self.client.get(url("task_list"))
        self.assertHttpStatus(response, 200)
        self.assertContains(response, "acme-visible-task")
        self.assertNotContains(response, "globex-hidden-task")

    def test_direct_urls_to_hidden_task_return_404(self):
        for name in ("task", "task_edit", "task_delete", "task_changelog", "task_journal"):
            with self.subTest(view=name):
                self.assertHttpStatus(self.client.get(url(name, self.globex_task.pk)), 404)

    def test_export_excludes_hidden_tasks(self):
        response = self.client.get(url("task_list"), {"export": "table"})
        self.assertHttpStatus(response, 200)
        content = response.content.decode()
        self.assertIn("acme-visible-task", content)
        self.assertNotIn("globex-hidden-task", content)

    def test_board_counts_only_include_visible_tasks(self):
        response = self.client.get(url("board_list"))
        self.assertHttpStatus(response, 200)
        rows = {board.slug: board for board in response.context["table"].data}
        self.assertEqual(rows["acme-noc"].task_count, 1)
        self.assertEqual(rows["globex-noc"].task_count, 0)
        self.assertEqual(rows["globex-noc"].open_task_count, 0)

    def test_board_related_counts_only_include_visible_tasks(self):
        response = self.client.get(url("board", self.globex_board.pk))
        self.assertHttpStatus(response, 200)
        names = [related.name for related in response.context["related_models"]]
        self.assertNotIn("Tasks", names)

    def test_bulk_edit_cannot_touch_hidden_selection(self):
        # A selection including a hidden task is refused as a whole (the pk choice is restricted).
        self.client.post(
            url("task_bulk_edit"),
            {"pk": [self.acme_task.pk, self.globex_task.pk], "priority": "urgent", "_apply": True},
        )
        self.globex_task.refresh_from_db()
        self.assertEqual(self.globex_task.priority, "none")
        response = self.client.post(
            url("task_bulk_edit"), {"pk": [self.acme_task.pk], "priority": "urgent", "_apply": True}
        )
        self.assertHttpStatus(response, 302)
        self.acme_task.refresh_from_db()
        self.assertEqual(self.acme_task.priority, "urgent")

    def test_bulk_delete_ignores_hidden_selection(self):
        response = self.client.post(
            url("task_bulk_delete"), {"pk": [self.acme_task.pk, self.globex_task.pk], "confirm": True, "_confirm": True}
        )
        self.assertHttpStatus(response, 302)
        self.assertFalse(Task.objects.filter(pk=self.acme_task.pk).exists())
        self.assertTrue(Task.objects.filter(pk=self.globex_task.pk).exists())

    def test_global_search_hides_restricted_tasks(self):
        response = self.client.get(reverse("search"), {"q": "hidden-task"})
        self.assertHttpStatus(response, 200)
        self.assertNotContains(response, "globex-hidden-task")


class TaskFormReferenceTest(PlanningPermissionTestBase):
    """Form selectors are restricted to objects the user may view (restrict_form_fields)."""

    def form_data(self, board, status, **extra):
        return {"board": board.pk, "status": status.pk, "title": "new-task", "priority": "none", **extra}

    def test_cannot_create_task_on_hidden_board(self):
        self.grant(Task, ["add", "view"])
        self.grant(Board, ["view"], {"tenant__slug": "acme"})
        self.grant(TaskStatus, ["view"])
        response = self.client.post(url("task_add"), self.form_data(self.globex_board, self.globex_todo))
        self.assertHttpStatus(response, 200)
        self.assertFalse(Task.objects.filter(title="new-task").exists())

    def test_add_constraint_is_enforced_on_the_new_task(self):
        self.grant(Task, ["add", "view"], ACME)
        self.grant(Board, ["view"])
        self.grant(TaskStatus, ["view"])
        response = self.client.post(url("task_add"), self.form_data(self.globex_board, self.globex_todo))
        self.assertHttpStatus(response, 200)
        self.assertFalse(Task.objects.filter(title="new-task").exists())
        response = self.client.post(url("task_add"), self.form_data(self.acme_board, self.acme_todo))
        self.assertHttpStatus(response, 302)
        self.assertTrue(Task.objects.filter(title="new-task", board=self.acme_board).exists())

    def test_status_selector_is_restricted(self):
        self.grant(Task, ["add", "view"])
        self.grant(Board, ["view"])
        self.grant(TaskStatus, ["view"], ACME)
        response = self.client.post(url("task_add"), self.form_data(self.globex_board, self.globex_todo))
        self.assertHttpStatus(response, 200)
        self.assertFalse(Task.objects.filter(title="new-task").exists())

    def test_assignee_requires_view_user(self):
        self.grant(Task, ["add", "view"])
        self.grant(Board, ["view"])
        self.grant(TaskStatus, ["view"])
        data = self.form_data(self.acme_board, self.acme_todo, assignees=[self.other_user.pk])
        response = self.client.post(url("task_add"), data)
        self.assertHttpStatus(response, 200)
        self.assertFalse(Task.objects.filter(title="new-task").exists())
        self.grant(User, ["view"])
        # Viewing the user is not enough: the assignee must be able to view the task (assignment is not visibility).
        response = self.client.post(url("task_add"), data)
        self.assertHttpStatus(response, 200)
        self.assertFalse(Task.objects.filter(title="new-task").exists())
        for model in (Board, Task):
            perm = ObjectPermission.objects.create(name=f"other {model.__name__}", actions=["view"])
            perm.object_types.add(ObjectType.objects.get_for_model(model))
            perm.users.add(self.other_user)
        self.assertHttpStatus(self.client.post(url("task_add"), data), 302)
        self.assertEqual(list(Task.objects.get(title="new-task").assignees.all()), [self.other_user])


class LinkedObjectVisibilityTest(PlanningPermissionTestBase):
    def setUp(self):
        super().setUp()
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view"])
        self.grant(TaskObject, ["view", "delete"])
        self.grant(Site, ["view"], {"slug": "site-visible"})

    def test_links_to_hidden_objects_are_not_listed(self):
        response = self.client.get(url("taskobject_list"))
        self.assertHttpStatus(response, 200)
        rows = list(response.context["table"].data)
        self.assertEqual([row.pk for row in rows], [self.link_visible.pk])
        self.assertNotContains(response, "Hidden site")
        self.assertNotContains(response, "secret-note")

    def test_links_to_hidden_objects_return_404(self):
        self.assertHttpStatus(self.client.get(url("taskobject", self.link_hidden.pk)), 404)
        self.assertHttpStatus(self.client.get(url("taskobject_delete", self.link_hidden.pk)), 404)

    def test_filtering_by_hidden_object_id_reveals_nothing(self):
        response = self.client.get(
            url("taskobject_list"), {"object_type": "dcim.site", "object_id": self.site_hidden.pk}
        )
        self.assertEqual(list(response.context["table"].data), [])

    def test_task_related_counts_exclude_hidden_links(self):
        response = self.client.get(url("task", self.acme_task.pk))
        self.assertHttpStatus(response, 200)
        counts = {related.name: related.queryset.count() for related in response.context["related_models"]}
        self.assertEqual(counts.get("Linked Objects"), 1)

    def test_bulk_delete_cannot_remove_hidden_links(self):
        self.client.post(
            url("taskobject_bulk_delete"),
            {"pk": [self.link_visible.pk, self.link_hidden.pk], "confirm": True, "_confirm": True},
        )
        self.assertTrue(TaskObject.objects.filter(pk=self.link_hidden.pk).exists())

    def test_superuser_sees_all_links(self):
        self.user.is_superuser = True
        self.user.save()
        response = self.client.get(url("taskobject_list"))
        self.assertEqual(len(list(response.context["table"].data)), 2)


class LinkCreationUITest(PlanningPermissionTestBase):
    def setUp(self):
        super().setUp()
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(TaskObject, ["add", "view"])
        self.grant(Task, ["view", "change"])
        self.grant(Site, ["view"], {"slug": "site-visible"})
        self.site_ct = ContentType.objects.get_for_model(Site)

    def post(self, site, task=None):
        return self.client.post(
            url("taskobject_add"),
            {
                "task": (task or self.globex_task).pk,
                "object_type": self.site_ct.pk,
                "objects": [site.pk],
                "note": "",
            },
        )

    def test_cannot_link_hidden_object(self):
        response = self.post(self.site_hidden)
        self.assertHttpStatus(response, 200)
        self.assertFalse(TaskObject.objects.filter(object_id=self.site_hidden.pk, task=self.globex_task).exists())

    def test_can_link_visible_object(self):
        response = self.post(self.site_visible)
        self.assertHttpStatus(response, 302)
        self.assertTrue(TaskObject.objects.filter(object_id=self.site_visible.pk, task=self.globex_task).exists())

    def test_link_requires_change_on_task(self):
        ObjectPermission.objects.filter(users=self.user, actions__contains=["change"]).delete()
        self.grant(Task, ["view"])
        response = self.post(self.site_visible)
        self.assertHttpStatus(response, 200)
        self.assertFalse(TaskObject.objects.filter(task=self.globex_task).exists())


class APIPermissionTest(PlanningPermissionTestBase):
    def test_list_and_detail_respect_tenant_constraint(self):
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view"], ACME)
        client = self.api()
        response = client.get(reverse("plugins-api:netbox_planning-api:task-list"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["title"] for row in response.json()["results"]], ["acme-visible-task"])
        detail = client.get(reverse("plugins-api:netbox_planning-api:task-detail", args=[self.globex_task.pk]))
        self.assertEqual(detail.status_code, 404)

    def test_hidden_related_objects_are_rejected_like_missing_ones(self):
        self.grant(Task, ["add", "view"])
        self.grant(Board, ["view"])
        self.grant(TaskStatus, ["view"], ACME)
        client = self.api()
        list_url = reverse("plugins-api:netbox_planning-api:task-list")
        hidden = client.post(
            list_url, {"board": self.globex_board.pk, "status": self.globex_todo.pk, "title": "x"}, format="json"
        )
        missing = client.post(list_url, {"board": self.globex_board.pk, "status": 999999, "title": "x"}, format="json")
        self.assertEqual(hidden.status_code, 400)
        self.assertEqual(missing.status_code, 400)
        self.assertIn("status", hidden.json())
        self.assertFalse(Task.objects.filter(title="x").exists())

    def test_assignee_requires_view_user(self):
        self.grant(Task, ["add", "view"])
        self.grant(Board, ["view"])
        self.grant(TaskStatus, ["view"])
        client = self.api()
        data = {
            "board": self.acme_board.pk,
            "status": self.acme_todo.pk,
            "title": "y",
            "assignees": [self.other_user.pk],
        }
        response = client.post(reverse("plugins-api:netbox_planning-api:task-list"), data, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Task.objects.filter(title="y").exists())

    def test_task_object_api_hides_links_to_hidden_objects(self):
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view"])
        self.grant(TaskObject, ["view"])
        self.grant(Site, ["view"], {"slug": "site-visible"})
        client = self.api()
        response = client.get(reverse("plugins-api:netbox_planning-api:taskobject-list"))
        self.assertEqual([row["id"] for row in response.json()["results"]], [self.link_visible.pk])
        self.assertNotIn("secret-note", response.content.decode())
        detail = client.get(reverse("plugins-api:netbox_planning-api:taskobject-detail", args=[self.link_hidden.pk]))
        self.assertEqual(detail.status_code, 404)
        filtered = client.get(
            reverse("plugins-api:netbox_planning-api:taskobject-list"), {"object_id": self.site_hidden.pk}
        )
        self.assertEqual(filtered.json()["count"], 0)

    def test_cannot_link_hidden_or_missing_object_via_api(self):
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view", "change"])
        self.grant(TaskObject, ["view", "add"])
        self.grant(Site, ["view"], {"slug": "site-visible"})
        client = self.api()
        list_url = reverse("plugins-api:netbox_planning-api:taskobject-list")
        responses = {}
        for label, object_id in (("hidden", self.site_hidden.pk), ("missing", 999999)):
            responses[label] = client.post(
                list_url,
                {"task": self.globex_task.pk, "object_type": "dcim.site", "object_id": object_id},
                format="json",
            )
            self.assertEqual(responses[label].status_code, 400, label)
        # Hidden and missing targets are indistinguishable.
        self.assertEqual(responses["hidden"].json(), responses["missing"].json())
        ok = client.post(
            list_url,
            {"task": self.globex_task.pk, "object_type": "dcim.site", "object_id": self.site_visible.pk},
            format="json",
        )
        self.assertEqual(ok.status_code, 201, ok.content)

    def test_link_requires_change_on_task_via_api(self):
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view"])
        self.grant(TaskObject, ["view", "add"])
        self.grant(Site, ["view"])
        client = self.api()
        response = client.post(
            reverse("plugins-api:netbox_planning-api:taskobject-list"),
            {"task": self.globex_task.pk, "object_type": "dcim.site", "object_id": self.site_visible.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_denied_object_types_cannot_be_linked(self):
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view", "change"])
        self.grant(TaskObject, ["view", "add"])
        self.grant(User, ["view"])
        client = self.api()
        response = client.post(
            reverse("plugins-api:netbox_planning-api:taskobject-list"),
            {"task": self.acme_task.pk, "object_type": "users.user", "object_id": self.other_user.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
