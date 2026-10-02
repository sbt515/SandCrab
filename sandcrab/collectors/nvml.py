"""In-process NVIDIA readings via nvml.dll.

``nvidia-smi`` is a fallback for machines where the driver library is missing.
NVML calls stay on the collector thread.
"""

from __future__ import annotations

import ctypes
from typing import Any

_NVML_TEMPERATURE_GPU = 0
_NVML_CLOCK_GRAPHICS = 0
_NVML_CLOCK_MEM = 2

_nvml = None
_device = None
_available: bool | None = None
_init_error = ""


class _Utilization(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _Memory(ctypes.Structure):
    _fields_ = [
        ("total", ctypes.c_ulonglong),
        ("free", ctypes.c_ulonglong),
        ("used", ctypes.c_ulonglong),
    ]


def _load():
    global _nvml, _available, _init_error
    if _available is not None:
        return _nvml
    try:
        lib = ctypes.WinDLL("nvml.dll")
    except OSError as exc:
        _available = False
        _init_error = str(exc)
        return None
    try:
        lib.nvmlInit_v2.restype = ctypes.c_int
        rc = lib.nvmlInit_v2()
        if rc != 0:
            _available = False
            _init_error = f"nvmlInit_v2 returned {rc}"
            return None
    except Exception as exc:
        _available = False
        _init_error = str(exc)
        return None
    _nvml = lib
    _available = True
    return lib


def is_available() -> bool:
    return _load() is not None


def unavailable_reason() -> str:
    _load()
    return _init_error


def _device_handle(lib):
    global _device
    if _device is not None:
        return _device
    lib.nvmlDeviceGetHandleByIndex_v2.argtypes = [
        ctypes.c_uint,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    lib.nvmlDeviceGetHandleByIndex_v2.restype = ctypes.c_int
    handle = ctypes.c_void_p()
    rc = lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(handle))
    if rc != 0 or not handle:
        return None
    _device = handle
    return handle


def _call_str(lib, fn_name: str, handle, buflen: int = 96) -> str | None:
    fn = getattr(lib, fn_name, None)
    if fn is None:
        return None
    buf = ctypes.create_string_buffer(buflen)
    fn.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint]
    fn.restype = ctypes.c_int
    if fn(handle, buf, buflen) != 0:
        return None
    text = buf.value.decode("utf-8", errors="replace").strip()
    return text or None


def _call_uint(lib, fn_name: str, handle, *extra: int) -> int | None:
    fn = getattr(lib, fn_name, None)
    if fn is None:
        return None
    out = ctypes.c_uint()
    argtypes = [ctypes.c_void_p]
    args: list[Any] = [handle]
    for value in extra:
        argtypes.append(ctypes.c_uint)
        args.append(int(value))
    argtypes.append(ctypes.POINTER(ctypes.c_uint))
    args.append(ctypes.byref(out))
    fn.argtypes = argtypes
    fn.restype = ctypes.c_int
    if fn(*args) != 0:
        return None
    return int(out.value)


def query(*, light: bool = False) -> dict[str, Any]:
    """Return nvidia-smi-shaped fields. Values are MiB, watts, MHz, percent."""
    lib = _load()
    if lib is None:
        return {}
    handle = _device_handle(lib)
    if not handle:
        return {}

    data: dict[str, Any] = {}
    name = _call_str(lib, "nvmlDeviceGetName", handle)
    if name:
        data["name"] = name

    mem = _Memory()
    mem_fn = getattr(lib, "nvmlDeviceGetMemoryInfo", None)
    if mem_fn is not None:
        mem_fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Memory)]
        mem_fn.restype = ctypes.c_int
        if mem_fn(handle, ctypes.byref(mem)) == 0:
            data["memory_total"] = mem.total / (1024 * 1024)
            data["memory_used"] = mem.used / (1024 * 1024)
            data["memory_free"] = mem.free / (1024 * 1024)

    temp = _call_uint(lib, "nvmlDeviceGetTemperature", handle, _NVML_TEMPERATURE_GPU)
    if temp is not None:
        data["temp"] = temp

    util = _Utilization()
    util_fn = getattr(lib, "nvmlDeviceGetUtilizationRates", None)
    if util_fn is not None:
        util_fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Utilization)]
        util_fn.restype = ctypes.c_int
        if util_fn(handle, ctypes.byref(util)) == 0:
            data["util_gpu"] = util.gpu
            data["util_mem"] = util.memory

    power_mw = _call_uint(lib, "nvmlDeviceGetPowerUsage", handle)
    if power_mw is not None:
        data["power"] = power_mw / 1000.0

    if light:
        return data

    limit_mw = _call_uint(lib, "nvmlDeviceGetPowerManagementLimit", handle)
    if limit_mw is not None:
        data["power_limit"] = limit_mw / 1000.0

    graphics = _call_uint(lib, "nvmlDeviceGetClockInfo", handle, _NVML_CLOCK_GRAPHICS)
    if graphics is not None:
        data["clock_gr"] = graphics
    mem_clock = _call_uint(lib, "nvmlDeviceGetClockInfo", handle, _NVML_CLOCK_MEM)
    if mem_clock is not None:
        data["clock_mem"] = mem_clock

    fan = _call_uint(lib, "nvmlDeviceGetFanSpeed", handle)
    if fan is not None:
        data["fan"] = fan

    gen = _call_uint(lib, "nvmlDeviceGetCurrPcieLinkGeneration", handle)
    if gen is not None:
        data["pcie_gen"] = str(gen)
    width = _call_uint(lib, "nvmlDeviceGetCurrPcieLinkWidth", handle)
    if width is not None:
        data["pcie_width"] = str(width)

    vbios = _call_str(lib, "nvmlDeviceGetVbiosVersion", handle)
    if vbios:
        data["vbios"] = vbios

    fn = getattr(lib, "nvmlSystemGetDriverVersion", None)
    if fn is not None:
        buf = ctypes.create_string_buffer(80)
        fn.argtypes = [ctypes.c_char_p, ctypes.c_uint]
        fn.restype = ctypes.c_int
        if fn(buf, 80) == 0:
            driver = buf.value.decode("utf-8", errors="replace").strip()
            if driver:
                data["driver_version"] = driver

    major = ctypes.c_int()
    minor = ctypes.c_int()
    cc = getattr(lib, "nvmlDeviceGetCudaComputeCapability", None)
    if cc is not None:
        cc.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
        ]
        cc.restype = ctypes.c_int
        if cc(handle, ctypes.byref(major), ctypes.byref(minor)) == 0:
            data["compute_cap"] = f"{major.value}.{minor.value}"
    return data
