"""
Overdue alert actions on object pages (M5, UI_UX 8; template_content.OverdueAlert).

``POST tasks/<pk>/dismiss-overdue/`` (CSRF-protected): dismisses the viewer's overdue warning for the task's current
due moment (services.my_work.dismiss_overdue). The task is fetched through ``restrict(user, "view")`` (hidden or
unknown → 404). Fetch requests (``Accept: application/json`` or ``X-Requested-With``) get JSON with the status code
(204, 400, 403); form posts get a message and a redirect to the safe ``return_url`` (else the task).
"""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils.translation import gettext as _
from django.views import View
from utilities.views import GetReturnURLMixin

from .models import Task
from .services import my_work

__all__ = ("TaskDismissOverdueView",)


def wants_json(request):
    return "application/json" in request.headers.get("Accept", "") or bool(request.headers.get("X-Requested-With"))


class TaskDismissOverdueView(LoginRequiredMixin, GetReturnURLMixin, View):
    http_method_names = ["post"]

    def post(self, request, pk):
        task = get_object_or_404(Task.objects.restrict(request.user, "view"), pk=pk)
        json = wants_json(request)
        try:
            my_work.dismiss_overdue(request.user, task)
        except PermissionDenied as error:
            message = str(error) or _("Only assignees of this task can dismiss the warning.")
            return self._error(request, task, json, message, 403)
        except ValidationError as error:
            return self._error(request, task, json, " ".join(error.messages), 400)
        if json:
            return HttpResponse(status=204)
        messages.success(request, _("Dismissed the overdue warning for “{title}”.").format(title=task.title))
        return redirect(self.get_return_url(request, task))

    def _error(self, request, task, json, message, status):
        if json:
            return JsonResponse({"detail": message}, status=status)
        messages.error(request, message)
        return redirect(self.get_return_url(request, task))
