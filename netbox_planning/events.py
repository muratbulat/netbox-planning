"""
Planning event types (M5; NETBOX_EXTENSION_POINTS 8, AD-16, AD-17).

Registered when this module is imported (from ``PluginConfig.ready()``), so event rules can select them and
``extras.Notification.event_type`` accepts them. The texts are plain strings: NetBox 4.7.6 calls ``str()`` on them
outside a request (lazy translations break there, finding 9). Registering a type does not make it fire: the plugin's
notification service pushes the matching events itself (finding 8).
"""

from netbox.events import EVENT_TYPE_KIND_INFO, EVENT_TYPE_KIND_WARNING, EventType

TASK_ASSIGNED = "netbox_planning.task_assigned"
TASK_QUEUED = "netbox_planning.task_queued"
TASK_COMMENTED = "netbox_planning.task_commented"
TASK_MENTIONED = "netbox_planning.task_mentioned"
TASK_DUE = "netbox_planning.task_due"

EVENT_TYPES = (
    EventType(TASK_ASSIGNED, "Planning task assigned", kind=EVENT_TYPE_KIND_INFO),
    EventType(TASK_QUEUED, "Planning task queued on a team", kind=EVENT_TYPE_KIND_INFO),
    EventType(TASK_COMMENTED, "Planning task commented", kind=EVENT_TYPE_KIND_INFO),
    EventType(TASK_MENTIONED, "Mentioned in a planning task", kind=EVENT_TYPE_KIND_INFO),
    EventType(TASK_DUE, "Planning task due or overdue", kind=EVENT_TYPE_KIND_WARNING),
)

for _event_type in EVENT_TYPES:
    _event_type.register()
