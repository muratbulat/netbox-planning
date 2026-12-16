from netbox.search import SearchIndex

from . import models

# TaskObject is deliberately not indexed: results would reveal which objects are linked to work.
#
# NetBox renders display_attrs of a search result without checking that the viewer may view a related object
# (SECURITY_AND_PERMISSIONS T22). Only relations the viewer can always see are shown: a status, milestone or task is
# only visible with its board, and a reference with its task (querysets.parent_scope). The tenant, the task status and
# the provider may be hidden from the viewer, so they are not display attributes.


class BoardIndex(SearchIndex):
    model = models.Board
    fields = (("name", 100), ("slug", 110), ("description", 500), ("comments", 5000))
    display_attrs = ("description",)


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
    display_attrs = ("board", "priority", "due_date")


class TaskReferenceIndex(SearchIndex):
    model = models.TaskReference
    fields = (("identifier", 60), ("note", 500))
    display_attrs = ("task", "scheme")


class MaintenanceWindowIndex(SearchIndex):
    model = models.MaintenanceWindow
    fields = (("name", 100), ("external_ref", 300), ("description", 500), ("comments", 5000))
    display_attrs = ("kind", "status", "starts_at")


# MaintenanceImpact is not indexed for the same reason as TaskObject.
indexes = [BoardIndex, TaskStatusIndex, MilestoneIndex, TaskIndex, TaskReferenceIndex, MaintenanceWindowIndex]
