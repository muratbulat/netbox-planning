from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from netbox.models import ChangeLoggedModel, PrimaryModel

from ..choices import ImpactLevelChoices, MaintenanceKindChoices, MaintenanceStatusChoices
from ..querysets import DEFAULT_WINDOW_LENGTH, MaintenanceImpactQuerySet, MaintenanceWindowQuerySet
from ..utils.object_types import is_linkable
from .mixins import NoModelDocsMixin

__all__ = (
    "MaintenanceImpact",
    "MaintenanceWindow",
)


class MaintenanceWindow(NoModelDocsMixin, PrimaryModel):
    """Planned maintenance or an outage, internal or announced by a provider (DATA_MODEL 4.8)."""

    name = models.CharField(verbose_name=_("name"), max_length=200)
    kind = models.CharField(
        verbose_name=_("kind"),
        max_length=12,
        choices=MaintenanceKindChoices,
        default=MaintenanceKindChoices.MAINTENANCE,
    )
    status = models.CharField(
        verbose_name=_("status"),
        max_length=30,
        choices=MaintenanceStatusChoices,
        default=MaintenanceStatusChoices.TENTATIVE,
    )
    starts_at = models.DateTimeField(verbose_name=_("starts at"))
    ends_at = models.DateTimeField(verbose_name=_("ends at"), blank=True, null=True)
    etr = models.DateTimeField(
        verbose_name=_("estimated restoration"), blank=True, null=True, help_text=_("Outages only.")
    )
    provider = models.ForeignKey(
        to="circuits.Provider",
        on_delete=models.SET_NULL,
        related_name="planning_maintenance_windows",
        blank=True,
        null=True,
        verbose_name=_("provider"),
        help_text=_("Leave empty for internal work."),
    )
    external_ref = models.CharField(
        verbose_name=_("provider reference"), max_length=120, blank=True, help_text=_("The provider's ticket ID.")
    )
    tenant = models.ForeignKey(
        to="tenancy.Tenant",
        on_delete=models.PROTECT,
        related_name="planning_maintenance_windows",
        blank=True,
        null=True,
        verbose_name=_("tenant"),
    )
    raw_notification = models.TextField(verbose_name=_("raw notification"), blank=True)
    change_freeze = models.BooleanField(
        verbose_name=_("change freeze"),
        default=False,
        help_text=_("No planned change should take effect inside this window."),
    )
    created_by = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="+",
        blank=True,
        null=True,
        editable=False,
        verbose_name=_("created by"),
    )

    objects = MaintenanceWindowQuerySet.as_manager()

    clone_fields = ("kind", "status", "provider", "tenant", "change_freeze")

    class Meta:
        ordering = ("-starts_at", "pk")
        verbose_name = _("maintenance window")
        verbose_name_plural = _("maintenance windows")
        indexes = (
            models.Index(fields=("kind", "status"), name="netbox_planning_mw_kind_status"),
            models.Index(fields=("starts_at",), name="netbox_planning_mw_starts"),
        )
        constraints = (
            models.UniqueConstraint(
                "provider",
                "external_ref",
                condition=~models.Q(external_ref=""),
                name="netbox_planning_mw_unique_provider_ref",
                violation_error_message=_("This provider already has a window with this reference."),
            ),
        )

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("plugins:netbox_planning:maintenancewindow", args=[self.pk])

    def get_kind_color(self):
        return MaintenanceKindChoices.colors.get(self.kind)

    def get_status_color(self):
        return MaintenanceStatusChoices.colors.get(self.status)

    @property
    def is_open(self):
        return self.status not in MaintenanceStatusChoices.CLOSED

    @property
    def is_outage(self):
        return self.kind == MaintenanceKindChoices.OUTAGE

    @property
    def effective_end(self):
        if self.starts_at is None:
            return None
        return self.ends_at or self.etr or self.starts_at + DEFAULT_WINDOW_LENGTH

    def clean(self):
        super().clean()
        errors = {}
        if self.kind == MaintenanceKindChoices.MAINTENANCE:
            if not self.ends_at:
                errors["ends_at"] = _("Maintenance windows require an end time.")
            if self.etr:
                errors["etr"] = _("Estimated restoration applies only to outages; set an end time for maintenance.")
        if self.starts_at and self.ends_at and self.ends_at < self.starts_at:
            errors["ends_at"] = _("Ends before it starts.")
        if self.starts_at and self.etr and self.etr < self.starts_at:
            errors.setdefault("etr", _("Ends before it starts."))  # an ETR before the start breaks effective_end
        if errors:
            raise ValidationError(errors)


class MaintenanceImpact(ChangeLoggedModel):
    """An object affected by a maintenance window or outage (DATA_MODEL 4.9)."""

    window = models.ForeignKey(
        to=MaintenanceWindow, on_delete=models.CASCADE, related_name="impacts", verbose_name=_("window")
    )
    object_type = models.ForeignKey(
        to="contenttypes.ContentType", on_delete=models.PROTECT, related_name="+", verbose_name=_("object type")
    )
    object_id = models.PositiveBigIntegerField(verbose_name=_("object ID"))
    object = GenericForeignKey(ct_field="object_type", fk_field="object_id")
    level = models.CharField(
        verbose_name=_("level"), max_length=20, choices=ImpactLevelChoices, default=ImpactLevelChoices.OUTAGE
    )
    note = models.CharField(verbose_name=_("note"), max_length=200, blank=True)

    objects = MaintenanceImpactQuerySet.as_manager()

    class Meta:
        ordering = ("window", "object_type", "object_id")
        verbose_name = _("impact")
        verbose_name_plural = _("impacts")
        indexes = (models.Index(fields=("object_type", "object_id"), name="netbox_planning_mi_obj"),)
        constraints = (
            models.UniqueConstraint(
                "window",
                "object_type",
                "object_id",
                name="netbox_planning_mi_unique",
                violation_error_message=_("This object is already impacted by the window."),
            ),
        )

    def __str__(self):
        # Rendered only for impacts the viewer may see (MaintenanceImpactQuerySet.restrict).
        target = self.object
        return f"{self.window} → {target}" if target is not None else str(self.window)

    def get_absolute_url(self):
        return reverse("plugins:netbox_planning:maintenanceimpact", args=[self.pk])

    def get_level_color(self):
        return ImpactLevelChoices.colors.get(self.level)

    def clean(self):
        if self.object_type_id and not is_linkable(self.object_type):
            raise ValidationError({"object_type": _("Objects of this type cannot be impacted.")})
        if self.pk:
            original = (
                MaintenanceImpact.objects.filter(pk=self.pk).values("window_id", "object_type_id", "object_id").first()
            )
            if original and (
                original["window_id"] != self.window_id
                or original["object_type_id"] != self.object_type_id
                or original["object_id"] != self.object_id
            ):
                raise ValidationError(_("The object of an impact is fixed; delete the impact and add a new one."))
        super().clean()
