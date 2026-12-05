"""
Planned-change pages (M6, UI_UX_SPECIFICATION 6): list, detail (diff, conflicts, timeline, state buttons), the plan
form, the note/date editor, delete, the apply confirmation, approve/revoke/cancel, and the *Planned changes* tab on
the object types of ``object_tab_models``.

Every page looks the change up through ``PlannedChange.objects.restrict(user, "view")`` (task and target visible),
so a hidden change is a 404 like a missing one. Every write goes through ``services.planned_changes``, which checks
the permissions again; the buttons shown come from ``services.planned_changes.allowed_actions``.
"""

import logging

from django.apps import apps
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views.generic import View
from netbox.plugins import get_plugin_config
from netbox.views import generic
from utilities.views import ViewTab, register_model_view

from . import filtersets, forms_m6, tables
from .choices import PlannedChangeStateChoices
from .constants import PLAN_SECRET_FIELD_RE
from .kanban_views import error_messages, guarded_write
from .models import PlannedChange, Task
from .services import planned_changes as service
from .services import tasks as task_service
from .utils.object_types import is_plannable

logger = logging.getLogger("netbox_planning")

__all__ = (
    "ObjectPlannedChangesView",
    "NewTaskView",
    "PlanChangeView",
    "PlannedChangeActionView",
    "PlannedChangeApplyView",
    "PlannedChangeDeleteView",
    "PlannedChangeEditView",
    "PlannedChangeListView",
    "PlannedChangeView",
    "register_change_tabs",
)

S = PlannedChangeStateChoices


def _visible_changes(user):
    return PlannedChange.objects.restrict(user, "view").select_related(
        "task", "task__board", "object_type", "created_by", "approved_by", "applied_by"
    )


def _change_or_404(request, pk):
    return get_object_or_404(_visible_changes(request.user), pk=pk)


def _safe_next(request, fallback):
    target = request.POST.get("return_url") or request.GET.get("return_url")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=False):
        return target
    return fallback


def _errors(exc):
    if isinstance(exc, ValidationError):
        return exc.messages
    return [str(exc) or gettext("You don't have permission to do this.")]


@register_model_view(PlannedChange, "list", path="", detail=False)
class PlannedChangeListView(generic.ObjectListView):
    queryset = PlannedChange.objects.select_related("task", "object_type", "created_by", "approved_by", "applied_by")
    filterset = filtersets.PlannedChangeFilterSet
    filterset_form = forms_m6.PlannedChangeFilterForm
    table = tables.PlannedChangeTable
    actions = ()


@register_model_view(PlannedChange)
class PlannedChangeView(generic.ObjectView):
    queryset = PlannedChange.objects.select_related(
        "task", "task__board", "object_type", "created_by", "approved_by", "applied_by"
    )
    template_name = "netbox_planning/plannedchange.html"
    actions = ()  # lifecycle buttons only (extra_controls); edits go through the note/date editor

    def get_extra_context(self, request, instance):
        user = request.user
        checks = service.checks(user, [instance])[instance.pk]
        live = service.live_display(user, instance)
        rows = [
            {**row, "live": live.get(row["field"]), "stale": row["field"] in checks["stale_fields"]}
            for row in service.display_rows(user, instance)
        ]
        target = None
        target_id = instance.object_id or instance.created_object_id
        model = instance.object_type.model_class()
        if target_id and model is not None:
            target = model.objects.restrict(user, "view").filter(pk=target_id).first()
        return {
            "rows": rows,
            "checks": checks,
            "target": target,
            "allowed": service.allowed_actions(user, instance),
            "require_approval": get_plugin_config("netbox_planning", "require_approval"),
        }


class PlannedChangeEditView(LoginRequiredMixin, View):
    """Note and date only (API_SPECIFICATION 4.3), through ``services.planned_changes.update``."""

    template_name = "netbox_planning/plannedchange_edit.html"

    def _render(self, request, change, form):
        return render(request, self.template_name, {"object": change, "form": form})

    def get(self, request, pk):
        change = _change_or_404(request, pk)
        return self._render(request, change, forms_m6.PlannedChangeEditForm(instance=change))

    def post(self, request, pk):
        change = _change_or_404(request, pk)
        form = forms_m6.PlannedChangeEditForm(request.POST, instance=PlannedChange.objects.get(pk=change.pk))
        if not form.is_valid():
            return self._render(request, change, form)
        try:
            service.update(
                request.user, change, note=form.cleaned_data["note"], planned_for=form.cleaned_data["planned_for"]
            )
        except (PermissionDenied, ValidationError) as exc:
            for message in _errors(exc):
                form.add_error(None, message)
            return self._render(request, change, form)
        messages.success(request, gettext("Planned change updated."))
        return redirect(change.get_absolute_url())


