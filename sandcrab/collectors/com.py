"""Windows COM helpers for WMI access from the collector thread."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Iterator

_thread_state = threading.local()


def ensure_com() -> None:
    """Initialize COM once for this thread and leave it initialized."""
    if getattr(_thread_state, "ready", False):
        return
    try:
        import pythoncom

        pythoncom.CoInitialize()
    except Exception:
        # Already initialized on this thread, or COM is unavailable.
        pass
    _thread_state.ready = True


@contextmanager
def com_initialized() -> Iterator[None]:
    """Ensure COM is initialized on the current thread (required for WMI)."""
    ensure_com()
    yield
