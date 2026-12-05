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
