"""
OpenAPI schema of the plugin's REST API (drf-spectacular, as NetBox serves it at /api/schema/).

Guards the maintenance window representation: ``impacts`` (request: impact specs; response: visible impacts,
single-window responses only, so optional) and ``tasks`` (brief tasks), the ``ingest`` action, schema validity,
no generator warnings for plugin components, and agreement between the schema and real responses.
"""

from drf_spectacular.drainage import GENERATOR_STATS
from drf_spectacular.settings import spectacular_settings
from drf_spectacular.validation import validate_schema

from netbox_planning.models import Board, MaintenanceImpact, MaintenanceWindow, Task

from .test_maintenance_integration import MaintenanceIntegrationBase, soon

PREFIX = "/api/plugins/planning/"
_schema = None
_messages = None


def generated():
    """Generate the full schema once per test run; return it with the generator's warnings and errors."""
    global _schema, _messages
    if _schema is None:
        GENERATOR_STATS.reset()
        generator = spectacular_settings.DEFAULT_GENERATOR_CLASS()
        _schema = generator.get_schema(request=None, public=True)
        _messages = [str(m) for m in (*GENERATOR_STATS._warn_cache, *GENERATOR_STATS._error_cache)]
        GENERATOR_STATS.reset()
    return _schema, _messages


def component(name):
    return generated()[0]["components"]["schemas"][name]


def ref(name):
    return f"#/components/schemas/{name}"


class SchemaStructureTest(MaintenanceIntegrationBase):
    def test_schema_is_valid_openapi(self):
        validate_schema(generated()[0])

    def test_no_generator_warnings_for_plugin(self):
        names = ("planning", "MaintenanceWindow", "MaintenanceImpact", "WindowImpact", "ImpactSpec", "Task", "Board")
        plugin = [m for m in generated()[1] if any(n in m for n in names)]
        self.assertEqual(plugin, [])

    def test_window_response_impacts_and_tasks(self):
        window = component("MaintenanceWindow")
        props = window["properties"]
        self.assertEqual(props["impacts"]["type"], "array")
        self.assertEqual(props["impacts"]["items"], {"$ref": ref("WindowImpact")})
        # Absent from list responses, so not required.
        self.assertNotIn("impacts", window["required"])
        self.assertEqual(props["tasks"]["type"], "array")
        self.assertEqual(props["tasks"]["items"], {"$ref": ref("BriefTask")})
        self.assertTrue(props["tasks"]["readOnly"])
        self.assertIn("tasks", window["required"])

    def test_window_request_impacts(self):
        for name in ("MaintenanceWindowRequest", "WritableMaintenanceWindowRequest"):
            props = component(name)["properties"]
            self.assertEqual(props["impacts"]["items"], {"$ref": ref("ImpactSpecRequest")}, name)
            self.assertNotIn("tasks", props, name)
        spec = component("ImpactSpecRequest")
        self.assertEqual(set(spec["properties"]), {"object_type", "object_id", "level", "note"})
        self.assertEqual(set(spec["required"]), {"object_type", "object_id"})

    def test_window_impact_component(self):
        impact = component("WindowImpact")
        self.assertEqual(
            set(impact["properties"]), {"id", "url", "display", "object_type", "object_id", "object", "level", "note"}
        )
        self.assertNotIn("window", impact["properties"])

    def test_list_uses_the_same_component(self):
        listing = component("PaginatedMaintenanceWindowList")
        self.assertEqual(listing["properties"]["results"]["items"], {"$ref": ref("MaintenanceWindow")})

    def test_ingest_operation(self):
        operation = generated()[0]["paths"][PREFIX + "maintenance-windows/ingest/"]["post"]
        body = operation["requestBody"]["content"]["application/json"]["schema"]
        self.assertEqual(body, {"$ref": ref("MaintenanceWindowRequest")})
        for code in ("200", "201"):
            schema = operation["responses"][code]["content"]["application/json"]["schema"]
            self.assertEqual(schema, {"$ref": ref("MaintenanceWindow")}, code)

    def test_no_internal_docstrings_in_descriptions(self):
        schemas = generated()[0]["components"]["schemas"]
        leaked = [
            name for name, value in schemas.items() if "get_related_object_by_attrs" in value.get("description", "")
        ]
        self.assertEqual(leaked, [])


class SchemaMatchesResponsesTest(MaintenanceIntegrationBase):
    """Real responses use exactly the fields the schema documents."""

    def setUp(self):
        super().setUp()
        self.grant_windows("view")
        self.grant_impacts("view")
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view"])
        self.see_sites("core")
        self.window = MaintenanceWindow.objects.create(name="Splice", starts_at=soon(24), ends_at=soon(26))
        MaintenanceImpact.objects.create(window=self.window, object=self.core, level="degraded")
        MaintenanceImpact.objects.create(window=self.window, object=self.secret)  # target hidden from the user
        board = Board.objects.create(name="Ops", slug="ops")
        Task.objects.create(
            board=board, status=board.statuses.first(), title="Swap optics", maintenance_window=self.window
        )

    def test_detail_response_matches_schema(self):
        data = self.api().get(f"{PREFIX}maintenance-windows/{self.window.pk}/").json()
        self.assertLessEqual(set(data), set(component("MaintenanceWindow")["properties"]))
        self.assertEqual(len(data["impacts"]), 1)  # the impact on the hidden site is not listed
        self.assertEqual(set(data["impacts"][0]), set(component("WindowImpact")["properties"]))
        self.assertEqual(data["impacts"][0]["object_id"], self.core.pk)
        self.assertEqual(len(data["tasks"]), 1)
        self.assertLessEqual(set(data["tasks"][0]), set(component("BriefTask")["properties"]))

    def test_list_response_omits_impacts(self):
        data = self.api().get(f"{PREFIX}maintenance-windows/").json()
        row = data["results"][0]
        self.assertNotIn("impacts", row)
        self.assertLessEqual(set(row), set(component("MaintenanceWindow")["properties"]))
        self.assertEqual(len(row["tasks"]), 1)

    def test_brief_response_omits_impacts_and_tasks(self):
        row = self.api().get(f"{PREFIX}maintenance-windows/{self.window.pk}/?brief=true").json()
        self.assertEqual(set(row), set(component("BriefMaintenanceWindow")["properties"]))

    def test_nested_window_in_impact_has_no_impacts(self):
        impact = MaintenanceImpact.objects.get(window=self.window, object_id=self.core.pk)
        data = self.api().get(f"{PREFIX}maintenance-impacts/{impact.pk}/").json()
        self.assertNotIn("impacts", data["window"])
        self.assertNotIn("tasks", data["window"])


class WindowListPrefetchTest(MaintenanceIntegrationBase):
    """NetBox derives prefetches from serializer field names; impacts and tasks must not be prefetched unrestricted."""

    def test_no_unrestricted_prefetch_of_impacts_or_tasks(self):
        from utilities.api import get_prefetches_for_serializer

        from netbox_planning.api.serializers import MaintenanceWindowSerializer

        prefetches = get_prefetches_for_serializer(MaintenanceWindowSerializer)
        self.assertNotIn("impacts", prefetches)
        self.assertNotIn("tasks", prefetches)
