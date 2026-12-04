from .choices import TaskStatusGroupChoices

# Columns created on a new board when no template statuses exist (Danbyte planning/models.py:64-69).
DEFAULT_STATUSES = (
    # name, group, color (NetBox ColorField: 6 hex digits, no '#'), weight
    ("Backlog", TaskStatusGroupChoices.BACKLOG, "a1a1aa", 100),
    ("To do", TaskStatusGroupChoices.UNSTARTED, "3b82f6", 200),
    ("In progress", TaskStatusGroupChoices.STARTED, "f59e0b", 300),
    ("Done", TaskStatusGroupChoices.COMPLETED, "10b981", 400),
)

# Gap between consecutive task weights inside a column.
WEIGHT_STEP = 100

# App labels whose models can never be linked to a task (security-sensitive or internal).
DENIED_LINK_APP_LABELS = ("users", "auth", "contenttypes", "sessions", "admin", "django_rq", "social_django")
# Individual models that can never be linked.
DENIED_LINK_MODELS = (
    "core.objectchange",
    "core.job",
    "core.configrevision",
    "extras.journalentry",
    "extras.notification",
    "extras.subscription",
    "extras.configrevision",
)

# Planned changes (DATA_MODEL 5, SECURITY_AND_PERMISSIONS T4): never plannable, whatever ``plannable_models`` says.
# Users, groups, permissions and tokens are changed directly; core internals, executable or template-rendering
# models (scripts, event rules, webhooks, export/config templates, custom links) and file uploads are excluded too.
DENIED_PLAN_APP_LABELS = (*DENIED_LINK_APP_LABELS, "core", "netbox_planning")
DENIED_PLAN_MODELS = (
    *DENIED_LINK_MODELS,
    "extras.script",
    "extras.scriptmodule",
    "extras.eventrule",
    "extras.webhook",
    "extras.exporttemplate",
    "extras.configtemplate",
    "extras.configcontext",
    "extras.configcontextprofile",
    "extras.customlink",
    "extras.customfield",
    "extras.customfieldchoiceset",
    "extras.imageattachment",
    "extras.savedfilter",
    "extras.tableconfig",
    "extras.dashboard",
)
# Payload keys that are never stored (SECURITY_AND_PERMISSIONS T5, Danbyte rule); write-only serializer fields too.
PLAN_SECRET_FIELD_RE = r"(?:^|_)(password|passwd|secret|token|passphrase|credential|private_key)(?:$|_|s$)"  # noqa: S105 - a pattern
