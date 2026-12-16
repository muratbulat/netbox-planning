from django.contrib.contenttypes.fields import GenericForeignKey
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy
from netbox.models import ChangeLoggedModel

from ..choices import TaskReferenceSchemeChoices
from ..querysets import TaskObjectQuerySet, TaskReferenceQuerySet
from ..utils.object_types import is_linkable
from .scoping import change_scope

__all__ = (
    "TaskObject",
    "TaskReference",
)


class TaskObject(ChangeLoggedModel):
    """Links a task to any NetBox object."""

    task = models.ForeignKey(
        to="netbox_planning.Task", on_delete=models.CASCADE, related_name="object_links", verbose_name=_("task")
    )
    object_type = models.ForeignKey(
        to="contenttypes.ContentType", on_delete=models.PROTECT, related_name="+", verbose_name=_("object type")
    )
    object_id = models.PositiveBigIntegerField(verbose_name=_("object ID"))
    object = GenericForeignKey(ct_field="object_type", fk_field="object_id")
    note = models.CharField(verbose_name=_("note"), max_length=200, blank=True)

    objects = TaskObjectQuerySet.as_manager()
    object_change_scope = change_scope("netbox_planning_taskobject")

    class Meta:
        ordering = ("task", "object_type", "object_id")
        # Matches the navigation label (M1 browser verification, D2).
        verbose_name = _("linked object")
        verbose_name_plural = _("linked objects")
        indexes = (models.Index(fields=("object_type", "object_id"), name="netbox_planning_taskobject_obj"),)
        constraints = (
            models.UniqueConstraint(
                "task",
                "object_type",
                "object_id",
                name="netbox_planning_taskobject_unique",
                violation_error_message=_("This object is already linked to the task."),
            ),
        )

    def __str__(self):
        # Rendered only for links the viewer may see (see TaskObjectQuerySet.restrict).
        target = self.object
        return f"{self.task} → {target}" if target is not None else str(self.task)

    def get_absolute_url(self):
        return reverse("plugins:netbox_planning:taskobject", args=[self.pk])

    def clean(self):
        if self.object_type_id and not is_linkable(self.object_type):
            raise ValidationError({"object_type": _("Objects of this type cannot be linked to tasks.")})
        if self.pk:
            original = TaskObject.objects.filter(pk=self.pk).values("task_id", "object_type_id", "object_id").first()
            if original and (
                original["task_id"] != self.task_id
                or original["object_type_id"] != self.object_type_id
                or original["object_id"] != self.object_id
            ):
                raise ValidationError(_("A link's object is fixed; delete the link and create a new one."))
        # Validates that the target exists (BaseModel.clean).
        super().clean()


class TaskReference(ChangeLoggedModel):
    """An external identifier attached to a task, e.g. a CVE or ticket (extension)."""

    task = models.ForeignKey(
        to="netbox_planning.Task", on_delete=models.CASCADE, related_name="references", verbose_name=_("task")
    )
    scheme = models.CharField(verbose_name=_("scheme"), max_length=30, choices=TaskReferenceSchemeChoices)
    identifier = models.CharField(verbose_name=pgettext_lazy("netbox_planning", "identifier"), max_length=100)
    link = models.URLField(verbose_name=_("link"), max_length=500, blank=True)
    note = models.CharField(verbose_name=_("note"), max_length=200, blank=True)

    objects = TaskReferenceQuerySet.as_manager()
    object_change_scope = change_scope("netbox_planning_taskreference")

    class Meta:
        ordering = ("task", "scheme", "identifier")
        verbose_name = _("reference")
        verbose_name_plural = _("references")
        indexes = (models.Index(fields=("scheme", "identifier"), name="netbox_planning_taskref_ident"),)
        constraints = (
            models.UniqueConstraint(
                "task",
                "scheme",
                "identifier",
                name="netbox_planning_taskreference_unique",
                violation_error_message=_("The task already has this reference."),
            ),
        )

    def __str__(self):
        return self.identifier

    def get_absolute_url(self):
        return reverse("plugins:netbox_planning:taskreference", args=[self.pk])

    def clean(self):
        super().clean()
        self.identifier = (self.identifier or "").strip()
        if self.scheme in TaskReferenceSchemeChoices.UPPERCASE:
            self.identifier = self.identifier.upper()

    def save(self, *args, **kwargs):
        self.identifier = (self.identifier or "").strip()
        if self.scheme in TaskReferenceSchemeChoices.UPPERCASE:
            self.identifier = self.identifier.upper()
        super().save(*args, **kwargs)
