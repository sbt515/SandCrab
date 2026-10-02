"""Summary tab — Windows About–style device overview (no repeated fields)."""

from __future__ import annotations

import customtkinter as ctk

from sandcrab import theme as T
from sandcrab.collectors.cpu import CPUInfo
from sandcrab.collectors.gpu import GPUInfo
from sandcrab.collectors.storage import DriveInfo
from sandcrab.collectors.system import SystemInfo, short_board_manufacturer
from sandcrab.ui.widgets import Card, KeyValueGrid, ScrollableTab, set_text


def _fmt_capacity(gb: float) -> str:
    """Format capacity like Windows About (GB under 1 TB, else TB)."""
    if gb <= 0:
        return "—"
    if gb >= 1000:
        tb = gb / 1024.0
        s = f"{tb:.2f}".rstrip("0").rstrip(".")
        return f"{s} TB"
    s = f"{gb:.1f}".rstrip("0").rstrip(".")
    return f"{s} GB"


def _fmt_ram_gb(gb: float) -> str:
    if gb <= 0:
        return "—"
    return f"{gb:.1f} GB"


def _gpu_vram_label(gpu: GPUInfo) -> str:
    mb = gpu.memory_total_mb
    if mb is None or mb <= 0:
        return "—"
    gb = mb / 1024.0
    if abs(gb - round(gb)) < 0.05:
        return f"{gb:.0f} GB"
    return f"{gb:.1f} GB"


def _unique_drives(drives: list[DriveInfo]) -> list[DriveInfo]:
    """One entry per physical model (first volume wins for capacity)."""
    seen: set[str] = set()
    out: list[DriveInfo] = []
    for d in drives:
        key = (d.model or d.device or d.label or "").strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(d)
    return out


def _storage_lines(drives: list[DriveInfo]) -> str:
    """One drive per line so the value can wrap cleanly."""
    parts: list[str] = []
    for d in _unique_drives(drives):
        size = _fmt_capacity(d.total_gb)
        media = (d.media_type or "").strip()
        model = (d.model or "Disk").strip()
        if media and media not in ("—", "Unknown"):
            short = media.replace("NVMe SSD", "SSD NVMe").replace("External ", "")
            parts.append(f"{size} {short} {model}")
        else:
            parts.append(f"{size} {model}")
    return "\n".join(parts) if parts else "—"


def _volume_lines(drives: list[DriveInfo]) -> str:
    """Drive-letter mapping, one per line."""
    if not drives:
        return "—"
    lines: list[str] = []
    for d in drives[:12]:
        letter = (d.label or "?").strip().rstrip(":")
        model = (d.model or "—").strip()
        media = (d.media_type or "").strip()
        size = _fmt_capacity(d.total_gb)
        if media and media not in ("—", "Unknown"):
            lines.append(f"{letter}:  {model}  ·  {media}  ·  {size}")
        else:
            lines.append(f"{letter}:  {model}  ·  {size}")
    return "\n".join(lines)


def _total_storage_gb(drives: list[DriveInfo]) -> tuple[float, float]:
    uniq = _unique_drives(drives)
    if uniq:
        total = sum(d.total_gb or 0.0 for d in uniq)
        used = sum(d.used_gb or 0.0 for d in uniq)
        return total, used
    return (
        sum(d.total_gb or 0.0 for d in drives),
        sum(d.used_gb or 0.0 for d in drives),
    )


def _ram_subtitle(system: SystemInfo) -> str:
    """Product name under capacity — HyperX Fury DDR4 2133, G.Skill Ripjaws V DDR4 3200."""
    name = (system.memory.product_name or "").strip()
    if name and name != "—":
        return name
    bits: list[str] = []
    if system.memory.type and system.memory.type != "—":
        bits.append(system.memory.type)
    if system.memory.speed_mhz:
        bits.append(f"{system.memory.speed_mhz} MHz")
    return " · ".join(bits) if bits else "—"


def _socket_label(cpu: CPUInfo) -> str:
    s = (cpu.platform_socket or "").strip()
    if not s or s in {"—", "-", "Unknown"}:
        return ""
    return s


def _motherboard_display(system: SystemInfo) -> str:
    for cand in (system.motherboard_display, system.motherboard, system.model):
        s = (cand or "").strip()
        if s and s != "—":
            return s
    return "—"


def _processor_display(cpu: CPUInfo) -> tuple[str, str]:
    """Return (main name, subtitle with GHz) similar to Windows About cards."""
    name = (cpu.model or "Unknown").strip()
    ghz = None
    if cpu.base_freq_mhz:
        ghz = cpu.base_freq_mhz / 1000.0
    elif cpu.max_freq_mhz:
        ghz = cpu.max_freq_mhz / 1000.0
    elif cpu.current_freq_mhz:
        ghz = cpu.current_freq_mhz / 1000.0
    sub = f"{ghz:.2f} GHz" if ghz else "—"
    return name, sub


