"""
Calendar feed token form (M5; feed_token_views.FeedTokenAddView). Owner: frontend.

Validation of the values (name, include, days, expiry, board visibility, the per-user limit) is in
``services.feeds.create_token``; the form only parses the input and offers the boards the user can view.
"""

from django import forms
from django.utils.translation import gettext_lazy as _
from utilities.forms.fields import DynamicModelMultipleChoiceField
from utilities.forms.widgets import DateTimePicker

from .models import Board
from .models.personal import FEED_DAYS_DEFAULT, FEED_DAYS_MAX, FEED_DAYS_MIN, FEED_KINDS

__all__ = ("FEED_KIND_LABELS", "FeedTokenForm")

FEED_KIND_LABELS = {
    "tasks": _("Tasks"),
    "milestones": _("Milestones"),
    "maintenance": _("Maintenance and outages"),
}


class FeedTokenForm(forms.Form):
    name = forms.CharField(
        label=_("Name"),
        max_length=100,
        help_text=_("Where you use this feed, for example “Phone calendar”."),
    )
    boards = DynamicModelMultipleChoiceField(
        label=_("Boards"),
        queryset=Board.objects.none(),
        required=False,
        help_text=_("Leave empty for every board you can see."),
    )
    include = forms.MultipleChoiceField(
        label=_("Include"),
        choices=[(kind, FEED_KIND_LABELS[kind]) for kind in FEED_KINDS],
        initial=list(FEED_KINDS),
        widget=forms.CheckboxSelectMultiple,
    )
    days = forms.IntegerField(
        label=_("Days ahead"),
        min_value=FEED_DAYS_MIN,
        max_value=FEED_DAYS_MAX,
        initial=FEED_DAYS_DEFAULT,
        help_text=_("The feed covers the last 7 days and this many days ahead."),
    )
    expires = forms.DateTimeField(
        label=_("Expires"),
        required=False,
        widget=DateTimePicker(),
        help_text=_("Optional. The feed stops working at this time."),
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["boards"].queryset = Board.objects.restrict(user, "view")
