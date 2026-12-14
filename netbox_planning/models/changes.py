from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from netbox.models import NetBoxModel

from ..choices import PlannedChangeKindChoices, PlannedChangeStateChoices
from ..querysets import PlannedChangeQuerySet
from .mixins import NoModelDocsMixin

__all__ = ("PlannedChange",)


class PlannedChange(NoModelDocsMixin, NetBoxModel):
    """
    A field-level edit (or a new object) recorded on a task now and applied later, after approval (DATA_MODEL
    4.10, ARCHITECTURE 4.2). Lifecycle and every write go through ``services.planned_changes``: once created only
    ``note`` and ``planned_for`` may change, and only while ``planned``; applied and cancelled rows are kept as a
    record.
    """

    task = models.ForeignKey(
        to="netbox_planning.Task", on_delete=models.CASCADE, related_name="planned_changes", verbose_name=_("task")
    )
    kind = models.CharField(
        verbose_name=_("kind"), max_length=6, choices=PlannedChangeKindChoices, default=PlannedChangeKindChoices.UPDATE
    )
    object_type = models.ForeignKey(
        to="contenttypes.ContentType", on_delete=models.PROTECT, related_name="+", verbose_name=_("object type")
    )
    object_id = models.PositiveBigIntegerField(verbose_name=_("object ID"), null=True, blank=True)
    object = GenericForeignKey(ct_field="object_type", fk_field="object_id")
    payload = models.JSONField(verbose_name=_("payload"), default=dict)
    before = models.JSONField(verbose_name=_("before"), default=dict, blank=True)
    display = models.JSONField(verbose_name=_("display"), default=list, blank=True)
    planned_for = models.DateField(verbose_name=_("planned for"), null=True, blank=True)
    state = models.CharField(
        verbose_name=_("state"),
        max_length=10,
        choices=PlannedChangeStateChoices,
        default=PlannedChangeStateChoices.PLANNED,
    )
    note = models.CharField(verbose_name=_("note"), max_length=200, blank=True)
    created_by = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("created by"),
    )
    approved_by = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("approved by"),
    )
    approved_at = models.DateTimeField(verbose_name=_("approved at"), null=True, blank=True)
    applied_by = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("applied by"),
    )
    applied_at = models.DateTimeField(verbose_name=_("applied at"), null=True, blank=True)
    created_object_id = models.PositiveBigIntegerField(verbose_name=_("created object ID"), null=True, blank=True)
    request_id = models.UUIDField(verbose_name=_("request ID"), null=True, blank=True)
    failure = models.TextField(verbose_name=_("failure"), blank=True)

    objects = PlannedChangeQuerySet.as_manager()

    class Meta:
        ordering = ("planned_for", "created", "pk")
        verbose_name = _("planned change")
        verbose_name_plural = _("planned changes")
        # Custom ObjectPermission action "approve" (NETBOX_EXTENSION_POINTS A6, SECURITY_AND_PERMISSIONS 1).
        permissions = (("approve_plannedchange", "Approve planned changes"),)
        indexes = (
            models.Index(
                fields=("object_type", "object_id"),
                condition=Q(state__in=PlannedChangeStateChoices.OPEN),
                name="netbox_planning_pc_open_obj",
            ),
            models.Index(fields=("task", "state"), name="netbox_planning_pc_task_state"),
            models.Index(fields=("state",), name="netbox_planning_pc_state"),
        )

    def __str__(self):
        labels = ", ".join(str(row.get("label") or row.get("field")) for row in self.display or [] if row)
        kind = self.get_kind_display()
        return f"#{self.pk} {kind}: {labels}" if labels else f"#{self.pk} {kind}"

    def get_absolute_url(self):
        return reverse("plugins:netbox_planning:plannedchange", args=[self.pk])

    def get_state_color(self):
        return PlannedChangeStateChoices.colors.get(self.state)

    def get_kind_color(self):
        return PlannedChangeKindChoices.colors.get(self.kind)

    def clean(self):
        if self.kind == PlannedChangeKindChoices.CREATE and self.object_id is None:
            # NetBoxModel.clean() requires both halves of a generic foreign key; a create has no object until applied.
            self._coerce_nullable_unique_chars()
            return
        super().clean()

    @property
    def effective_date(self):
        return self.planned_for or (self.task.due_date if self.task_id else None)

    @property
    def is_open(self):
        return self.state in PlannedChangeStateChoices.OPEN
