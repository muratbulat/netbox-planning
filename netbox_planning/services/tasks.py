"""
Task helpers shared by the REST ``upsert`` action and the Python integration API.

``lock_source_key`` serialises concurrent upserts of one (source, external ID) pair with a PostgreSQL
transaction-level advisory lock: the second caller waits for the first to commit and then finds the task, so a
pair is never created twice and no caller sees a duplicate error. The unique constraint on Task stays the last
line of defence.
"""

import hashlib

from django.db import connections, router

from ..choices import TaskStatusGroupChoices
from ..models import Task, TaskStatus

__all__ = ("default_status", "lock_source_key")


def default_status(board):
    """The column a new task lands in when none is given: the first unstarted, else the first open, else any."""
    statuses = TaskStatus.objects.filter(board=board).order_by("weight", "name", "pk")
    return (
        statuses.filter(group=TaskStatusGroupChoices.UNSTARTED).first()
        or statuses.exclude(group__in=TaskStatusGroupChoices.CLOSED).first()
        or statuses.first()
    )


def _advisory_key(source, external_id):
    digest = hashlib.sha256(f"netbox_planning.task\0{source}\0{external_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def lock_source_key(source, external_id):
    """Take the advisory lock for the pair until the current transaction ends. Call inside transaction.atomic()."""
    connection = connections[router.db_for_write(Task)]
    if connection.vendor != "postgresql":  # NetBox supports PostgreSQL only; kept for safety
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [_advisory_key(source, external_id)])
