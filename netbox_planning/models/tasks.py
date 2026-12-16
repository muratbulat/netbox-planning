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
from .scoping import change_scope, journal_scope

__all__ = ("Task",)


class Task(NoModelDocsMixin, NetBoxModel):
    """A unit of work on a board. Labels are NetBox tags."""

    board = models.ForeignKey(
        to="netbox_planning.Board", on_delete=models.CASCADE, related_name="tasks", verbose_name=_("board")
    )
    status = models.ForeignKey(
        to="netbox_planning.TaskStatus", on_delete=models.RESTRICT, related_name="tasks", verbose_name=_("status")
    )
    title = models.CharField(verbose_name=_("title"), max_length=255)
    description = models.TextField(
        verbose_name=_("description"), blank=True, help_text=_("Describe the work (Markdown supported).")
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
    # Reverse lookups for journal and change-record permission constraints (models/scoping.py).
    journal_entries = journal_scope("netbox_planning_task")
    object_change_scope = change_scope("netbox_planning_task")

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
        """Identifies the current due moment; overdue dismissals re-arm when it changes."""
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
        if self.board_id and self.status_id and self.status.board_id != self.board_id:
            errors["status"] = _("This status is on another board.")
        if self.board_id and self.milestone_id and self.milestone.board_id != self.board_id:
            errors["milestone"] = _("This milestone is on another board.")
        if self.start_date and self.due_date and self.due_date < self.start_date:
            errors["due_date"] = _("The due date cannot be earlier than the start date.")
        same_day = self.start_date is not None and self.start_date == self.due_date
        if same_day and self.start_time and self.due_time and self.due_time < self.start_time:
            errors["due_time"] = _("The due time cannot be earlier than the start time on the same day.")
        if self.start_time and not self.start_date:
            errors["start_time"] = _("Set a date before setting a time.")
        if self.due_time and not self.due_date:
            errors["due_time"] = _("Set a date before setting a time.")
        if bool(self.source) != bool(self.external_id):
            errors["external_id" if self.source else "source"] = _("Source and external ID are set together.")
        if "team" not in errors and self.board_id:
            from ..services.assignments import team_error

            if message := team_error(self):
                errors["team"] = message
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
        # Track when the task entered its current closed group: reopening clears the time, and switching between
        # completed and cancelled stamps it again (services.tasks.closure reads the change that set it).
        if self.status_id:
            if not self.is_closed:
                self.closed_at = None
            elif self.closed_at is None or self._closed_group_changed():
                self.closed_at = timezone.now()
        super().save(*args, **kwargs)

    def _closed_group_changed(self):
        """True if the stored task is closed in the other closed group (completed <-> cancelled)."""
        if self.pk is None:
            return False
        stored = Task.objects.filter(pk=self.pk).values_list("status__group", flat=True).first()
        return stored in TaskStatusGroupChoices.CLOSED and stored != self.status.group
