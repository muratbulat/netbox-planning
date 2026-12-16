"""
Planning e-mails: the e-mail language preference, the HTML and plain-text alternatives, what each mail may name, and
escaping. Triggers, recipients and idempotency are covered by test_m5_notifications and test_m5_security.
"""

import datetime

from django.contrib.auth.models import AnonymousUser
from django.core import mail
from django.test import override_settings
from django.urls import reverse
from django.utils import translation
from extras.models import JournalEntry
from users.models import ObjectPermission, User
from utilities.testing import TestCase

from netbox_planning import events
from netbox_planning.choices import TaskPriorityChoices
from netbox_planning.services import notifications

from .preferences import set_preference
from .test_m5_notifications import LOCMEM, NotificationFixtures, grant, plugin_config

LANGUAGE = "plugins.netbox_planning.email_language"
BASE = plugin_config(base_url="https://nb.example/")


def html_of(message):
    ((content, mimetype),) = message.alternatives
    assert mimetype == "text/html", mimetype
    return content


@override_settings(MAILERS=LOCMEM, EXEMPT_VIEW_PERMISSIONS=[], PLUGINS_CONFIG=BASE, LANGUAGE_CODE="en-us")
class EmailRenderingTest(NotificationFixtures, TestCase):
    def assign(self, *users, task=None, **fields):
        task = task or self.task(**fields)
        mail.outbox.clear()
        with self.committed(self.actor):
            task.assignees.add(*users)
        return task

    def only_mail(self, user):
        (message,) = self.mails_to(user)
        return message

    def test_email_language_preference_and_fallbacks(self):
        cases = (
            # e-mail preference, NetBox language, expected
            (None, None, "en-us"),
            ("", "tr", "tr"),
            (None, "tr", "tr"),
            ("en", "tr", "en"),
            ("tr", "en", "tr"),
            ("xx", "tr", "tr"),
            ("xx", None, "en-us"),
        )
        for number, (chosen, netbox, expected) in enumerate(cases):
            user = User.objects.create_user(username=f"lang{number}")
            if chosen is not None:
                set_preference(user, LANGUAGE, chosen)
            if netbox is not None:
                set_preference(user, "locale.language", netbox)
            self.assertEqual(notifications.email_language(user), expected, (chosen, netbox))

    def test_plugin_default_language_and_priority(self):
        cases = (
            # plugin setting, e-mail preference, NetBox language, expected
            ("tr", None, "en", "tr"),  # the plugin default beats the NetBox language
            ("tr", "", "en", "tr"),  # "Use plugin default"
            ("en", "tr", None, "tr"),  # an explicit language beats the plugin default
            ("tr", "en", "tr", "en"),
            ("tr", "netbox", "en", "en"),  # "Use NetBox language" skips the plugin default
            ("tr", "netbox", None, "en-us"),
            (None, "netbox", "tr", "tr"),
            ("", None, "tr", "tr"),
            ("tr", "xx", "en", "tr"),  # an unsupported preference counts as unset
        )
        for number, (default, chosen, netbox, expected) in enumerate(cases):
            user = User.objects.create_user(username=f"default{number}")
            if chosen is not None:
                set_preference(user, LANGUAGE, chosen)
            if netbox is not None:
                set_preference(user, "locale.language", netbox)
            config = plugin_config(default_email_language=default)
            with override_settings(PLUGINS_CONFIG=config):
                self.assertEqual(notifications.email_language(user), expected, (default, chosen, netbox))

    def test_unsupported_plugin_default_is_ignored_with_a_warning(self):
        set_preference(self.alice, "locale.language", "tr")
        with (
            override_settings(PLUGINS_CONFIG=plugin_config(default_email_language="de")),
            self.assertLogs("netbox_planning.notifications", "WARNING"),
        ):
            self.assertEqual(notifications.email_language(self.alice), "tr")

    def test_plugin_default_applies_to_all_five_mail_types(self):
        set_preference(self.bob, LANGUAGE, "en")
        config = plugin_config(base_url="https://nb.example/", default_email_language="tr")
        team = self.alice.groups.get()
        with override_settings(PLUGINS_CONFIG=config):
            mail.outbox.clear()
            task = self.assign(self.alice, self.bob, due_date=datetime.date(2026, 1, 5))
            sent = list(mail.outbox)
            for comment in ("done", "@alice @bob please check"):
                mail.outbox.clear()
                with self.committed(self.actor):
                    JournalEntry.objects.create(assigned_object=task, created_by=self.actor, comments=comment)
                sent += mail.outbox
            mail.outbox.clear()
            with self.committed(self.actor):
                self.task("For the team", team=team)
            sent += mail.outbox
            mail.outbox.clear()
            notifications.send_reminders(datetime.datetime(2026, 1, 7, 12, tzinfo=datetime.UTC))
            sent += mail.outbox
        for user, language in ((self.alice, "tr"), (self.bob, "en")):
            subjects = [m.subject for m in sent if user.email in m.to]
            self.assertEqual(len(subjects), 5, (language, subjects))
            for message in (m for m in sent if user.email in m.to):
                self.assertIn(f'<html lang="{language}">', html_of(message))

    def test_each_recipient_gets_their_own_language_whatever_is_active(self):
        set_preference(self.alice, LANGUAGE, "tr")
        set_preference(self.bob, "locale.language", "tr")
        set_preference(self.bob, LANGUAGE, "en")
        with translation.override("de"):  # the actor's (or the worker's) language
            self.assign(self.alice, self.bob)
            self.assertEqual(translation.get_language(), "de")
        turkish, english = self.only_mail(self.alice), self.only_mail(self.bob)
        self.assertIn('<html lang="tr">', html_of(turkish))
        self.assertIn("Görevi görüntüle", html_of(turkish))
        self.assertIn("Bir göreve atandınız.", turkish.body)
        self.assertIn("Size atandı:", turkish.subject)
        self.assertIn('<html lang="en">', html_of(english))
        self.assertIn("View task", html_of(english))
        self.assertIn("Assigned to you:", english.subject)
        self.assertNotIn("Görevi", html_of(english) + english.body)

    def test_multipart_with_button_link_and_details(self):
        task = self.assign(
            self.alice,
            priority=TaskPriorityChoices.HIGH,
            due_date=datetime.date(2026, 12, 24),
            description="Replace the\n\nsupervisor module.",
        )
        message = self.only_mail(self.alice)
        built = message.message()
        self.assertEqual(built.get_content_type(), "multipart/alternative")
        self.assertEqual([p.get_content_type() for p in built.iter_parts()], ["text/plain", "text/html"])
        html = html_of(message)
        url = f"https://nb.example{task.get_absolute_url()}"
        self.assertIn(f'<a href="{url}"', html)
        for body in (html, message.body):
            for expected in (url, "Patch the core", f"#{task.pk}", "Secret-Board-NOC", "To do", "High", "2026-12-24"):
                self.assertIn(expected, body)
            self.assertIn("Replace the supervisor module.", body)
            self.assertIn("https://nb.example/user/preferences/", body)

    def test_without_base_url_there_is_no_button_but_the_path(self):
        with override_settings(PLUGINS_CONFIG=plugin_config(base_url=None)):
            task = self.assign(self.alice)
        message = self.only_mail(self.alice)
        self.assertNotIn("<a ", html_of(message))
        self.assertIn(task.get_absolute_url(), html_of(message))
        self.assertNotIn("http", message.body)

    def test_empty_optional_fields_are_left_out(self):
        self.assign(self.alice)
        message = self.only_mail(self.alice)
        for body in (html_of(message), message.body):
            for label in ("Priority", "Due", "Assigned by"):
                self.assertNotIn(label, body)

    def test_actor_is_named_only_to_a_recipient_who_may_view_them(self):
        User.objects.filter(pk=self.actor.pk).update(first_name="Acting", last_name="Person")
        grant([self.alice], User, constraints={"username": "actor"})
        self.assign(self.alice, self.bob)
        for body in (html_of(self.only_mail(self.alice)), self.only_mail(self.alice).body):
            self.assertIn("Assigned by", body)
            self.assertIn("Acting Person", body)
        hidden = self.only_mail(self.bob)
        self.assertNotIn("Acting Person", html_of(hidden) + hidden.body)
        self.assertEqual(notifications._actor_name(AnonymousUser(), self.actor.pk), "")

    def test_description_is_cut_and_only_in_assigned_and_queued_mails(self):
        task = self.assign(self.alice, description="word " * 200 + "TAIL")
        message = self.only_mail(self.alice)
        self.assertIn("word word", message.body)
        self.assertNotIn("TAIL", message.body + html_of(message))
        mail.outbox.clear()
        with self.committed(self.actor):
            JournalEntry.objects.create(
                assigned_object=task, created_by=self.actor, kind="info", comments="SECRET-NOTE"
            )
        comment = self.only_mail(self.alice)
        for body in (comment.body, html_of(comment)):
            self.assertNotIn("word word", body)
            self.assertNotIn("SECRET-NOTE", body)

    def test_user_content_is_escaped_in_html(self):
        User.objects.filter(pk=self.alice.pk).update(first_name="<b>Al</b>")
        self.assign(self.alice, title='<script>alert("x")</script> & Ünïcode', description="<img src=x onerror=1>")
        message = self.only_mail(self.alice)
        html = html_of(message)
        for raw in ("<script>", "<img", "<b>Al</b>"):
            self.assertNotIn(raw, html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("&lt;img src=x onerror=1&gt;", html)
        self.assertIn("Ünïcode", html)
        self.assertIn('<script>alert("x")</script> & Ünïcode', message.body)  # plain text is not HTML-escaped

    def test_long_names_are_kept_whole(self):
        title = "T" * 200
        self.assign(self.alice, title=title)
        self.assertIn(title, html_of(self.only_mail(self.alice)))

    def test_hidden_status_is_not_in_the_html(self):
        ObjectPermission.objects.filter(object_types__model="taskstatus").delete()
        self.alice = User.objects.get(pk=self.alice.pk)
        self.assign(self.alice)
        html = html_of(self.only_mail(self.alice))
        self.assertIn("Secret-Board-NOC", html)  # the board is viewable: the task is seen through it
        self.assertNotIn("To do", html)

    def test_recipient_who_may_not_view_the_board_gets_no_mail(self):
        """Parent visibility (SECURITY_AND_PERMISSIONS 1.4): the task is not visible, so nothing is sent about it."""
        task = self.task(assignees=[self.alice])  # assigned while they could view it
        self.journal(task, "first")
        self.assertEqual(self.bells(self.alice, events.TASK_COMMENTED), [task.pk])  # the control: they are notified
        ObjectPermission.objects.filter(object_types__model__in=("board", "taskstatus")).delete()
        self.alice = User.objects.get(pk=self.alice.pk)
        mail.outbox.clear()
        self.journal(task, "second")
        self.assertEqual(self.mails_to(self.alice), [])
        self.assertNotIn("Secret-Board-NOC", "".join(html_of(m) for m in mail.outbox))

    def test_reminder_digest_in_the_recipients_language(self):
        set_preference(self.alice, LANGUAGE, "tr")
        task = self.task("Geciken görev <i>", assignees=[self.alice], due_date=datetime.date(2026, 1, 5))
        mail.outbox.clear()
        notifications.send_reminders(datetime.datetime(2026, 1, 7, 12, tzinfo=datetime.UTC))
        message = self.only_mail(self.alice)
        html = html_of(message)
        self.assertIn("Planlama hatırlatıcınız", html)
        self.assertIn("Geciken görev &lt;i&gt;", html)
        self.assertIn(f'href="https://nb.example{task.get_absolute_url()}"', html)
        self.assertIn("Geciken görev <i>", message.body)

    def test_jobs_queued_before_the_upgrade_still_send(self):
        task = self.task(assignees=[self.alice])
        item = {"user": self.alice.pk, "key": "old", "event": events.TASK_ASSIGNED, "task": task.pk}  # no "actor"
        mail.outbox.clear()
        self.assertEqual(notifications.send_emails([item]), 1)
        self.assertNotIn("Assigned by", html_of(self.only_mail(self.alice)))

    def test_preferences_page_offers_and_stores_the_language(self):
        response = self.client.get(reverse("account:preferences"))
        self.assertContains(response, "plugins.netbox_planning.email_language")
        self.assertContains(response, "Use plugin default")
        self.assertContains(response, "Use NetBox language")
        self.assertContains(response, "Türkçe")
