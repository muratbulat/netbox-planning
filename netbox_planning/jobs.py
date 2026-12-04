"""
Background jobs (M5; AD-11, NETBOX_EXTENSION_POINTS A7 and findings 1, 10, 13). Imported by PluginConfig.ready().

- ``PlanningReminderJob``: hourly system job. Due reminders (services.notifications.send_reminders: at most one
  digest e-mail per user and local day, one bell entry per newly overdue task and due moment) and the pruning of
  notification receipts older than 90 days. Hourly, not daily, because a daily system job runs 1440 minutes after
  the previous run rather than at a clock time, and users live in different time zones (finding 13).
- ``EmailNotificationJob``: sends queued notification e-mails (``low`` queue). Retrying it is safe: every mail has
  its own receipt.

Both write rows (receipts, bell entries) and run inside ``utils.context.change_logging`` (finding 1), which also
gives the planning events they push a request context for NetBox's event pipeline.
"""

from core.choices import JobIntervalChoices
from netbox.jobs import JobRunner, system_job

from .services import notifications
from .utils.context import change_logging

__all__ = ("EmailNotificationJob", "PlanningReminderJob")


@system_job(interval=JobIntervalChoices.INTERVAL_HOURLY)
class PlanningReminderJob(JobRunner):
    class Meta:
        name = "Planning reminders"

    def run(self, *args, **kwargs):
        with change_logging(self.job.user):
            stats = notifications.send_reminders()
            pruned = notifications.prune_receipts()
        self.logger.info(
            "Reminders: %(users)d user(s) checked, %(bells)d overdue notification(s), %(digests)d digest(s)", stats
        )
        if pruned:
            self.logger.info("Pruned %d old notification receipt(s)", pruned)


class EmailNotificationJob(JobRunner):
    class Meta:
        name = "Planning e-mail notifications"

    def run(self, *args, items=None, **kwargs):
        with change_logging(self.job.user):
            sent = notifications.send_emails(items or [])
        self.logger.info("Sent %d notification e-mail(s)", sent)
