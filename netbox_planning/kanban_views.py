"""
Kanban board and task drawer views (M3, UI_UX_SPECIFICATION 4).

Every view restricts its querysets to the requesting user and re-checks permissions on every write; templates only
hide controls. Business rules live in services.tasks (move, quick_add) and the model (``Task.clean()``); these views
translate requests and responses.

Responses. Board fragments (cards, a column page, the drawer) are server-rendered HTML. Writes answer JSON when the
request asks for it (``Accept: application/json``, which board.js and drawer.js send) and otherwise redirect back
with a message, so the keyboard "Move to" menu, quick-add and the column rail also work without JavaScript.
"""

import logging
from contextlib import contextmanager
from urllib.parse import urlencode

from core.signals import clear_events
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.db import router, transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views.generic import View
from netbox.views import generic
from utilities.exceptions import AbortRequest
from utilities.views import ContentTypePermissionRequiredMixin, ViewTab, register_model_view

from . import forms
from .models import Board, MaintenanceWindow, Milestone, Task, TaskObject, TaskReference, TaskStatus
from .services import board as board_service
from .services import calendar as calendar_service
from .services import tasks as task_service

logger = logging.getLogger("netbox_planning")

__all__ = (
    "KanbanIndexView",
    "BoardAddColumnView",
    "BoardColumnView",
    "BoardKanbanView",
    "BoardQuickAddView",
    "TaskCardView",
    "TaskDrawerView",
    "TaskFieldView",
    "TaskMoveView",
)


#: Largest ``offset`` accepted by the paging endpoints (the column's size is bounded by smallint-sized weights).
MAX_OFFSET = 1_000_000

#: The board's display options (Display menu), kept in the viewer's NetBox user preferences (``UserConfig``, written by
#: board.js through NetBox's own ``PATCH /api/users/config/``, as NetBox's table configuration does). Presentation only:
#: they never change which tasks are counted or filtered.
DISPLAY_PREFERENCE = "plugins.netbox_planning.kanban"
DISPLAY_DEFAULTS = {"hide_empty": False, "hide_closed": False, "density": "comfortable"}


def display_options(user):
    """The viewer's board display options, validated (unknown or malformed values fall back to the defaults)."""
    options = dict(DISPLAY_DEFAULTS)
    try:
        stored = user.config.get(DISPLAY_PREFERENCE) if user.is_authenticated else None
    except ObjectDoesNotExist:  # a user without a UserConfig row
        stored = None
    if isinstance(stored, dict):
        for key in ("hide_empty", "hide_closed"):
            if isinstance(stored.get(key), bool):
                options[key] = stored[key]
        if stored.get("density") in ("comfortable", "compact"):
            options["density"] = stored["density"]
    return options


@contextmanager
def guarded_write(sender, model):
    """
    One transaction for a write, and no queued webhook or event-rule events when it fails: a write that is
    saved and then refused (the permission re-check after saving) is rolled back, and NetBox's change logging
    has queued its events already. Mirrors ``discard_events_on_rollback`` of the REST actions.
    """
    try:
        with transaction.atomic(using=router.db_for_write(model)):
            yield
    except Exception:
        clear_events.send(sender=sender)
        raise


def wants_json(request):
    return "application/json" in request.headers.get("Accept", "")


def safe_return_url(request, fallback):
    url = request.POST.get("return_url") or request.GET.get("return_url")
    if url and url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()}, require_https=False):
        return url
    return fallback


def kanban_url(board, query=None):
    url = reverse("plugins:netbox_planning:board_kanban", kwargs={"pk": board.pk})
    return f"{url}?{query}" if query else url


def error_messages(error):
    if isinstance(error, ValidationError):
        if hasattr(error, "message_dict"):
            return {field: [str(m) for m in msgs] for field, msgs in error.message_dict.items()}
        return {"__all__": [str(m) for m in error.messages]}
    return {"__all__": [str(error) or gettext("You don't have permission to do this.")]}


