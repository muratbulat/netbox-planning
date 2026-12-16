"""
Schedule label of a task card (UI_UX_SPECIFICATION 4.3).

Computed on the server in the viewer's calendar time zone (``today``/``now_time`` come from
services.calendar.local_now). Dates are ISO 8601 (language-independent); the words are translated. A closed task
never reads as overdue: it shows when and how it was closed (never "4 days overdue" on a Done card, never "Done" on
a cancelled one).
"""

from dataclasses import dataclass

from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from ..choices import TaskStatusGroupChoices

__all__ = ("ScheduleLabel", "schedule_label")


@dataclass(frozen=True)
class ScheduleLabel:
    text: str
    tone: str  # muted, warning, danger, success
    overdue: bool = False
    closed: str = ""  # a closed task: "completed", "cancelled" or "closed" (outcome not shown to this viewer)


def schedule_label(task, today, now_time=None, closed_on=None, status_visible=True):
    """
    The card's schedule label, or None for a task without dates. ``closed_on`` is the local date the task was
    closed (None when unknown). A closed task reads "Done" only when its status is in the *completed* group and
    "Cancelled" in the *cancelled* group (the status group, never its name); when the viewer may not view the
    status (``status_visible`` False) it reads "Closed", like the closure panel (services.tasks.closure).
    """
    if task.is_closed:
        outcome = task.status.group if status_visible else None
        if outcome == TaskStatusGroupChoices.COMPLETED:
            words, dated, tone, closed = _("Done"), _("Done {date}"), "success", "completed"
        elif outcome == TaskStatusGroupChoices.CANCELLED:
            words, dated, tone, closed = _("Cancelled"), _("Cancelled {date}"), "muted", "cancelled"
        else:
            words, dated, tone, closed = _("Closed"), _("Closed {date}"), "muted", "closed"
        text = dated.format(date=closed_on.isoformat()) if closed_on is not None else words
        return ScheduleLabel(text, tone, closed=closed)
    due = task.due_date
    if due is None:
        start = task.start_date
        if start is None:
            return None
        if start > today:
            return ScheduleLabel(_("Starts {date}").format(date=start.isoformat()), "muted")
        return ScheduleLabel(_("Started"), "muted")
    when = due.isoformat()
    days = (due - today).days
    if task.is_overdue(today, now_time):
        if days < 0:
            text = ngettext("{n} day overdue · {date}", "{n} days overdue · {date}", -days).format(n=-days, date=when)
        else:
            text = _("Overdue · {date}").format(date=when)
        return ScheduleLabel(text, "danger", overdue=True)
    if days == 0:
        return ScheduleLabel(_("Due today · {date}").format(date=when), "warning")
    if days == 1:
        return ScheduleLabel(_("Due tomorrow · {date}").format(date=when), "warning")
    if 2 <= days <= 7:
        return ScheduleLabel(
            ngettext("Due in {n} day · {date}", "Due in {n} days · {date}", days).format(n=days, date=when), "muted"
        )
    return ScheduleLabel(_("Due {date}").format(date=when), "muted")
