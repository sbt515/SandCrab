"""GPU diagnostics collector — GPU-Z–style metrics."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any

from . import hardware_monitor as lhm
from . import nvml
from .wmi_session import get_wmi

logger = logging.getLogger(__name__)


@dataclass
class GPUInfo:
    name: str = "Unknown GPU"
    vendor: str = "—"
    device_id: str = "—"
    vendor_id: str = "—"
    subvendor: str = "—"
    driver_version: str = "—"
    driver_date: str = "—"
    vbios_version: str = "—"
    memory_total_mb: float | None = None
    memory_used_mb: float | None = None
    memory_free_mb: float | None = None
    memory_type: str = "—"
    memory_bus_width: str = "—"
    memory_bandwidth: str = "—"
    gpu_clock_mhz: float | None = None
    mem_clock_mhz: float | None = None
    boost_clock_mhz: float | None = None
    base_clock_mhz: float | None = None
    temp_c: float | None = None
    temp_hotspot_c: float | None = None
    temp_mem_c: float | None = None
    temp_min_c: float | None = None
    temp_max_c: float | None = None
    power_w: float | None = None
    power_limit_w: float | None = None
    tdp_w: float | None = None
    fan_rpm: float | None = None
    fan_pct: float | None = None
    load_pct: float | None = None
    mem_load_pct: float | None = None
    video_engine_pct: float | None = None
    pcie_gen: str = "—"
    pcie_width: str = "—"
    compute_capability: str = "—"
    cuda_cores: str = "—"
    shader_units: str = "—"
    rops: str = "—"
    tmus: str = "—"
    bus_interface: str = "—"
    lithography: str = "—"
    release_date: str = "—"
    sensor_backend: str = "WMI"
    adapters: list[dict[str, Any]] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


# Rough static table for popular cards (fills blanks like CUDA cores / process)
_GPU_META: dict[str, dict[str, Any]] = {
    "rtx 4090": {"cuda_cores": "16384", "memory_type": "GDDR6X", "bus": "384-bit", "tdp": 450, "lithography": "5 nm", "boost": 2520},
    "rtx 4080": {"cuda_cores": "9728", "memory_type": "GDDR6X", "bus": "256-bit", "tdp": 320, "lithography": "5 nm", "boost": 2505},
    "rtx 4070 ti": {"cuda_cores": "7680", "memory_type": "GDDR6X", "bus": "192-bit", "tdp": 285, "lithography": "5 nm", "boost": 2610},
    "rtx 4070": {"cuda_cores": "5888", "memory_type": "GDDR6X", "bus": "192-bit", "tdp": 200, "lithography": "5 nm", "boost": 2475},
    "rtx 4060 ti": {"cuda_cores": "4352", "memory_type": "GDDR6", "bus": "128-bit", "tdp": 160, "lithography": "5 nm", "boost": 2535},
    "rtx 4060": {"cuda_cores": "3072", "memory_type": "GDDR6", "bus": "128-bit", "tdp": 115, "lithography": "5 nm", "boost": 2460},
    "rtx 3090": {"cuda_cores": "10496", "memory_type": "GDDR6X", "bus": "384-bit", "tdp": 350, "lithography": "8 nm", "boost": 1695},
    "rtx 3080": {"cuda_cores": "8704", "memory_type": "GDDR6X", "bus": "320-bit", "tdp": 320, "lithography": "8 nm", "boost": 1710},
    "rtx 3070": {"cuda_cores": "5888", "memory_type": "GDDR6", "bus": "256-bit", "tdp": 220, "lithography": "8 nm", "boost": 1725},
    "rtx 3060 ti": {"cuda_cores": "4864", "memory_type": "GDDR6", "bus": "256-bit", "tdp": 200, "lithography": "8 nm", "boost": 1665},
    "rtx 3060": {"cuda_cores": "3584", "memory_type": "GDDR6", "bus": "192-bit", "tdp": 170, "lithography": "8 nm", "boost": 1777},
    "rtx 2080 ti": {"cuda_cores": "4352", "memory_type": "GDDR6", "bus": "352-bit", "tdp": 250, "lithography": "12 nm", "boost": 1545},
    "rtx 2080": {"cuda_cores": "2944", "memory_type": "GDDR6", "bus": "256-bit", "tdp": 215, "lithography": "12 nm", "boost": 1710},
    "rtx 2070": {"cuda_cores": "2304", "memory_type": "GDDR6", "bus": "256-bit", "tdp": 175, "lithography": "12 nm", "boost": 1620},
    "rtx 2060": {"cuda_cores": "1920", "memory_type": "GDDR6", "bus": "192-bit", "tdp": 160, "lithography": "12 nm", "boost": 1680},
    "gtx 1660": {"cuda_cores": "1408", "memory_type": "GDDR5", "bus": "192-bit", "tdp": 120, "lithography": "12 nm", "boost": 1785},
    "gtx 1650": {"cuda_cores": "896", "memory_type": "GDDR5", "bus": "128-bit", "tdp": 75, "lithography": "12 nm", "boost": 1665},
    "gtx 1080": {"cuda_cores": "2560", "memory_type": "GDDR5X", "bus": "256-bit", "tdp": 180, "lithography": "16 nm", "boost": 1733},
    "gtx 1060": {"cuda_cores": "1280", "memory_type": "GDDR5", "bus": "192-bit", "tdp": 120, "lithography": "16 nm", "boost": 1708},
    "rx 7900 xtx": {"shader_units": "12288", "memory_type": "GDDR6", "bus": "384-bit", "tdp": 355, "lithography": "5 nm", "boost": 2500},
    "rx 7900 xt": {"shader_units": "10752", "memory_type": "GDDR6", "bus": "320-bit", "tdp": 300, "lithography": "5 nm", "boost": 2400},
    "rx 7800 xt": {"shader_units": "3840", "memory_type": "GDDR6", "bus": "256-bit", "tdp": 263, "lithography": "5 nm", "boost": 2430},
    "rx 7700 xt": {"shader_units": "3456", "memory_type": "GDDR6", "bus": "192-bit", "tdp": 245, "lithography": "5 nm", "boost": 2544},
    "rx 7600": {"shader_units": "2048", "memory_type": "GDDR6", "bus": "128-bit", "tdp": 165, "lithography": "6 nm", "boost": 2655},
    "rx 6800 xt": {"shader_units": "4608", "memory_type": "GDDR6", "bus": "256-bit", "tdp": 300, "lithography": "7 nm", "boost": 2250},
    "rx 6700 xt": {"shader_units": "2560", "memory_type": "GDDR6", "bus": "192-bit", "tdp": 230, "lithography": "7 nm", "boost": 2581},
    "rx 6600": {"shader_units": "1792", "memory_type": "GDDR6", "bus": "128-bit", "tdp": 132, "lithography": "7 nm", "boost": 2491},
    "rx 580": {"shader_units": "2304", "memory_type": "GDDR5", "bus": "256-bit", "tdp": 185, "lithography": "14 nm", "boost": 1340},
    "arc a770": {"shader_units": "4096", "memory_type": "GDDR6", "bus": "256-bit", "tdp": 225, "lithography": "6 nm", "boost": 2100},
    "arc a750": {"shader_units": "3584", "memory_type": "GDDR6", "bus": "256-bit", "tdp": 225, "lithography": "6 nm", "boost": 2050},
}


def _match_gpu_meta(name: str) -> dict[str, Any]:
    n = name.lower()
    # Prefer longer keys first
    for key in sorted(_GPU_META.keys(), key=len, reverse=True):
        if key in n:
            return _GPU_META[key]
    return {}


class GPUCollector:
    def __init__(self) -> None:
        self._temp_min: float | None = None
        self._temp_max: float | None = None
        self._wmi_cache: list[dict[str, Any]] | None = None
        self._nvidia_smi_path: str | None | bool = None  # None=unknown, False=missing
        self._nvidia_cache: dict[str, Any] = {}
        self._nvidia_cache_mono: float = 0.0
        self._base_info: GPUInfo | None = None
        self._nv_min_interval_s = 2.0
        # Last live readings. A fast NVML sample must not blank LHM-only fields
        # (hotspot, memory temp, fan RPM) or an AMD/Intel reading between updates.
        self._saved_live: dict[str, float] = {}
        self._saved_lhm_backend = False

    def _wmi_adapters(self) -> list[dict[str, Any]]:
        if self._wmi_cache is not None:
            return self._wmi_cache
        adapters: list[dict[str, Any]] = []
        try:
            c = get_wmi()
            for g in c.Win32_VideoController():
                    name = (g.Name or "").strip()
                    if not name:
                        continue
                    adapters.append(
                        {
                            "name": name,
                            "driver_version": (g.DriverVersion or "").strip(),
                            "driver_date": str(g.DriverDate or "")[:8],
                            "adapter_ram": int(g.AdapterRAM or 0) if g.AdapterRAM else 0,
                            "pnp_device_id": (g.PNPDeviceID or "").strip(),
                            "video_processor": (g.VideoProcessor or "").strip(),
                            "status": (g.Status or "").strip(),
                            "compatibility": (g.AdapterCompatibility or "").strip(),
                            "current_refresh": getattr(g, "CurrentRefreshRate", None),
                            "video_mode": (g.VideoModeDescription or "").strip(),
                        }
                    )
        except Exception as exc:
            logger.warning("WMI GPU query failed: %s", exc)
        self._wmi_cache = adapters
        return adapters

    def _pick_primary(self, adapters: list[dict[str, Any]]) -> dict[str, Any]:
        if not adapters:
            return {}
        scored = []
        for a in adapters:
            name = a.get("name", "").lower()
            score = a.get("adapter_ram") or 0
            if "microsoft" in name or "basic" in name or "remote" in name:
                score -= 10**12
            if any(x in name for x in ("nvidia", "geforce", "radeon", "amd", "intel arc", "quadro", "rtx", "gtx")):
                score += 10**9
            scored.append((score, a))
        scored.sort(key=lambda x: x[0], reverse=True)
        return scored[0][1]

    def _parse_pnp(self, pnp: str) -> tuple[str, str]:
        vendor = "—"
        device = "—"
        m = re.search(r"VEN_([0-9A-Fa-f]+)", pnp)
        if m:
            vendor = m.group(1).upper()
        m = re.search(r"DEV_([0-9A-Fa-f]+)", pnp)
        if m:
            device = m.group(1).upper()
        return vendor, device

    def _resolve_nvidia_smi(self) -> str | None:
        if self._nvidia_smi_path is False:
            return None
        if isinstance(self._nvidia_smi_path, str):
            return self._nvidia_smi_path
        path = shutil.which("nvidia-smi")
        self._nvidia_smi_path = path if path else False
        return path

    def _nvidia_smi(self, *, force: bool = False, light: bool = False) -> dict[str, Any]:
        """Query nvidia-smi with throttling; reuses last good reading within interval."""
        import time

        path = self._resolve_nvidia_smi()
        if not path:
            return {}

        now = time.monotonic()
        interval = 3.5 if light else self._nv_min_interval_s
        if (
            not force
            and self._nvidia_cache
            and (now - self._nvidia_cache_mono) < interval
        ):
            return self._nvidia_cache

        if light:
            query_fields = (
                "name,memory.used,memory.total,temperature.gpu,utilization.gpu,power.draw"
            )
            keys = ["name", "memory_used", "memory_total", "temp", "util_gpu", "power"]
        else:
            query_fields = (
                "name,driver_version,memory.total,memory.used,memory.free,"
                "temperature.gpu,temperature.memory,utilization.gpu,utilization.memory,"
                "clocks.gr,clocks.mem,power.draw,power.limit,fan.speed,"
                "pcie.link.gen.current,pcie.link.width.current,vbios_version,compute_cap"
            )
            keys = [
                "name", "driver_version", "memory_total", "memory_used", "memory_free",
                "temp", "temp_mem", "util_gpu", "util_mem", "clock_gr", "clock_mem",
                "power", "power_limit", "fan", "pcie_gen", "pcie_width", "vbios", "compute_cap",
            ]
        query = [path, f"--query-gpu={query_fields}", "--format=csv,noheader,nounits"]
        try:
            r = subprocess.run(
                query,
                capture_output=True,
                text=True,
                timeout=1.5,
                creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
            )
            if r.returncode != 0 or not r.stdout.strip():
                return self._nvidia_cache
            line = r.stdout.strip().splitlines()[0]
            parts = [p.strip() for p in line.split(",")]
            data = dict(self._nvidia_cache) if light and self._nvidia_cache else {}
            for k, v in zip(keys, parts):
                if v in ("[N/A]", "N/A", ""):
                    data[k] = None
                else:
                    data[k] = v
            self._nvidia_cache = data
            self._nvidia_cache_mono = now
            return data
        except Exception as exc:
            logger.warning("nvidia-smi failed: %s", exc)
            return self._nvidia_cache

    def _live_nv(self, *, light: bool, allow_smi: bool) -> dict[str, Any]:
        """NVML when the driver library is present, otherwise throttled nvidia-smi."""
        if nvml.is_available():
            data = nvml.query(light=light)
            if data:
                if light and self._nvidia_cache:
                    merged = dict(self._nvidia_cache)
                    merged.update(data)
                    data = merged
                self._nvidia_cache = data
                self._nvidia_cache_mono = time.monotonic()
                return data
            return self._nvidia_cache
        if not allow_smi:
            return self._nvidia_cache
        return self._nvidia_smi(light=light)

    def _apply_meta(self, info: GPUInfo) -> None:
        meta = _match_gpu_meta(info.name)
        if not meta:
            return
        if meta.get("cuda_cores"):
            info.cuda_cores = str(meta["cuda_cores"])
        if meta.get("shader_units"):
            info.shader_units = str(meta["shader_units"])
        if meta.get("memory_type") and info.memory_type == "—":
            info.memory_type = meta["memory_type"]
        if meta.get("bus"):
            info.memory_bus_width = meta["bus"]
        if meta.get("tdp"):
            info.tdp_w = float(meta["tdp"])
            if info.power_limit_w is None:
                info.power_limit_w = float(meta["tdp"])
        if meta.get("lithography"):
            info.lithography = meta["lithography"]
        if meta.get("boost") and info.boost_clock_mhz is None:
            info.boost_clock_mhz = float(meta["boost"])

    def _apply_lhm(self, info: GPUInfo, snap: lhm.LHMSnapshot) -> None:
        info.sensor_backend = (info.sensor_backend + " + LHM").strip(" +")
        for s in snap.gpu_temps():
            if s.value is None:
                continue
            n = s.name.lower()
            if "hot" in n:
                info.temp_hotspot_c = s.value
            elif "mem" in n:
                info.temp_mem_c = s.value
            elif info.temp_c is None or "core" in n or "gpu" in n:
                info.temp_c = s.value

        for s in snap.sensors:
            if s.value is None:
                continue
            hw = s.hardware.lower()
            if "gpu" not in hw and "nvidia" not in hw and "amd" not in hw and "radeon" not in hw:
                continue
            st = s.sensor_type.lower()
            n = s.name.lower()
            if st == "load" and ("core" in n or "gpu" in n or "d3d" in n) and info.load_pct is None:
                info.load_pct = s.value
            elif st == "load" and "mem" in n and info.mem_load_pct is None:
                info.mem_load_pct = s.value
            elif st == "clock" and ("core" in n or "gpu" in n) and info.gpu_clock_mhz is None:
                info.gpu_clock_mhz = s.value
            elif st == "clock" and "mem" in n and info.mem_clock_mhz is None:
                info.mem_clock_mhz = s.value
            elif st == "power" and info.power_w is None:
                info.power_w = s.value
            elif st == "fan" and "rpm" not in n and info.fan_pct is None:
                info.fan_pct = s.value
            elif st == "fan" and info.fan_rpm is None:
                info.fan_rpm = s.value
            elif st == "smalldata" and "memory" in n:
                pass

    def _build_base(self) -> GPUInfo:
        """One-time WMI identity + static meta (cached)."""
        if self._base_info is not None:
            return self._base_info
        adapters = self._wmi_adapters()
        primary = self._pick_primary(adapters)
        info = GPUInfo(adapters=adapters)
        if primary:
            info.name = primary.get("name") or info.name
            info.driver_version = primary.get("driver_version") or "—"
            dd = primary.get("driver_date") or ""
            if len(dd) == 8 and dd.isdigit():
                info.driver_date = f"{dd[0:4]}-{dd[4:6]}-{dd[6:8]}"
            else:
                info.driver_date = dd or "—"
            ram = primary.get("adapter_ram") or 0
            if 0 < ram < 2**31:
                info.memory_total_mb = ram / (1024 * 1024)
            info.vendor = primary.get("compatibility") or "—"
            ven, dev = self._parse_pnp(primary.get("pnp_device_id") or "")
            info.vendor_id = ven
            info.device_id = dev
            if primary.get("video_mode"):
                info.bus_interface = primary["video_mode"]
        self._apply_meta(info)
        n = info.name.lower()
        if "nvidia" in n or "geforce" in n or "rtx" in n or "gtx" in n:
            info.vendor = "NVIDIA"
        elif "radeon" in n or "amd" in n:
            info.vendor = "AMD"
        elif "intel" in n or "arc" in n or "uhd" in n or "iris" in n:
            info.vendor = "Intel"
        self._base_info = info
        return info

    def sample(
        self,
        *,
        snap: lhm.LHMSnapshot | None = None,
        include_sensors: bool = True,
        light: bool = False,
        force_nv: bool = False,
        load_identity: bool = True,
        allow_smi: bool = True,
    ) -> GPUInfo:
        """Sample GPU metrics.

        Live NVIDIA data comes from NVML. ``nvidia-smi`` runs only when NVML
        is missing. WMI identity is skipped until ``load_identity`` is set.
        """
        if self._base_info is None and load_identity:
            base = self._build_base()
        else:
            base = self._base_info or GPUInfo()
        # Copy fields into a fresh instance so UI can hold previous samples safely
        info = GPUInfo(
            name=base.name,
            vendor=base.vendor,
            device_id=base.device_id,
            vendor_id=base.vendor_id,
            subvendor=base.subvendor,
            driver_version=base.driver_version,
            driver_date=base.driver_date,
            vbios_version=base.vbios_version,
            memory_total_mb=base.memory_total_mb,
            memory_type=base.memory_type,
            memory_bus_width=base.memory_bus_width,
            memory_bandwidth=base.memory_bandwidth,
            boost_clock_mhz=base.boost_clock_mhz,
            base_clock_mhz=base.base_clock_mhz,
            power_limit_w=base.power_limit_w,
            tdp_w=base.tdp_w,
            pcie_gen=base.pcie_gen,
            pcie_width=base.pcie_width,
            compute_capability=base.compute_capability,
            cuda_cores=base.cuda_cores,
            shader_units=base.shader_units,
            rops=base.rops,
            tmus=base.tmus,
            bus_interface=base.bus_interface,
            lithography=base.lithography,
            release_date=base.release_date,
            sensor_backend=base.sensor_backend,
            adapters=base.adapters,
        )

        if force_nv and not nvml.is_available():
            nv = self._nvidia_smi(force=True, light=light)
        else:
            nv = self._live_nv(light=light, allow_smi=allow_smi)
        if nv:
            info.sensor_backend = "NVML" if nvml.is_available() else "nvidia-smi"
            if nv.get("name"):
                info.name = nv["name"]
            if nv.get("driver_version"):
                info.driver_version = nv["driver_version"]
            info.vendor = "NVIDIA"
            for src, dest, cast in [
                ("memory_total", "memory_total_mb", float),
                ("memory_used", "memory_used_mb", float),
                ("memory_free", "memory_free_mb", float),
                ("temp", "temp_c", float),
                ("temp_mem", "temp_mem_c", float),
                ("util_gpu", "load_pct", float),
                ("util_mem", "mem_load_pct", float),
                ("clock_gr", "gpu_clock_mhz", float),
                ("clock_mem", "mem_clock_mhz", float),
                ("power", "power_w", float),
                ("power_limit", "power_limit_w", float),
                ("fan", "fan_pct", float),
            ]:
                if nv.get(src) is not None:
                    try:
                        setattr(info, dest, cast(nv[src]))
                    except Exception:
                        pass
            if nv.get("pcie_gen"):
                info.pcie_gen = f"Gen {nv['pcie_gen']}"
            if nv.get("pcie_width"):
                info.pcie_width = f"x{nv['pcie_width']}"
            if nv.get("vbios"):
                info.vbios_version = nv["vbios"]
            if nv.get("compute_cap"):
                info.compute_capability = nv["compute_cap"]
            self._apply_meta(info)

        # LHM: skip expensive walk when NVIDIA already provides live data and no shared snap.
        # If a shared snap was taken for the CPU this cycle, merge it (cheap).
        if include_sensors and not light:
            has_nv_live = bool(nv and info.temp_c is not None and info.load_pct is not None)
            if snap is None and not has_nv_live:
                snap = lhm.snapshot()
            if snap is not None and snap.available:
                self._apply_lhm(info, snap)

        self._overlay_saved_sensors(info)

        if info.temp_c is not None:
            if self._temp_min is None or info.temp_c < self._temp_min:
                self._temp_min = info.temp_c
            if self._temp_max is None or info.temp_c > self._temp_max:
                self._temp_max = info.temp_c
            info.temp_min_c = self._temp_min
            info.temp_max_c = self._temp_max

        if info.memory_used_mb is not None and info.memory_total_mb:
            info.mem_load_pct = info.mem_load_pct or (
                100.0 * info.memory_used_mb / info.memory_total_mb
            )

        if info.power_limit_w and not info.tdp_w:
            info.tdp_w = info.power_limit_w

        return info

    def _overlay_saved_sensors(self, info: GPUInfo) -> None:
        for name in (
            "temp_c",
            "temp_hotspot_c",
            "temp_mem_c",
            "load_pct",
            "mem_load_pct",
            "gpu_clock_mhz",
            "mem_clock_mhz",
            "power_w",
            "fan_pct",
            "fan_rpm",
        ):
            value = getattr(info, name)
            if value is not None:
                self._saved_live[name] = value
            elif name in self._saved_live:
                setattr(info, name, self._saved_live[name])
        backend = info.sensor_backend or ""
        if "LHM" in backend:
            self._saved_lhm_backend = True
        elif self._saved_lhm_backend and "LHM" not in backend:
            info.sensor_backend = (backend + " + LHM").strip(" +")

    def reset_minmax(self) -> None:
        self._temp_min = None
        self._temp_max = None
