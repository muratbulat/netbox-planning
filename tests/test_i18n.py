"""
Internationalization: the plugin follows the NetBox interface language.

NetBox activates the language with Django's LocaleMiddleware, which reads the language cookie
(set from the user's "locale.language" preference) or the Accept-Language header. The tests
use the cookie, as NetBox does, and translation.override() for checks below the view layer.
"""

import ast
import gettext
import re
from pathlib import Path

from django.conf import settings
from django.urls import reverse
from django.utils import translation
from utilities.testing import APITestCase, TestCase

import netbox_planning
from netbox_planning.choices import TaskPriorityChoices, TaskStatusGroupChoices
from netbox_planning.models import Board, Task, TaskObject, TaskReference

P = "plugins:netbox_planning"
PACKAGE = Path(netbox_planning.__file__).parent
REPO = Path(__file__).resolve().parents[1]  # the checkout, also when testing an installed wheel
LOCALE = PACKAGE / "locale"
GETTEXT_CALLS = {"_", "gettext", "gettext_lazy", "gettext_noop", "pgettext", "pgettext_lazy"}


def url(name, *args):
    return reverse(f"{P}:{name}", args=args)


def read_po(path):
    """Minimal .po reader: {(msgctxt or None, msgid): msgstr}, plus the set of fuzzy keys."""
    entries, fuzzy = {}, set()
    current, field, is_fuzzy = {}, None, False

    def flush():
        if "msgid" in current and current["msgid"]:
            key = (current.get("msgctxt"), current["msgid"])
            entries[key] = current.get("msgstr", "")
            if is_fuzzy:
                fuzzy.add(key)

    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            flush()
            current, field, is_fuzzy = {}, None, False
        elif line.startswith("#,") and "fuzzy" in line:
            is_fuzzy = True
        elif line.startswith("#"):
            continue
        elif line.startswith('"'):
            current[field] += ast.literal_eval(line)
        else:
            field, _, value = line.partition(" ")
            if field == "msgstr[0]":  # plural entries: the first form stands for the entry
                field = "msgstr"
            elif field.startswith("msgstr["):
                field = "msgstr_" + field[7:-1]
            current[field] = ast.literal_eval(value)
    flush()
    return entries, fuzzy


def source_messages():
    """Every literal passed to a gettext function in the plugin's Python code (excluding tests)."""
    found = set()
    for path in PACKAGE.rglob("*.py"):
        if "tests" in path.parts or "migrations" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", getattr(node.func, "attr", None))
            args = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            if name in ("pgettext", "pgettext_lazy") and len(args) == 2:
                found.add((args[0], args[1]))
            elif name in GETTEXT_CALLS and len(args) == 1:
                found.add((None, args[0]))
    return found


class LanguageMixin:
    """
    Requests carry the language cookie NetBox sets from the user's preference. LocaleMiddleware
    activates that language on the test thread and leaves it active, so each request runs in
    translation.override(), which restores the previous language for the tests that follow.
    """

    def get_in(self, language, path, **params):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        with translation.override(settings.LANGUAGE_CODE):
            return self.client.get(path, params)

    def post_in(self, language, path, data):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        with translation.override(settings.LANGUAGE_CODE):
            return self.client.post(path, data)

    def tearDown(self):
        translation.activate(settings.LANGUAGE_CODE)
        super().tearDown()


class I18nTestBase(LanguageMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="Ops", slug="ops")
        cls.todo = cls.board.statuses.get(name="To do")
        cls.task = Task.objects.create(
            board=cls.board, status=cls.todo, title="Patch core", priority=TaskPriorityChoices.URGENT
        )

    def setUp(self):
        super().setUp()
        self.user.is_superuser = True
        self.user.save()