def drawer_strings():
    """Strings of the drawer script (drawer.js), translated in the active language."""
    return {
        "loading": gettext("Loading…"),
        "loadFailed": gettext("The task could not be loaded."),
        "saved": gettext("Saved."),
        "saveFailed": gettext("Not saved: {errors}"),
        "conflict": gettext(
            "This task was changed by someone else in the meantime. The latest version is shown; nothing was saved."
        ),
        "forbidden": gettext("You don't have permission to change this task. Nothing was saved."),
        "gone": gettext("This task no longer exists or is no longer visible to you."),
        "network": gettext("The server could not be reached. Nothing was saved."),
        "session": gettext("Your session has ended or the server answered unexpectedly. Reload the page."),
        "unsavedTitle": gettext("Discard unsaved changes?"),
        "unsavedBody": gettext("You have changes that are not saved yet."),
        "discard": gettext("Discard changes"),
        "keepEditing": gettext("Keep editing"),
        "close": gettext("Close"),
    }


def drawer_config(request):
    """The drawer's JSON config, shared by the board and the calendar (templates/…/inc/task_drawer_shell.html)."""
    placeholder = 999999999
    return {
        "drawerUrl": reverse("plugins:netbox_planning:task_drawer", kwargs={"pk": placeholder}),
        "fieldUrl": reverse("plugins:netbox_planning:task_field", kwargs={"pk": placeholder, "group": "FIELD"}),
        "placeholder": str(placeholder),
        "csrfToken": get_token(request),
        "strings": drawer_strings(),
    }


#
# The board
#


#: Session key of the board last opened in the kanban view (Planning > Kanban reopens it if still visible).
LAST_BOARD_SESSION_KEY = "netbox_planning.kanban_board"


class KanbanIndexView(LoginRequiredMixin, View):
    """*Planning > Kanban*: the way into the kanban boards.

    Opens the board last viewed in the kanban view if the user may still view it, else the only visible board, else
    lists the visible boards to choose from (``?choose=1`` always lists them). Only boards from
    ``Board.objects.restrict(user, "view")`` are named or counted; a remembered board that is no longer visible is
    forgotten without a word, so the page never reveals that it exists. Without ``view_task`` and ``view_board`` the
    page shows its empty state.
    """

    template_name = "netbox_planning/kanban_index.html"

    def get(self, request):
        user = request.user
        allowed = user.has_perms(["netbox_planning.view_board", "netbox_planning.view_task"])
        boards = Board.objects.restrict(user, "view").order_by("name", "pk") if allowed else Board.objects.none()
        if not request.GET.get("choose"):
            remembered = request.session.get(LAST_BOARD_SESSION_KEY)
            if remembered:
                board = boards.filter(pk=remembered).first() if isinstance(remembered, int) else None
                if board is not None:
                    return redirect(kanban_url(board))
                request.session.pop(LAST_BOARD_SESSION_KEY, None)
            only = list(boards[:2])
            if len(only) == 1:
                return redirect(kanban_url(only[0]))
        from .services.workspaces import annotate_boards

        return render(request, self.template_name, {"boards": annotate_boards(boards), "allowed": allowed})