class PlannedChangeDeleteView(LoginRequiredMixin, View):
    template_name = "netbox_planning/plannedchange_confirm.html"

    def get(self, request, pk):
        change = _change_or_404(request, pk)
        return render(request, self.template_name, {"object": change, "action": "delete"})

    def post(self, request, pk):
        change = _change_or_404(request, pk)
        task_url = change.task.get_absolute_url()
        try:
            service.delete(request.user, change)
        except (PermissionDenied, ValidationError) as exc:
            for message in _errors(exc):
                messages.error(request, message)
            return redirect(change.get_absolute_url())
        messages.success(request, gettext("Planned change deleted."))
        return redirect(_safe_next(request, task_url))


class PlannedChangeActionView(LoginRequiredMixin, View):
    """POST approve / revoke / cancel; the result is reported as a message on the change's page."""

    def post(self, request, pk, action):
        change = _change_or_404(request, pk)
        done = {
            "approve": gettext("Planned change approved."),
            "revoke": gettext("Approval revoked."),
            "cancel": gettext("Planned change cancelled."),
        }
        if action not in done:
            raise Http404()
        try:
            if action == "approve":
                service.approve(request.user, change, request.POST.get("comment", "")[:200])
            elif action == "revoke":
                service.revoke(request.user, change)
            else:
                service.cancel(request.user, change, request.POST.get("reason", "")[:200])
        except (PermissionDenied, ValidationError) as exc:
            for message in _errors(exc):
                messages.error(request, message)
        else:
            messages.success(request, done[action])
        return redirect(change.get_absolute_url())


class PlannedChangeApplyView(LoginRequiredMixin, View):
    """The apply confirmation (UI_UX 6.4): the diff, stale fields and an *overwrite* checkbox when stale."""

    template_name = "netbox_planning/plannedchange_confirm.html"

    def _context(self, request, change, **extra):
        checks = service.checks(request.user, [change])[change.pk]
        live = service.live_display(request.user, change)
        rows = [
            {**row, "live": live.get(row["field"]), "stale": row["field"] in checks["stale_fields"]}
            for row in service.display_rows(request.user, change)
        ]
        return {"object": change, "action": "apply", "rows": rows, "checks": checks, **extra}

    def get(self, request, pk):
        change = _change_or_404(request, pk)
        if "apply" not in service.allowed_actions(request.user, change):
            messages.error(request, gettext("You can't apply this change now."))
            return redirect(change.get_absolute_url())
        return render(request, self.template_name, self._context(request, change))

    def post(self, request, pk):
        change = _change_or_404(request, pk)
        try:
            change = service.apply(
                request.user,
                change,
                confirm=request.POST.get("confirm") == "on",
                overwrite=request.POST.get("overwrite") == "on",
            )
        except service.ApplyStale:
            context = self._context(request, change, stale_refused=True)
            return render(request, self.template_name, context, status=409)
        except (PermissionDenied, ValidationError) as exc:
            for message in _errors(exc):
                messages.error(request, message)
            return redirect(change.get_absolute_url())
        if change.state == S.FAILED:
            messages.error(request, gettext("The change failed: {reason}").format(reason=change.failure))
        else:
            messages.success(request, gettext("Planned change applied."))
        return redirect(change.get_absolute_url())


