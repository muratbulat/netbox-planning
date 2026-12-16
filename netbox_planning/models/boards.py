from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models.functions import Lower
from django.utils.translation import gettext_lazy as _
from netbox.models import NetBoxModel, PrimaryModel
from utilities.fields import ColorField

from ..choices import TaskStatusGroupChoices
from ..constants import DEFAULT_STATUSES
from ..querysets import BoardScopedQuerySet, TaskStatusQuerySet
from .mixins import NoModelDocsMixin
from .scoping import change_scope, journal_scope

__all__ = (
    "Board",
    "Milestone",
    "TaskStatus",
)


class Board(NoModelDocsMixin, PrimaryModel):
    """A planning board: a kanban surface for a team or project."""

    name = models.CharField(verbose_name=_("name"), max_length=100, unique=True)
    slug = models.SlugField(verbose_name=_("slug"), max_length=100, unique=True)
    tenant = models.ForeignKey(
        to="tenancy.Tenant",
        on_delete=models.PROTECT,
        related_name="planning_boards",
        blank=True,
        null=True,
        verbose_name=_("tenant"),
    )

    # Reverse lookups for journal and change-record permission constraints (models/scoping.py).
    journal_entries = journal_scope("netbox_planning_board")
    object_change_scope = change_scope("netbox_planning_board")

    clone_fields = ("tenant", "description")

    class Meta:
        ordering = ("name",)
        verbose_name = _("board")
        verbose_name_plural = _("boards")

    def __str__(self):
        return self.name

    @property
    def workspace_kind(self):
        """
        The kind of the board's workspace (services.workspaces: personal, team, shared, custom, empty, unset), from
        the owner's membership. A label only: it grants and hides nothing. Lists set ``_workspace_kind`` in bulk.
        """
        if getattr(self, "_workspace_kind", None) is None or getattr(self, "_workspace_owner", None) != self.owner_id:
            from ..services.workspaces import classify

            self._workspace_kind = classify(self.owner_id)
            self._workspace_owner = self.owner_id
        return self._workspace_kind

    @property
    def workspace_label(self):
        from ..services.workspaces import workspace_label

        return workspace_label(self.workspace_kind)

    def save(self, *args, **kwargs):
        creating = self._state.adding
        with transaction.atomic():
            super().save(*args, **kwargs)
            if creating:
                self.seed_statuses()

    def seed_statuses(self):
        """
        Give a new board its columns: copies of the template statuses (board=NULL), or the
        four built-in defaults when no template exists.
        """
        if self.statuses.exists():
            return []
        templates = list(TaskStatus.objects.filter(board__isnull=True).order_by("weight", "name"))
        if templates:
            rows = [(t.name, t.group, t.color, t.weight, t.description) for t in templates]
        else:
            rows = [(name, group, color, weight, "") for name, group, color, weight in DEFAULT_STATUSES]
        created = []
        for name, group, color, weight, description in rows:
            status = TaskStatus(board=self, name=name, group=group, color=color, weight=weight, description=description)
            status.full_clean()
            status.save()
            created.append(status)
        return created


