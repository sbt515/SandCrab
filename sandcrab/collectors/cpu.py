"""CPU diagnostics collector — Core Temp–style metrics."""

from __future__ import annotations

import logging
import platform
import re
from dataclasses import dataclass, field
from typing import Any

import psutil

from . import hardware_monitor as lhm
from .clocks import read_cpu_clocks
from .cpu_db import lookup_cpu_meta
from .wmi_session import get_wmi

logger = logging.getLogger(__name__)


@dataclass
class CoreStats:
    index: int
    load_pct: float
    temp_c: float | None = None
    temp_min_c: float | None = None
    temp_max_c: float | None = None
    clock_mhz: float | None = None


@dataclass
class CPUInfo:
    model: str = "Unknown"
    brand: str = "Unknown"
    vendor: str = "Unknown"
    architecture: str = "Unknown"
    platform_socket: str = "—"
    core_count: int = 0
    thread_count: int = 0
    physical_cores: int = 0
    logical_cores: int = 0
    base_freq_mhz: float | None = None
    current_freq_mhz: float | None = None
    max_freq_mhz: float | None = None
    vid_v: float | None = None
    cpuid: str = "—"
    lithography: str = "—"
    tdp_w: float | None = None
    power_package_w: float | None = None
    power_cores_w: float | None = None
    tj_max_c: float | None = None
    package_temp_c: float | None = None
    package_temp_min_c: float | None = None
    package_temp_max_c: float | None = None
    overall_load_pct: float = 0.0
    cores: list[CoreStats] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    l1_cache: str = "—"
    l2_cache: str = "—"
    l3_cache: str = "—"
    stepping: str = "—"
    family: str = "—"
    model_id: str = "—"
    sensor_backend: str = "psutil/wmi"
    raw: dict[str, Any] = field(default_factory=dict)


# WMI SocketDesignation is often an Intel/AMD stepping code (U3E1), not LGA 1151.
_SOCKET_ALIASES: dict[str, str] = {
    "U3E1": "LGA 1151",
    "FCLGA1151": "LGA 1151",
    "LGA1151": "LGA 1151",
    "FCLGA1200": "LGA 1200",
    "LGA1200": "LGA 1200",
    "FCLGA1700": "LGA 1700",
    "LGA1700": "LGA 1700",
    "FCLGA1851": "LGA 1851",
    "LGA1851": "LGA 1851",
    "FCLGA2011": "LGA 2011",
    "FCLGA2066": "LGA 2066",
    "AM4": "AM4",
    "AM5": "AM5",
    "SP3": "SP3",
    "SP5": "SP5",
    "S1": "AM4",
    "FP6": "FP6",
    "FP7": "FP7",
    "FP8": "FP8",
}


def normalize_socket(raw: str | None) -> str:
    s = (raw or "").strip()
    if not s or s in {"—", "-", "CPU 0", "Socket 0"}:
        return ""
    key = re.sub(r"[\s_\-]", "", s).upper()
    if key in _SOCKET_ALIASES:
        return _SOCKET_ALIASES[key]
    m = re.match(r"^(?:FC)?LGA\s*(\d+)$", s, re.I)
    if m:
        return f"LGA {m.group(1)}"
    if re.fullmatch(r"AM\d", s, re.I):
        return s.upper()
    return s