@register_model_view(Board, "kanban", path="kanban")
class BoardKanbanView(generic.ObjectView):
    """The kanban board of a board (tab *Kanban*): one column per status, cards ordered by weight."""

    queryset = Board.objects.all()
    template_name = "netbox_planning/board_kanban.html"
    tab = ViewTab(label=_("Kanban"), permission="netbox_planning.view_task", weight=100)

    def get_extra_context(self, request, instance):
        user = request.user
        if request.session.get(LAST_BOARD_SESSION_KEY) != instance.pk:
            request.session[LAST_BOARD_SESSION_KEY] = instance.pk  # Planning > Kanban reopens it (if still visible)
        form = forms.KanbanFilterForm(request.GET or None, user=user, board=instance)
        filters = form.filters() if request.GET else board_service.BoardFilters()
        columns, shown, total = board_service.board_columns(user, instance, filters)
        query = request.GET.copy()
        query.pop("task", None)
        filter_query = query.urlencode()
        calendar_query = {"board_id": instance.pk}
        if form.is_bound and form.is_valid():
            for name, target in forms.KanbanFilterForm.CALENDAR_PARAMS.items():
                values = [obj.pk for obj in form.cleaned_data.get(name) or []]
                if values:
                    calendar_query[target] = values
        chips = form.chips(request.GET) if request.GET else []
        mine_query = query.copy()
        if filters.mine:
            mine_query.pop("mine", None)
        else:
            mine_query["mine"] = "on"
        display = display_options(user)
        can_add = user.has_perm("netbox_planning.add_task")
        can_move = user.has_perm("netbox_planning.change_task")
        api_move = reverse("plugins-api:netbox_planning-api:task-move", kwargs={"pk": 999999999})
        config = {
            **drawer_config(request),
            "boardId": instance.pk,
            "moveUrl": api_move,
            "cardUrl": reverse("plugins:netbox_planning:task_card", kwargs={"pk": 999999999}),
            "quickAddUrl": reverse("plugins:netbox_planning:board_quick_add", kwargs={"pk": instance.pk}),
            "filterQuery": filter_query,
            "canMove": can_move,
            "canAdd": can_add,
            "openTask": request.GET.get("task", ""),
            "displayUrl": reverse("users-api:userconfig-list") if user.is_authenticated else "",
            "displayPreference": DISPLAY_PREFERENCE,
            "closedOnly": filters.state == "closed",
            "boardStrings": {
                "displayFailed": gettext("The display option could not be saved; it applies until you leave the page."),
                "moved": gettext("Moved “{title}” to {status}."),
                "reordered": gettext("Moved “{title}” within {status}."),
                "added": gettext("Added “{title}” to {status}."),
                "addedEnd": gettext("Added “{title}” at the end of {status}; show more cards to see it."),
                "conflict": gettext(
                    "“{title}” or its column was changed by someone else in the meantime. The column has been "
                    "reloaded; try again."
                ),
                "forbidden": gettext("You don't have permission to move “{title}”. It is back where it was."),
                "gone": gettext("“{title}” no longer exists or is no longer visible to you."),
                "invalid": gettext("“{title}” could not be moved: {errors}"),
                "network": gettext("The server could not be reached. “{title}” is back where it was."),
                "session": gettext("Your session has ended or the server answered unexpectedly. Reload the page."),
                "addFailed": gettext("The task was not added: {errors}"),
                "dropHere": gettext("Drop here"),
                "loadFailed": gettext("More cards could not be loaded."),
            },
        }
        return {
            "filter_form": form,
            "filters": filters,
            "chips": chips,
            "panel_fields": [form[name] for name in forms.KanbanFilterForm.PANEL_FIELDS if name in form.fields],
            # The Filter button's badge: one per filter of the panel in use (the search box is visible on its own).
            "filter_count": len({name for name, *_rest in chips if name != "q"}),
            "mine_url": kanban_url(instance, mine_query.urlencode()),
            "clear_url": kanban_url(instance),
            "display": display,
            # Hiding empty columns when every column is empty would leave a blank board: they stay.
            "hide_empty": display["hide_empty"] and any(column.count for column in columns),
            # Likewise "Completed only" (state=closed) keeps the completed columns it asks for.
            "hide_closed": display["hide_closed"] and filters.state != "closed",
            "columns": columns,
            "shown": shown,
            "total": total,
            "can_add": can_add,
            "can_move": can_move,
            # The toolbar's ⋮ menu: each action with its own permission (the views enforce them again).
            "can_add_column": user.has_perm("netbox_planning.add_taskstatus"),
            "can_manage_columns": user.has_perm("netbox_planning.view_taskstatus"),
            "config": config,
            "filter_query": filter_query,
            "calendar_url": reverse("plugins:netbox_planning:calendar") + "?" + urlencode(calendar_query, doseq=True),
            "add_task_url": reverse("plugins:netbox_planning:task_add")
            + "?"
            + urlencode({"board": instance.pk, "return_url": kanban_url(instance, filter_query)}),
            "statuses_url": reverse("plugins:netbox_planning:taskstatus_list") + f"?board_id={instance.pk}",
            "return_url": kanban_url(instance, filter_query),
            # Targets of the cards' "Move to" menus: every column the viewer may see, whatever the filters.
            "statuses": board_service.visible_statuses(user, instance, board_service.BoardFilters()),
        }


