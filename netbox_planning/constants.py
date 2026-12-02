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
