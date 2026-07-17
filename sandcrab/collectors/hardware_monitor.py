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
            # Prefer hardware identity — "GPU Core" must not count as a CPU temp.
            if any(k in hw for k in ("cpu", "amd", "intel", "ryzen", "core i", "core ultra")):
                out.append(s)
                continue
            name = s.name.lower()
            if "tdie" in name or "tctl" in name or name.startswith("cpu "):
                if not any(k in hw for k in ("gpu", "nvidia", "radeon", "geforce", "arc")):
                    out.append(s)
        return out

    def gpu_temps(self) -> list[SensorReading]:
        out = []
        for s in self.sensors:
            if s.sensor_type.lower() != "temperature":
                continue
            hw = s.hardware.lower()
            if "gpu" in hw or "nvidia" in hw or "amd" in hw or "radeon" in hw or "geforce" in hw:
                out.append(s)
        return out

    def find(
        self,
        name_contains: str,
        sensor_type: str | None = None,
        *,
        hardware_contains: str | None = None,
    ) -> SensorReading | None:
        key = name_contains.lower()
        hw_key = hardware_contains.lower() if hardware_contains else None
        for s in self.sensors:
            if key not in s.name.lower():
                continue
            if sensor_type is not None and s.sensor_type.lower() != sensor_type.lower():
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
        # Only categories SandCrab surfaces — fewer Update() walks = faster polls.
        c.IsCpuEnabled = True
        c.IsGpuEnabled = True
        c.IsMemoryEnabled = True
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


def _hw_kind(name: str) -> str:
    n = (name or "").lower()
    if any(k in n for k in ("gpu", "nvidia", "geforce", "radeon", "arc ")):
        return "gpu"
    if any(k in n for k in ("cpu", "intel", "amd", "ryzen", "core i", "core ultra")):
        return "cpu"
    if "memory" in n or "ram" in n:
        return "memory"
    return "other"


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
_last_snap_include: frozenset[str] = frozenset()
# Reuse LHM walks within this window (CPU tab polls ~2.5s)
_SNAP_MIN_INTERVAL_S = 2.0


def snapshot(
    max_age_s: float | None = None,
    *,
    include: set[str] | None = None,
) -> LHMSnapshot:
    """Read sensors, optionally reusing a recent snapshot to cut overhead.

    include: optional subset of {"cpu", "gpu", "memory"} to update/walk.
    Cache is only reused when the include set matches (or is a subset of) the
    previous walk and the snapshot is still fresh.
    """
    global _last_snap, _last_snap_mono, _last_snap_include
    import time

    wanted = frozenset(include or {"cpu", "gpu", "memory"})
    age_limit = _SNAP_MIN_INTERVAL_S if max_age_s is None else max_age_s
    now = time.monotonic()
    if (
        _last_snap is not None
        and _last_snap.available
        and wanted <= _last_snap_include
        and (now - _last_snap_mono) < age_limit
    ):
        return _last_snap

    computer = _get_computer()
    if computer is None:
        snap = LHMSnapshot(available=False)
        _last_snap = snap
        _last_snap_mono = now
        _last_snap_include = wanted
        return snap
    sensors: list[SensorReading] = []
    try:
        for hw in computer.Hardware:
            kind = _hw_kind(str(getattr(hw, "Name", "") or ""))
            if kind not in wanted and kind != "other":
                continue
            if kind == "other" and "memory" not in wanted:
                continue
            _walk_hardware(hw, sensors)
    except Exception as exc:
        logger.warning("LHM snapshot failed: %s", exc)
        snap = LHMSnapshot(available=False)
        _last_snap = snap
        _last_snap_mono = now
        _last_snap_include = wanted
        return snap
    snap = LHMSnapshot(sensors=sensors, available=True)
    _last_snap = snap
    _last_snap_mono = now
    _last_snap_include = wanted
    return snap


def invalidate_snapshot_cache() -> None:
    global _last_snap, _last_snap_mono, _last_snap_include
    _last_snap = None
    _last_snap_mono = 0.0
    _last_snap_include = frozenset()
