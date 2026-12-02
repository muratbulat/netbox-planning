from django.utils.translation import gettext_lazy as _
from utilities.choices import ChoiceSet

__all__ = (
    "TaskPriorityChoices",
    "TaskReferenceSchemeChoices",
    "TaskStatusGroupChoices",
)


class TaskStatusGroupChoices(ChoiceSet):
    """Semantic group of a board column (Danbyte planning/models.py:53-58). Fixed: logic depends on it."""

    BACKLOG = "backlog"
    UNSTARTED = "unstarted"
    STARTED = "started"
    COMPLETED = "completed"
    CANCELLED = "cancelled"

    CHOICES = [
        (BACKLOG, _("Backlog"), "gray"),
        (UNSTARTED, _("Unstarted"), "blue"),
        (STARTED, _("Started"), "orange"),
        (COMPLETED, _("Completed"), "green"),
        (CANCELLED, _("Cancelled"), "red"),
    ]

    CLOSED = (COMPLETED, CANCELLED)


class TaskPriorityChoices(ChoiceSet):
    """Task priority (Danbyte planning/models.py:163-168). Fixed: drives sort rank."""

    NONE = "none"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"

    CHOICES = [
        (NONE, _("None"), "white"),
        (LOW, _("Low"), "gray"),
        (MEDIUM, _("Medium"), "cyan"),
        (HIGH, _("High"), "orange"),
        (URGENT, _("Urgent"), "red"),
    ]

    # Lower rank sorts first (urgent first, none last).
    RANK = {URGENT: 0, HIGH: 1, MEDIUM: 2, LOW: 3, NONE: 4}


class TaskReferenceSchemeChoices(ChoiceSet):
    """External identifier schemes for TaskReference. Extendable through FIELD_CHOICES."""

    key = "TaskReference.scheme"

    CVE = "cve"
    GHSA = "ghsa"
    VENDOR_ADVISORY = "vendor_advisory"
    TICKET = "ticket"
    URL = "url"
    OTHER = "other"

    CHOICES = [
        (CVE, "CVE"),
        (GHSA, "GHSA"),
        (VENDOR_ADVISORY, _("Vendor advisory")),
        (TICKET, _("Ticket")),
        (URL, "URL"),
        (OTHER, _("Other")),
    ]

    # Schemes whose identifiers are normalised to upper case.
    UPPERCASE = (CVE, GHSA)