class PlanChangeView(LoginRequiredMixin, View):
    """
    *Plan change* (UI_UX 6.2): ``?object_type=<app_label.model or id>&object_id=<pk>`` for an edit, without
    ``object_id`` for a new object; ``task=<pk>`` preselects the task. Nothing is written to the object.
    """

    template_name = "netbox_planning/plannedchange_plan.html"

    def _setup(self, request):
        user = request.user
        if not user.has_perm("netbox_planning.add_plannedchange"):
            raise PermissionDenied()
        source = request.POST if request.method == "POST" else request.GET
        try:
            content_type = service.resolve_type(source.get("object_type", ""))
        except ValidationError:
            raise Http404() from None
        model = content_type.model_class()
        target = None
        object_id = source.get("object_id")
        if object_id:
            # Missing and hidden objects: the same 404.
            target = model.objects.restrict(user, "view").filter(pk=object_id).first() if object_id.isdigit() else None
            if target is None:
                raise Http404()
        form_class = forms_m6.target_form_class(model)
        if form_class is None:
            raise Http404()
        return content_type, model, target, form_class

    def _choices(self, target_form):
        import re

        secret = re.compile(PLAN_SECRET_FIELD_RE, re.IGNORECASE)
        choices = []
        for name, field in target_form.fields.items():
            if name in forms_m6.SKIPPED_FIELDS or secret.search(name) or isinstance(field.widget, _password_widgets()):
                continue
            choices.append((name, str(field.label or name.replace("_", " "))))
        return choices

    def _render(self, request, content_type, target, target_form, form, status=200):
        picked = set(form.data.getlist("plan_fields")) if form.is_bound else set()
        can_add_task = request.user.has_perm("netbox_planning.add_task")
        rows = [
            {"field": target_form[name], "name": name, "label": label, "picked": name in picked}
            for name, label in form.fields["plan_fields"].choices
        ]
        return render(
            request,
            self.template_name,
            {
                "content_type": content_type,
                "target": target,
                "target_form": target_form,
                "form": form,
                "rows": rows,
                "new_task_form": forms_m6.NewTaskForm(user=request.user, auto_id="nbp-new-task-%s")
                if can_add_task
                else None,
                "new_task_strings": _new_task_strings() if can_add_task else None,
                "return_url": _safe_next(request, target.get_absolute_url() if target is not None else ""),
            },
            status=status,
        )

    def get(self, request):
        content_type, model, target, form_class = self._setup(request)
        fresh = model.objects.get(pk=target.pk) if target is not None else None
        target_form = form_class(instance=fresh, prefix="target")
        initial = {}
        task_id = request.GET.get("task")
        if task_id and task_id.isdigit():
            initial["task"] = task_id
        form = forms_m6.PlanChangeForm(user=request.user, field_choices=self._choices(target_form), initial=initial)
        return self._render(request, content_type, target, target_form, form)

    def post(self, request):
        content_type, model, target, form_class = self._setup(request)
        fresh = model.objects.get(pk=target.pk) if target is not None else None
        target_form = form_class(request.POST, request.FILES, instance=fresh, prefix="target")
        form = forms_m6.PlanChangeForm(request.POST, user=request.user, field_choices=self._choices(target_form))
        if not (form.is_valid() & target_form.is_valid()):
            return self._render(request, content_type, target, target_form, form, status=400)
        payload = forms_m6.form_payload(target_form, form.cleaned_data["plan_fields"])
        try:
            change = service.plan(
                request.user,
                form.cleaned_data["task"],
                object_type=content_type,
                object_id=target.pk if target is not None else None,
                payload=payload,
                planned_for=form.cleaned_data["planned_for"],
                note=form.cleaned_data["note"],
            )
        except (PermissionDenied, ValidationError) as exc:
            if isinstance(exc, ValidationError) and hasattr(exc, "error_dict"):
                for field, errors in exc.message_dict.items():
                    for message in errors:
                        form.add_error(None, f"{field}: {message}" if field not in ("payload", "__all__") else message)
            else:
                for message in _errors(exc):
                    form.add_error(None, message)
            return self._render(request, content_type, target, target_form, form, status=400)
        messages.success(request, gettext("Planned change recorded on the task."))
        return redirect(change.get_absolute_url())


def _new_task_strings():
    """Strings of the *Create a new task* script (plan_change.js), translated in the active language."""
    return {
        "saving": gettext("Creating the task…"),
        "network": gettext("The server could not be reached. The task was not created."),
        "session": gettext("Your session has ended or the server answered unexpectedly. Reload the page."),
        "forbidden": gettext("You don't have permission to create this task."),
        "failed": gettext("The task was not created."),
        "created": gettext("Created the task “{title}” and selected it."),
    }


