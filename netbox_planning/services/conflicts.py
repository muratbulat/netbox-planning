"""
Schedule conflict detection (ARCHITECTURE.md section 6, "Schedule").

The single place that decides schedule warnings. The calendar feed and the maintenance window page both call
it; the browser only displays the localized messages it returns.

Implemented (M4):

- ``maintenance_overlap``: two open maintenance windows overlap in time and impact at least one common object.
- ``outage_overlap``: an open outage overlaps in time with another open window (outage or maintenance) that
  impacts a common object.

Windows overlap when their spans ``[starts_at, effective end)`` intersect (effective end = ends_at, else ETR,
else starts_at + 1 hour). Closed windows (completed, cancelled, rescheduled, resolved) never conflict.

Planned-change checks (M6: stale target, overlapping plans, effective date outside the task's window, inside another
open window or a change freeze, in the past) live in services.planned_changes.checks.

Permissions: only windows the user may view and impacts whose target the user may view take part, so a
warning never reveals a hidden window or object.
"""

import datetime
from collections import defaultdict
from dataclasses import dataclass, field

from django.utils.translation import gettext as _

from ..choices import MaintenanceKindChoices
from ..models import MaintenanceImpact, MaintenanceWindow

__all__ = (
    "CODE_MAINTENANCE_OVERLAP",
    "CODE_OUTAGE_OVERLAP",
    "UNAVAILABLE_CHECKS",
    "Conflict",
    "window_conflicts",
)

CODE_MAINTENANCE_OVERLAP = "maintenance_overlap"
CODE_OUTAGE_OVERLAP = "outage_overlap"
#: Checks from the specification that are not implemented (none since M6; kept for the documented feed field).
UNAVAILABLE_CHECKS = ()


@dataclass
class Conflict:
    code: str
    window: MaintenanceWindow
    other: MaintenanceWindow
    objects: list = field(default_factory=list)

    @property
    def message(self):
        names = ", ".join(str(obj) for obj in self.objects[:3])
        if len(self.objects) > 3:
            names = _("{names} and {count} more").format(names=names, count=len(self.objects) - 3)
        if self.code == CODE_OUTAGE_OVERLAP:
            return _("Outage overlap with “{other}” on {objects}.").format(other=self.other, objects=names)
        return _("Overlaps maintenance “{other}” on {objects}.").format(other=self.other, objects=names)

    def as_dict(self):
        return {
            "code": self.code,
            "message": self.message,
            "other": {
                "id": self.other.pk,
                "name": self.other.name,
                "url": self.other.get_absolute_url(),
                "kind": self.other.kind,
            },
            "objects": [
                {
                    "type": f"{obj._meta.app_label}.{obj._meta.model_name}",
                    "id": obj.pk,
                    "display": str(obj),
                    "url": obj.get_absolute_url() if hasattr(obj, "get_absolute_url") else None,
                }
                for obj in self.objects
            ],
        }


def _overlap(a, b):
    a_end, b_end = a.effective_end, b.effective_end
    return a.starts_at < b_end and b.starts_at < a_end or a.starts_at == b.starts_at


def window_conflicts(user, windows):
    """
    Conflicts for each of ``windows`` (MaintenanceWindow instances), keyed by window pk. Other windows are
    looked up among all open windows the user may view that overlap the given windows' overall span.
    """
    windows = [w for w in windows if w.is_open]
    result = defaultdict(list)
    if not windows:
        return result
    span_start = min(w.starts_at for w in windows)
    # Candidates only; _overlap decides. One microsecond past the end keeps a window that starts exactly at a
    # zero-length window's instant (the same start counts as an overlap).
    span_end = max(w.effective_end for w in windows) + datetime.timedelta(microseconds=1)
    candidates = {
        w.pk: w for w in MaintenanceWindow.objects.restrict(user, "view").open().overlapping(span_start, span_end)
    }
    for w in windows:
        candidates.setdefault(w.pk, w)

    impacts = (
        MaintenanceImpact.objects.restrict(user, "view")
        .filter(window_id__in=list(candidates))
        .select_related("object_type")
        .prefetch_related("object")
    )
    by_target = defaultdict(set)
    targets = {}
    for impact in impacts:
        key = (impact.object_type_id, impact.object_id)
        by_target[key].add(impact.window_id)
        if impact.object is not None:
            targets[key] = impact.object

    # Window pairs sharing at least one visible target.
    shared = defaultdict(list)
    for key, window_ids in by_target.items():
        if key not in targets or len(window_ids) < 2:
            continue
        for a in window_ids:
            for b in window_ids:
                if a != b:
                    shared[(a, b)].append(targets[key])

    for window in windows:
        for (a, b), objects in shared.items():
            if a != window.pk:
                continue
            other = candidates[b]
            if not _overlap(window, other):
                continue
            outage = MaintenanceKindChoices.OUTAGE in (window.kind, other.kind)
            code = CODE_OUTAGE_OVERLAP if outage else CODE_MAINTENANCE_OVERLAP
            result[window.pk].append(Conflict(code, window, other, sorted(objects, key=str)))
        result[window.pk].sort(key=lambda c: (c.other.starts_at, c.other.pk))
    return result
