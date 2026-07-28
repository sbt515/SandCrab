"""System summary — motherboard, RAM, OS (Windows About–style fields)."""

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
    # Windows About–style identity
    device_id: str = "—"
    product_id: str = "—"
    system_type: str = "—"
    pen_and_touch: str = "—"
    windows_edition: str = "—"
    windows_version: str = "—"
    windows_install_date: str = "—"
    os_build: str = "—"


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
            system_type=_default_system_type(),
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
                    sys_type = getattr(cs, "SystemType", None)
                    if sys_type:
                        # e.g. "x64-based PC" — expand to Windows About phrasing below
                        pass
                    break
                for bios in c.Win32_BIOS():
                    info.bios = f"{(bios.Manufacturer or '').strip()} {(bios.SMBIOSBIOSVersion or bios.Version or '').strip()}".strip()
                    break
                for prod in c.Win32_ComputerSystemProduct():
                    uuid = (getattr(prod, "UUID", None) or "").strip()
                    if uuid:
                        info.device_id = uuid
                    break
                for os in c.Win32_OperatingSystem():
                    caption = (os.Caption or "").strip()
                    if caption:
                        # Windows About shows "Windows 10 Pro" without "Microsoft "
                        short = caption
                        if short.lower().startswith("microsoft "):
                            short = short[10:].strip()
                        info.windows_edition = short
                        info.os_name = short
                    build = (os.BuildNumber or "").strip()
                    if build:
                        info.os_build = build
                    arch = (os.OSArchitecture or "").strip()
                    if arch:
                        # "64-bit" → full Windows About line
                        bitness = arch if "bit" in arch.lower() else f"{arch}-bit"
                        proc = "x64-based processor" if "64" in arch else "x86-based processor"
                        if platform.machine().lower() in ("amd64", "x86_64", "x64"):
                            proc = "x64-based processor"
                        elif platform.machine().lower() in ("arm64", "aarch64"):
                            proc = "ARM-based processor"
                        info.system_type = f"{bitness} operating system, {proc}"
                    install = getattr(os, "InstallDate", None)
                    if install:
                        info.windows_install_date = _format_wmi_datetime(str(install))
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

        # Registry fields: ProductId, DisplayVersion, UBR, install date fallback
        try:
            _apply_registry_windows_info(info)
        except Exception as exc:
            logger.warning("Windows registry OS info failed: %s", exc)

        info.pen_and_touch = _detect_pen_and_touch()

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
            device_id=base.device_id,
            product_id=base.product_id,
            system_type=base.system_type,
            pen_and_touch=base.pen_and_touch,
            windows_edition=base.windows_edition,
            windows_version=base.windows_version,
            windows_install_date=base.windows_install_date,
            os_build=base.os_build,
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


def _default_system_type() -> str:
    bits = 64 if platform.machine().endswith("64") else 32
    mach = platform.machine().lower()
    if mach in ("amd64", "x86_64", "x64"):
        proc = "x64-based processor"
    elif mach in ("arm64", "aarch64"):
        proc = "ARM-based processor"
    else:
        proc = "x86-based processor"
    return f"{bits}-bit operating system, {proc}"


def _format_wmi_datetime(raw: str) -> str:
    """Convert WMI CIM datetime (YYYYMMDDHHMMSS.mmmmmm±UUU) to M/D/YYYY."""
    try:
        core = raw.split(".")[0]
        if len(core) < 8:
            return raw
        y, mo, d = int(core[0:4]), int(core[4:6]), int(core[6:8])
        return f"{mo}/{d}/{y}"
    except Exception:
        return raw


def _apply_registry_windows_info(info: SystemInfo) -> None:
    try:
        import winreg
    except ImportError:
        return

    key_path = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
        def _get(name: str, default: str = "") -> str:
            try:
                val, _ = winreg.QueryValueEx(key, name)
                return str(val).strip() if val is not None else default
            except OSError:
                return default

        product_id = _get("ProductId")
        if product_id:
            info.product_id = product_id

        display = _get("DisplayVersion") or _get("ReleaseId")
        if display:
            info.windows_version = display

        product_name = _get("ProductName")
        if product_name:
            short = product_name
            if short.lower().startswith("microsoft "):
                short = short[10:].strip()
            if not info.windows_edition or info.windows_edition == "—":
                info.windows_edition = short
            # Prefer cleaned edition over platform.system() default
            if not info.os_name or info.os_name == "—" or info.os_name == (
                f"{platform.system()} {platform.release()}"
            ):
                info.os_name = short
            elif info.os_name.lower().startswith("microsoft "):
                info.os_name = info.os_name[10:].strip()

        build = _get("CurrentBuild") or _get("CurrentBuildNumber")
        ubr = _get("UBR")
        if build:
            info.os_build = f"{build}.{ubr}" if ubr else build

        # Install date as Unix seconds in some builds
        install_ts = _get("InstallDate")
        if install_ts and (not info.windows_install_date or info.windows_install_date == "—"):
            try:
                import datetime

                ts = int(install_ts)
                dt = datetime.datetime.fromtimestamp(ts)
                info.windows_install_date = f"{dt.month}/{dt.day}/{dt.year}"
            except Exception:
                pass

        # Full version string for legacy field
        current = _get("CurrentVersion")
        if current:
            info.os_version = current


def _detect_pen_and_touch() -> str:
    """Best-effort tablet PC / digitizer detection (no full PnP walk)."""
    try:
        import ctypes

        # SM_DIGITIZER = 94; if non-zero, some digitizer is present
        # https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getsystemmetrics
        n = int(ctypes.windll.user32.GetSystemMetrics(94))
        if n:
            # NID_INTEGRATED_TOUCH=0x01, NID_EXTERNAL_TOUCH=0x02,
            # NID_INTEGRATED_PEN=0x04, NID_EXTERNAL_PEN=0x08
            has_touch = bool(n & 0x03)
            has_pen = bool(n & 0x0C)
            if has_touch and has_pen:
                return "Pen and touch support available for this display"
            if has_touch:
                return "Touch support available for this display"
            if has_pen:
                return "Pen support available for this display"
            return "Digitizer support available for this display"
    except Exception:
        pass

    return "No pen or touch input is available for this display"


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