class BoardColumnView(ContentTypePermissionRequiredMixin, View):
    """
    The next page of cards of one column (its "Show more" button), as HTML. ``X-NBP-Has-More`` says whether more
    follow and ``X-NBP-Next-Offset`` where the next page starts.
    """

    def get_required_permission(self):
        return "netbox_planning.view_task"

    def get(self, request, pk, status_pk):
        user = request.user
        board = get_object_or_404(Board.objects.restrict(user, "view"), pk=pk)
        status = get_object_or_404(TaskStatus.objects.restrict(user, "view"), pk=status_pk, board=board)
        form = forms.KanbanFilterForm(request.GET, user=user, board=board)
        filters = form.filters()
        try:
            offset = min(MAX_OFFSET, max(0, int(request.GET.get("offset", 0))))
        except ValueError:
            offset = 0
        cards, has_more = board_service.column_page(user, board, status, filters, offset)
        query = request.GET.copy()
        for name in ("offset", "task"):
            query.pop(name, None)
        response = HttpResponse(
            render_to_string(
                "netbox_planning/inc/kanban_cards.html",
                {
                    "cards": cards,
                    "statuses": board_service.visible_statuses(user, board, board_service.BoardFilters()),
                    "return_url": kanban_url(board, query.urlencode()),
                },
                request=request,
            )
        )
        response["X-NBP-Has-More"] = "1" if has_more else "0"
        response["X-NBP-Next-Offset"] = str(offset + len(cards))
        return response


def _json_or_redirect(request, url, *, status=200, message=None, level=messages.SUCCESS, **payload):
    if wants_json(request):
        if message:
            payload.setdefault("message", message)
        return JsonResponse(payload, status=status)
    if message:
        messages.add_message(request, level if status < 400 else messages.ERROR, message)
    return redirect(url)


class BoardQuickAddView(ContentTypePermissionRequiredMixin, View):
    """Quick-add in a column (services.tasks.quick_add). JSON: 201 with the card's HTML, or 400/403/404."""

    def get_required_permission(self):
        return "netbox_planning.add_task"

    def post(self, request, pk):
        user = request.user
        board = get_object_or_404(Board.objects.restrict(user, "view"), pk=pk)
        back = safe_return_url(request, kanban_url(board))
        form = forms.QuickAddForm(request.POST)
        if not form.is_valid():
            errors = {field: [str(m) for m in msgs] for field, msgs in form.errors.items()}
            return _json_or_redirect(
                request, back, status=400, errors=errors, message=" ".join(m for v in errors.values() for m in v)
            )
        try:
            with guarded_write(self, Task):
                task = task_service.quick_add(user, board, form.cleaned_data["status"], form.cleaned_data["title"])
        except Board.DoesNotExist as e:
            raise Http404() from e
        except (ValidationError, PermissionDenied) as e:
            errors = error_messages(e)
            code = 403 if isinstance(e, PermissionDenied) else 400
            return _json_or_redirect(
                request, back, status=code, errors=errors, message=" ".join(m for v in errors.values() for m in v)
            )
        try:
            html = render_card(request, _visible_task(user, task.pk), back)
        except Http404:  # added, but outside what the viewer may see: nothing to show
            html = ""
        return _json_or_redirect(
            request,
            back,
            status=201,
            message=gettext("Added “{title}”.").format(title=task.title),
            id=task.pk,
            title=task.title,
            status_id=task.status_id,
            card=html,
        )


