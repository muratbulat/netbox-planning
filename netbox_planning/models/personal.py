"""
Per-user planning state (M5): overdue dismissals, calendar feed tokens and notification receipts.

None of these is change-logged or shown through NetBox's generic UI/API: they belong to one user, who manages them
through the plugin's own views (DATA_MODEL 4.7, 4.11; SECURITY_AND_PERMISSIONS 3).
"""

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

__all__ = (
    "CalendarFeedToken",
    "NotificationReceipt",
    "TaskOverdueDismissal",
)

FEED_KINDS = ("tasks", "milestones", "maintenance")
FEED_DAYS_MIN, FEED_DAYS_MAX, FEED_DAYS_DEFAULT = 7, 366, 60


def default_feed_include():
    return list(FEED_KINDS)


class TaskOverdueDismissal(models.Model):
    """The user dismissed the overdue warning of a task for its current due moment (Danbyte parity)."""

    user = models.ForeignKey(
        to=settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+", verbose_name=_("user")
    )
    task = models.ForeignKey(
        to="netbox_planning.Task",
        on_delete=models.CASCADE,
        related_name="overdue_dismissals",
        verbose_name=_("task"),
    )
    # Task.due_key at dismissal time; a different current key means the task was rescheduled and warns again.
    due_key = models.CharField(verbose_name=_("due moment"), max_length=32, blank=True)
    dismissed = models.DateTimeField(verbose_name=_("dismissed"), auto_now=True)

    _netbox_private = True

    class Meta:
        verbose_name = _("overdue dismissal")
        verbose_name_plural = _("overdue dismissals")
        constraints = (
            models.UniqueConstraint(fields=("user", "task"), name="netbox_planning_dismissal_unique_user_task"),
        )

    def __str__(self):
        return f"{self.user_id}:{self.task_id}:{self.due_key}"


class CalendarFeedToken(models.Model):
    """
    A read-only, revocable secret for one user's iCalendar feed (AD-9). Only the SHA-256 of the secret is stored;
    the secret is shown once, when the token is created. The feed runs with the owner's current permissions.
    """

    user = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="planning_feed_tokens",
        verbose_name=_("user"),
    )
    name = models.CharField(verbose_name=_("name"), max_length=100)
    key_prefix = models.CharField(verbose_name=_("key prefix"), max_length=8, editable=False)
    key_hash = models.CharField(verbose_name=_("key hash"), max_length=64, unique=True, editable=False)
    # Scope: every board the owner can view (all_boards) or only ``boards``. A scoped token whose boards were all
    # deleted, or are no longer visible, gives an empty feed; it never widens to all boards (M5 security review).
    all_boards = models.BooleanField(verbose_name=_("all boards"), default=True)
    boards = models.ManyToManyField(
        to="netbox_planning.Board",
        related_name="+",
        blank=True,
        verbose_name=_("boards"),
        help_text=_("Used when the feed is limited to chosen boards."),
    )
    include = models.JSONField(verbose_name=_("include"), default=default_feed_include)
    days = models.PositiveSmallIntegerField(
        verbose_name=_("days ahead"),
        default=FEED_DAYS_DEFAULT,
        validators=(MinValueValidator(FEED_DAYS_MIN), MaxValueValidator(FEED_DAYS_MAX)),
    )
    expires = models.DateTimeField(verbose_name=_("expires"), blank=True, null=True)
    enabled = models.BooleanField(verbose_name=_("enabled"), default=True)
    created = models.DateTimeField(verbose_name=_("created"), auto_now_add=True)
    last_used = models.DateTimeField(verbose_name=_("last used"), blank=True, null=True, editable=False)

    _netbox_private = True

    class Meta:
        ordering = ("user", "name", "pk")
        verbose_name = _("calendar feed token")
        verbose_name_plural = _("calendar feed tokens")

    def __str__(self):
        return f"{self.name} ({self.key_prefix}…)"


class NotificationReceipt(models.Model):
    """
    One row per delivered (user, key): makes notification delivery and the daily reminder idempotent, so a retried
    job or a repeated signal never notifies twice. ``key`` is built by services.notifications (e.g.
    ``assigned:<task>:<change id>``, ``reminder:<YYYY-MM-DD>``); old receipts are pruned by the daily job.
    """

    user = models.ForeignKey(
        to=settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+", verbose_name=_("user")
    )
    key = models.CharField(verbose_name=_("key"), max_length=100)
    created = models.DateTimeField(verbose_name=_("created"), auto_now_add=True, db_index=True)

    _netbox_private = True

    class Meta:
        verbose_name = _("notification receipt")
        verbose_name_plural = _("notification receipts")
        constraints = (models.UniqueConstraint(fields=("user", "key"), name="netbox_planning_receipt_unique_user_key"),)

    def __str__(self):
        return f"{self.user_id}:{self.key}"
