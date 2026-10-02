"""LibreHardwareMonitor bridge via pythonnet.

Bundled LibreHardwareMonitorLib.dll (sandcrab/native/) exposes sensors when
pythonnet can load it. Many CPU package/core temps, real RAPL power, VID, and
motherboard Super I/O readings also need the separate PawnIO system driver
(https://pawnio.eu/ — not redistributed here). Without PawnIO, collectors fall
back to WMI / psutil / nvidia-smi where possible.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_computer = None
_available: bool | None = None
_owner_ident: int | None = None


@dataclass
class _BoundSensor:
    name: str
    sensor_type: str
    hardware: str
    kind: str
    ref: Any


# .NET sensor objects kept after Open(). Update() touches only the hardware
# group the active tab asked for, then we read .Value from these refs.
_bound: list[_BoundSensor] = []
_hw_by_kind: dict[str, list[Any]] = {}
_indexed = False


@dataclass
class SensorReading:
    name: str
    value: float | None
    unit: str
    sensor_type: str
    hardware: str


@dataclass
class LHMSnapshot:
    sensors: list[SensorReading] = field(default_factory=list)
    available: bool = False
    # type -> readings, built once per walk so find() does not rescan everything
    by_type_index: dict[str, list[SensorReading]] = field(default_factory=dict)
    cpu_temp_list: list[SensorReading] = field(default_factory=list)
    gpu_temp_list: list[SensorReading] = field(default_factory=list)

    def by_type(self, sensor_type: str) -> list[SensorReading]:
        return list(self.by_type_index.get(sensor_type.lower(), []))

    def cpu_temps(self) -> list[SensorReading]:
        return self.cpu_temp_list

    def gpu_temps(self) -> list[SensorReading]:
        return self.gpu_temp_list

    def find(
        self,
        name_contains: str,
        sensor_type: str | None = None,
        *,
        hardware_contains: str | None = None,
    ) -> SensorReading | None:
        key = name_contains.lower()
        hw_key = hardware_contains.lower() if hardware_contains else None
        if sensor_type is not None:
            pool = self.by_type_index.get(sensor_type.lower(), [])
        else:
            pool = self.sensors
        for s in pool:
            if key not in s.name.lower():
                continue
            if hw_key is not None and hw_key not in s.hardware.lower():
                continue
            return s
        return None


def _dll_candidates() -> list[Path]:
    root = Path(__file__).resolve().parent.parent
    candidates = [
        root / "native" / "LibreHardwareMonitorLib.dll",
        root.parent / "native" / "LibreHardwareMonitorLib.dll",
        Path(os.environ.get("LIBREHARDWAREMONITOR_DLL", "")),
    ]
    return [p for p in candidates if str(p) and p.exists()]


def is_available() -> bool:
    global _available
    if _available is not None:
        return _available
    try:
        import clr  # type: ignore  # noqa: F401

        _available = bool(_dll_candidates())
    except Exception:
        _available = False
    return _available


def _claim_owner() -> bool:
    """LHM objects stay on the collector thread. Other threads get a no-op."""
    global _owner_ident
    me = threading.get_ident()
    if _owner_ident is None:
        _owner_ident = me
        return True
    if me != _owner_ident:
        logger.warning("LibreHardwareMonitor called off the collector thread; skipping")
        return False
    return True


def _get_computer() -> Any | None:
    global _computer, _available
    if _computer is not None:
        return _computer
    if not _claim_owner():
        return None
    if not is_available():
        return None
    try:
        import clr  # type: ignore

        dll = _dll_candidates()[0]
        sys.path.append(str(dll.parent))
        clr.AddReference(str(dll))
        from LibreHardwareMonitor.Hardware import Computer  # type: ignore

        c = Computer()
        # Only categories SandCrab surfaces — fewer Update() walks = faster polls.
        c.IsCpuEnabled = True
        c.IsGpuEnabled = True
        c.IsMemoryEnabled = False
        c.IsMotherboardEnabled = False
        c.IsControllerEnabled = False
        c.IsNetworkEnabled = False
        c.IsStorageEnabled = False
        c.IsBatteryEnabled = False
        c.IsPsuEnabled = False
        c.IsPowerMonitorEnabled = False
        c.Open()
        _computer = c
        logger.info("LibreHardwareMonitor opened via %s", dll)
        return _computer
    except Exception as exc:
        logger.warning("LibreHardwareMonitor unavailable: %s", exc)
        _available = False
        return None


def _sensor_type_name(sensor: Any) -> str:
    stype = str(sensor.SensorType)
    if "." in stype:
        stype = stype.split(".")[-1]
    return stype


def _index_hardware(hardware: Any, kind: str, parent_name: str = "") -> None:
    try:
        hardware.Update()
    except Exception:
        return
    hw_name = str(getattr(hardware, "Name", parent_name) or parent_name)
    try:
        for sensor in hardware.Sensors:
            try:
                _bound.append(
                    _BoundSensor(
                        name=str(sensor.Name),
                        sensor_type=_sensor_type_name(sensor),
                        hardware=hw_name,
                        kind=kind,
                        ref=sensor,
                    )
                )
            except Exception:
                continue
    except Exception:
        pass
    try:
        for sub in hardware.SubHardware:
            _index_hardware(sub, kind, hw_name)
    except Exception:
        pass


def _ensure_index() -> None:
    global _indexed
    if _indexed:
        return
    computer = _get_computer()
    if computer is None:
        return
    _bound.clear()
    _hw_by_kind.clear()
    try:
        for hw in computer.Hardware:
            name = str(getattr(hw, "Name", "") or "")
            kind = _hw_kind(name)
            _hw_by_kind.setdefault(kind, []).append(hw)
            _index_hardware(hw, kind, name)
    except Exception as exc:
        logger.warning("LHM sensor index failed: %s", exc)
        return
    _indexed = True
    logger.info("LibreHardwareMonitor indexed %s sensors", len(_bound))


def open_monitor() -> bool:
    """Open LHM and cache sensor object references. Collector thread only."""
    if not _claim_owner():
        return False
    computer = _get_computer()
    if computer is None:
        return False
    _ensure_index()
    return _indexed


def _update_kinds(wanted: frozenset[str]) -> None:
    seen: set[int] = set()
    for kind, devices in _hw_by_kind.items():
        if kind not in wanted and not (kind == "other" and "memory" in wanted):
            continue
        for hw in devices:
            ident = id(hw)
            if ident in seen:
                continue
            seen.add(ident)
            try:
                hw.Update()
            except Exception:
                continue
            try:
                for sub in hw.SubHardware:
                    try:
                        sub.Update()
                    except Exception:
                        continue
            except Exception:
                continue


def _hw_kind(name: str) -> str:
    n = (name or "").lower()
    if any(k in n for k in ("gpu", "nvidia", "geforce", "radeon", "arc ")):
        return "gpu"
    if any(k in n for k in ("cpu", "intel", "amd", "ryzen", "core i", "core ultra")):
        return "cpu"
    if "memory" in n or "ram" in n:
        return "memory"
    return "other"


def _is_cpu_temp(reading: SensorReading) -> bool:
    if reading.sensor_type.lower() != "temperature":
        return False
    hw = reading.hardware.lower()
    if any(k in hw for k in ("cpu", "amd", "intel", "ryzen", "core i", "core ultra")):
        return True
    name = reading.name.lower()
    if "tdie" in name or "tctl" in name or name.startswith("cpu "):
        if not any(k in hw for k in ("gpu", "nvidia", "radeon", "geforce", "arc")):
            return True
    return False


def _is_gpu_temp(reading: SensorReading) -> bool:
    if reading.sensor_type.lower() != "temperature":
        return False
    hw = reading.hardware.lower()
    return "gpu" in hw or "nvidia" in hw or "amd" in hw or "radeon" in hw or "geforce" in hw


_last_snap: LHMSnapshot | None = None
_last_snap_mono: float = 0.0
_last_snap_include: frozenset[str] = frozenset()
# Collapse accidental double reads inside one poll. The collector paces real walks.
_SNAP_MIN_INTERVAL_S = 0.4


def snapshot(
    max_age_s: float | None = None,
    *,
    include: set[str] | None = None,
) -> LHMSnapshot:
    """Read sensors, reusing a recent snapshot when it is still fresh.

    include: optional subset of {"cpu", "gpu", "memory"}. Only those hardware
    groups get Update(). Sensor .NET objects are cached at open time.
    """
    global _last_snap, _last_snap_mono, _last_snap_include

    wanted = frozenset(include or {"cpu", "gpu"})
    age_limit = _SNAP_MIN_INTERVAL_S if max_age_s is None else max_age_s
    now = time.monotonic()
    if (
        _last_snap is not None
        and _last_snap.available
        and wanted <= _last_snap_include
        and (now - _last_snap_mono) < age_limit
    ):
        return _last_snap

    if not _claim_owner():
        return _last_snap or LHMSnapshot(available=False)

    _ensure_index()
    if not _indexed:
        snap = LHMSnapshot(available=False)
        _last_snap = snap
        _last_snap_mono = now
        _last_snap_include = wanted
        return snap

    try:
        _update_kinds(wanted)
        sensors: list[SensorReading] = []
        by_type: dict[str, list[SensorReading]] = {}
        for bound in _bound:
            if bound.kind not in wanted and not (bound.kind == "other" and "memory" in wanted):
                continue
            try:
                val = bound.ref.Value
                value = float(val) if val is not None else None
            except Exception:
                value = None
            reading = SensorReading(
                name=bound.name,
                value=value,
                unit="",
                sensor_type=bound.sensor_type,
                hardware=bound.hardware,
            )
            sensors.append(reading)
            by_type.setdefault(bound.sensor_type.lower(), []).append(reading)
        snap = LHMSnapshot(
            sensors=sensors,
            available=True,
            by_type_index=by_type,
            cpu_temp_list=[s for s in sensors if _is_cpu_temp(s)],
            gpu_temp_list=[s for s in sensors if _is_gpu_temp(s)],
        )
    except Exception as exc:
        logger.warning("LHM snapshot failed: %s", exc)
        snap = LHMSnapshot(available=False)
    _last_snap = snap
    _last_snap_mono = now
    _last_snap_include = wanted
    return snap


def invalidate_snapshot_cache() -> None:
    global _last_snap, _last_snap_mono, _last_snap_include
    _last_snap = None
    _last_snap_mono = 0.0
    _last_snap_include = frozenset()