class SummaryTab(ScrollableTab):
    """Windows About–inspired system overview (first tab)."""

    def __init__(self, master, **kwargs):
        super().__init__(master, **kwargs)
        self._ready = False
        self._last_sig = ""
        self._build()

    def _build(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 8))
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header,
            text="System Summary",
            font=T.FONTS["title"],
            text_color=T.TEXT,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            header,
            text="Device overview in the style of Windows Settings → System → About",
            font=T.FONTS["body"],
            text_color=T.TEXT_MUTED,
            anchor="w",
        ).grid(row=1, column=0, sticky="w")

        # Top metric cards — primary place for RAM / CPU / GPU / storage totals
        cards = ctk.CTkFrame(self, fg_color="transparent")
        cards.grid(row=1, column=0, sticky="ew", padx=16, pady=8)
        for i in range(4):
            cards.grid_columnconfigure(i, weight=1)

        self.card_ram = self._metric_card(cards, "Installed RAM")
        self.card_cpu = self._metric_card(cards, "Processor")
        self.card_gpu = self._metric_card(cards, "Graphics Card")
        self.card_sto = self._metric_card(cards, "Storage")
        for i, w in enumerate([self.card_ram, self.card_cpu, self.card_gpu, self.card_sto]):
            w.grid(row=0, column=i, sticky="nsew", padx=4)

        self.card_mb = self._metric_card(cards, "Motherboard")
        self.card_mb.grid(row=1, column=0, columnspan=2, sticky="nsew", padx=4, pady=(8, 0))
        self.card_mb._value_lbl.configure(wraplength=420)  # type: ignore[attr-defined]
        self.card_mb._sub_lbl.configure(wraplength=420)  # type: ignore[attr-defined]

        # Device name banner (hostname + pretty board · socket)
        banner = ctk.CTkFrame(
            self,
            fg_color=T.BG_PANEL,
            corner_radius=10,
            border_width=1,
            border_color=T.BORDER,
        )
        banner.grid(row=2, column=0, sticky="ew", padx=16, pady=(4, 8))
        banner.grid_columnconfigure(0, weight=1)
        self.device_name_lbl = ctk.CTkLabel(
            banner,
            text="—",
            font=T.FONTS["heading"],
            text_color=T.TEXT,
            anchor="w",
        )
        self.device_name_lbl.grid(row=0, column=0, sticky="w", padx=14, pady=(12, 0))
        self.device_model_lbl = ctk.CTkLabel(
            banner,
            text="—",
            font=T.FONTS["body"],
            text_color=T.TEXT,
            anchor="w",
            wraplength=900,
            justify="left",
        )
        self.device_model_lbl.grid(row=1, column=0, sticky="ew", padx=14, pady=(2, 12))

        # Device identity only (cards already cover CPU/RAM/GPU/totals)
        dev = Card(self, "Device Specifications")
        dev.grid(row=3, column=0, sticky="ew", padx=16, pady=8)
        self.dev_grid = KeyValueGrid(dev, columns=1, key_min_width=120)
        self.dev_grid.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 12))

        win = Card(self, "Windows Specifications")
        win.grid(row=4, column=0, sticky="ew", padx=16, pady=8)
        self.win_grid = KeyValueGrid(win, columns=1, key_min_width=120)
        self.win_grid.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 12))

        # Only fields not shown above (no re-list of CPU/GPU/hostname/board name)
        extra = Card(self, "Additional Details")
        extra.grid(row=5, column=0, sticky="ew", padx=16, pady=8)
        self.extra_grid = KeyValueGrid(extra, columns=1, key_min_width=120)
        self.extra_grid.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 12))

        mem = Card(self, "Memory Modules")
        mem.grid(row=6, column=0, sticky="ew", padx=16, pady=(8, 24))
        self.mem_grid = KeyValueGrid(mem, columns=1, key_min_width=100)
        self.mem_grid.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 12))

    def _metric_card(self, master, title: str) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(
            master,
            fg_color=T.BG_CARD,
            corner_radius=12,
            border_width=1,
            border_color=T.BORDER,
        )
        frame.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            frame,
            text=title,
            font=T.FONTS["small"],
            text_color=T.TEXT_MUTED,
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 0))
        value = ctk.CTkLabel(
            frame,
            text="—",
            font=T.FONTS["stat"],
            text_color=T.TEXT,
            anchor="w",
            wraplength=240,
            justify="left",
        )
        value.grid(row=1, column=0, sticky="ew", padx=14, pady=(4, 0))
        sub = ctk.CTkLabel(
            frame,
            text="—",
            font=T.FONTS["small"],
            text_color=T.TEXT_MUTED,
            anchor="w",
            wraplength=240,
            justify="left",
        )
        sub.grid(row=2, column=0, sticky="ew", padx=14, pady=(6, 12))
        frame._value_lbl = value  # type: ignore[attr-defined]
        frame._sub_lbl = sub  # type: ignore[attr-defined]
        return frame

    def _set_metric(self, card: ctk.CTkFrame, value: str, sub: str) -> None:
        set_text(card._value_lbl, value)  # type: ignore[attr-defined]
        set_text(card._sub_lbl, sub)  # type: ignore[attr-defined]

    def refresh(
        self,
        cpu: CPUInfo,
        gpu: GPUInfo,
        system: SystemInfo,
        drives: list[DriveInfo],
    ) -> None:
        cpu_name, cpu_ghz = _processor_display(cpu)
        ram_total = _fmt_ram_gb(system.memory.total_gb)
        ram_sub = _ram_subtitle(system)
        board_name = _motherboard_display(system)
        socket = _socket_label(cpu)
        mb_sub = socket if socket else (system.motherboard_product or "—")

        gpu_vram = _gpu_vram_label(gpu)
        gpu_name = (gpu.name or "—").strip()
        sto_total, sto_used = _total_storage_gb(drives)
        sto_main = _fmt_capacity(sto_total)
        sto_sub = (
            f"{_fmt_capacity(sto_used)} of {sto_main} used"
            if sto_total > 0
            else "—"
        )
        sig = "|".join(
            [
                cpu_name,
                cpu_ghz,
                ram_total,
                ram_sub,
                board_name,
                socket,
                gpu_name,
                gpu_vram,
                sto_main,
                f"{sto_used:.0f}",
                system.hostname or "",
                system.device_id or "",
                system.os_build or "",
                f"{system.memory.percent:.0f}",
                system.memory.product_name or "",
                gpu.driver_version or "",
                system.bios or "",
            ]
        )
        if self._ready and sig == self._last_sig:
            return

        self._set_metric(self.card_ram, ram_total, ram_sub)
        self._set_metric(self.card_cpu, cpu_name, cpu_ghz)
        self._set_metric(self.card_gpu, gpu_vram, gpu_name)
        self._set_metric(self.card_sto, sto_main, sto_sub)
        self._set_metric(self.card_mb, board_name, mb_sub)

        set_text(self.device_name_lbl, system.hostname or "—")
        if board_name != "—":
            board_line = f"{board_name} · {socket}" if socket else board_name
        elif socket:
            board_line = socket
        else:
            board_line = "—"
        set_text(self.device_model_lbl, board_line)

        # Identity + storage inventory (board / socket live on the motherboard card + banner)
        storage_detail = _storage_lines(drives)
        dev_pairs = [
            ("Device ID", system.device_id or "—"),
            ("Product ID", system.product_id or "—"),
            ("System Type", system.system_type or "—"),
            ("Pen and touch", system.pen_and_touch or "—"),
            ("Storage", storage_detail),
        ]
        self.dev_grid.set_rows(dev_pairs)

        win_pairs = [
            ("Edition", system.windows_edition or system.os_name or "—"),
            ("Version", system.windows_version or "—"),
            ("Installed on", system.windows_install_date or "—"),
            ("OS Build", system.os_build or "—"),
        ]
        self.win_grid.set_rows(win_pairs)

        # Unique extras only — no CPU/GPU/hostname/board re-list
        extra_pairs: list[tuple[str, str]] = []
        mfr_short = short_board_manufacturer(system.manufacturer) or system.manufacturer
        if mfr_short and mfr_short != "—":
            extra_pairs.append(("Manufacturer", mfr_short))
        if system.model and system.model != "—":
            extra_pairs.append(("Model", system.model))
        if system.bios and system.bios != "—":
            extra_pairs.append(("BIOS", system.bios))
        if system.boot_time and system.boot_time != "—":
            extra_pairs.append(("Boot time", system.boot_time))

        mem_use = (
            f"{system.memory.used_gb:.1f} GB used "
            f"({system.memory.percent:.0f}%)  ·  "
            f"{system.memory.available_gb:.1f} GB available"
        )
        if system.memory.form_factor and system.memory.form_factor != "—":
            mem_use += f"  ·  {system.memory.form_factor}"
        extra_pairs.append(("Memory use", mem_use))

        if gpu.driver_version and gpu.driver_version != "—":
            drv = gpu.driver_version
            if gpu.driver_date and gpu.driver_date != "—":
                drv = f"{drv}  ·  {gpu.driver_date}"
            extra_pairs.append(("GPU driver", drv))

        extra_pairs.append(("Volumes", _volume_lines(drives)))
        self.extra_grid.set_rows(extra_pairs)

        if system.memory.modules:
            mem_pairs: list[tuple[str, str]] = []
            for i, m in enumerate(system.memory.modules, start=1):
                bank = m.get("bank") or f"Slot {i}"
                part = (m.get("part_number") or "").strip() or "—"
                mfr = (m.get("manufacturer") or "").strip()
                cap = m.get("capacity_gb")
                spd = m.get("speed_mhz")
                mtype = m.get("type") or "—"
                ff = m.get("form_factor") or "—"
                val = (
                    f"{cap:.0f} GB {mtype} {ff} @ {spd or '—'} MHz"
                    f"  ·  {mfr} {part}".strip()
                )
                mem_pairs.append((bank, val))
            self.mem_grid.set_rows(mem_pairs)
        else:
            self.mem_grid.set_rows([("Modules", "No module details available")])

        self._ready = True
        self._last_sig = sig
