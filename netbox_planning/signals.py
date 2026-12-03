"""
Signal receivers, connected in NetBoxPlanningConfig.ready().

Linked-object cleanup (DATA_MODEL.md 4.5). Task links point at their targets through a generic foreign key, which
the database cannot cascade, and NetBox core models have no GenericRelation to the plugin. A ``pre_delete``
receiver therefore removes the links of every object being deleted, the pattern NetBox uses for its own generic
relations. It runs for single deletes, bulk deletes and cascades alike (Django sends ``pre_delete`` for every
collected object), in the deleting transaction: if the deletion rolls back, the links are kept.

Each link is deleted with ``delete()``, so NetBox records the usual ObjectChange (attributed to the deleting
request's user). The task gets a journal entry that names neither the object nor its type: the people who can
read the task's journal may not be allowed to see what was linked. The task and its other links and references
are untouched.

Impacts of maintenance windows (MaintenanceImpact) are deliberately left alone here: see
docs/architecture/DATA_MODEL.md 4.9.
"""

from django.contrib.contenttypes.models import ContentType
from django.db.models.signals import pre_delete
from django.utils.translation import gettext as _

from .constants import DENIED_LINK_APP_LABELS, DENIED_LINK_MODELS

__all__ = ("remove_links_to_deleted_object",)

#: Models whose deletion never needs the lookup (they can never be linked).
_SKIPPED_APPS = frozenset((*DENIED_LINK_APP_LABELS, "netbox_planning"))
_SKIPPED_MODELS = frozenset(DENIED_LINK_MODELS)


def remove_links_to_deleted_object(sender, instance, using=None, **kwargs):
    meta = sender._meta
    if meta.app_label in _SKIPPED_APPS or meta.label_lower in _SKIPPED_MODELS or instance.pk is None:
        return
    from extras.choices import JournalEntryKindChoices
    from extras.models import JournalEntry

    from .models import TaskObject

    content_type = ContentType.objects.db_manager(using).get_for_model(sender)
    links = list(
        TaskObject.objects.using(using).filter(object_type=content_type, object_id=instance.pk).select_related("task")
    )
    for link in links:
        task = link.task
        link.delete()
        JournalEntry.objects.using(using).create(
            assigned_object=task,
            kind=JournalEntryKindChoices.KIND_INFO,
            comments=_("A linked object was deleted, so its link was removed."),
        )


def connect():
    pre_delete.connect(remove_links_to_deleted_object, dispatch_uid="netbox_planning.remove_links_to_deleted_object")
