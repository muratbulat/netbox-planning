from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Max
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from netbox.models import NetBoxModel

from ..choices import TaskPriorityChoices, TaskStatusGroupChoices
from ..constants import WEIGHT_STEP
from ..querysets import TaskQuerySet
from .mixins import NoModelDocsMixin

__all__ = ("Task",)


class Task(NoModelDocsMixin, NetBoxModel):
    """A unit of work on a board (Danbyte planning.Task). Labels are NetBox tags."""

    board = models.ForeignKey(
        to="netbox_planning.Board", on_delete=models.CASCADE, related_name="tasks", verbose_name=_("board")
    )
    status = models.ForeignKey(
        to="netbox_planning.TaskStatus", on_delete=models.RESTRICT, related_name="tasks", verbose_name=_("status")
    )
    title = models.CharField(verbose_name=_("title"), max_length=255)
    description = models.TextField(
        verbose_name=_("description"), blank=True, help_text=_("What needs to happen? Markdown works.")
    )
    priority = models.CharField(
        verbose_name=_("priority"), max_length=10, choices=TaskPriorityChoices, default=TaskPriorityChoices.NONE
    )
    assignees = models.ManyToManyField(
        to=settings.AUTH_USER_MODEL, related_name="planning_tasks", blank=True, verbose_name=_("assignees")
    )
    team = models.ForeignKey(
        to="users.Group",
        on_delete=models.SET_NULL,
        related_name="planning_tasks",
        blank=True,
        null=True,
        verbose_name=_("team"),
        help_text=_("Queue the task on a team; members see it as their work until someone is assigned."),
    )
    milestone = models.ForeignKey(
        to="netbox_planning.Milestone",
        on_delete=models.SET_NULL,
        related_name="tasks",
        blank=True,
        null=True,
        verbose_name=_("milestone"),
    )
    maintenance_window = models.ForeignKey(
        to="netbox_planning.MaintenanceWindow",
        on_delete=models.SET_NULL,
        related_name="tasks",
        blank=True,
        null=True,
        verbose_name=_("maintenance window"),
        help_text=_("The window the work runs in."),
    )
    start_date = models.DateField(verbose_name=_("start date"), blank=True, null=True)
    start_time = models.TimeField(verbose_name=_("start time"), blank=True, null=True)
    due_date = models.DateField(verbose_name=_("due date"), blank=True, null=True)
    due_time = models.TimeField(verbose_name=_("due time"), blank=True, null=True)
    weight = models.PositiveIntegerField(
        verbose_name=_("weight"), default=0, help_text=_("Order within the status column; 0 places the task last.")
    )
    created_by = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="+",
        blank=True,
        null=True,
        editable=False,
        verbose_name=_("created by"),
    )
    closed_at = models.DateTimeField(verbose_name=_("closed"), blank=True, null=True, editable=False)
    source = models.CharField(
        verbose_name=_("source"),
        max_length=50,
        blank=True,
        help_text=_("Integration namespace that owns this task, e.g. a plugin name."),
    )
    external_id = models.CharField(
        verbose_name=_("external ID"), max_length=200, blank=True, help_text=_("Identifier within the source.")
    )

    objects = TaskQuerySet.as_manager()

    clone_fields = ("board", "status", "priority", "team", "milestone", "assignees")

    class Meta:
        ordering = ("weight", "pk")
        verbose_name = _("task")
        verbose_name_plural = _("tasks")
        indexes = (
            models.Index(fields=("board", "status", "weight"), name="netbox_planning_task_column"),
            models.Index(fields=("due_date",), name="netbox_planning_task_due"),
            models.Index(fields=("source", "external_id"), name="netbox_planning_task_source"),
        )
        constraints = (
            models.UniqueConstraint(
                "source",
                "external_id",
                condition=~models.Q(source=""),
                name="netbox_planning_task_unique_source_external_id",
                violation_error_message=_("A task with this source and external ID already exists."),
            ),
        )

    def __str__(self):
        return self.title

    def get_priority_color(self):
        return TaskPriorityChoices.colors.get(self.priority)

    @property
    def is_closed(self):
        return self.status_id is not None and self.status.group in TaskStatusGroupChoices.CLOSED

    @property
    def priority_rank(self):
        return TaskPriorityChoices.RANK.get(self.priority, len(TaskPriorityChoices.RANK))

    @property
    def due_key(self):
        """Identifies the current due moment; overdue dismissals re-arm when it changes (Danbyte task_due_key)."""
        if not self.due_date:
            return ""
        if not self.due_time:
            return self.due_date.isoformat()
        return f"{self.due_date.isoformat()}T{self.due_time.strftime('%H:%M:%S')}"

    def is_overdue(self, today, now_time=None):
        if self.is_closed or not self.due_date:
            return False
        if self.due_date < today:
            return True
        return bool(self.due_date == today and self.due_time and now_time and self.due_time <= now_time)

    def clean(self):
        super().clean()
        errors = {}
        # Messages follow Danbyte planning/serializers.py:213-243.
        if self.board_id and self.status_id and self.status.board_id != self.board_id:
            errors["status"] = _("Status belongs to a different board.")
        if self.board_id and self.milestone_id and self.milestone.board_id != self.board_id:
            errors["milestone"] = _("Milestone belongs to a different board.")
        if self.start_date and self.due_date and self.due_date < self.start_date:
            errors["due_date"] = _("Due date is before the start date.")
        if self.start_time and not self.start_date:
            errors["start_time"] = _("A time needs its date.")
        if self.due_time and not self.due_date:
            errors["due_time"] = _("A time needs its date.")
        if bool(self.source) != bool(self.external_id):
            errors["external_id" if self.source else "source"] = _("Source and external ID are set together.")
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        # New tasks without an explicit weight go to the bottom of their column.
        if not self.weight and self.board_id and self.status_id:
            current = (
                Task.objects.filter(board_id=self.board_id, status_id=self.status_id)
                .exclude(pk=self.pk)
                .aggregate(m=Max("weight"))["m"]
            )
            self.weight = (current or 0) + WEIGHT_STEP
        # Track when the task entered a closed group.
        if self.status_id:
            if self.is_closed and self.closed_at is None:
                self.closed_at = timezone.now()
            elif not self.is_closed:
                self.closed_at = None
        super().save(*args, **kwargs)
