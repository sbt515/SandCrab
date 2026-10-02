"""One WMI connection per thread.

Constructing ``wmi.WMI()`` is the slow part of a query. Collectors on the
sensor thread share a single connection for the life of that thread.
"""

from __future__ import annotations

import threading

_thread_state = threading.local()


def get_wmi():
    """Return the thread-local WMI service, opening it on first use."""
    cached = getattr(_thread_state, "wmi", None)
    if cached is not None:
        return cached
    from .com import ensure_com

    ensure_com()
    import wmi

    cached = wmi.WMI()
    _thread_state.wmi = cached
    return cached
