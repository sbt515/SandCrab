"""Optional LibreHardwareMonitor bridge via pythonnet.

If LibreHardwareMonitorLib.dll is placed in sandcrab/native/, sensor
readings (temps, power, clocks, VID) become available. Otherwise collectors
fall back to WMI / psutil / nvidia-smi.
"""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_computer = None
_available: bool | None = None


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

    def by_type(self, sensor_type: str) -> list[SensorReading]:
        return [s for s in self.sensors if s.sensor_type.lower() == sensor_type.lower()]

    def cpu_temps(self) -> list[SensorReading]:
        out = []
        for s in self.sensors:
            if s.sensor_type.lower() != "temperature":
                continue
            hw = s.hardware.lower()
            name = s.name.lower()
            if "cpu" in hw or "core" in name or "package" in name or "tdie" in name:
                out.append(s)
        return out

    def gpu_temps(self) -> list[SensorReading]:
        out = []
        for s in self.sensors:
            if s.sensor_type.lower() != "temperature":
                continue
            hw = s.hardware.lower()
            if "gpu" in hw or "nvidia" in hw or "amd" in hw or "radeon" in hw:
                out.append(s)
        return out

    def find(self, name_contains: str, sensor_type: str | None = None) -> SensorReading | None:
        key = name_contains.lower()
        for s in self.sensors:
            if key in s.name.lower():
                if sensor_type is None or s.sensor_type.lower() == sensor_type.lower():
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


def _get_computer() -> Any | None:
    global _computer
    if _computer is not None:
        return _computer
    if not is_available():
        return None
    try:
        import clr  # type: ignore

        dll = _dll_candidates()[0]
        sys.path.append(str(dll.parent))
        clr.AddReference(str(dll))
        from LibreHardwareMonitor.Hardware import Computer  # type: ignore

        c = Computer()
        c.IsCpuEnabled = True
        c.IsGpuEnabled = True
        c.IsMemoryEnabled = True
        c.IsMotherboardEnabled = True
        c.IsStorageEnabled = True
        c.Open()
        _computer = c
        logger.info("LibreHardwareMonitor opened via %s", dll)
        return _computer
    except Exception as exc:
        logger.warning("LibreHardwareMonitor unavailable: %s", exc)
        _available = False
        return None


def _walk_hardware(hardware: Any, sensors: list[SensorReading], parent_name: str = "") -> None:
    try:
        hardware.Update()
    except Exception:
        return

    hw_name = getattr(hardware, "Name", parent_name) or parent_name
    try:
        for sensor in hardware.Sensors:
            try:
                stype = str(sensor.SensorType)
                # SensorType enum string like "Temperature"
                if "." in stype:
                    stype = stype.split(".")[-1]
                val = sensor.Value
                sensors.append(
                    SensorReading(
                        name=str(sensor.Name),
                        value=float(val) if val is not None else None,
                        unit="",
                        sensor_type=stype,
                        hardware=str(hw_name),
                    )
                )
            except Exception:
                continue
    except Exception:
        pass

    try:
        for sub in hardware.SubHardware:
            _walk_hardware(sub, sensors, hw_name)
    except Exception:
        pass


_last_snap: LHMSnapshot | None = None
_last_snap_mono: float = 0.0
# Reuse LHM walks within this window (ms of wall time via time.monotonic)
_SNAP_MIN_INTERVAL_S = 1.25


def snapshot(max_age_s: float | None = None) -> LHMSnapshot:
    """Read sensors, optionally reusing a recent snapshot to cut overhead."""
    global _last_snap, _last_snap_mono
    import time

    age_limit = _SNAP_MIN_INTERVAL_S if max_age_s is None else max_age_s
    now = time.monotonic()
    if _last_snap is not None and (now - _last_snap_mono) < age_limit:
        return _last_snap

    computer = _get_computer()
    if computer is None:
        snap = LHMSnapshot(available=False)
        _last_snap = snap
        _last_snap_mono = now
        return snap
    sensors: list[SensorReading] = []
    try:
        for hw in computer.Hardware:
            _walk_hardware(hw, sensors)
    except Exception as exc:
        logger.warning("LHM snapshot failed: %s", exc)
        snap = LHMSnapshot(available=False)
        _last_snap = snap
        _last_snap_mono = now
        return snap
    snap = LHMSnapshot(sensors=sensors, available=True)
    _last_snap = snap
    _last_snap_mono = now
    return snap


def invalidate_snapshot_cache() -> None:
    global _last_snap, _last_snap_mono
    _last_snap = None
    _last_snap_mono = 0.0