class CatalogTest(TestCase):
    """Catalog files: present, complete for Turkish, compiled and in sync with the source code."""

    def test_supported_languages_are_netbox_languages(self):
        netbox_languages = {code for code, _ in settings.LANGUAGES}
        for language in ("en", "tr"):
            with self.subTest(language=language):
                self.assertIn(language, netbox_languages)
                self.assertTrue((LOCALE / language / "LC_MESSAGES" / "django.po").is_file())
                self.assertTrue((LOCALE / language / "LC_MESSAGES" / "django.mo").is_file())

    def test_every_source_string_is_in_the_catalogs(self):
        for language in ("en", "tr"):
            entries, _ = read_po(LOCALE / language / "LC_MESSAGES" / "django.po")
            missing = source_messages() - set(entries)
            with self.subTest(language=language):
                self.assertFalse(missing, f"run `just messages`: {sorted(m for _, m in missing)}")

    def test_turkish_catalog_is_complete(self):
        entries, fuzzy = read_po(LOCALE / "tr" / "LC_MESSAGES" / "django.po")
        self.assertFalse([k for k, v in entries.items() if not v], "untranslated Turkish entries")
        self.assertFalse(fuzzy, "fuzzy Turkish entries")

    def test_english_catalog_keeps_source_text(self):
        # English is the source language: empty translations fall back to the msgid.
        entries, _ = read_po(LOCALE / "en" / "LC_MESSAGES" / "django.po")
        self.assertTrue(all(v in ("", k[1]) for k, v in entries.items()))

    def test_compiled_catalogs_match_sources(self):
        for language in ("en", "tr"):
            entries, _ = read_po(LOCALE / language / "LC_MESSAGES" / "django.po")
            with open(LOCALE / language / "LC_MESSAGES" / "django.mo", "rb") as fh:
                compiled = gettext.GNUTranslations(fh)._catalog
            with self.subTest(language=language):
                for (context, msgid), msgstr in entries.items():
                    if not msgstr:
                        continue
                    key = f"{context}\x04{msgid}" if context else msgid
                    found = compiled.get(key, compiled.get((key, 0)))  # plural entries are keyed (msgid, n)
                    self.assertEqual(found, msgstr, f"stale .mo, run `just compilemessages`: {msgid}")

    def test_placeholders_survive_translation(self):
        entries, _ = read_po(LOCALE / "tr" / "LC_MESSAGES" / "django.po")
        for (_, msgid), msgstr in entries.items():
            with self.subTest(msgid=msgid):
                self.assertEqual(
                    sorted(re.findall(r"\{\w*\}|%\(\w+\)s", msgid)), sorted(re.findall(r"\{\w*\}|%\(\w+\)s", msgstr))
                )

    def test_catalogs_are_packaged(self):
        pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('"locale/**/*.mo"', pyproject)
        self.assertIn('"locale/**/*.po"', pyproject)
        self.assertIn("recursive-include netbox_planning/locale *.po *.mo", (REPO / "MANIFEST.in").read_text())


class ModelLabelTest(TestCase):
    def test_choice_labels_follow_language(self):
        with translation.override("en"):
            self.assertEqual(str(dict(TaskPriorityChoices)[TaskPriorityChoices.URGENT]), "Urgent")
            self.assertEqual(str(dict(TaskStatusGroupChoices)[TaskStatusGroupChoices.BACKLOG]), "Backlog")
        with translation.override("tr"):
            self.assertEqual(str(dict(TaskPriorityChoices)[TaskPriorityChoices.URGENT]), "Acil")
            self.assertEqual(str(dict(TaskStatusGroupChoices)[TaskStatusGroupChoices.BACKLOG]), "Bekleyen işler")

    def test_verbose_names_follow_language(self):
        expected = {
            "en": (Task, "task", "tasks", TaskObject, "linked objects", TaskReference, "references"),
            "tr": (Task, "görev", "görevler", TaskObject, "bağlı nesneler", TaskReference, "referanslar"),
        }
        for language, (task, one, many, link, links, ref, refs) in expected.items():
            with self.subTest(language=language), translation.override(language):
                self.assertEqual(str(task._meta.verbose_name), one)
                self.assertEqual(str(task._meta.verbose_name_plural), many)
                self.assertEqual(str(link._meta.verbose_name_plural), links)
                self.assertEqual(str(ref._meta.verbose_name_plural), refs)

    def test_plugin_context_overrides_netbox_wording(self):
        # NetBox translates "identifier" as a verb; the plugin's own context entry wins.
        with translation.override("tr"):
            self.assertEqual(str(TaskReference._meta.get_field("identifier").verbose_name), "tanımlayıcı")

    def test_missing_translation_falls_back_to_english(self):
        # German is a NetBox language without a plugin catalog; unknown languages use the default.
        with translation.override("de"):
            self.assertEqual(str(TaskObject._meta.verbose_name_plural), "linked objects")
            self.assertEqual(str(dict(TaskPriorityChoices)[TaskPriorityChoices.URGENT]), "Urgent")
        with translation.override("xx"):
            self.assertEqual(str(Task._meta.verbose_name), "task")


class StoredValuesTest(I18nTestBase):
    def test_choice_values_and_seeded_statuses_are_language_independent(self):
        with translation.override("tr"):
            board = Board.objects.create(name="Değişiklik", slug="degisiklik")
            self.assertEqual(
                list(board.statuses.values_list("name", flat=True)), ["Backlog", "To do", "In progress", "Done"]
            )
            self.assertEqual(
                set(board.statuses.values_list("group", flat=True)), {"backlog", "unstarted", "started", "completed"}
            )
            self.assertEqual(Task.objects.get(pk=self.task.pk).get_priority_display(), "Acil")
        self.assertEqual(Task.objects.filter(priority="urgent").count(), 1)

    def test_form_submission_in_turkish_stores_language_independent_values(self):
        data = {"board": self.board.pk, "status": self.todo.pk, "title": "Yeni görev", "priority": "high"}
        self.assertHttpStatus(self.post_in("tr", url("task_add"), data), 302)
        self.assertEqual(Task.objects.get(title="Yeni görev").priority, "high")


