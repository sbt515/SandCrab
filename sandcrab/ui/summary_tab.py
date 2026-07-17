"""Summary tab — UserBenchmark scores, upgrades with Amazon links, PC Builder deep-link."""

from __future__ import annotations

import threading
import webbrowser
from tkinter import messagebox
from typing import Any

import customtkinter as ctk

from sandcrab import theme as T
from sandcrab.collectors.cpu import CPUInfo
from sandcrab.collectors.gpu import GPUInfo
from sandcrab.collectors.storage import DriveInfo
from sandcrab.collectors.system import SystemInfo
from sandcrab.scoring.scorer import ScoreReport, SystemScorer
from sandcrab.scoring.ubm_db import UBMPart
from sandcrab.scoring.ubm_links import (
    amazon_search_url,
    build_pcbuilder_url,
    fetch_virtual_benchmarks,
)
from sandcrab.scoring.upgrades import UpgradeAdvisor, UpgradeOption, UpgradePlan
from sandcrab.ui.widgets import Card, KeyValueGrid, ProgressRow, ScrollableTab, StatBadge, set_text


class SummaryTab(ScrollableTab):
    def __init__(self, master, **kwargs):
        super().__init__(master, **kwargs)
        self.scorer = SystemScorer()
        self.advisor = UpgradeAdvisor(ubm=self.scorer.db)
        self._last_report: ScoreReport | None = None
        self._inventory_ready = False
        self._bars_ready = False
        self._upgrade_sig: str | None = None
        self._matched_parts: dict[str, UBMPart | None] = {}
        self._motherboard_name = ""
        self._motherboard_product = ""
        self._last_class_text = ""
        self._last_match_text = ""
        self._last_insight = ""
        self._last_notes = ""
        self._score_cache: dict[str, str] = {}
        self._vbench_fetching = False
        self._vbench_key: str | None = None
        self._pending_ctx: dict[str, Any] | None = None
        self._build()

    def _build(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 8))
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header,
            text="UserBenchmark Scores & Upgrades",
            font=T.FONTS["title"],
            text_color=T.TEXT,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            header,
            text="Component Effective Speed from UBM CSVs · Game/Desk/Work from PC Builder Virtual Benchmarks when online",
            font=T.FONTS["body"],
            text_color=T.TEXT_MUTED,
            anchor="w",
        ).grid(row=1, column=0, sticky="w")

        btns = ctk.CTkFrame(header, fg_color="transparent")
        btns.grid(row=0, column=1, rowspan=2, sticky="e")
        ctk.CTkButton(
            btns,
            text="Open PC Builder",
            width=140,
            height=30,
            fg_color=T.INFO,
            hover_color="#3d8fd1",
            command=self._open_pcbuilder,
        ).pack(side="top", pady=2)
        ctk.CTkButton(
            btns,
            text="Recalculate",
            width=140,
            height=28,
            fg_color=T.CORAL,
            hover_color=T.CORAL_DIM,
            command=self._request_recalc,
        ).pack(side="top", pady=2)
        ctk.CTkButton(
            btns,
            text="Update UBM data",
            width=140,
            height=28,
            fg_color=T.BG_HOVER,
            hover_color=T.BORDER,
            command=self._update_ubm_data,
        ).pack(side="top", pady=2)

        scores = ctk.CTkFrame(self, fg_color="transparent")
        scores.grid(row=1, column=0, sticky="ew", padx=16, pady=8)
        for i in range(4):
            scores.grid_columnconfigure(i, weight=1)
        self.s_overall = StatBadge(scores, "Overall", "—", T.CORAL)
        self.s_gaming = StatBadge(scores, "Gaming", "—", T.INFO)
        self.s_desktop = StatBadge(scores, "Desktop", "—", T.TEAL)
        self.s_work = StatBadge(scores, "Workstation", "—", T.SAND)
        for i, w in enumerate([self.s_overall, self.s_gaming, self.s_desktop, self.s_work]):
            w.grid(row=0, column=i, sticky="ew", padx=4)

        self.class_lbl = ctk.CTkLabel(
            self,
            text="",
            font=T.FONTS["small"],
            text_color=T.SAND,
            anchor="w",
            justify="left",
        )
        self.class_lbl.grid(row=2, column=0, sticky="ew", padx=20, pady=(0, 4))

        inv = Card(self, "Detected Components")
        inv.grid(row=3, column=0, sticky="ew", padx=16, pady=8)
        self.inv_grid = KeyValueGrid(inv, columns=1)
        self.inv_grid.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 12))

        parts = Card(self, "UserBenchmark Effective Speed")
        parts.grid(row=4, column=0, sticky="ew", padx=16, pady=8)
        box = ctk.CTkFrame(parts, fg_color="transparent")
        box.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 4))
        box.grid_columnconfigure(0, weight=1)
        self.bar_cpu = ProgressRow(box, "CPU")
        self.bar_gpu = ProgressRow(box, "GPU")
        self.bar_ram = ProgressRow(box, "RAM")
        self.bar_sto = ProgressRow(box, "Storage")
        for i, b in enumerate([self.bar_cpu, self.bar_gpu, self.bar_ram, self.bar_sto]):
            b.grid(row=i, column=0, sticky="ew", pady=4)
        self.match_lbl = ctk.CTkLabel(
            parts,
            text="",
            font=T.FONTS["small"],
            text_color=T.TEXT_MUTED,
            anchor="w",
            justify="left",
            wraplength=920,
        )
        self.match_lbl.grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 10))

        insight = Card(self, "Insights & methodology")
        insight.grid(row=5, column=0, sticky="ew", padx=16, pady=8)
        self.insight_lbl = ctk.CTkLabel(
            insight,
            text="Scores update from live hardware reads matched to UserBenchmark CSVs.",
            font=T.FONTS["body"],
            text_color=T.TEXT,
            justify="left",
            anchor="w",
            wraplength=920,
        )
        self.insight_lbl.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 12))

        up = Card(self, "Upgrade Recommendations (UBM Effective Speed / $)")
        up.grid(row=6, column=0, sticky="ew", padx=16, pady=8)
        self.upgrade_host = ctk.CTkFrame(up, fg_color="transparent")
        self.upgrade_host.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 12))
        self.upgrade_host.grid_columnconfigure(0, weight=1)

        self.notes_lbl = ctk.CTkLabel(
            self,
            text="",
            font=T.FONTS["small"],
            text_color=T.TEXT_MUTED,
            justify="left",
            anchor="w",
            wraplength=920,
        )
        self.notes_lbl.grid(row=7, column=0, sticky="ew", padx=20, pady=(4, 24))

        self._recalc_cb = None

    def set_recalc_callback(self, cb) -> None:
        self._recalc_cb = cb

    def _request_recalc(self) -> None:
        if self._recalc_cb:
            self._recalc_cb()

    def _update_ubm_data(self) -> None:
        def work() -> None:
            try:
                result = self.scorer.db.ensure_fresh(force=True)
                status = result.get("status") or {}
                lines = [f"{k}: {v}" for k, v in status.items()]
                counts = result.get("counts") or {}
                if counts:
                    lines.append("")
                    lines.append(
                        "Loaded — "
                        + ", ".join(f"{k}: {n}" for k, n in counts.items() if n)
                    )
                body = "\n".join(lines) if lines else result.get("reason", "Done")
                self.after(
                    0,
                    lambda: messagebox.showinfo(
                        "UserBenchmark data",
                        f"Forced refresh finished ({result.get('action')}).\n\n"
                        f"{body}\n\nClick Recalculate to refresh scores.",
                    ),
                )
            except Exception as exc:
                self.after(0, lambda: messagebox.showerror("UserBenchmark data", str(exc)))

        threading.Thread(target=work, daemon=True).start()
        messagebox.showinfo(
            "UserBenchmark data",
            "Downloading official CSVs in the background…\n"
            "(App also auto-refreshes if files are older than 7 days.)",
        )

    def _open_pcbuilder(self) -> None:
        def work() -> None:
            try:
                url = build_pcbuilder_url(
                    cpu=self._matched_parts.get("cpu"),
                    gpu=self._matched_parts.get("gpu"),
                    ssd=self._matched_parts.get("storage"),
                    ram=self._matched_parts.get("ram"),
                    motherboard_name=self._motherboard_name,
                    motherboard_product=self._motherboard_product,
                    # Prefer MBD tab when we can attach a board; falls back to CPU
                    tab=None,
                )
                webbrowser.open(url)
            except Exception as exc:
                self.after(
                    0,
                    lambda: messagebox.showerror(
                        "PC Builder",
                        f"Could not open UserBenchmark PC Builder:\n{exc}",
                    ),
                )

        # Resolving builder + motherboard IDs may hit the network once (then cached)
        threading.Thread(target=work, daemon=True).start()

    def _part_from_component(self, report: ScoreReport, category: str) -> UBMPart | None:
        for c in report.components:
            if c.category.lower() != category.lower():
                continue
            mp = c.matched_part
            if not mp:
                return None
            return UBMPart(
                type=category.upper() if category.upper() != "STORAGE" else "SSD",
                part_number="",
                brand=str(mp.get("brand") or ""),
                model=str(mp.get("model") or ""),
                rank=int(mp.get("rank") or 0),
                benchmark=float(mp.get("benchmark") or c.score),
                samples=int(mp.get("samples") or 0),
                url=str(mp.get("url") or c.url or ""),
            )
        return None

    def refresh(
        self,
        cpu: CPUInfo,
        gpu: GPUInfo,
        system: SystemInfo,
        drives: list[DriveInfo],
    ) -> None:
        primary = drives[0] if drives else None
        for d in drives:
            if d.label.upper() == "C":
                primary = d
                break

        media = primary.media_type if primary else "Unknown"
        cap = primary.total_gb if primary else 0.0
        sto_name = primary.model if primary else ""

        score_kwargs = dict(
            cpu_name=cpu.model,
            cpu_cores=cpu.core_count,
            cpu_threads=cpu.thread_count,
            gpu_name=gpu.name,
            gpu_vram_mb=gpu.memory_total_mb,
            ram_gb=system.memory.total_gb,
            ram_speed=system.memory.speed_mhz,
            ram_type=system.memory.type,
            storage_media=media,
            storage_gb=cap,
            storage_name=sto_name,
            extra={
                "motherboard": system.motherboard,
                "os": system.os_name,
            },
        )
        report = self.scorer.score(**score_kwargs)
        self._last_report = report
        self._matched_parts = {
            "cpu": self._part_from_component(report, "CPU"),
            "gpu": self._part_from_component(report, "GPU"),
            "ram": self._part_from_component(report, "RAM"),
            "storage": self._part_from_component(report, "Storage"),
        }
        # WMI board strings for PC Builder S##### resolution
        self._motherboard_name = system.motherboard or ""
        self._motherboard_product = system.model or ""
        plan = self.advisor.recommend(report)
        self._render(report, plan, cpu, gpu, system, drives)

        # Pull website Virtual Benchmarks in the background so Game/Desk/Work match PC Builder
        self._pending_ctx = {
            "score_kwargs": score_kwargs,
            "cpu": cpu,
            "gpu": gpu,
            "system": system,
            "drives": drives,
        }
        self._schedule_virtual_benchmarks()

    def _schedule_virtual_benchmarks(self) -> None:
        if self._vbench_fetching:
            return
        parts_key = "|".join(
            [
                (p.display_name if p else "") + f":{p.benchmark if p else 0}"
                for p in (
                    self._matched_parts.get("cpu"),
                    self._matched_parts.get("gpu"),
                    self._matched_parts.get("storage"),
                    self._matched_parts.get("ram"),
                )
            ]
        )
        parts_key += f"|{self._motherboard_name}|{self._motherboard_product}"
        if parts_key == self._vbench_key and self._last_report and self._last_report.score_mode == "pcbuilder_virtual":
            return

        self._vbench_fetching = True

        def work() -> None:
            url = ""
            vb = None
            try:
                url = build_pcbuilder_url(
                    cpu=self._matched_parts.get("cpu"),
                    gpu=self._matched_parts.get("gpu"),
                    ssd=self._matched_parts.get("storage"),
                    ram=self._matched_parts.get("ram"),
                    motherboard_name=self._motherboard_name,
                    motherboard_product=self._motherboard_product,
                    tab=None,
                )
                vb = fetch_virtual_benchmarks(url)
            except Exception:
                vb = None
            finally:
                self.after(0, lambda: self._apply_virtual_benchmarks(url, vb, parts_key))

        threading.Thread(target=work, name="sandcrab-vbench", daemon=True).start()

    def _apply_virtual_benchmarks(
        self,
        url: str,
        vb: dict[str, float] | None,
        parts_key: str,
    ) -> None:
        self._vbench_fetching = False
        if not vb or not self._pending_ctx:
            return
        ctx = self._pending_ctx
        kwargs = dict(ctx["score_kwargs"])
        extra = dict(kwargs.get("extra") or {})
        extra["virtual_benchmarks"] = vb
        extra["pcbuilder_url"] = url
        kwargs["extra"] = extra
        report = self.scorer.score(**kwargs)
        self._last_report = report
        self._vbench_key = parts_key
        plan = self.advisor.recommend(report)
        self._render(
            report,
            plan,
            ctx["cpu"],
            ctx["gpu"],
            ctx["system"],
            ctx["drives"],
        )

    def _set_score_badge(self, badge: StatBadge, key: str, value: str) -> None:
        if self._score_cache.get(key) == value:
            return
        self._score_cache[key] = value
        badge.set(value)

    def _render(
        self,
        report: ScoreReport,
        plan: UpgradePlan,
        cpu: CPUInfo,
        gpu: GPUInfo,
        system: SystemInfo,
        drives: list[DriveInfo],
    ) -> None:
        self._set_score_badge(self.s_overall, "overall", f"{report.overall:.0f}%")
        self._set_score_badge(self.s_gaming, "gaming", f"{report.gaming:.0f}%")
        self._set_score_badge(self.s_desktop, "desktop", f"{report.desktop:.0f}%")
        self._set_score_badge(self.s_work, "work", f"{report.workstation:.0f}%")

        src = (
            "PC Builder Virtual Benchmarks"
            if report.score_mode == "pcbuilder_virtual"
            else "local FAQ-weight blend (may differ from website)"
        )
        class_text = (
            f"Classifications — Gaming: {report.gaming_class}  ·  "
            f"Desktop: {report.desktop_class}  ·  "
            f"Workstation: {report.workstation_class}  ·  {src}"
        )
        if class_text != self._last_class_text:
            self._last_class_text = class_text
            set_text(self.class_lbl, class_text)

        drive_summary = ", ".join(
            f"{d.label}: {d.model} ({d.media_type}, {d.total_gb:.0f} GB)" for d in drives[:4]
        ) or "—"

        inv_pairs = [
            ("CPU", cpu.model),
            ("GPU", gpu.name),
            ("Motherboard", system.motherboard or "—"),
            (
                "Memory",
                f"{system.memory.total_gb:.1f} GB {system.memory.type} @ "
                f"{system.memory.speed_mhz or '—'} MHz",
            ),
            ("Storage", drive_summary),
            ("OS", f"{system.os_name}  ·  {system.hostname}"),
            ("BIOS", system.bios or "—"),
        ]
        if not self._inventory_ready:
            self.inv_grid.set_rows(inv_pairs)
            self._inventory_ready = True
        else:
            self.inv_grid.set_rows(inv_pairs)  # updates in place if keys match

        bars = {
            "CPU": self.bar_cpu,
            "GPU": self.bar_gpu,
            "RAM": self.bar_ram,
            "Storage": self.bar_sto,
        }
        match_lines = []
        for c in report.components:
            bar = bars.get(c.category)
            if not bar:
                continue
            frac = min(1.0, c.effective_pct / 150.0)
            rank = f"  ·  #{c.rank}" if c.rank else ""
            src = "UBM" if c.source == "userbenchmark" else "est."
            bar.set(frac, f"{c.score:.1f}%{rank}  ({src})")
            if c.matched_name:
                match_lines.append(f"{c.category}: matched “{c.matched_name}”")
            else:
                match_lines.append(f"{c.category}: no CSV match — estimated")

        match_text = "  |  ".join(match_lines)
        if match_text != self._last_match_text:
            self._last_match_text = match_text
            set_text(self.match_lbl, match_text)

        method = (
            f"{report.data_source}\n"
            f"{report.weights_note}\n"
            + "\n".join(f"• {b}" for b in report.summary_bits)
        )
        if method != self._last_insight:
            self._last_insight = method
            set_text(self.insight_lbl, method)

        sig = self._plan_signature(plan)
        if sig != self._upgrade_sig:
            self._upgrade_sig = sig
            self._render_upgrades(plan)

        notes = "\n".join(plan.notes)
        if notes != self._last_notes:
            self._last_notes = notes
            set_text(self.notes_lbl, notes)

    @staticmethod
    def _plan_signature(plan: UpgradePlan) -> str:
        bits = []
        if plan.best_value:
            b = plan.best_value
            bits.append(f"best:{b.part_name}:{b.price}:{b.score_gain}")
        for cat, opts in plan.options.items():
            for o in opts:
                bits.append(f"{cat}:{o.tier}:{o.part_name}:{o.price}:{o.score}")
        return "|".join(bits)

    def _render_upgrades(self, plan: UpgradePlan) -> None:
        for w in self.upgrade_host.winfo_children():
            w.destroy()

        if plan.best_value:
            best = ctk.CTkFrame(
                self.upgrade_host,
                fg_color=T.BG_PANEL,
                corner_radius=10,
                border_width=1,
                border_color=T.CORAL,
            )
            best.grid(row=0, column=0, sticky="ew", pady=(0, 10))
            ctk.CTkLabel(
                best,
                text=f"★ Best value overall: {plan.best_value.part_name}",
                font=T.FONTS["heading"],
                text_color=T.CORAL,
                anchor="w",
            ).pack(anchor="w", padx=12, pady=(10, 2))
            ctk.CTkLabel(
                best,
                text=(
                    f"{plan.best_value.category.upper()} · ~${plan.best_value.price:.0f} · "
                    f"+{plan.best_value.score_gain:.1f}% Effective Speed  "
                    f"({plan.best_value.value_ratio:.3f}% per $)"
                ),
                font=T.FONTS["body"],
                text_color=T.TEXT,
                anchor="w",
            ).pack(anchor="w", padx=12, pady=(0, 4))
            self._amazon_button(best, plan.best_value.part_name).pack(
                anchor="w", padx=12, pady=(0, 10)
            )

        row_i = 1
        for category in ("cpu", "gpu", "ram", "storage"):
            opts = plan.options.get(category) or []
            sec = ctk.CTkFrame(self.upgrade_host, fg_color=T.BG_PANEL, corner_radius=10)
            sec.grid(row=row_i, column=0, sticky="ew", pady=6)
            sec.grid_columnconfigure((0, 1, 2), weight=1)
            ctk.CTkLabel(
                sec,
                text=f"{category.upper()} upgrades",
                font=T.FONTS["heading"],
                text_color=T.SAND,
                anchor="w",
            ).grid(row=0, column=0, columnspan=3, sticky="w", padx=12, pady=(10, 6))

            if not opts:
                ctk.CTkLabel(
                    sec,
                    text="No clear upgrade found in the UserBenchmark dataset.",
                    font=T.FONTS["small"],
                    text_color=T.TEXT_MUTED,
                ).grid(row=1, column=0, sticky="w", padx=12, pady=(0, 10))
            else:
                tier_color = {"cheap": T.TEAL, "average": T.INFO, "expensive": T.CORAL}
                for col, opt in enumerate(opts):
                    card = ctk.CTkFrame(
                        sec,
                        fg_color=T.BG_CARD,
                        corner_radius=8,
                        border_width=1,
                        border_color=T.BORDER,
                    )
                    card.grid(row=1, column=col, sticky="nsew", padx=8, pady=(0, 12))
                    ctk.CTkLabel(
                        card,
                        text=opt.tier.upper(),
                        font=T.FONTS["small"],
                        text_color=tier_color.get(opt.tier, T.TEXT_MUTED),
                    ).pack(anchor="w", padx=10, pady=(10, 0))
                    ctk.CTkLabel(
                        card,
                        text=opt.part_name,
                        font=T.FONTS["body"],
                        text_color=T.TEXT,
                        wraplength=240,
                        justify="left",
                        anchor="w",
                    ).pack(anchor="w", padx=10, pady=(4, 4))
                    rank = f"  ·  #{opt.rank}" if opt.rank else ""
                    ctk.CTkLabel(
                        card,
                        text=f"~${opt.price:.0f}  ·  +{opt.score_gain:.1f}%{rank}",
                        font=T.FONTS["stat"],
                        text_color=tier_color.get(opt.tier, T.CORAL),
                    ).pack(anchor="w", padx=10, pady=(0, 2))
                    ctk.CTkLabel(
                        card,
                        text=f"UBM {opt.score:.1f}% Effective Speed\n{opt.reason}",
                        font=T.FONTS["small"],
                        text_color=T.TEXT_MUTED,
                        wraplength=240,
                        justify="left",
                        anchor="w",
                    ).pack(anchor="w", padx=10, pady=(0, 4))
                    self._amazon_button(card, opt.part_name).pack(
                        anchor="w", padx=10, pady=(0, 10)
                    )
            row_i += 1

    def _amazon_button(self, parent, part_name: str) -> ctk.CTkButton:
        url = amazon_search_url(part_name)

        def open_link(u=url) -> None:
            webbrowser.open(u)

        return ctk.CTkButton(
            parent,
            text="View on Amazon",
            width=130,
            height=26,
            fg_color="#ff9900",
            text_color="#111111",
            hover_color="#e68a00",
            command=open_link,
        )
