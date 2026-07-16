"""Storage / drive inventory collector."""

from __future__ import annotations

import logging
import re
import string
from dataclasses import dataclass, field
from typing import Any

import psutil

logger = logging.getLogger(__name__)


def re_search(pattern: str, text: str) -> bool:
    return bool(re.search(pattern, text, re.I))


def re_has_nvme_model(model: str) -> bool:
    m = model.lower()
    # Common NVMe retail model patterns
    if re.search(r"\b(970|980|990|9100)\b", m):
        return True
    if re.search(r"\bsn\d{3,4}", m):
        return True
    if "nvme" in m:
        return True
    return False


@dataclass
class DriveInfo:
    device: str
    mountpoint: str
    label: str
    fstype: str
    total_gb: float
    used_gb: float
    free_gb: float
    percent_used: float
    model: str = "—"
    serial: str = "—"
    interface: str = "—"
    media_type: str = "—"  # SSD / HDD / NVMe / Removable
    bus_type: str = "—"
    size_bytes: int = 0
    partitions: list[str] = field(default_factory=list)


class StorageCollector:
    def __init__(self) -> None:
        self._disk_meta: dict[str, dict[str, Any]] | None = None
        self._wmi_disks_cache: list[dict[str, Any]] | None = None
        # letter -> static drive fields (model, media, etc.)
        self._letter_meta: dict[str, dict[str, Any]] | None = None
        self._meta_mono: float = 0.0
        self._meta_ttl_s = 120.0

    def _wmi_disks(self, force: bool = False) -> list[dict[str, Any]]:
        if self._wmi_disks_cache is not None and not force:
            return self._wmi_disks_cache
        disks: list[dict[str, Any]] = []
        try:
            from .com import com_initialized
            import wmi

            with com_initialized():
                c = wmi.WMI()
                for d in c.Win32_DiskDrive():
                    disks.append(
                        {
                            "model": (d.Model or "").strip(),
                            "serial": (d.SerialNumber or "").strip(),
                            "interface": (d.InterfaceType or "").strip(),
                            "media": (getattr(d, "MediaType", None) or "").strip(),
                            "size": int(d.Size or 0),
                            "device_id": (d.DeviceID or "").strip(),
                            "pnp": (d.PNPDeviceID or "").strip(),
                            "index": int(d.Index) if d.Index is not None else -1,
                        }
                    )
        except Exception as exc:
            logger.warning("WMI disk query failed: %s", exc)
        self._wmi_disks_cache = disks
        return disks

    def _infer_media(self, model: str, interface: str, media: str, pnp: str = "") -> str:
        blob = f"{model} {interface} {media} {pnp}".lower()
        # NVMe indicators (Samsung 97x/99x/980/990, WD SN, etc.)
        nvme_hints = (
            "nvme", "nvm express", "970", "980", "990", "9100", "sn550", "sn570",
            "sn750", "sn770", "sn850", "sn850x", "sn7100", "firecuda", "mp600",
            "rocket", "a2000", "p31", "p44", "kd512", "gen4", "gen5",
        )
        if any(h in blob for h in nvme_hints) or "scsi\\disk&ven_" in blob and "nvme" in blob:
            return "NVMe SSD"
        if re_has_nvme_model(model):
            return "NVMe SSD"
        if any(x in blob for x in ("ssd", "solid state", "solid-state", "evo", "mx500", "bx500")):
            return "SSD"
        if any(x in blob for x in ("usb", "removable", "passport", "portable")):
            if "ssd" in blob:
                return "External SSD"
            return "External HDD" if "hdd" in blob or "disk" in blob else "Removable"
        if "hdd" in blob or "wd[0-9]" in blob or re_search(r"\bwd\d", blob):
            return "HDD"
        if media and "fixed" in media.lower() and "ssd" not in blob:
            return "HDD"
        return media or "Unknown"

    def _build_letter_meta(self) -> dict[str, dict[str, Any]]:
        """Heavy WMI mapping letter → disk model/media (cached)."""
        import time

        now = time.monotonic()
        if self._letter_meta is not None and (now - self._meta_mono) < self._meta_ttl_s:
            return self._letter_meta

        wmi_disks = self._wmi_disks(force=self._wmi_disks_cache is None)
        by_index = {d["index"]: d for d in wmi_disks if d.get("index", -1) >= 0}
        letter_meta: dict[str, dict[str, Any]] = {}

        # Single WMI session + one LogicalDiskToPartition scan
        try:
            from .com import com_initialized
            import wmi

            with com_initialized():
                c = wmi.WMI()
                # Build dependent letter -> disk index map once
                letter_to_idx: dict[str, int] = {}
                for p in c.Win32_LogicalDiskToPartition():
                    dep = str(p.Dependent)
                    ant = str(p.Antecedent)
                    lm = re.search(r'DeviceID\s*=\s*"([A-Z]:)"', dep, re.I)
                    if not lm:
                        lm = re.search(r"([A-Z]:)", dep)
                    dm = re.search(r"Disk\s*#(\d+)", ant, re.I)
                    if lm and dm:
                        letter_to_idx[lm.group(1)[0].upper()] = int(dm.group(1))

                for letter, idx in letter_to_idx.items():
                    meta = by_index.get(idx, {})
                    model = meta.get("model") or "—"
                    interface = meta.get("interface") or "—"
                    media_type = self._infer_media(
                        model, interface, meta.get("media") or "", meta.get("pnp") or ""
                    )
                    if media_type in ("SSD", "Unknown", "—") and re_has_nvme_model(model):
                        media_type = "NVMe SSD"
                    letter_meta[letter] = {
                        "model": model,
                        "serial": meta.get("serial") or "—",
                        "interface": interface,
                        "media_type": media_type,
                        "size_bytes": meta.get("size") or 0,
                    }
        except Exception as exc:
            logger.warning("WMI letter map failed: %s", exc)

        if not letter_meta and wmi_disks:
            d0 = wmi_disks[0]
            model = d0.get("model") or "—"
            interface = d0.get("interface") or "—"
            media_type = self._infer_media(
                model, interface, d0.get("media") or "", d0.get("pnp") or ""
            )
            letter_meta["*"] = {
                "model": model,
                "serial": d0.get("serial") or "—",
                "interface": interface,
                "media_type": media_type,
                "size_bytes": d0.get("size") or 0,
            }

        self._letter_meta = letter_meta
        self._meta_mono = now
        return letter_meta

    def list_drives(self, force_meta: bool = False) -> list[DriveInfo]:
        """List drives. WMI model mapping is cached; free/used space is always live."""
        if force_meta:
            self._letter_meta = None
            self._wmi_disks_cache = None
        letter_meta = self._build_letter_meta()
        drives: list[DriveInfo] = []

        for part in psutil.disk_partitions(all=False):
            mp = part.mountpoint
            if not mp or mp[0].upper() not in string.ascii_uppercase:
                continue
            if part.fstype in ("", "cdfs"):
                continue
            try:
                usage = psutil.disk_usage(mp)
            except Exception:
                continue

            letter = mp[0].upper()
            meta = letter_meta.get(letter) or letter_meta.get("*") or {}
            model = meta.get("model") or "—"
            serial = meta.get("serial") or "—"
            interface = meta.get("interface") or "—"
            media_type = meta.get("media_type") or "—"
            size_bytes = int(meta.get("size_bytes") or usage.total)

            drives.append(
                DriveInfo(
                    device=part.device,
                    mountpoint=mp if mp.endswith("\\") else mp + "\\",
                    label=letter,
                    fstype=part.fstype or "—",
                    total_gb=usage.total / (1024**3),
                    used_gb=usage.used / (1024**3),
                    free_gb=usage.free / (1024**3),
                    percent_used=usage.percent,
                    model=model,
                    serial=serial,
                    interface=interface,
                    media_type=media_type,
                    bus_type=interface,
                    size_bytes=size_bytes,
                    partitions=[part.device],
                )
            )

        drives.sort(key=lambda d: d.label)
        return drives

    def physical_disks(self) -> list[dict[str, Any]]:
        out = []
        for d in self._wmi_disks():
            out.append(
                {
                    **d,
                    "media_type": self._infer_media(
                        d.get("model") or "",
                        d.get("interface") or "",
                        d.get("media") or "",
                        d.get("pnp") or "",
                    ),
                    "size_gb": (d.get("size") or 0) / (1024**3),
                }
            )
        return out
