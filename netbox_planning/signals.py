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

Notifications (M5, services.notifications): assignees added (any write path: forms, bulk edit, REST, drawer,
integration API; both sides of the many-to-many), the team set or changed (also on create) and journal entries
created on a task (comments and ``@mentions``; entries without an author, such as the link-removal note above, notify
nobody). Receivers only schedule the delivery for after the commit.

Outgoing integration signals (API_SPECIFICATION 9): ``task_created(task, user)``,
``task_status_changed(task, old_status, new_status, user)`` and ``task_closed(task, user)``, sent with
``send_robust`` after the change commits (a failing receiver is logged and does not affect the change or other
receivers). ``user`` is the user of the active request context (web, API, integration API, job), else None (for
``task_created`` the task's creator). ``QuerySet.update()`` and ``bulk_create()`` send no model signals and are not
reported.
"""

import logging

from django.apps import apps as global_apps
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db.models.signals import m2m_changed, post_save, pre_delete, pre_save
from django.dispatch import Signal
from django.utils.translation import gettext as _

from .constants import DENIED_LINK_APP_LABELS, DENIED_LINK_MODELS

__all__ = (
    "planned_change_applied",
    "remove_links_to_deleted_object",
    "task_closed",
    "task_created",
    "task_status_changed",
)

logger = logging.getLogger("netbox_planning.signals")

#: kwargs: task, user
task_created = Signal()
#: kwargs: task, old_status, new_status, user
task_status_changed = Signal()
#: kwargs: task, user
task_closed = Signal()
#: kwargs: change, user (M6; sent by services.planned_changes.apply after the commit)
planned_change_applied = Signal()

#: Models whose deletion never needs the lookup (they can never be linked).
_SKIPPED_APPS = frozenset((*DENIED_LINK_APP_LABELS, "netbox_planning"))
_SKIPPED_MODELS = frozenset(DENIED_LINK_MODELS)


def remove_links_to_deleted_object(sender, instance, using=None, **kwargs):
    meta = sender._meta
    if meta.app_label in _SKIPPED_APPS or meta.label_lower in _SKIPPED_MODELS or instance.pk is None:
        return
    # Only models of the project's app registry can be linked. Others are Django's migration recorder (whose rows
    # `migrate` deletes while unapplying, when the plugin's own tables may already be half rolled back) and the
    # historical models of migration code: querying TaskObject for them broke `migrate netbox_planning zero`.
    if meta.apps is not global_apps:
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


#
# Tasks: integration signals and team notifications
#


def _send_after_commit(signal, **kwargs):
    def send():
        for receiver, result in signal.send_robust(sender=kwargs["task"].__class__, **kwargs):
            if isinstance(result, Exception):
                logger.error("Receiver %r of a planning signal failed: %r", receiver, result, exc_info=result)

    transaction.on_commit(send)


def remember_task_state(sender, instance, raw=False, **kwargs):
    """Before a task is saved: its stored team, status and closed state (for the post_save receiver)."""
    if raw or instance._state.adding or instance.pk is None:
        instance._nbp_before = None
        return
    instance._nbp_before = sender.objects.filter(pk=instance.pk).values("team_id", "status_id", "closed_at").first()


def task_saved(sender, instance, created=False, raw=False, **kwargs):
    if raw:
        return
    from .services import notifications

    actor = notifications.current_actor()
    before = getattr(instance, "_nbp_before", None)
    instance._nbp_before = None
    if created or before is None:
        _send_after_commit(task_created, task=instance, user=actor or instance.created_by)
        if instance.closed_at is not None:  # M7: a task created already closed is reported as closed too
            _send_after_commit(task_closed, task=instance, user=actor or instance.created_by)
        if instance.team_id:
            notifications.schedule(notifications.events.TASK_QUEUED, instance, actor=actor, team_id=instance.team_id)
        return
    if instance.team_id and instance.team_id != before["team_id"]:
        notifications.schedule(notifications.events.TASK_QUEUED, instance, actor=actor, team_id=instance.team_id)
    if instance.status_id != before["status_id"]:
        from .models import TaskStatus

        old_status = TaskStatus.objects.filter(pk=before["status_id"]).first()
        _send_after_commit(
            task_status_changed, task=instance, old_status=old_status, new_status=instance.status, user=actor
        )
    if instance.closed_at is not None and before["closed_at"] is None:
        _send_after_commit(task_closed, task=instance, user=actor)


def assignees_changed(sender, instance, action, reverse, model, pk_set, **kwargs):
    """Assignees added through either side of Task.assignees (``task.assignees.add`` or ``user.planning_tasks``)."""
    if action != "post_add" or not pk_set:
        return
    from .models import Task
    from .services import notifications

    actor = notifications.current_actor()
    if not reverse:
        notifications.schedule(notifications.events.TASK_ASSIGNED, instance, actor=actor, user_ids=pk_set)
        return
    occurrence = notifications.occurrence_id(instance)
    for task in Task.objects.filter(pk__in=pk_set):
        notifications.schedule(
            notifications.events.TASK_ASSIGNED, task, actor=actor, user_ids=(instance.pk,), occurrence=occurrence
        )


def journal_entry_created(sender, instance, created=False, raw=False, **kwargs):
    """A journal entry with an author on a task: comment and mention notifications."""
    if not created or raw or not instance.created_by_id:
        return
    from .models import Task
    from .services import notifications

    if instance.assigned_object_type_id != ContentType.objects.get_for_model(Task).pk:
        return
    task = Task.objects.filter(pk=instance.assigned_object_id).first()
    if task is None:
        return
    for event_type in (notifications.events.TASK_COMMENTED, notifications.events.TASK_MENTIONED):
        notifications.schedule(event_type, task, actor=instance.created_by, entry_id=instance.pk)


def connect():
    from extras.models import JournalEntry

    from .models import Board, Task
    from .services import assignments, privacy, workspaces

    privacy.connect()
    m2m_changed.connect(
        assignments.guard_assignees, sender=Task.assignees.through, dispatch_uid="netbox_planning.guard_assignees"
    )

    pre_save.connect(workspaces.remember_owner, sender=Board, dispatch_uid="netbox_planning.remember_board_owner")
    post_save.connect(
        workspaces.enforce_owner_policy, sender=Board, dispatch_uid="netbox_planning.enforce_board_owner_policy"
    )
    pre_delete.connect(remove_links_to_deleted_object, dispatch_uid="netbox_planning.remove_links_to_deleted_object")
    pre_save.connect(remember_task_state, sender=Task, dispatch_uid="netbox_planning.remember_task_state")
    post_save.connect(task_saved, sender=Task, dispatch_uid="netbox_planning.task_saved")
    m2m_changed.connect(
        assignees_changed, sender=Task.assignees.through, dispatch_uid="netbox_planning.assignees_changed"
    )
    post_save.connect(journal_entry_created, sender=JournalEntry, dispatch_uid="netbox_planning.journal_entry_created")