class TaskStatus(NoModelDocsMixin, NetBoxModel):
    """
    A board column. Rows with board=NULL are templates copied to new boards
    (see docs/architecture/DATA_MODEL.md section 4.2).
    """

    board = models.ForeignKey(
        to=Board,
        on_delete=models.CASCADE,
        related_name="statuses",
        blank=True,
        null=True,
        verbose_name=_("board"),
        help_text=_("Leave empty to create a default column that is copied to new boards."),
    )
    name = models.CharField(verbose_name=_("name"), max_length=64)
    group = models.CharField(
        verbose_name=_("semantic group"),
        max_length=16,
        choices=TaskStatusGroupChoices,
        default=TaskStatusGroupChoices.UNSTARTED,
        help_text=_("Completed and cancelled columns count as closed."),
    )
    color = ColorField(verbose_name=_("color"), default="9e9e9e")
    weight = models.PositiveSmallIntegerField(
        verbose_name=_("weight"), default=100, help_text=_("Columns are ordered by weight, lowest on the left.")
    )
    description = models.CharField(verbose_name=_("description"), max_length=200, blank=True)

    objects = TaskStatusQuerySet.as_manager()
    journal_entries = journal_scope("netbox_planning_taskstatus")
    object_change_scope = change_scope("netbox_planning_taskstatus")

    clone_fields = ("board", "group", "color", "weight")

    class Meta:
        ordering = ("board", "weight", "name")
        verbose_name = _("task status")
        verbose_name_plural = _("task statuses")
        constraints = (
            models.UniqueConstraint(
                "board",
                Lower("name"),
                name="netbox_planning_taskstatus_unique_board_name",
                violation_error_message=_("This board already has a status with this name."),
            ),
            models.UniqueConstraint(
                Lower("name"),
                condition=models.Q(board__isnull=True),
                name="netbox_planning_taskstatus_unique_template_name",
                violation_error_message=_("A default status with this name already exists."),
            ),
        )

    def __str__(self):
        return self.name

    def get_group_color(self):
        return TaskStatusGroupChoices.colors.get(self.group)

    @property
    def is_closed(self):
        return self.group in TaskStatusGroupChoices.CLOSED

    @property
    def is_template(self):
        return self.board_id is None

    def clean(self):
        """
        A status in use keeps its board (also not becoming a template, board=NULL) and its open or closed meaning:
        its tasks' ``closed_at``, completion record and notifications were set for the group they entered. Renaming,
        recolouring and switching between open groups stay possible.
        """
        super().clean()
        stored = TaskStatus.objects.filter(pk=self.pk).values("board_id", "group").first() if self.pk else None
        if stored is None:
            return
        moved = stored["board_id"] != self.board_id
        regrouped = stored["group"] != self.group and (
            stored["group"] in TaskStatusGroupChoices.CLOSED or self.group in TaskStatusGroupChoices.CLOSED
        )
        if not (moved or regrouped) or not self.tasks.exists():
            return
        errors = {}
        if moved:
            errors["board"] = _("A status with tasks cannot move to another board.")
        if regrouped:
            errors["group"] = _(
                "A status with tasks can only switch between open groups; move its tasks to another status first."
            )
        raise ValidationError(errors)


class Milestone(NoModelDocsMixin, NetBoxModel):
    """A target on a board that tasks roll up to."""

    board = models.ForeignKey(to=Board, on_delete=models.CASCADE, related_name="milestones", verbose_name=_("board"))
    name = models.CharField(verbose_name=_("name"), max_length=120)
    due_date = models.DateField(verbose_name=_("due date"), blank=True, null=True)
    color = ColorField(verbose_name=_("color"), blank=True)
    weight = models.PositiveSmallIntegerField(verbose_name=_("weight"), default=100)
    description = models.CharField(verbose_name=_("description"), max_length=200, blank=True)

    objects = BoardScopedQuerySet.as_manager()
    journal_entries = journal_scope("netbox_planning_milestone")
    object_change_scope = change_scope("netbox_planning_milestone")

    clone_fields = ("board", "color", "weight")

    def clean(self):
        super().clean()
        original = Milestone.objects.filter(pk=self.pk).values_list("board_id", flat=True).first() if self.pk else None
        if original is not None and original != self.board_id and self.tasks.exists():
            raise ValidationError({"board": _("A milestone with tasks cannot move to another board.")})

    class Meta:
        ordering = ("board", "weight", "due_date", "name")
        verbose_name = _("milestone")
        verbose_name_plural = _("milestones")
        constraints = (
            models.UniqueConstraint(
                "board",
                "name",
                name="netbox_planning_milestone_unique_board_name",
                violation_error_message=_("This board already has a milestone with this name."),
            ),
        )

    def __str__(self):
        return self.name
