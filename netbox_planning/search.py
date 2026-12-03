from netbox.search import SearchIndex

from . import models

# TaskObject is deliberately not indexed: results would reveal which objects are linked to work.


class BoardIndex(SearchIndex):
    model = models.Board
    fields = (("name", 100), ("slug", 110), ("description", 500), ("comments", 5000))
    display_attrs = ("tenant", "description")


class TaskStatusIndex(SearchIndex):
    model = models.TaskStatus
    fields = (("name", 100), ("description", 500))
    display_attrs = ("board", "group")


class MilestoneIndex(SearchIndex):
    model = models.Milestone
    fields = (("name", 100), ("description", 500))
    display_attrs = ("board", "due_date")


class TaskIndex(SearchIndex):
    model = models.Task
    fields = (("title", 100), ("external_id", 300), ("description", 2000))
    display_attrs = ("board", "status", "priority", "due_date")


class TaskReferenceIndex(SearchIndex):
    model = models.TaskReference
    fields = (("identifier", 60), ("note", 500))
    display_attrs = ("task", "scheme")


class MaintenanceWindowIndex(SearchIndex):
    model = models.MaintenanceWindow
    fields = (("name", 100), ("external_ref", 300), ("description", 500), ("comments", 5000))
    display_attrs = ("kind", "status", "provider", "starts_at")


# MaintenanceImpact is not indexed for the same reason as TaskObject.
indexes = [BoardIndex, TaskStatusIndex, MilestoneIndex, TaskIndex, TaskReferenceIndex, MaintenanceWindowIndex]