class CPUCollector:
    """Collect static + live CPU metrics."""

    def __init__(self) -> None:
        self._static: dict[str, Any] | None = None
        self._core_min: dict[int, float] = {}
        self._core_max: dict[int, float] = {}
        self._pkg_min: float | None = None
        self._pkg_max: float | None = None
        self._cpuinfo_data: dict[str, Any] | None = None
        self._cpu_percent_primed = False
        self._spec_freq_done = False
        self._saved_pkg_temp: float | None = None
        self._saved_power: float | None = None
        self._saved_cores_power: float | None = None
        self._saved_vid: float | None = None
        self._saved_backend: str | None = None
        self._saved_core_temps: dict[int, float] = {}
        self._saved_core_clocks: dict[int, float] = {}
        # Prime non-blocking counters once
        try:
            psutil.cpu_percent(interval=None, percpu=True)
            self._cpu_percent_primed = True
        except Exception:
            pass

    def _load_cpuinfo(self) -> dict[str, Any]:
        if self._cpuinfo_data is not None:
            return self._cpuinfo_data
        try:
            import cpuinfo

            self._cpuinfo_data = cpuinfo.get_cpu_info()
        except Exception as exc:
            logger.warning("cpuinfo failed: %s", exc)
            self._cpuinfo_data = {}
        return self._cpuinfo_data

    def _wmi_processor(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        try:
            c = get_wmi()
            for p in c.Win32_Processor():
                    out = {
                        "Name": (p.Name or "").strip(),
                        "Manufacturer": (p.Manufacturer or "").strip(),
                        "NumberOfCores": int(p.NumberOfCores or 0),
                        "NumberOfLogicalProcessors": int(p.NumberOfLogicalProcessors or 0),
                        "MaxClockSpeed": int(p.MaxClockSpeed or 0),
                        "CurrentClockSpeed": int(p.CurrentClockSpeed or 0),
                        "L2CacheSize": int(p.L2CacheSize or 0),
                        "L3CacheSize": int(p.L3CacheSize or 0),
                        "Architecture": p.Architecture,
                        "ProcessorId": (p.ProcessorId or "").strip(),
                        "Description": (p.Description or "").strip(),
                        "SocketDesignation": (p.SocketDesignation or "").strip(),
                        "VoltageCaps": p.VoltageCaps,
                        "CurrentVoltage": p.CurrentVoltage,
                        "Family": p.Family,
                        "Stepping": getattr(p, "Stepping", None),
                    }
                    break
        except Exception as exc:
            logger.warning("WMI processor query failed: %s", exc)
        return out

    def capture_spec_freq(self) -> None:
        """Read psutil's WMI-backed clock once for the spec sheet, not the live path."""
        if self._spec_freq_done:
            return
        self._spec_freq_done = True
        if not self._static:
            return
        try:
            freq = psutil.cpu_freq()
        except Exception:
            return
        if not freq:
            return
        if freq.max and not self._static.get("max_freq_mhz"):
            self._static["max_freq_mhz"] = float(freq.max)
        if not self._static.get("base_freq_mhz"):
            base = self._static.get("max_freq_mhz")
            if base:
                self._static["base_freq_mhz"] = float(base)

    def _cpuid_string(self, wmi_data: dict[str, Any], info: dict[str, Any]) -> str:
        pid = wmi_data.get("ProcessorId") or ""
        if pid:
            return pid
        # Build from family/model/stepping when possible
        try:
            fam = info.get("family")
            mod = info.get("model")
            step = info.get("stepping")
            if fam is not None and mod is not None:
                return f"F{fam:X}_M{mod:X}_S{step if step is not None else '?'}"
        except Exception:
            pass
        return "—"

    def _vid_from_wmi(self, wmi_data: dict[str, Any]) -> float | None:
        # CurrentVoltage is often in tenths of a volt (legacy), or None on modern CPUs
        cv = wmi_data.get("CurrentVoltage")
        if cv is None:
            return None
        try:
            v = int(cv)
            if v == 0:
                return None
            # MSB set means value is in 1/10 volt
            if v & 0x80:
                return (v & 0x7F) / 10.0
            # Mapping table — rare now
            return None
        except Exception:
            return None

    def _format_cache(self, kb: int | None, label: str = "") -> str:
        if not kb:
            return "—"
        if kb >= 1024:
            return f"{kb / 1024:.1f} MB"
        return f"{kb} KB"

    def get_static(self) -> dict[str, Any]:
        if self._static is not None:
            return self._static
        wmi_data = self._wmi_processor()
        # py-cpuinfo shells out and can take over a second. Skip it when WMI
        # already returned the processor name (the usual case).
        if (wmi_data.get("Name") or "").strip():
            info: dict[str, Any] = {}
        else:
            info = self._load_cpuinfo()
        brand = (
            wmi_data.get("Name")
            or info.get("brand_raw")
            or platform.processor()
            or "Unknown CPU"
        ).strip()
        meta = lookup_cpu_meta(brand)

        physical = wmi_data.get("NumberOfCores") or psutil.cpu_count(logical=False) or 0
        logical = wmi_data.get("NumberOfLogicalProcessors") or psutil.cpu_count(logical=True) or 0

        l2 = wmi_data.get("L2CacheSize") or info.get("l2_cache_size")
        l3 = wmi_data.get("L3CacheSize") or info.get("l3_cache_size")
        # cpuinfo sometimes returns bytes
        if isinstance(l2, int) and l2 > 1024 * 100:
            l2 = l2 // 1024
        if isinstance(l3, int) and l3 > 1024 * 100:
            l3 = l3 // 1024

        arch = platform.machine() or info.get("arch", "—")
        vendor = (info.get("vendor_id_raw") or wmi_data.get("Manufacturer") or "—").strip()

        self._static = {
            "model": brand,
            "brand": brand,
            "vendor": vendor,
            "architecture": arch,
            "platform_socket": meta.platform
            or normalize_socket(wmi_data.get("SocketDesignation"))
            or "—",
            "physical_cores": int(physical),
            "logical_cores": int(logical),
            "core_count": int(physical),
            "thread_count": int(logical),
            "max_freq_mhz": float(wmi_data["MaxClockSpeed"]) if wmi_data.get("MaxClockSpeed") else None,
            "base_freq_mhz": float(wmi_data["MaxClockSpeed"]) if wmi_data.get("MaxClockSpeed") else None,
            "cpuid": self._cpuid_string(wmi_data, info),
            "lithography": meta.lithography or "—",
            "tdp_w": float(meta.tdp_w) if meta.tdp_w else None,
            "tj_max_c": float(meta.tj_max) if meta.tj_max else None,
            "flags": list(info.get("flags") or [])[:40],
            "l2_cache": self._format_cache(int(l2) if l2 else None),
            "l3_cache": self._format_cache(int(l3) if l3 else None),
            "l1_cache": self._format_cache(
                int(info["l1_data_cache_size"] // 1024)
                if isinstance(info.get("l1_data_cache_size"), int)
                else None
            ),
            "stepping": str(info.get("stepping") if info.get("stepping") is not None else "—"),
            "family": str(info.get("family") if info.get("family") is not None else "—"),
            "model_id": str(info.get("model") if info.get("model") is not None else "—"),
            "codename": meta.codename,
            "vid_v": self._vid_from_wmi(wmi_data),
            "wmi": wmi_data,
            "cpuinfo": {k: info.get(k) for k in ("brand_raw", "hz_advertised", "hz_actual", "bits", "count") if k in info},
        }

        # Max frequency from cpuinfo if WMI missing
        if not self._static["max_freq_mhz"]:
            hz = info.get("hz_advertised")
            if isinstance(hz, (list, tuple)) and hz:
                try:
                    self._static["max_freq_mhz"] = float(hz[0]) / 1_000_000
                except Exception:
                    pass
            friendly = info.get("hz_advertised_friendly") or ""
            m = re.search(r"([\d.]+)\s*GHz", str(friendly), re.I)
            if m and not self._static["max_freq_mhz"]:
                self._static["max_freq_mhz"] = float(m.group(1)) * 1000

        return self._static

    def _apply_lhm(self, info: CPUInfo, snap: lhm.LHMSnapshot) -> None:
        info.sensor_backend = "LibreHardwareMonitor"

        # Package / die temp (restrict hardware so GPU "Package"/"Core" never win)
        for key in ("CPU Package", "Core (Tctl/Tdie)", "CPU Tctl/Tdie", "Package"):
            s = snap.find(key, "Temperature", hardware_contains="cpu") or snap.find(
                key, "Temperature", hardware_contains="amd"
            ) or snap.find(key, "Temperature", hardware_contains="intel")
            if s and s.value is not None:
                info.package_temp_c = s.value
                break
        if info.package_temp_c is None:
            temps = [s for s in snap.cpu_temps() if s.value is not None]
            if temps:
                info.package_temp_c = max(t.value for t in temps if t.value is not None)

        # Power
        for key in ("CPU Package", "Package", "PPT"):
            s = (
                snap.find(key, "Power", hardware_contains="cpu")
                or snap.find(key, "Power", hardware_contains="amd")
                or snap.find(key, "Power", hardware_contains="intel")
            )
            if s and s.value is not None and s.value > 0:
                info.power_package_w = s.value
                break
        s = snap.find("CPU Cores", "Power") or snap.find(
            "Cores", "Power", hardware_contains="cpu"
        )
        if s and s.value is not None and s.value > 0:
            info.power_cores_w = s.value

        # VID / Voltage — prefer sensors named VID/Vcore over generic "Core"
        for key in ("VID", "Vcore", "CPU Core", "Core"):
            s = (
                snap.find(key, "Voltage", hardware_contains="cpu")
                or snap.find(key, "Voltage", hardware_contains="amd")
                or snap.find(key, "Voltage", hardware_contains="intel")
            )
            if s and s.value is not None and s.value > 0:
                info.vid_v = s.value
                break

        # Per-core temps: "CPU Core #0", "Core #0", etc.
        core_temps: dict[int, float] = {}
        for s in snap.cpu_temps():
            if s.value is None:
                continue
            m = re.search(r"core\s*#?\s*(\d+)", s.name, re.I)
            if m:
                core_temps[int(m.group(1))] = s.value

        # Clocks
        core_clocks: dict[int, float] = {}
        for s in snap.sensors:
            if s.sensor_type.lower() != "clock" or s.value is None:
                continue
            m = re.search(r"core\s*#?\s*(\d+)", s.name, re.I)
            if m:
                core_clocks[int(m.group(1))] = s.value
            elif "bus" not in s.name.lower() and info.current_freq_mhz is None:
                if "cpu" in s.name.lower() or "core" in s.name.lower():
                    info.current_freq_mhz = s.value

        self._saved_core_temps = dict(core_temps)
        self._saved_core_clocks = dict(core_clocks)
        for c in info.cores:
            if c.index in core_temps:
                c.temp_c = core_temps[c.index]
            elif c.index + 1 in core_temps:  # some report 1-based
                c.temp_c = core_temps[c.index + 1]
            if c.index in core_clocks:
                c.clock_mhz = core_clocks[c.index]

        if info.package_temp_c is not None:
            self._saved_pkg_temp = info.package_temp_c
        if info.power_package_w is not None:
            self._saved_power = info.power_package_w
        if info.power_cores_w is not None:
            self._saved_cores_power = info.power_cores_w
        if info.vid_v is not None:
            self._saved_vid = info.vid_v
        self._saved_backend = info.sensor_backend

        # TjMax from LHM if present
        s = snap.find("TjMax", "Temperature") or snap.find("Distance to TjMax", "Temperature")
        # Distance sensors aren't absolute — skip unless named TjMax
        s = snap.find("TjMax", "Temperature")
        if s and s.value is not None:
            info.tj_max_c = s.value

    def _info_from_static(self) -> CPUInfo:
        static = self._static
        if not static:
            return CPUInfo()
        return CPUInfo(
            model=static["model"],
            brand=static["brand"],
            vendor=static["vendor"],
            architecture=static["architecture"],
            platform_socket=static["platform_socket"],
            core_count=static["core_count"],
            thread_count=static["thread_count"],
            physical_cores=static["physical_cores"],
            logical_cores=static["logical_cores"],
            max_freq_mhz=static.get("max_freq_mhz"),
            base_freq_mhz=static.get("base_freq_mhz") or static.get("max_freq_mhz"),
            cpuid=static["cpuid"],
            lithography=static["lithography"],
            tdp_w=static.get("tdp_w"),
            tj_max_c=static.get("tj_max_c"),
            vid_v=static.get("vid_v"),
            flags=static.get("flags") or [],
            l1_cache=static.get("l1_cache", "—"),
            l2_cache=static.get("l2_cache", "—"),
            l3_cache=static.get("l3_cache", "—"),
            stepping=static.get("stepping", "—"),
            family=static.get("family", "—"),
            model_id=static.get("model_id", "—"),
            sensor_backend=self._saved_backend or "psutil/wmi",
        )

    def _overlay_saved_sensors(self, info: CPUInfo) -> None:
        if info.package_temp_c is None:
            info.package_temp_c = self._saved_pkg_temp
        if info.power_package_w is None:
            info.power_package_w = self._saved_power
        if info.power_cores_w is None:
            info.power_cores_w = self._saved_cores_power
        if info.vid_v is None:
            info.vid_v = self._saved_vid
        if self._saved_backend and info.sensor_backend == "psutil/wmi":
            info.sensor_backend = self._saved_backend
        for core in info.cores:
            if core.temp_c is None and core.index in self._saved_core_temps:
                core.temp_c = self._saved_core_temps[core.index]
            saved_clock = self._saved_core_clocks.get(core.index)
            if core.clock_mhz is None and saved_clock is not None:
                core.clock_mhz = saved_clock

    def sample(
        self,
        *,
        snap: lhm.LHMSnapshot | None = None,
        include_sensors: bool = True,
        light: bool = False,
        per_core: bool | None = None,
    ) -> CPUInfo:
        """Sample CPU metrics.

        Does not query WMI or ``cpu_freq``. Identity comes from ``get_static``
        (once). Live clocks come from ``CallNtPowerInformation``. Pass an LHM
        snapshot when package temps and power should refresh.
        """
        if per_core is None:
            per_core = not light
        info = self._info_from_static()

        # Non-blocking load (primed at init). Avoid interval= sleeps.
        per: list[float] = []
        try:
            if per_core:
                per = list(psutil.cpu_percent(interval=None, percpu=True) or [])
                if per:
                    info.overall_load_pct = sum(per) / len(per)
                else:
                    info.overall_load_pct = float(psutil.cpu_percent(interval=None))
            else:
                info.overall_load_pct = float(psutil.cpu_percent(interval=None))
        except Exception:
            per = []

        package_mhz, logical_mhz = read_cpu_clocks()
        if package_mhz:
            info.current_freq_mhz = package_mhz
        elif self._static:
            wmi_cur = self._static.get("wmi", {}).get("CurrentClockSpeed")
            if wmi_cur:
                try:
                    info.current_freq_mhz = float(wmi_cur)
                except Exception:
                    pass

        if per_core:
            cores: list[CoreStats] = []
            n_physical = info.physical_cores or len(per) or 1
            logical_n = info.logical_cores or len(per) or len(logical_mhz) or 1
            threads_per_core = max(1, logical_n // max(n_physical, 1))
            for i in range(n_physical):
                start = i * threads_per_core
                chunk = per[start : start + threads_per_core] if per else [0.0]
                load = sum(chunk) / len(chunk) if chunk else 0.0
                clock_chunk = logical_mhz[start : start + threads_per_core]
                clock = max(clock_chunk) if clock_chunk else None
                cores.append(CoreStats(index=i, load_pct=load, clock_mhz=clock))
            info.cores = cores

        if include_sensors and snap is not None and snap.available:
            self._apply_lhm(info, snap)
        elif include_sensors and snap is None and not light:
            # Collector normally passes a snapshot. This keeps older call sites working.
            opened = lhm.snapshot(include={"cpu"})
            if opened.available:
                self._apply_lhm(info, opened)
            else:
                info.sensor_backend = self._saved_backend or "psutil + WMI (+ optional LHM DLL)"

        self._overlay_saved_sensors(info)

        if info.package_temp_c is not None:
            if self._pkg_min is None or info.package_temp_c < self._pkg_min:
                self._pkg_min = info.package_temp_c
            if self._pkg_max is None or info.package_temp_c > self._pkg_max:
                self._pkg_max = info.package_temp_c
            info.package_temp_min_c = self._pkg_min
            info.package_temp_max_c = self._pkg_max

        for core in info.cores:
            if core.temp_c is None:
                continue
            prev_min = self._core_min.get(core.index)
            prev_max = self._core_max.get(core.index)
            if prev_min is None or core.temp_c < prev_min:
                self._core_min[core.index] = core.temp_c
            if prev_max is None or core.temp_c > prev_max:
                self._core_max[core.index] = core.temp_c
            core.temp_min_c = self._core_min.get(core.index)
            core.temp_max_c = self._core_max.get(core.index)

        if info.power_package_w is None and info.tdp_w:
            idle_frac = 0.08
            info.power_package_w = info.tdp_w * (
                idle_frac + (1 - idle_frac) * (info.overall_load_pct / 100.0)
            )
            # Estimated power is not a sensor reading; do not pin it as saved LHM power.

        return info

    def reset_minmax(self) -> None:
        self._core_min.clear()
        self._core_max.clear()
        self._pkg_min = None
        self._pkg_max = None
