"""
Query efficiency of the M2 paths on heavily linked objects (synthetic data, isolated test database): the number of
queries must not grow with the number of linked tasks, links or references. Set NBP_REPORT_QUERIES=1 to print the
counts. These are query counts on the test runner, not throughput measurements.
"""

import os

from core.models import ObjectType
from dcim.models import Site
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient
from users.constants import TOKEN_PREFIX
from users.models import ObjectPermission, Token
from utilities.testing import TestCase

from netbox_planning.models import Board, Task, TaskObject, TaskReference, TaskStatus
from netbox_planning.services import linking

REPORT = os.environ.get("NBP_REPORT_QUERIES")


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class HeavilyLinkedQueryCountTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="NOC", slug="noc")
        cls.todo = cls.board.statuses.get(name="To do")
        cls.hub = Site.objects.create(name="Hub", slug="hub")
        cls.sites = [Site.objects.create(name=f"S{n}", slug=f"s{n}") for n in range(200)]

    def setUp(self):
        super().setUp()
        for model in (Board, TaskStatus, Task, TaskObject, TaskReference, Site):
            perm = ObjectPermission.objects.create(name=model._meta.label_lower, actions=["view", "add", "change"])
            perm.object_types.add(ObjectType.objects.get_for_model(model))
            perm.users.add(self.user)
        token = Token.objects.create(user=self.user)
        self.api = APIClient()
        self.api.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{token.key}.{token.token}")

    def add_tasks(self, count, links_each=1):
        for number in range(count):
            task = Task.objects.create(board=self.board, status=self.todo, title=f"T{Task.objects.count()}-{number}")
            task.assignees.add(self.user)
            TaskObject.objects.create(task=task, object=self.hub)
            for site in self.sites[: links_each - 1]:
                TaskObject.objects.create(task=task, object=site)
            TaskReference.objects.create(task=task, scheme="ticket", identifier=f"INC-{task.pk}")

    def queries(self, call):
        with CaptureQueriesContext(connection) as captured:
            response = call()
        self.assertIn(response.status_code, (200, 201), getattr(response, "content", b"")[:300])
        return len(captured)

    def compare(self, label, call, grow):
        call()  # warm-up: per-process caches (content types, user config) are filled on the first request
        small = self.queries(call)
        grow()
        large = self.queries(call)
        if REPORT:
            print(f"\nQUERIES {label}: {small} -> {large}")
        self.assertEqual(small, large, label)

    def test_tasks_tab(self):
        url = reverse("dcim:site_planning_tasks", args=[self.hub.pk]) + "?state=all&per_page=100"
        self.add_tasks(2)
        self.compare("tasks tab (2 -> 52 linked tasks)", lambda: self.client.get(url), lambda: self.add_tasks(50))

    def test_object_page_badge_and_panel(self):
        self.add_tasks(2)
        self.compare(
            "site page with tab badge (2 -> 52 linked tasks)",
            lambda: self.client.get(self.hub.get_absolute_url()),
            lambda: self.add_tasks(50),
        )

    def test_rest_filter_by_linked_object(self):
        url = reverse("plugins-api:netbox_planning-api:task-list") + f"?object_type=dcim.site&object_id={self.hub.pk}"
        self.add_tasks(2)
        self.compare("REST tasks by linked object (2 -> 52)", lambda: self.api.get(url), lambda: self.add_tasks(50))

    def test_rest_detail_with_many_links(self):
        self.add_tasks(1, links_each=2)
        task = Task.objects.get()
        url = reverse("plugins-api:netbox_planning-api:task-detail", args=[task.pk])

        def grow():
            for site in self.sites[1:150]:
                TaskObject.objects.create(task=task, object=site)

        self.compare("REST task detail (2 -> 151 links)", lambda: self.api.get(url), grow)

    def test_graphql_list(self):
        query = """{ planning_task_list { title board { name } status { name } assignees { username }
                    object_links { object_id } references { identifier } } }"""
        self.add_tasks(2, links_each=3)
        self.compare(
            "GraphQL task list with relations (2 -> 52 tasks)",
            lambda: self.api.post(reverse("graphql"), {"query": query}, format="json"),
            lambda: self.add_tasks(50, links_each=3),
        )

    def test_link_many_objects_at_once(self):
        task = Task.objects.create(board=self.board, status=self.todo, title="Bulk")
        site_type = ContentType.objects.get_for_model(Site)
        specs = [linking.LinkSpec(object_type=site_type, object_id=site.pk) for site in self.sites]
        with CaptureQueriesContext(connection) as captured:
            result = linking.link_objects(self.user, task, specs)
        self.assertEqual(len(result.created), 200)
        if REPORT:
            print(f"\nQUERIES link 200 objects in one call: {len(captured)}")
        # One INSERT per link (each is change-logged) plus a constant overhead: no per-link lookups.
        self.assertLess(len(captured), 200 * 3 + 30)

    def test_delete_heavily_linked_object(self):
        self.add_tasks(100)
        hub_id = self.hub.pk
        with CaptureQueriesContext(connection) as captured:
            self.hub.delete()
        self.assertFalse(TaskObject.objects.filter(object_id=hub_id, object_type__model="site").exists())
        self.assertEqual(Task.objects.count(), 100)
        if REPORT:
            print(f"\nQUERIES delete a site linked to 100 tasks: {len(captured)}")