class BoardAddColumnView(ContentTypePermissionRequiredMixin, View):
    """Add a column to the board (dashed rail): a status in group *unstarted*, after the last column."""

    def get_required_permission(self):
        return "netbox_planning.add_taskstatus"

    def post(self, request, pk):
        user = request.user
        board = get_object_or_404(Board.objects.restrict(user, "view"), pk=pk)
        back = safe_return_url(request, kanban_url(board))
        form = forms.AddColumnForm(request.POST)
        if not form.is_valid():
            return _json_or_redirect(request, back, status=400, message=gettext("Enter a column name."))
        try:
            with guarded_write(self, TaskStatus):
                status = board_service.add_column(user, board, form.cleaned_data["name"])
        except (ValidationError, PermissionDenied) as e:
            errors = error_messages(e)
            return _json_or_redirect(
                request,
                back,
                status=403 if isinstance(e, PermissionDenied) else 400,
                message=" ".join(m for v in errors.values() for m in v),
            )
        return _json_or_redirect(
            request, back, status=201, message=gettext("Added the column “{name}”.").format(name=status.name)
        )


#
# Tasks: card, keyboard move, drawer, inline fields
#


def _visible_task(user, pk):
    return get_object_or_404(Task.objects.restrict(user, "view").select_related("board", "status"), pk=pk)


def render_card(request, task, return_url=None):
    """One card; 404 when the task is gone or no longer visible to the viewer (never an unrestricted read)."""
    user = request.user
    task = _visible_task(user, task.pk)
    card = board_service.decorate(user, board_service.card_queryset(Task.objects.filter(pk=task.pk)))[0]
    return render_to_string(
        "netbox_planning/inc/kanban_card.html",
        {
            "task": card,
            "statuses": board_service.visible_statuses(user, task.board, board_service.BoardFilters()),
            "return_url": return_url or kanban_url(task.board),
        },
        request=request,
    )


class TaskCardView(ContentTypePermissionRequiredMixin, View):
    """One card as HTML (refreshed by board.js after a move or an edit in the drawer)."""

    def get_required_permission(self):
        return "netbox_planning.view_task"

    def get(self, request, pk):
        task = _visible_task(request.user, pk)
        return HttpResponse(render_card(request, task, safe_return_url(request, None)))


class TaskMoveView(ContentTypePermissionRequiredMixin, View):
    """
    The card's keyboard "Move to…" menu (and its fallback without JavaScript): move to the bottom of another column,
    or one place up or down among the cards the user can see in the column.
    """

    def get_required_permission(self):
        return "netbox_planning.change_task"

    def post(self, request, pk):
        user = request.user
        task = _visible_task(user, pk)
        back = safe_return_url(request, kanban_url(task.board))
        form = forms.TaskMoveForm(request.POST)
        if not form.is_valid():
            return _json_or_redirect(request, back, status=400, message=gettext("Invalid move."))
        data = form.cleaned_data
        status_id = data.get("status") or task.status_id
        before = after = None
        if data.get("direction"):
            neighbour = task_service.neighbour(user, task, data["direction"])
            if neighbour is None:
                return _json_or_redirect(request, back, message=None, id=task.pk, unchanged=True)
            before, after = (neighbour.pk, None) if data["direction"] == "up" else (None, neighbour.pk)
        try:
            with guarded_write(self, Task):
                task = task_service.move(
                    user, task, status_id, before=before, after=after, expected_etag=data.get("etag") or None
                )
        except Task.DoesNotExist as e:
            raise Http404() from e
        except task_service.TaskConflict as e:
            return _json_or_redirect(request, back, status=409, message=e.message, etag=e.etag)
        except (ValidationError, PermissionDenied) as e:
            errors = error_messages(e)
            return _json_or_redirect(
                request,
                back,
                status=403 if isinstance(e, PermissionDenied) else 400,
                message=" ".join(m for v in errors.values() for m in v),
            )
        return _json_or_redirect(
            request,
            back,
            message=gettext("Moved “{title}” to {status}.").format(title=task.title, status=task.status.name),
            id=task.pk,
            status_id=task.status_id,
            weight=task.weight,
            etag=task_service.etag(task),
        )


class TaskDrawerView(ContentTypePermissionRequiredMixin, View):
    """The task drawer's content (UI_UX_SPECIFICATION 4.6), as HTML."""

    def get_required_permission(self):
        return "netbox_planning.view_task"

    def get(self, request, pk):
        task = _visible_task(request.user, pk)
        return HttpResponse(render_drawer(request, task))


