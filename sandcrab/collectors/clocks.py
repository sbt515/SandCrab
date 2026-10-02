"""Live CPU clocks via CallNtPowerInformation (no WMI)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

import psutil

# PROCESSOR_INFORMATION = 11
_PROCESSOR_INFORMATION = 11


class _ProcessorPowerInformation(ctypes.Structure):
    _fields_ = [
        ("Number", wintypes.ULONG),
        ("MaxMhz", wintypes.ULONG),
        ("CurrentMhz", wintypes.ULONG),
        ("MhzLimit", wintypes.ULONG),
        ("MaxIdleState", wintypes.ULONG),
        ("CurrentIdleState", wintypes.ULONG),
    ]


_powrprof = None
_failed = False


def read_cpu_clocks() -> tuple[float | None, list[float]]:
    """Return ``(package_mhz, per_logical_mhz)``.

    Package is the highest current logical clock. Both are empty when the
    API is unavailable.
    """
    global _powrprof, _failed
    if _failed:
        return None, []
    try:
        if _powrprof is None:
            _powrprof = ctypes.WinDLL("powrprof")
            _powrprof.CallNtPowerInformation.argtypes = [
                ctypes.c_int,
                ctypes.c_void_p,
                wintypes.ULONG,
                ctypes.c_void_p,
                wintypes.ULONG,
            ]
            _powrprof.CallNtPowerInformation.restype = ctypes.c_long
        n = int(psutil.cpu_count(logical=True) or 1)
        arr = (_ProcessorPowerInformation * n)()
        status = _powrprof.CallNtPowerInformation(
            _PROCESSOR_INFORMATION,
            None,
            0,
            ctypes.byref(arr),
            ctypes.sizeof(arr),
        )
        if status != 0:
            return None, []
        logical = [float(row.CurrentMhz) for row in arr if row.CurrentMhz]
        package = max(logical) if logical else None
        return package, logical
    except Exception:
        _failed = True
        return None, []
