"""
Keeping planning objects out of NetBox's own notifications, subscriptions and bookmarks for users who may not view
them (SECURITY_AND_PERMISSIONS 1.5, T19-T21).

NetBox creates a notification for every subscriber of a changed or deleted object, with the object's name, without
checking that the subscriber may still view it (``extras.signals.notify_object_changed``); and its subscribe and
bookmark views and API accept any object id. For planning objects the plugin therefore:

* refuses a new subscription or bookmark on a planning object its user may not view (a ``pre_save`` receiver; the
  view and the API report it like a missing object);
* removes the notifications NetBox has just created for subscribers who may not view the object (a receiver connected
  after NetBox's own, so it runs after it in the same transaction).

Existing subscriptions and bookmarks are never removed automatically: ``manage.py planning_access_audit`` counts
those that point at objects their user may no longer view.
"""

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from netbox.context import current_request
from utilities.exceptions import AbortRequest

__all__ = ("APP_LABEL", "guard_personal_reference", "may_view", "prune_notifications")

User = get_user_model()

APP_LABEL = "netbox_planning"
NOT_FOUND = gettext_noop("The object does not exist or you may not view it.")


def may_view(user, model, pk):
    """True if ``user`` (active) may view the ``model`` row ``pk``, constraints and parent visibility included."""
    if user is None or not user.is_active or pk is None:
        return False
    manager = getattr(model, "objects", None)
    if manager is None or not hasattr(manager, "restrict"):
        return False
    return manager.restrict(user, "view").filter(pk=pk).exists()


def guard_personal_reference(sender, instance, raw=False, **kwargs):
    """
    pre_save on Subscription and Bookmark: a planning object must be viewable by the row's user. Requests only (the
    UI and the API); writes outside a request (scripts, management commands) are trusted, as for the other rules.
    """
    if raw or instance.pk is not None or current_request.get() is None:
        return
    object_type = getattr(instance, "object_type", None)
    if object_type is None or object_type.app_label != APP_LABEL:
        return
    model = object_type.model_class()
    if model is None or not may_view(instance.user, model, instance.object_id):
        raise AbortRequest(_(NOT_FOUND))


def prune_notifications(sender, instance, raw=False, **kwargs):
    """
    post_save and pre_delete on planning models: delete the notifications NetBox created a moment ago for subscribers
    who may not view the object. One permission query per subscriber; objects without subscribers cost one query.
    """
    if raw or kwargs.get("created"):
        return
    from extras.models import Notification, Subscription

    object_type = ContentType.objects.get_for_model(instance)
    subscriber_ids = set(
        Subscription.objects.filter(object_type=object_type, object_id=instance.pk).values_list("user_id", flat=True)
    )
    if not subscriber_ids:
        return
    model = type(instance)
    hidden = [user.pk for user in User.objects.filter(pk__in=subscriber_ids) if not may_view(user, model, instance.pk)]
    if hidden:
        from core.events import OBJECT_DELETED, OBJECT_UPDATED

        Notification.objects.filter(
            object_type=object_type,
            object_id=instance.pk,
            user_id__in=hidden,
            event_type__in=(OBJECT_UPDATED, OBJECT_DELETED),
        ).delete()


def connect():
    """Connect the receivers (called from signals.connect, after NetBox connected its own)."""
    from django.apps import apps
    from django.db.models.signals import post_save, pre_delete, pre_save
    from extras.models import Bookmark, Subscription
    from netbox.models.features import NotificationsMixin

    pre_save.connect(guard_personal_reference, sender=Subscription, dispatch_uid="netbox_planning.guard_subscription")
    pre_save.connect(guard_personal_reference, sender=Bookmark, dispatch_uid="netbox_planning.guard_bookmark")
    for model in apps.get_app_config(APP_LABEL).get_models():
        # A class check, not has_feature(): that reads ObjectType rows, and ready() must not query the database.
        if not issubclass(model, NotificationsMixin):
            continue
        uid = f"netbox_planning.prune_notifications.{model._meta.model_name}"
        post_save.connect(prune_notifications, sender=model, dispatch_uid=f"{uid}.save")
        pre_delete.connect(prune_notifications, sender=model, dispatch_uid=f"{uid}.delete")