def render_drawer(request, task, bound=None, message=None, level="danger"):
    """The drawer's HTML; ``bound`` is a submitted TaskFieldForm whose input and errors are shown again."""
    user = request.user
    task = get_object_or_404(
        Task.objects.restrict(user, "view").select_related(
            "board", "status", "milestone", "team", "maintenance_window", "created_by"
        ),
        pk=task.pk,
    )
    can_change = Task.objects.restrict(user, "change").filter(pk=task.pk).exists()
    current = task_service.etag(task)
    rows = {}
    for group in forms.TaskFieldForm.GROUPS:
        if bound is not None and bound.group == group:
            rows[group] = bound
            continue
        initial = {"etag": current}
        rows[group] = forms.TaskFieldForm(instance=task, group=group, user=user, initial=initial)
    for form in rows.values():
        form.fields["etag"].initial = current
    card = board_service.decorate(user, board_service.card_queryset(Task.objects.filter(pk=task.pk)))[0].card
    links = (
        TaskObject.objects.restrict(user, "view")
        .filter(task=task)
        .select_related("object_type")
        .prefetch_related("object")
        .order_by("object_type__app_label", "object_type__model", "pk")
    )
    groups = {}
    for link in links:
        if link.object is None:
            continue
        groups.setdefault(link.object_type, []).append(link)
    full_page = task.get_absolute_url()
    return_to = safe_return_url(request, kanban_url(task.board))
    return_to = f"{return_to}{'&' if '?' in return_to else '?'}task={task.pk}"
    can_link = can_change and user.has_perm("netbox_planning.add_taskobject")
    editable = {group: can_change and forms.TaskFieldForm.editable(group, user) for group in rows}
    complete_with_note = None
    if editable["status"] and task.closed_at is None and (done := task_service.completion_status(user, task.board)):
        # The full edit form with the completed column selected: the note is NetBox's changelog message.
        complete_with_note = (
            reverse("plugins:netbox_planning:task_edit", kwargs={"pk": task.pk})
            + "?"
            + urlencode({"status": done.pk, "return_url": return_to})
        )
    can_reference = can_change and user.has_perm("netbox_planning.add_taskreference")
    return render_to_string(
        "netbox_planning/inc/task_drawer.html",
        {
            "task": task,
            # The drawer names the board and the status only when the viewer may view them.
            "board_visible": Board.objects.restrict(user, "view").filter(pk=task.board_id).exists(),
            "status_visible": TaskStatus.objects.restrict(user, "view").filter(pk=task.status_id).exists(),
            "card": card,
            "rows": rows,
            "can_change": can_change,
            "editable": editable,
            "closure": task_service.closure(user, task),
            "complete_with_note_url": complete_with_note,
            "etag": current,
            "link_groups": list(groups.items()),
            "references": TaskReference.objects.restrict(user, "view").filter(task=task).order_by("scheme", "pk"),
            "milestone": card.milestone,
            "maintenance_window": card.maintenance_window,
            "team": card.team,
            "people": list(_visible_people(user, task)),
            "assigned_to_me": card.assigned_to_me,
            "full_page_url": full_page,
            "link_url": (
                reverse("plugins:netbox_planning:taskobject_add")
                + "?"
                + urlencode({"task": task.pk, "return_url": return_to})
                if can_link
                else None
            ),
            "reference_url": (
                reverse("plugins:netbox_planning:taskreference_add")
                + "?"
                + urlencode({"task": task.pk, "return_url": return_to})
                if can_reference
                else None
            ),
            "can_delete_links": user.has_perm("netbox_planning.delete_taskobject"),
            "return_to": return_to,
            "message": message,
            "message_level": level,
            "today": calendar_service.local_now(user).date(),
            "windows_visible": MaintenanceWindow.objects.restrict(user, "view").exists(),
            "milestones_visible": Milestone.objects.restrict(user, "view").filter(board=task.board).exists(),
        },
        request=request,
    )


