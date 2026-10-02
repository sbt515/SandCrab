"""CPU tab — Core Temp style. Static identity once; live sensors only thereafter."""

from __future__ import annotations

import customtkinter as ctk

from sandcrab import theme as T
from sandcrab.collectors.cpu import CPUCollector, CPUInfo
from sandcrab.ui.widgets import (
    Card,
    KeyValueGrid,
    ProgressRow,
    ScrollableTab,
    StatBadge,
    fmt_mhz,
    fmt_pct,
    fmt_temp,
    fmt_w,
    set_text,
)


class CPUTab(ScrollableTab):
    def __init__(self, master, collector: CPUCollector, on_reset=None, **kwargs):
        super().__init__(master, **kwargs)
        self.collector = collector
        self._on_reset = on_reset
        self._core_rows: list[ProgressRow] = []
        self._static_ready = False
        self._last_core_count = 0
        self._last_hint = ""
        self._build()

    def _build(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 8))
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header,
            text="CPU Diagnostics",
            font=T.FONTS["title"],
            text_color=T.TEXT,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self.subtitle = ctk.CTkLabel(
            header,
            text="Loading…",
            font=T.FONTS["body"],
            text_color=T.TEXT_MUTED,
            anchor="w",
        )
        self.subtitle.grid(row=1, column=0, sticky="w")
        ctk.CTkButton(
            header,
            text="Reset min/max",
            width=110,
            height=28,
            fg_color=T.BG_HOVER,
            hover_color=T.BORDER,
            command=self._reset,
        ).grid(row=0, column=1, rowspan=2, padx=8)

        stats = ctk.CTkFrame(self, fg_color="transparent")
        stats.grid(row=1, column=0, sticky="ew", padx=16, pady=8)
        for i in range(5):
            stats.grid_columnconfigure(i, weight=1)
        self.stat_load = StatBadge(stats, "Overall Load", "—", T.CORAL)
        self.stat_temp = StatBadge(stats, "Package Temp", "—", T.WARNING)
        self.stat_freq = StatBadge(stats, "Frequency", "—", T.INFO)
        self.stat_power = StatBadge(stats, "Package Power", "—", T.TEAL)
        self.stat_vid = StatBadge(stats, "VID / Vcore", "—", T.SAND)
        for i, w in enumerate(
            [self.stat_load, self.stat_temp, self.stat_freq, self.stat_power, self.stat_vid]
        ):
            w.grid(row=0, column=i, sticky="ew", padx=4)

        id_card = Card(self, "Processor Identity")
        id_card.grid(row=2, column=0, sticky="ew", padx=16, pady=8)
        self.id_grid = KeyValueGrid(id_card, columns=2)
        self.id_grid.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 12))

        spec_card = Card(self, "Specifications")
        spec_card.grid(row=3, column=0, sticky="ew", padx=16, pady=8)
        self.spec_grid = KeyValueGrid(spec_card, columns=2)
        self.spec_grid.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 12))

        therm = Card(self, "Power & Thermals")
        therm.grid(row=4, column=0, sticky="ew", padx=16, pady=8)
        self.therm_grid = KeyValueGrid(therm, columns=2)
        self.therm_grid.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 12))

        core_card = Card(self, "Per-Core Load & Temperature")
        core_card.grid(row=5, column=0, sticky="ew", padx=16, pady=8)
        self.core_frame = ctk.CTkFrame(core_card, fg_color="transparent")
        self.core_frame.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 12))
        self.core_frame.grid_columnconfigure(0, weight=1)
        self.core_hint = ctk.CTkLabel(
            self.core_frame,
            text="Core temps need PawnIO (system install) + LHM — see README: winget install namazso.PawnIO",
            font=T.FONTS["small"],
            text_color=T.TEXT_MUTED,
            anchor="w",
        )
        self.core_hint.grid(row=0, column=0, sticky="w", pady=4)

    def _reset(self) -> None:
        if self._on_reset:
            self._on_reset()
        else:
            self.collector.reset_minmax()

    def _ensure_core_rows(self, n: int) -> None:
        if n == self._last_core_count and len(self._core_rows) >= n:
            return
        while len(self._core_rows) < n:
            i = len(self._core_rows)
            row = ProgressRow(self.core_frame, f"Core {i}")
            row.grid(row=i + 1, column=0, sticky="ew", pady=3)
            self._core_rows.append(row)
        for i, row in enumerate(self._core_rows):
            if i < n:
                row.grid()
            else:
                row.grid_remove()
        self._last_core_count = n

    def _apply_static(self, info: CPUInfo) -> None:
        self.id_grid.set_rows(
            [
                ("Model", info.model),
                ("Vendor", info.vendor),
                ("Architecture", info.architecture),
                ("Platform / Socket", info.platform_socket),
                ("CPUID", info.cpuid),
                ("Family / Model / Stepping", f"{info.family} / {info.model_id} / {info.stepping}"),
            ]
        )
        self.spec_grid.set_rows(
            [
                ("Cores", str(info.core_count)),
                ("Threads", str(info.thread_count)),
                ("Base / Max Freq", f"{fmt_mhz(info.base_freq_mhz)} / {fmt_mhz(info.max_freq_mhz)}"),
                ("Lithography", info.lithography),
                ("TDP", fmt_w(info.tdp_w)),
                ("L1 / L2 / L3", f"{info.l1_cache} / {info.l2_cache} / {info.l3_cache}"),
            ]
        )
        # Seed thermal keys once so live updates only touch values
        self.therm_grid.set_rows(
            [
                ("Tj. Max", fmt_temp(info.tj_max_c)),
                ("Package Temp", "—"),
                ("Package Min / Max", "—"),
                ("Package Power", "—"),
                ("Cores Power", "—"),
                ("VID", "—"),
            ]
        )
        set_text(self.subtitle, f"{info.model}  ·  sensors: {info.sensor_backend}")
        self._static_ready = True

    def update(self, info: CPUInfo) -> None:
        if not self._static_ready:
            self._apply_static(info)

        # Live badges
        self.stat_load.set(fmt_pct(info.overall_load_pct))
        self.stat_temp.set(fmt_temp(info.package_temp_c))
        self.stat_freq.set(fmt_mhz(info.current_freq_mhz))
        self.stat_power.set(fmt_w(info.power_package_w))
        self.stat_vid.set(f"{info.vid_v:.3f} V" if info.vid_v is not None else "—")

        # Live thermal grid values only
        self.therm_grid.update_values(
            {
                "Package Temp": fmt_temp(info.package_temp_c),
                "Package Min / Max": (
                    f"{fmt_temp(info.package_temp_min_c)} / {fmt_temp(info.package_temp_max_c)}"
                ),
                "Package Power": fmt_w(info.power_package_w),
                "Cores Power": fmt_w(info.power_cores_w),
                "VID": f"{info.vid_v:.3f} V" if info.vid_v is not None else "—",
            }
        )

        n = len(info.cores)
        self._ensure_core_rows(n)
        any_temp = False
        for i, core in enumerate(info.cores):
            any_temp = any_temp or core.temp_c is not None
            load_txt = f"{core.load_pct:.0f}%"
            if core.temp_c is not None:
                load_txt += f"  |  {core.temp_c:.0f}°C"
                if core.temp_min_c is not None and core.temp_max_c is not None:
                    load_txt += f"  ({core.temp_min_c:.0f}–{core.temp_max_c:.0f})"
            if core.clock_mhz is not None:
                load_txt += f"  |  {core.clock_mhz:.0f} MHz"
            self._core_rows[i].set(core.load_pct / 100.0, load_txt)

        if any_temp:
            hint = "Showing live load %, current temp, session min–max, and core clock when available."
            if hint != self._last_hint:
                self._last_hint = hint
                set_text(self.core_hint, hint)
