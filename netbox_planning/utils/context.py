"""
Change-logging context for writes made outside an HTTP request (NETBOX_EXTENSION_POINTS Part B 1).

NetBox records an ObjectChange, and queues event rules, only while a request context is active. Inside a request
(a view, an API call, a script run through NetBox) the active context is kept, so changes are attributed to the
request's user as usual. Outside one (a background job, a management command, another plugin's worker) the write
runs inside NetBox's own ``event_tracking`` with a stand-in request for ``user``: the changes are attributed to
that user and queued events are flushed only if the block succeeds.
"""

import uuid
from contextlib import contextmanager

from netbox.context import current_request
from netbox.context_managers import event_tracking
from utilities.request import NetBoxFakeRequest

__all__ = ("change_logging",)


@contextmanager
def change_logging(user):
    if current_request.get() is not None:
        yield
        return
    request = NetBoxFakeRequest(
        {
            "META": {},
            "COOKIES": {},
            "POST": {},
            "GET": {},
            "FILES": {},
            "user": user,
            "method": "POST",
            "path": "",
            "path_info": "",
            "id": uuid.uuid4(),
        }
    )
    with event_tracking(request):
        yield
