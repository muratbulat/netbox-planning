from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy
from utilities.choices import ChoiceSet

__all__ = (
    "ImpactLevelChoices",
    "MaintenanceKindChoices",
    "MaintenanceStatusChoices",
    "TaskPriorityChoices",
    "TaskReferenceSchemeChoices",
    "TaskStatusGroupChoices",
    "WorkspaceChoices",
)


class TaskStatusGroupChoices(ChoiceSet):
    """Semantic group of a board column. Fixed: logic depends on it."""

    BACKLOG = "backlog"
    UNSTARTED = "unstarted"
    STARTED = "started"
    COMPLETED = "completed"
    CANCELLED = "cancelled"

    CHOICES = [
        (BACKLOG, _("Backlog"), "gray"),
        (UNSTARTED, _("Unstarted"), "blue"),
        (STARTED, _("Started"), "indigo"),
        (COMPLETED, _("Completed"), "dark"),
        (CANCELLED, _("Cancelled"), "purple"),
    ]

    CLOSED = (COMPLETED, CANCELLED)


class TaskPriorityChoices(ChoiceSet):
    """Task priority. Fixed: drives sort rank."""

    NONE = "none"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"

    CHOICES = [
        (NONE, _("None"), "white"),
        (LOW, _("Low"), "gray"),
        (MEDIUM, _("Medium"), "blue"),
        (HIGH, _("High"), "purple"),
        (URGENT, _("Urgent"), "dark"),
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


class MaintenanceKindChoices(ChoiceSet):
    """Planned maintenance or an unplanned outage. Fixed: logic depends on it."""

    MAINTENANCE = "maintenance"
    OUTAGE = "outage"

    CHOICES = [
        (MAINTENANCE, _("Maintenance"), "indigo"),
        (OUTAGE, _("Outage"), "purple"),
    ]


class MaintenanceStatusChoices(ChoiceSet):
    """Window status. Extendable; added statuses count as open."""

    key = "MaintenanceWindow.status"

    TENTATIVE = "tentative"
    CONFIRMED = "confirmed"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    RESCHEDULED = "rescheduled"
    REPORTED = "reported"
    INVESTIGATING = "investigating"
    IDENTIFIED = "identified"
    MONITORING = "monitoring"
    RESOLVED = "resolved"

    CHOICES = [
        (TENTATIVE, _("Tentative"), "gray"),
        (CONFIRMED, _("Confirmed"), "blue"),
        (IN_PROGRESS, _("In progress"), "indigo"),
        (COMPLETED, _("Completed"), "dark"),
        (CANCELLED, _("Cancelled"), "purple"),
        (RESCHEDULED, _("Rescheduled"), "purple"),
        (REPORTED, _("Reported"), "purple"),
        (INVESTIGATING, _("Investigating"), "indigo"),
        (IDENTIFIED, _("Identified"), "indigo"),
        (MONITORING, _("Monitoring"), "blue"),
        (RESOLVED, _("Resolved"), "dark"),
    ]

    # Fixed in code (DATA_MODEL section 3).
    CLOSED = (COMPLETED, CANCELLED, RESCHEDULED, RESOLVED)


class ImpactLevelChoices(ChoiceSet):
    """How a window affects an object."""

    NO_IMPACT = "no_impact"
    REDUCED_REDUNDANCY = "reduced_redundancy"
    DEGRADED = "degraded"
    OUTAGE = "outage"

    CHOICES = [
        (NO_IMPACT, _("No impact"), "gray"),
        (REDUCED_REDUNDANCY, _("Reduced redundancy"), "indigo"),
        (DEGRADED, _("Degraded"), "indigo"),
        (OUTAGE, _("Outage"), "purple"),
    ]


class PlannedChangeKindChoices(ChoiceSet):
    """What a planned change does (DATA_MODEL 4.10). Fixed: logic depends on it."""

    UPDATE = "update"
    CREATE = "create"

    CHOICES = [
        (UPDATE, _("Edit an object"), "blue"),
        (CREATE, _("Create an object"), "dark"),
    ]


class PlannedChangeStateChoices(ChoiceSet):
    """
    Lifecycle of a planned change (DATA_MODEL 4.10). ``approved`` requires a separate approval step; ``failed``
    records a refused apply. Fixed.
    """

    PLANNED = "planned"
    APPROVED = "approved"
    APPLIED = "applied"
    CANCELLED = "cancelled"
    FAILED = "failed"

    CHOICES = [
        (PLANNED, _("Planned"), "blue"),
        (APPROVED, _("Approved"), "indigo"),
        (APPLIED, _("Applied"), "dark"),
        (CANCELLED, _("Cancelled"), "gray"),
        (FAILED, _("Failed"), "purple"),
    ]

    #: Open changes: shown as pending work, compared for overlaps, may still be applied or cancelled.
    OPEN = (PLANNED, APPROVED, FAILED)
    #: History: immutable, never deleted.
    FINAL = (APPLIED, CANCELLED)
    #: May be deleted, directly or with their task; every other state is a decision or a record that is kept.
    DELETABLE = (PLANNED, FAILED)


class WorkspaceChoices(ChoiceSet):
    """The ``workspace`` filter of boards, tasks and My work (services.workspaces.FILTERS)."""

    PERSONAL = "personal"
    TEAM = "team"
    SHARED = "shared"
    UNSET = "unset"

    CHOICES = (
        (PERSONAL, pgettext_lazy("workspace", "Personal")),
        (TEAM, pgettext_lazy("workspace", "Team")),
        (SHARED, pgettext_lazy("workspace", "Shared")),
        (UNSET, _("Owner not set")),
    )
