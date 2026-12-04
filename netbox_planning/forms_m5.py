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

__all__ = ("FEED_KIND_LABELS", "SCOPE_ALL", "SCOPE_CHOSEN", "FeedTokenForm")

FEED_KIND_LABELS = {
    "tasks": _("Tasks"),
    "milestones": _("Milestones"),
    "maintenance": _("Maintenance and outages"),
}


SCOPE_ALL, SCOPE_CHOSEN = "all", "chosen"


class FeedTokenForm(forms.Form):
    name = forms.CharField(
        label=_("Name"),
        max_length=100,
        help_text=_("Where you use this feed, for example “Phone calendar”."),
    )
    scope = forms.ChoiceField(
        label=_("Boards"),
        choices=((SCOPE_ALL, _("All boards I can see")), (SCOPE_CHOSEN, _("Only these boards"))),
        initial=SCOPE_ALL,
        widget=forms.RadioSelect,
    )
    boards = DynamicModelMultipleChoiceField(
        label=_("Chosen boards"),
        queryset=Board.objects.none(),
        required=False,
        help_text=_(
            "Used with “Only these boards”. Boards added later are not included. Maintenance windows and outages "
            "belong to no board, so a feed limited to boards leaves them out."
        ),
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

    def clean(self):
        data = super().clean()
        if data.get("scope") == SCOPE_CHOSEN:
            if not data.get("boards"):
                self.add_error("boards", _("Choose at least one board, or choose “All boards I can see”."))
        else:
            data["boards"] = []  # all boards: chosen boards are ignored
        return data
