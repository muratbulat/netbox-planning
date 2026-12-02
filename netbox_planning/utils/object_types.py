"""Which NetBox object types may be linked to tasks (DATA_MODEL section 5)."""

from django.contrib.contenttypes.models import ContentType
from netbox.plugins import get_plugin_config

from ..constants import DENIED_LINK_APP_LABELS, DENIED_LINK_MODELS

__all__ = ("is_linkable", "linkable_object_types")


def _label(content_type):
    return f"{content_type.app_label}.{content_type.model}"


def linkable_object_types():
    """
    ContentType queryset of public NetBox models (core and plugins) that tasks may link to,
    minus a fixed deny-list and this plugin's own models, optionally narrowed by the
    ``linkable_models`` plugin setting (list of "app_label.model" strings).
    """
    from core.models import ObjectType

    queryset = (
        ContentType.objects.filter(pk__in=ObjectType.objects.public().values("pk"))
        .exclude(app_label__in=DENIED_LINK_APP_LABELS)
        .exclude(app_label="netbox_planning")
    )
    for label in DENIED_LINK_MODELS:
        app_label, model = label.split(".")
        queryset = queryset.exclude(app_label=app_label, model=model)
    allowed = get_plugin_config("netbox_planning", "linkable_models")
    if allowed:
        pks = [ct.pk for ct in queryset if _label(ct) in {str(item).lower() for item in allowed}]
        queryset = queryset.filter(pk__in=pks)
    return queryset.order_by("app_label", "model")


def is_linkable(content_type):
    return content_type is not None and linkable_object_types().filter(pk=content_type.pk).exists()
