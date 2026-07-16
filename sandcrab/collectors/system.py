"""System summary — motherboard, RAM, OS."""

from __future__ import annotations

import logging
import platform
from dataclasses import dataclass, field
from typing import Any

import psutil

logger = logging.getLogger(__name__)


@dataclass
class MemoryInfo:
    total_gb: float = 0.0
    used_gb: float = 0.0
    available_gb: float = 0.0
    percent: float = 0.0
    speed_mhz: int | None = None
    modules: list[dict[str, Any]] = field(default_factory=list)
    form_factor: str = "—"
    type: str = "—"


@dataclass
class SystemInfo:
    os_name: str = "—"
    os_version: str = "—"
    hostname: str = "—"
    motherboard: str = "—"
    bios: str = "—"
    manufacturer: str = "—"
    model: str = "—"
    memory: MemoryInfo = field(default_factory=MemoryInfo)
    boot_time: str = "—"


class SystemCollector:
    def __init__(self) -> None:
        self._static: SystemInfo | None = None

    def _load_static(self) -> SystemInfo:
        if self._static is not None:
            return self._static
        info = SystemInfo(
            os_name=f"{platform.system()} {platform.release()}",
            os_version=platform.version(),
            hostname=platform.node(),
        )
        try:
            from .com import com_initialized
            import wmi

            with com_initialized():
                c = wmi.WMI()
                for b in c.Win32_BaseBoard():
                    info.motherboard = f"{(b.Manufacturer or '').strip()} {(b.Product or '').strip()}".strip()
                    info.manufacturer = (b.Manufacturer or "").strip() or info.manufacturer
                    break
                for cs in c.Win32_ComputerSystem():
                    info.model = (cs.Model or "").strip()
                    if cs.Manufacturer:
                        info.manufacturer = (cs.Manufacturer or "").strip()
                    break
                for bios in c.Win32_BIOS():
                    info.bios = f"{(bios.Manufacturer or '').strip()} {(bios.SMBIOSBIOSVersion or bios.Version or '').strip()}".strip()
                    break

                modules = []
                speeds = []
                types = set()
                for m in c.Win32_PhysicalMemory():
                    cap = int(m.Capacity or 0) / (1024**3)
                    speed = int(m.Speed or 0) or None
                    if speed:
                        speeds.append(speed)
                    smbios = getattr(m, "SMBIOSMemoryType", None)
                    mem_type = _smbios_mem_type(smbios)
                    if mem_type != "—":
                        types.add(mem_type)
                    modules.append(
                        {
                            "capacity_gb": round(cap, 2),
                            "speed_mhz": speed,
                            "manufacturer": (m.Manufacturer or "").strip(),
                            "part_number": (m.PartNumber or "").strip(),
                            "bank": (m.BankLabel or "").strip(),
                            "form_factor": _form_factor(getattr(m, "FormFactor", None)),
                            "type": mem_type,
                        }
                    )
                info.memory.modules = modules
                if speeds:
                    info.memory.speed_mhz = max(speeds)
                if types:
                    info.memory.type = "/".join(sorted(types))
                if modules:
                    info.memory.form_factor = modules[0].get("form_factor") or "—"
        except Exception as exc:
            logger.warning("System WMI failed: %s", exc)

        try:
            import datetime

            bt = datetime.datetime.fromtimestamp(psutil.boot_time())
            info.boot_time = bt.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass

        self._static = info
        return info

    def sample(self) -> SystemInfo:
        """Return system info; WMI identity is cached, RAM usage is live via psutil."""
        base = self._load_static()
        info = SystemInfo(
            os_name=base.os_name,
            os_version=base.os_version,
            hostname=base.hostname,
            motherboard=base.motherboard,
            bios=base.bios,
            manufacturer=base.manufacturer,
            model=base.model,
            boot_time=base.boot_time,
            memory=MemoryInfo(
                speed_mhz=base.memory.speed_mhz,
                modules=list(base.memory.modules),
                form_factor=base.memory.form_factor,
                type=base.memory.type,
            ),
        )
        vm = psutil.virtual_memory()
        info.memory.total_gb = vm.total / (1024**3)
        info.memory.used_gb = vm.used / (1024**3)
        info.memory.available_gb = vm.available / (1024**3)
        info.memory.percent = vm.percent
        return info


def _smbios_mem_type(code: Any) -> str:
    # SMBIOS 3.2+ Memory Device Type
    mapping = {
        20: "DDR",
        21: "DDR2",
        24: "DDR3",
        26: "DDR4",
        34: "DDR5",
        18: "DDR",
        0: "—",
    }
    try:
        return mapping.get(int(code), f"Type {code}")
    except Exception:
        return "—"


def _form_factor(code: Any) -> str:
    mapping = {8: "DIMM", 12: "SODIMM", 13: "SRIMM"}
    try:
        return mapping.get(int(code), str(code))
    except Exception:
        return "—"