class NewTaskView(LoginRequiredMixin, View):
    """
    *Create a new task* from the plan form (UI_UX 6.2). POST ``board``, ``title``, ``due_date`` (optional); needs
    ``add_task`` and a board the user may view; the new task must pass the user's ``add`` constraints (else the
    transaction is rolled back). 201 ``{"id", "display"}``, 400 ``{"errors": {field: [message]}}``, 403.
    """

    http_method_names = ["post", "options"]

    def post(self, request):
        user = request.user
        if not user.has_perm("netbox_planning.add_task"):
            return JsonResponse(
                {"errors": {"__all__": [gettext("You don't have permission to create tasks.")]}}, status=403
            )
        form = forms_m6.NewTaskForm(request.POST, user=user)
        if not form.is_valid():
            errors = {field: [str(m) for m in msgs] for field, msgs in form.errors.items()}
            return JsonResponse({"errors": errors}, status=400)
        board = form.cleaned_data["board"]
        status = task_service.default_status(board)
        if status is None:
            return JsonResponse({"errors": {"board": [gettext("This board has no columns yet.")]}}, status=400)
        try:
            with guarded_write(self, Task):
                task = Task(
                    board=board,
                    status=status,
                    title=form.cleaned_data["title"],
                    due_date=form.cleaned_data["due_date"],
                    created_by=user,
                )
                task.full_clean()
                task.save()
                if not Task.objects.restrict(user, "add").filter(pk=task.pk).exists():
                    raise PermissionDenied()
        except PermissionDenied:
            return JsonResponse(
                {"errors": {"__all__": [gettext("You don't have permission to create this task.")]}}, status=403
            )
        except ValidationError as exc:
            return JsonResponse({"errors": error_messages(exc)}, status=400)
        return JsonResponse({"id": task.pk, "display": str(task)}, status=201)


def _password_widgets():
    from django.forms import PasswordInput

    return (PasswordInput,)


#
# The *Planned changes* tab on NetBox objects (object_tab_models)
#


def _open_change_badge(instance):
    from netbox.context import current_request

    request = current_request.get()
    user = getattr(request, "user", None)
    if user is None or not user.has_perm("netbox_planning.view_plannedchange"):
        return None
    content_type = ContentType.objects.get_for_model(instance)
    return (
        PlannedChange.objects.restrict(user, "view")
        .filter(object_type=content_type, object_id=instance.pk, state__in=S.OPEN)
        .count()
        or None
    )


class ObjectPlannedChangesView(generic.ObjectChildrenView):
    """Planned changes on a NetBox object (open ones by default; ``?state=all`` for the history)."""

    child_model = PlannedChange
    table = tables.PlannedChangeTable
    filterset = filtersets.PlannedChangeFilterSet
    template_name = "netbox_planning/object_planned_changes.html"
    actions = ()

    def get(self, request, *args, **kwargs):
        if not request.user.has_perm("netbox_planning.view_plannedchange"):
            raise PermissionDenied()
        return super().get(request, *args, **kwargs)

    def get_children(self, request, parent):
        content_type = ContentType.objects.get_for_model(parent)
        changes = _visible_changes(request.user).filter(
            Q(object_id=parent.pk) | Q(kind="create", created_object_id=parent.pk), object_type=content_type
        )
        if request.GET.get("state") != "all":
            changes = changes.filter(state__in=S.OPEN)
        return changes

    def get_table(self, data, request, bulk_actions=True):
        table = super().get_table(data, request, bulk_actions)
        table.empty_text = gettext("No planned changes on this object.")
        return table

    def get_extra_context(self, request, instance):
        content_type = ContentType.objects.get_for_model(instance)
        plan_url = None
        if request.user.has_perm("netbox_planning.add_plannedchange") and is_plannable(content_type):
            plan_url = plan_change_url(instance, request.path)
        return {"show_all": request.GET.get("state") == "all", "plan_url": plan_url}


def plan_change_url(instance, return_url=""):
    from urllib.parse import urlencode

    content_type = ContentType.objects.get_for_model(instance)
    query = {"object_type": f"{content_type.app_label}.{content_type.model}", "object_id": instance.pk}
    if return_url:
        query["return_url"] = return_url
    return f"{reverse('plugins:netbox_planning:plannedchange_plan')}?{urlencode(query)}"


def register_change_tabs():
    """Register the *Planned changes* tab on each model of ``object_tab_models`` (runs at import, no queries)."""
    registered = []
    for label in get_plugin_config("netbox_planning", "object_tab_models") or []:
        try:
            model = apps.get_model(str(label))
        except (LookupError, ValueError):
            continue
        if model._meta.app_label == "netbox_planning":
            continue
        view = type(
            f"{model.__name__}PlannedChangesView",
            (ObjectPlannedChangesView,),
            {
                "queryset": model.objects.all(),
                "tab": ViewTab(
                    label=_("Planned changes"),
                    badge=_open_change_badge,
                    permission="netbox_planning.view_plannedchange",
                    weight=2510,
                ),
            },
        )
        register_model_view(model, "planned_changes", path="planned-changes")(view)
        registered.append(view)
    return registered


register_change_tabs()
