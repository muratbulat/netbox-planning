"""
OpenAPI descriptions for fields that DRF introspection cannot describe on its own.

- ``impacts`` takes a list of impact specs on create and returns the visible impacts on single-window responses
  (absent from lists, so not required in the response schema).
- ``tasks`` returns the visible tasks in brief form.
- A task's ``object_links`` and ``references`` list the visible links and references on single-task responses.
"""

from drf_spectacular.extensions import OpenApiSerializerFieldExtension
from drf_spectacular.plumbing import build_array_type


class WindowImpactsFieldExtension(OpenApiSerializerFieldExtension):
    target_class = "netbox_planning.api.serializers.WindowImpactsField"

    def map_serializer_field(self, auto_schema, direction):
        from .serializers import ImpactSpecSerializer, WindowImpactSerializer

        serializer = ImpactSpecSerializer() if direction == "request" else WindowImpactSerializer()
        return build_array_type(auto_schema.resolve_serializer(serializer, direction).ref)


class WindowTasksFieldExtension(OpenApiSerializerFieldExtension):
    target_class = "netbox_planning.api.serializers.WindowTasksField"

    def map_serializer_field(self, auto_schema, direction):
        from .serializers import TaskSerializer

        return build_array_type(auto_schema.resolve_serializer(TaskSerializer(nested=True), direction).ref)


class TaskLinksFieldExtension(OpenApiSerializerFieldExtension):
    """``object_links`` of a task: the visible links, on single-task responses only."""

    target_class = "netbox_planning.api.serializers.TaskLinksField"

    def map_serializer_field(self, auto_schema, direction):
        from .serializers import TaskLinkSerializer

        return build_array_type(auto_schema.resolve_serializer(TaskLinkSerializer(), direction).ref)


class TaskReferencesFieldExtension(OpenApiSerializerFieldExtension):
    """``references`` of a task: the visible references, on single-task responses only."""

    target_class = "netbox_planning.api.serializers.TaskReferencesField"

    def map_serializer_field(self, auto_schema, direction):
        from .serializers import TaskReferenceItemSerializer

        return build_array_type(auto_schema.resolve_serializer(TaskReferenceItemSerializer(), direction).ref)