def _visible_people(user, task):
    from users.models import User

    return User.objects.restrict(user, "view").filter(pk__in=task.assignees.values("pk")).order_by("username")


class TaskFieldView(ContentTypePermissionRequiredMixin, View):
    """
    Save one property of a task from the drawer. JSON: ``drawer`` (the re-rendered drawer, with the user's input
    and the errors on 400), ``card`` (the updated card), ``status_id``. 400 invalid, 403 not permitted, 404 not
    visible, 409 changed meanwhile (``etag`` of the form is not the task's: nothing is saved, the drawer shows the
    current values).
    """

    def get_required_permission(self):
        return "netbox_planning.change_task"

    @staticmethod
    def gone():
        return JsonResponse(
            {"message": gettext("This task no longer exists or is no longer visible to you.")}, status=404
        )

    @staticmethod
    def invalid(request, task, form):
        return JsonResponse(
            {
                "errors": {f: [str(m) for m in msgs] for f, msgs in form.errors.items()},
                "drawer": render_drawer(request, task, bound=form),
            },
            status=400,
        )

    def post(self, request, pk, group):
        user = request.user
        if group not in forms.TaskFieldForm.GROUPS:
            raise Http404()
        task = _visible_task(user, pk)
        if not Task.objects.restrict(user, "change").filter(pk=task.pk).exists() or not (
            forms.TaskFieldForm.editable(group, user)
        ):
            return JsonResponse(
                {"message": gettext("You don't have permission to change this task. Nothing was saved.")}, status=403
            )
        expected = request.POST.get("etag") or ""
        try:
            with guarded_write(self, Task):
                if group == "status":
                    # Through services.tasks.move (bottom of the new column), which locks the columns before the
                    # task and checks the ETag itself: the same lock order as every other move.
                    form = forms.TaskFieldForm(request.POST, instance=task, group=group, user=user)
                    if not form.is_valid():
                        return self.invalid(request, task, form)
                    locked = task_service.move(user, task, form.cleaned_data["status"], expected_etag=expected or None)
                else:
                    locked, form = task_service.update_fields(
                        user,
                        task,
                        lambda instance: forms.TaskFieldForm(request.POST, instance=instance, group=group, user=user),
                        expected_etag=expected or None,
                    )
                    if not form.is_valid():
                        return self.invalid(request, task, form)
        except Task.DoesNotExist:
            return self.gone()
        except task_service.TaskConflict as e:
            try:
                drawer, card = render_drawer(request, task), render_card(request, task)
            except Http404:
                return self.gone()
            return JsonResponse(
                {
                    "message": gettext(
                        "This task was changed by someone else in the meantime. The latest version is shown; "
                        "nothing was saved."
                    ),
                    "etag": e.etag,
                    "drawer": drawer,
                    "card": card,
                    "status_id": Task.objects.filter(pk=task.pk).values_list("status_id", flat=True).first(),
                },
                status=409,
            )
        except AbortRequest as e:  # a receiver refused the write (e.g. an assignee who may not view the task)
            try:
                drawer = render_drawer(request, task)
            except Http404:
                return self.gone()
            return JsonResponse({"errors": {}, "message": str(e.message), "drawer": drawer}, status=400)
        except (ValidationError, PermissionDenied) as e:
            errors = error_messages(e)
            try:
                drawer = render_drawer(request, task)
            except Http404:
                return self.gone()
            return JsonResponse(
                {"errors": errors, "message": " ".join(m for v in errors.values() for m in v), "drawer": drawer},
                status=403 if isinstance(e, PermissionDenied) else 400,
            )
        locked.refresh_from_db()
        try:
            drawer, card = render_drawer(request, locked), render_card(request, locked)
        except Http404:  # saved, but now outside what the viewer may see
            return JsonResponse({"message": gettext("Saved."), "id": locked.pk, "gone": True})
        return JsonResponse(
            {
                "message": gettext("Saved."),
                "id": locked.pk,
                "title": locked.title,
                "status_id": locked.status_id,
                "etag": task_service.etag(locked),
                "drawer": drawer,
                "card": card,
            }
        )