class PageLanguageTest(I18nTestBase):
    def test_navigation_labels(self):
        english = self.get_in("en", reverse("home"))
        turkish = self.get_in("tr", reverse("home"))
        for text in ("Planning", "Tasks", "Boards", "Milestones", "Statuses", "Linked Objects", "References"):
            self.assertContains(english, text)
        for text in (
            "Planlama",
            "Görevler",
            "Panolar",
            "Kilometre Taşları",
            "Durumlar",
            "Bağlı Nesneler",
            "Referanslar",
        ):
            self.assertContains(turkish, text)
        self.assertNotContains(turkish, "Linked Objects")

    def test_list_page_title_table_and_filters(self):
        english = self.get_in("en", url("task_list"))
        turkish = self.get_in("tr", url("task_list"))
        self.assertContains(english, "Has due date")
        self.assertContains(english, "Urgent")
        for text in ("Görevler", "Bitiş tarihi var", "Durum grubu", "Acil", "Atama"):
            self.assertContains(turkish, text)
        # NetBox's own menu uses "Ödev" for "Assignment"; the plugin's fieldsets use their own context ("Atama").
        for text in ("Has due date", "Status group", ">Urgent<"):
            self.assertNotContains(turkish, text)

    def test_form_labels_and_help_text(self):
        turkish = self.get_in("tr", url("task_add"))
        for text in ("Pano", "Kilometre taşı", "Atanan kişiler", "Ekip", "Zamanlama", "Başlangıç tarihi", "Atama"):
            self.assertContains(turkish, text)
        statuses = self.get_in("tr", url("taskstatus_add"))
        self.assertContains(statuses, "Yeni panolara kopyalanan varsayılan bir durum oluşturmak için boş bırakın.")
        self.assertContains(statuses, "Anlamsal grup")

    def test_validation_messages(self):
        other = Board.objects.create(name="Other", slug="other")
        data = {"board": self.board.pk, "status": other.statuses.first().pk, "title": "Mixed", "priority": "none"}
        self.assertContains(self.post_in("en", url("task_add"), data), "This status is on another board.")
        self.assertContains(self.post_in("tr", url("task_add"), data), "Bu durum başka bir panoda.")

    def test_detail_edit_and_delete_pages(self):
        reference = TaskReference.objects.create(task=self.task, scheme="ticket", identifier="INC-7")
        detail = self.get_in("tr", url("task", self.task.pk))
        self.assertContains(detail, "Bağlı nesneler")
        self.assertContains(detail, "Referans ekle")
        self.assertContains(self.get_in("tr", url("taskreference", reference.pk)), "Talep kaydı")
        self.assertContains(self.get_in("tr", url("task_delete", self.task.pk)), "görev")

    def test_import_page(self):
        turkish = self.get_in("tr", url("taskstatus_bulk_import"))
        self.assertContains(turkish, "Pano kısa adı; varsayılan durum için boş bırakın")

    def test_unsupported_language_falls_back_to_english(self):
        response = self.get_in("xx", url("task_list"))
        self.assertContains(response, "Has due date")

    def test_installed_plugin_pages_render_product_name(self):
        # PluginConfig.verbose_name is the product name in every language; NetBox copies it into its plugin catalog.
        self.assertEqual(netbox_planning.NetBoxPlanningConfig.verbose_name, "NetBox Planning")
        pages = (reverse("core:plugin_list"), reverse("core:plugin", args=["netbox_planning"]))
        for language in ("en", "tr"):
            for page in pages:
                with self.subTest(language=language, page=page):
                    self.assertContains(self.get_in(language, page), "NetBox Planning")


class APILanguageTest(LanguageMixin, APITestCase):
    def test_status_endpoint_lists_plugin(self):
        response = self.client.get(reverse("api-status"), HTTP_ACCEPT_LANGUAGE="tr", **self.header)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["plugins"]["netbox_planning"], netbox_planning.__version__)

    @classmethod
    def setUpTestData(cls):
        board = Board.objects.create(name="Ops", slug="ops")
        Task.objects.create(board=board, status=board.statuses.get(name="To do"), title="T", priority="urgent")

    def setUp(self):
        super().setUp()
        self.user.is_superuser = True
        self.user.save()

    def test_field_names_and_values_do_not_change(self):
        responses = {}
        for language in ("en", "tr"):
            responses[language] = self.client.get(
                reverse("plugins-api:netbox_planning-api:task-list"), HTTP_ACCEPT_LANGUAGE=language, **self.header
            ).json()["results"][0]
        self.assertEqual(responses["en"].keys(), responses["tr"].keys())
        self.assertEqual(responses["tr"]["priority"]["value"], "urgent")
        self.assertEqual(responses["en"]["priority"]["label"], "Urgent")
        self.assertEqual(responses["tr"]["priority"]["label"], "Acil")
        self.assertEqual(responses["tr"]["status"]["name"], "To do")

    def test_validation_messages(self):
        board = Board.objects.get(slug="ops")
        other = Board.objects.create(name="Other", slug="other")
        payload = {"board": board.pk, "status": other.statuses.first().pk, "title": "Mixed"}
        path = reverse("plugins-api:netbox_planning-api:task-list")
        for language, message in (
            ("en", "This status is on another board."),
            ("tr", "Bu durum başka bir panoda."),
        ):
            with self.subTest(language=language):
                response = self.client.post(path, payload, format="json", HTTP_ACCEPT_LANGUAGE=language, **self.header)
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, str(response.json()))
