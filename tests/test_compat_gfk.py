"""NetBox 4.7.0 compatibility of the generic-foreign-key REST field (CI matrix: NetBox v4.7.0 / Python 3.12)."""

from pathlib import Path
from unittest import mock

from dcim.models import Site
from django.test import RequestFactory, SimpleTestCase
from netbox.api.exceptions import SerializerNotFound
from netbox.api.gfk_fields import GFKSerializerField

from netbox_planning.api import serializers


class OptionalGFKSerializerFieldTest(SimpleTestCase):
    def _field(self):
        field = serializers.OptionalGFKSerializerField(read_only=True)
        field._context = {"request": RequestFactory().get("/")}
        return field

    def test_constructed_without_4_7_6_only_keyword(self):
        # 4.7.0's GFKSerializerField.__init__ forwards every keyword to DRF Field, which rejects
        # allow_missing_serializer; the plugin must not pass it anywhere.
        package = Path(serializers.__file__).resolve().parents[1]
        for path in package.rglob("*.py"):
            self.assertNotIn("allow_missing_serializer=", path.read_text(encoding="utf-8"), str(path))
        for serializer in (serializers.TaskObjectSerializer, serializers.MaintenanceImpactSerializer):
            self.assertIsInstance(serializer().fields["object"], serializers.OptionalGFKSerializerField)
            self.assertIsInstance(serializer().fields["object"], GFKSerializerField)

    def test_model_without_serializer_renders_null(self):
        field = self._field()
        with mock.patch("netbox.api.gfk_fields.get_serializer_for_model", side_effect=SerializerNotFound("x")):
            self.assertIsNone(field.to_representation(Site(pk=1, name="s", slug="s")))

    def test_none_and_known_model(self):
        field = self._field()
        self.assertIsNone(field.to_representation(None))
        nested = mock.Mock()
        nested.return_value.to_representation.return_value = {"id": 1}
        with mock.patch("netbox.api.gfk_fields.get_serializer_for_model", return_value=nested):
            self.assertEqual(field.to_representation(Site(pk=1, name="s", slug="s")), {"id": 1})


class MigrationDependencyBaselineTest(SimpleTestCase):
    """
    The plugin supports NetBox 4.7.0 (min_version): its migrations may depend only on NetBox migrations that 4.7.0
    ships. makemigrations records the newest core migration present when it runs (on 4.7.6 that was extras 0145,
    added in 4.7.4), which made `migrate` fail on 4.7.0 with NodeNotFoundError; lower such dependencies by hand.
    """

    # Newest migration of each app in NetBox v4.7.0 (git ls-tree v4.7.0 netbox/<app>/migrations).
    NETBOX_4_7_0 = {
        "circuits": "0060",
        "core": "0026",
        "dcim": "0250",
        "extras": "0144",
        "ipam": None,
        "tenancy": "0026",
        "users": "0016",
        "virtualization": None,
    }

    def test_dependencies_exist_in_netbox_4_7_0(self):
        from django.db.migrations.loader import MigrationLoader

        loader = MigrationLoader(None, ignore_no_migrations=True)
        for (app, name), migration in loader.disk_migrations.items():
            if app != "netbox_planning":
                continue
            for dep_app, dep_name in migration.dependencies:
                if dep_app not in self.NETBOX_4_7_0 or dep_name.startswith("__"):  # __first__: swappable user
                    continue
                newest = self.NETBOX_4_7_0[dep_app]
                self.assertIsNotNone(newest, f"{name} depends on {dep_app}; add its 4.7.0 baseline")
                self.assertLessEqual(dep_name[:4], newest, f"{name} depends on {dep_app}.{dep_name} (after 4.7.0)")
