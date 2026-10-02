"""GPU tab — GPU-Z style. Static identity once; live sensors only thereafter."""

from __future__ import annotations

import customtkinter as ctk

from sandcrab import theme as T
from sandcrab.collectors.gpu import GPUCollector, GPUInfo
from sandcrab.ui.widgets import (
    Card,
    KeyValueGrid,
    ProgressRow,
    ScrollableTab,
    StatBadge,
    fmt_mb,
    fmt_mhz,
    fmt_pct,
    fmt_temp,
    fmt_w,
    set_text,
)


class GPUTab(ScrollableTab):
    def __init__(self, master, collector: GPUCollector, on_reset=None, **kwargs):
        super().__init__(master, **kwargs)
        self.collector = collector
        self._on_reset = on_reset
        self._static_ready = False
        self._build()

    def _build(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 8))
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header, text="GPU Diagnostics", font=T.FONTS["title"], text_color=T.TEXT, anchor="w"
        ).grid(row=0, column=0, sticky="w")
        self.subtitle = ctk.CTkLabel(
            header, text="Loading…", font=T.FONTS["body"], text_color=T.TEXT_MUTED, anchor="w"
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
        ).grid(row=0, column=1, rowspan=2)

        stats = ctk.CTkFrame(self, fg_color="transparent")
        stats.grid(row=1, column=0, sticky="ew", padx=16, pady=8)
        for i in range(5):
            stats.grid_columnconfigure(i, weight=1)
        self.stat_load = StatBadge(stats, "GPU Load", "—", T.CORAL)
        self.stat_temp = StatBadge(stats, "GPU Temp", "—", T.WARNING)
        self.stat_clock = StatBadge(stats, "Core Clock", "—", T.INFO)
        self.stat_power = StatBadge(stats, "Power Draw", "—", T.TEAL)
        self.stat_vram = StatBadge(stats, "VRAM Used", "—", T.SAND)
        for i, w in enumerate(
            [self.stat_load, self.stat_temp, self.stat_clock, self.stat_power, self.stat_vram]
        ):
            w.grid(row=0, column=i, sticky="ew", padx=4)

        meters = Card(self, "Live Utilization")
        meters.grid(row=2, column=0, sticky="ew", padx=16, pady=8)
        box = ctk.CTkFrame(meters, fg_color="transparent")
        box.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 12))
        box.grid_columnconfigure(0, weight=1)
        self.bar_gpu = ProgressRow(box, "Core")
        self.bar_mem = ProgressRow(box, "Memory")
        self.bar_fan = ProgressRow(box, "Fan")
        self.bar_gpu.grid(row=0, column=0, sticky="ew", pady=4)
        self.bar_mem.grid(row=1, column=0, sticky="ew", pady=4)
        self.bar_fan.grid(row=2, column=0, sticky="ew", pady=4)

        id_card = Card(self, "Graphics Card")
        id_card.grid(row=3, column=0, sticky="ew", padx=16, pady=8)
        self.id_grid = KeyValueGrid(id_card, columns=2)
        self.id_grid.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 12))

        mem_card = Card(self, "Memory & Bus")
        mem_card.grid(row=4, column=0, sticky="ew", padx=16, pady=8)
        self.mem_grid = KeyValueGrid(mem_card, columns=2)
        self.mem_grid.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 12))

        clock_card = Card(self, "Clocks, Power & Sensors")
        clock_card.grid(row=5, column=0, sticky="ew", padx=16, pady=8)
        self.clock_grid = KeyValueGrid(clock_card, columns=2)
        self.clock_grid.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 12))

        feat = Card(self, "Architecture Details")
        feat.grid(row=6, column=0, sticky="ew", padx=16, pady=8)
        self.feat_grid = KeyValueGrid(feat, columns=2)
        self.feat_grid.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 12))

    def _apply_static(self, info: GPUInfo) -> None:
        set_text(self.subtitle, f"{info.name}  ·  {info.vendor}  ·  {info.sensor_backend}")
        self.id_grid.set_rows(
            [
                ("Name", info.name),
                ("Vendor", info.vendor),
                ("GPU Device ID", f"VEN_{info.vendor_id} DEV_{info.device_id}"),
                ("Driver Version", info.driver_version),
                ("Driver Date", info.driver_date),
                ("BIOS / VBIOS", info.vbios_version),
            ]
        )
        self.mem_grid.set_rows(
            [
                ("Memory Size", fmt_mb(info.memory_total_mb)),
                ("Memory Used / Free", "—"),
                ("Memory Type", info.memory_type),
                ("Bus Width", info.memory_bus_width),
                ("PCIe", f"{info.pcie_gen} {info.pcie_width}".strip()),
                ("Bandwidth", info.memory_bandwidth),
            ]
        )
        self.clock_grid.set_rows(
            [
                ("GPU Clock", "—"),
                ("Memory Clock", "—"),
                ("Boost Clock (spec)", fmt_mhz(info.boost_clock_mhz)),
                ("Temperature", "—"),
                ("Hotspot / Mem Temp", "—"),
                ("Temp Min / Max", "—"),
                ("Power Draw", "—"),
                ("Power Limit / TDP", f"{fmt_w(info.power_limit_w)} / {fmt_w(info.tdp_w)}"),
            ]
        )
        bus = (
            info.bus_interface
            if info.bus_interface != "—"
            else f"{info.pcie_gen} {info.pcie_width}"
        )
        self.feat_grid.set_rows(
            [
                ("CUDA Cores", info.cuda_cores),
                ("Shaders / CUs", info.shader_units),
                ("ROPs / TMUs", f"{info.rops} / {info.tmus}"),
                ("Compute Capability", info.compute_capability),
                ("Lithography", info.lithography),
                ("Bus Interface", bus),
            ]
        )
        self._static_ready = True

    def _reset(self) -> None:
        if self._on_reset:
            self._on_reset()
        else:
            self.collector.reset_minmax()

    def update(self, info: GPUInfo) -> None:
        if not self._static_ready:
            self._apply_static(info)

        self.stat_load.set(fmt_pct(info.load_pct))
        self.stat_temp.set(fmt_temp(info.temp_c))
        self.stat_clock.set(fmt_mhz(info.gpu_clock_mhz))
        self.stat_power.set(fmt_w(info.power_w))
        if info.memory_used_mb is not None and info.memory_total_mb:
            self.stat_vram.set(f"{fmt_mb(info.memory_used_mb)} / {fmt_mb(info.memory_total_mb)}")
        else:
            self.stat_vram.set(fmt_mb(info.memory_total_mb))

        self.bar_gpu.set((info.load_pct or 0) / 100.0, fmt_pct(info.load_pct))
        self.bar_mem.set((info.mem_load_pct or 0) / 100.0, fmt_pct(info.mem_load_pct))

        fan_frac = 0.0
        fan_txt = "—"
        if info.fan_pct is not None:
            fan_frac = info.fan_pct / 100.0
            fan_txt = fmt_pct(info.fan_pct)
        elif info.fan_rpm is not None:
            fan_frac = min(1.0, info.fan_rpm / 4000.0)
            fan_txt = f"{info.fan_rpm:.0f} RPM"
        self.bar_fan.set(fan_frac, fan_txt)

        self.mem_grid.update_values(
            {
                "Memory Used / Free": (
                    f"{fmt_mb(info.memory_used_mb)} / {fmt_mb(info.memory_free_mb)}"
                ),
                "PCIe": f"{info.pcie_gen} {info.pcie_width}".strip(),
            }
        )
        self.clock_grid.update_values(
            {
                "GPU Clock": fmt_mhz(info.gpu_clock_mhz),
                "Memory Clock": fmt_mhz(info.mem_clock_mhz),
                "Temperature": fmt_temp(info.temp_c),
                "Hotspot / Mem Temp": (
                    f"{fmt_temp(info.temp_hotspot_c)} / {fmt_temp(info.temp_mem_c)}"
                ),
                "Temp Min / Max": f"{fmt_temp(info.temp_min_c)} / {fmt_temp(info.temp_max_c)}",
                "Power Draw": fmt_w(info.power_w),
                "Power Limit / TDP": f"{fmt_w(info.power_limit_w)} / {fmt_w(info.tdp_w)}",
            }
        )
