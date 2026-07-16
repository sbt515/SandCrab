"""Windows COM helpers for WMI access from worker threads."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Iterator

_thread_state = threading.local()


@contextmanager
def com_initialized() -> Iterator[None]:
    """Ensure COM is initialized on the current thread (required for WMI).

    Initializes once per thread and leaves COM alive for the thread lifetime
    to avoid WMI/IUnknown teardown races.
    """
    if not getattr(_thread_state, "ready", False):
        try:
            import pythoncom

            pythoncom.CoInitialize()
            _thread_state.ready = True
        except Exception:
            # Already initialized on this thread, or COM unavailable
            _thread_state.ready = True
    yield
