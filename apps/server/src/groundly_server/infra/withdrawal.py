"""A request that was given up on while its work runs on. It may no longer commit."""

import threading
from contextvars import ContextVar

# Set to the event of the request whose work this is; once the event is set, `run_unit_of_work`
# refuses to commit for it.
withdrawn: ContextVar[threading.Event | None] = ContextVar("withdrawn", default=None)
