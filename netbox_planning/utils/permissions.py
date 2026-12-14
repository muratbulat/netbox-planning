"""Permission helpers shared by forms, API serializers and views."""

from django.db.models import Count, OuterRef, Subquery
from django.db.models.functions import Coalesce

__all__ = ("can_view_object", "restricted_count")


def can_view_object(user, obj):
    """True if ``user`` may view ``obj`` under NetBox object permissions (constraints included)."""
    if user is None or obj is None or obj.pk is None:
        return False
    manager = getattr(type(obj), "objects", None)
    if manager is None or not hasattr(manager, "restrict"):
        return False
    return manager.restrict(user, "view").filter(pk=obj.pk).exists()


def restricted_count(model, field, user, exclude=None):
    """
    Subquery annotation counting related ``model`` rows that ``user`` may view. Use instead of
    count_related() wherever a count is displayed, so totals never reveal hidden objects.
    ``exclude`` is an optional dict of lookups removed from the count (e.g. closed tasks).
    """
    subquery = (
        model.objects.restrict(user, "view")
        .filter(**{field: OuterRef("pk")})
        .exclude(**(exclude or {"pk__in": []}))
        .order_by()
        .values(field)
        .annotate(c=Count("*"))
        .values("c")
    )
    return Coalesce(Subquery(subquery), 0)
