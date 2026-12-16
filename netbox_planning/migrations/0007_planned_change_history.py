import netbox_planning.models.changes
from django.db import migrations, models
from django.db.models import OuterRef, Q, Subquery


def keep_decided_dates(apps, schema_editor):
    """
    Changes approved, applied or cancelled before this release may still inherit their task's due date; copy it into
    planned_for, as approve(), apply() and cancel() now do, so a later reschedule of the task cannot move them.
    """
    PlannedChange = apps.get_model("netbox_planning", "PlannedChange")
    Task = apps.get_model("netbox_planning", "Task")
    decided = Q(state__in=("approved", "applied", "cancelled")) | Q(state="failed", approved_at__isnull=False)
    PlannedChange.objects.using(schema_editor.connection.alias).filter(
        decided, planned_for__isnull=True, task__due_date__isnull=False
    ).update(planned_for=Subquery(Task.objects.filter(pk=OuterRef("task_id")).values("due_date")[:1]))


class Migration(migrations.Migration):
    dependencies = [
        ("netbox_planning", "0006_planned_changes"),
    ]

    operations = [
        migrations.AlterField(
            model_name="plannedchange",
            name="task",
            field=models.ForeignKey(
                on_delete=netbox_planning.models.changes.keep_decided_changes,
                related_name="planned_changes",
                to="netbox_planning.task",
                verbose_name="task",
            ),
        ),
        migrations.RunPython(keep_decided_dates, migrations.RunPython.noop),
    ]
