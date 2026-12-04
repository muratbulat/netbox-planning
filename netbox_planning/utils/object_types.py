"""Which NetBox object types may be linked to tasks (DATA_MODEL section 5)."""

from django.contrib.contenttypes.models import ContentType
from netbox.plugins import get_plugin_config

from ..constants import DENIED_LINK_APP_LABELS, DENIED_LINK_MODELS, DENIED_PLAN_APP_LABELS, DENIED_PLAN_MODELS

__all__ = ("is_linkable", "is_plan_denied", "is_plannable", "linkable_object_types", "plannable_object_types")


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


def is_plan_denied(content_type):
    """True for types that may never be planned (DENIED_PLAN_*), independent of settings and of ObjectType."""
    if content_type is None:
        return True
    return content_type.app_label in DENIED_PLAN_APP_LABELS or _label(content_type) in DENIED_PLAN_MODELS


def plannable_object_types():
    """
    ContentType queryset of public models whose objects a planned change may edit or create (DATA_MODEL 5):
    public NetBox models with a REST serializer, minus the hard deny-list, optionally narrowed by the
    ``plannable_models`` plugin setting ("app_label.model" strings).
    """
    from core.models import ObjectType
    from netbox.api.exceptions import SerializerNotFound
    from utilities.api import get_serializer_for_model

    queryset = ContentType.objects.filter(pk__in=ObjectType.objects.public().values("pk")).exclude(
        app_label__in=DENIED_PLAN_APP_LABELS
    )
    for label in DENIED_PLAN_MODELS:
        app_label, model = label.split(".")
        queryset = queryset.exclude(app_label=app_label, model=model)
    allowed = {str(item).lower() for item in (get_plugin_config("netbox_planning", "plannable_models") or ())}
    pks = []
    for ct in queryset:
        if allowed and _label(ct) not in allowed:
            continue
        model = ct.model_class()
        if model is None:
            continue
        try:
            get_serializer_for_model(model)
        except SerializerNotFound:  # no REST serializer: cannot be validated, so cannot be planned
            continue
        pks.append(ct.pk)
    return ContentType.objects.filter(pk__in=pks).order_by("app_label", "model")


def is_plannable(content_type):
    return (
        content_type is not None
        and not is_plan_denied(content_type)
        and plannable_object_types().filter(pk=content_type.pk).exists()
    )
