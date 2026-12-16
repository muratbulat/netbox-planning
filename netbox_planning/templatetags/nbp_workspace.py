"""``{% workspace_badge kind %}``: the workspace label of a board (services.workspaces), with an icon and text."""

from django import template

from ..services import workspaces

register = template.Library()

ICONS = {
    workspaces.PERSONAL: "mdi-account-outline",
    workspaces.TEAM: "mdi-account-group-outline",
    workspaces.SHARED: "mdi-account-multiple-outline",
    workspaces.CUSTOM: "mdi-account-cog-outline",
    workspaces.EMPTY: "mdi-account-off-outline",
    workspaces.UNSET: "mdi-help-circle-outline",
}


#: Tabler "light" badge colours (NetBox's stylesheet): readable in the light and the dark theme. The text label is
#: always shown, so the colour is never the only cue.
COLOURS = {
    workspaces.PERSONAL: "bg-azure-lt",
    workspaces.TEAM: "bg-green-lt",
    workspaces.SHARED: "bg-purple-lt",
}


@register.inclusion_tag("netbox_planning/inc/workspace_badge.html")
def workspace_badge(kind):
    kind = kind or workspaces.UNSET
    return {
        "kind": kind,
        "label": workspaces.workspace_label(kind),
        "icon": ICONS.get(kind, ICONS[workspaces.CUSTOM]),
        "colour": COLOURS.get(kind, "bg-secondary-lt"),
    }


@register.simple_tag(takes_context=True)
def visible_owner(context, board):
    """The board's owner if the viewer may view it (users.view_owner), else None: the name is never shown otherwise."""
    request = context.get("request")
    user = getattr(request, "user", None)
    if board is None or board.owner_id is None or user is None:
        return None
    from users.models import Owner

    return Owner.objects.restrict(user, "view").filter(pk=board.owner_id).first()
