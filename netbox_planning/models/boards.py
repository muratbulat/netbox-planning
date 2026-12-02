from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models.functions import Lower
from django.utils.translation import gettext_lazy as _
from netbox.models import NetBoxModel, PrimaryModel
from utilities.fields import ColorField

from ..choices import TaskStatusGroupChoices
from ..constants import DEFAULT_STATUSES
from .mixins import NoModelDocsMixin

__all__ = (
    "Board",
    "Milestone",
    "TaskStatus",
)


class Board(NoModelDocsMixin, PrimaryModel):
    """A planning board: a kanban surface for a team or project (Danbyte planning.Board)."""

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

    clone_fields = ("tenant", "description")

    class Meta:
        ordering = ("name",)
        verbose_name = _("board")
        verbose_name_plural = _("boards")

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        creating = self._state.adding
        with transaction.atomic():
            super().save(*args, **kwargs)
            if creating:
                self.seed_statuses()

    def seed_statuses(self):
        """
        Give a new board its columns: copies of the template statuses (board=NULL), or the
        four built-in defaults when no template exists (Danbyte viewsets.py:72-98).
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
    A board column. Rows with board=NULL are templates copied to new boards (replaces
    Danbyte's is_default flag; see docs/architecture/DATA_MODEL.md section 4.2).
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
        verbose_name=_("weight"), default=100, help_text=_("Lower weights order columns left to right.")
    )
    description = models.CharField(verbose_name=_("description"), max_length=200, blank=True)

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
        super().clean()
        if self.pk and self.board_id is not None:
            original = TaskStatus.objects.filter(pk=self.pk).values_list("board_id", flat=True).first()
            if original is not None and original != self.board_id and self.tasks.exists():
                raise ValidationError({"board": _("A status with tasks cannot move to another board.")})


class Milestone(NoModelDocsMixin, NetBoxModel):
    """A target on a board that tasks roll up to (Danbyte planning.Milestone)."""

    board = models.ForeignKey(to=Board, on_delete=models.CASCADE, related_name="milestones", verbose_name=_("board"))
    name = models.CharField(verbose_name=_("name"), max_length=120)
    due_date = models.DateField(verbose_name=_("due date"), blank=True, null=True)
    color = ColorField(verbose_name=_("color"), blank=True)
    weight = models.PositiveSmallIntegerField(verbose_name=_("weight"), default=100)
    description = models.CharField(verbose_name=_("description"), max_length=200, blank=True)

    clone_fields = ("board", "color", "weight")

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
