"""Storage tab — CrystalDiskMark-style benchmarks."""

from __future__ import annotations

import threading
from tkinter import messagebox

import customtkinter as ctk

from sandcrab import theme as T
from sandcrab.benchmarks.disk_benchmark import BenchmarkProgress, BenchmarkResult, DiskBenchmark
from sandcrab.collectors.storage import DriveInfo, StorageCollector
from sandcrab.ui.widgets import Card, ScrollableTab


class StorageTab(ScrollableTab):
    def __init__(self, master, collector: StorageCollector, on_bench=None, on_refresh=None, **kwargs):
        super().__init__(master, **kwargs)
        self.collector = collector
        self._on_bench = on_bench
        self._on_refresh = on_refresh
        self._drives: list[DriveInfo] = []
        self._bench: DiskBenchmark | None = None
        self._running = False
        self._drive_text = ""
        self._menu_labels: tuple[str, ...] = ()
        self._result_labels: dict[str, dict[str, ctk.CTkLabel]] = {}
        self._build()

    def _build(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 8))
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header, text="Storage Benchmark", font=T.FONTS["title"], text_color=T.TEXT, anchor="w"
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            header,
            text="CrystalDiskMark-style sequential & random tests (SandCrab engine)",
            font=T.FONTS["body"],
            text_color=T.TEXT_MUTED,
            anchor="w",
        ).grid(row=1, column=0, sticky="w")

        # Drive inventory
        inv = Card(self, "Detected Drives")
        inv.grid(row=1, column=0, sticky="ew", padx=16, pady=8)
        self.drive_list = ctk.CTkTextbox(
            inv, height=110, font=T.FONTS["mono_sm"], fg_color=T.BG_PANEL, text_color=T.TEXT
        )
        self.drive_list.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 12))
        self.drive_list.insert("1.0", "Loading drives…")

        # Controls
        ctrl = Card(self, "Test Configuration")
        ctrl.grid(row=2, column=0, sticky="ew", padx=16, pady=8)
        row = ctk.CTkFrame(ctrl, fg_color="transparent")
        row.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 12))
        row.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(row, text="Drive", font=T.FONTS["small"], text_color=T.TEXT_MUTED).grid(
            row=0, column=0, sticky="w", padx=(0, 8)
        )
        self.drive_var = ctk.StringVar(value="")
        self.drive_menu = ctk.CTkOptionMenu(
            row,
            variable=self.drive_var,
            values=["—"],
            fg_color=T.BG_HOVER,
            button_color=T.CORAL_DIM,
            button_hover_color=T.CORAL,
            width=280,
        )
        self.drive_menu.grid(row=0, column=1, sticky="w", pady=4)

        ctk.CTkLabel(row, text="Test size", font=T.FONTS["small"], text_color=T.TEXT_MUTED).grid(
            row=1, column=0, sticky="w", padx=(0, 8), pady=4
        )
        self.size_var = ctk.StringVar(value="1 GiB")
        self.size_menu = ctk.CTkOptionMenu(
            row,
            variable=self.size_var,
            values=["64 MiB", "256 MiB", "512 MiB", "1 GiB", "2 GiB", "4 GiB"],
            fg_color=T.BG_HOVER,
            button_color=T.CORAL_DIM,
            button_hover_color=T.CORAL,
            width=140,
        )
        self.size_menu.grid(row=1, column=1, sticky="w", pady=4)

        btns = ctk.CTkFrame(row, fg_color="transparent")
        btns.grid(row=2, column=0, columnspan=2, sticky="w", pady=(10, 0))
        self.start_btn = ctk.CTkButton(
            btns,
            text="Start Benchmark",
            fg_color=T.CORAL,
            hover_color=T.CORAL_DIM,
            command=self._start,
            width=150,
        )
        self.start_btn.pack(side="left", padx=(0, 8))
        self.cancel_btn = ctk.CTkButton(
            btns,
            text="Cancel",
            fg_color=T.BG_HOVER,
            hover_color=T.BORDER,
            command=self._cancel,
            width=100,
            state="disabled",
        )
        self.cancel_btn.pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            btns,
            text="Refresh Drives",
            fg_color=T.BG_HOVER,
            hover_color=T.BORDER,
            command=self._request_refresh,
            width=120,
        ).pack(side="left")

        self.progress = ctk.CTkProgressBar(
            ctrl, height=14, progress_color=T.TEAL, fg_color=T.BG_HOVER
        )
        self.progress.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 4))
        self.progress.set(0)
        self.status_lbl = ctk.CTkLabel(
            ctrl, text="Idle", font=T.FONTS["small"], text_color=T.TEXT_MUTED, anchor="w"
        )
        self.status_lbl.grid(row=3, column=0, sticky="ew", padx=12, pady=(0, 12))

        # Results matrix
        res = Card(self, "Results (MB/s)")
        res.grid(row=3, column=0, sticky="ew", padx=16, pady=8)
        grid = ctk.CTkFrame(res, fg_color="transparent")
        grid.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 12))
        headers = ["Test", "Read", "Write", "Read IOPS", "Write IOPS"]
        for c, h in enumerate(headers):
            ctk.CTkLabel(
                grid, text=h, font=T.FONTS["small"], text_color=T.SAND, anchor="w"
            ).grid(row=0, column=c, sticky="ew", padx=8, pady=6)
            grid.grid_columnconfigure(c, weight=1)

        tests = ["SEQ1M Q8T1", "SEQ1M Q1T1", "RND4K Q32T1", "RND4K Q1T1"]
        for r, name in enumerate(tests, start=1):
            ctk.CTkLabel(
                grid, text=name, font=T.FONTS["mono_sm"], text_color=T.TEXT, anchor="w"
            ).grid(row=r, column=0, sticky="w", padx=8, pady=8)
            cells = {}
            for c, key in enumerate(["read", "write", "r_iops", "w_iops"], start=1):
                lbl = ctk.CTkLabel(
                    grid, text="—", font=T.FONTS["stat"], text_color=T.CORAL, anchor="w"
                )
                lbl.grid(row=r, column=c, sticky="w", padx=8, pady=8)
                cells[key] = lbl
            self._result_labels[name] = cells

        note = ctk.CTkLabel(
            self,
            text=(
                "Note: Results use unbuffered overlapped I/O, so queue depth is real outstanding commands. "
                "If that open fails, SandCrab falls back to its Python I/O engine. "
                "Numbers will not match CrystalDiskMark bit-for-bit. Use the same profile "
                "for relative comparisons. Large test sizes are more accurate. Avoid running on nearly-full drives."
            ),
            font=T.FONTS["small"],
            text_color=T.TEXT_MUTED,
            wraplength=900,
            justify="left",
            anchor="w",
        )
        note.grid(row=4, column=0, sticky="ew", padx=20, pady=(4, 20))

    def _request_refresh(self) -> None:
        if self._on_refresh:
            self.status_lbl.configure(text="Refreshing drives…")
            self._on_refresh()
        else:
            self.set_drives(self.collector.list_drives(force_meta=True))

    def set_drives(self, drives: list[DriveInfo]) -> None:
        self._drives = list(drives)
        lines = []
        labels = []
        for d in self._drives:
            lines.append(
                f"{d.label}:  {d.model}  |  {d.media_type}  |  {d.fstype}  |  "
                f"{d.total_gb:.0f} GB ({d.percent_used:.0f}% used)  |  free {d.free_gb:.1f} GB"
            )
            labels.append(f"{d.label}: {d.mountpoint} — {d.model}")
        text = "\n".join(lines) if lines else "No drives found."
        if text != self._drive_text:
            self._drive_text = text
            self.drive_list.delete("1.0", "end")
            self.drive_list.insert("1.0", text)
        menu_key = tuple(labels)
        if menu_key != self._menu_labels:
            self._menu_labels = menu_key
            if labels:
                current = self.drive_var.get()
                self.drive_menu.configure(values=labels)
                if current not in labels:
                    self.drive_var.set(labels[0])
            else:
                self.drive_menu.configure(values=["—"])
                self.drive_var.set("—")
        if not self._running and str(self.status_lbl.cget("text")).startswith("Refreshing"):
            self.status_lbl.configure(text="Idle")

    def _size_mb(self) -> int:
        mapping = {
            "64 MiB": 64,
            "256 MiB": 256,
            "512 MiB": 512,
            "1 GiB": 1024,
            "2 GiB": 2048,
            "4 GiB": 4096,
        }
        return mapping.get(self.size_var.get(), 1024)

    def _selected_mount(self) -> str | None:
        val = self.drive_var.get()
        if not val or val == "—":
            return None
        # "C: C:\ — model"
        letter = val.split(":")[0].strip()
        for d in self._drives:
            if d.label.upper() == letter.upper():
                return d.mountpoint
        return None

    def _start(self) -> None:
        if self._running:
            return
        mount = self._selected_mount()
        if not mount:
            messagebox.showwarning("SandCrab", "Select a drive to benchmark.")
            return
        if not messagebox.askyesno(
            "SandCrab Benchmark",
            f"Run disk benchmark on {mount}?\n\n"
            f"Test size: {self.size_var.get()}\n"
            "This creates a temporary file, measures read/write, then deletes it.\n"
            "Close other disk-heavy apps for best results.",
        ):
            return

        for cells in self._result_labels.values():
            for lbl in cells.values():
                lbl.configure(text="…")

        self._running = True
        if self._on_bench:
            self._on_bench(True)
        self.start_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        self.progress.set(0)

        size_mb = self._size_mb()

        def on_progress(p: BenchmarkProgress) -> None:
            self.after(0, lambda: self._ui_progress(p))

        def worker() -> None:
            bench = DiskBenchmark(mount, test_size_mb=size_mb, on_progress=on_progress)
            self._bench = bench
            try:
                result = bench.run()
            except Exception as exc:
                result = BenchmarkResult(drive=mount, test_size_mb=size_mb)
                result.tests = []
                self.after(0, lambda: self.status_lbl.configure(text=f"Error: {exc}"))
            self.after(0, lambda: self._ui_done(result))

        threading.Thread(target=worker, daemon=True).start()

    def _cancel(self) -> None:
        if self._bench:
            self._bench.cancel()
        self.status_lbl.configure(text="Cancelling…")

    def _ui_progress(self, p: BenchmarkProgress) -> None:
        self.progress.set(p.percent / 100.0)
        msg = p.message
        if p.current_mb_s is not None:
            msg += f"  ({p.current_mb_s:.0f} MB/s)"
        self.status_lbl.configure(text=msg)

    def _ui_done(self, result: BenchmarkResult) -> None:
        self._running = False
        self._bench = None
        if self._on_bench:
            self._on_bench(False)
        self.start_btn.configure(state="normal")
        self.cancel_btn.configure(state="disabled")
        self.progress.set(1.0 if not result.cancelled else self.progress.get())

        for t in result.tests:
            cells = self._result_labels.get(t.name)
            if not cells:
                continue
            if not t.ok:
                cells["read"].configure(text="err")
                cells["write"].configure(text="err")
                continue
            cells["read"].configure(text=f"{t.read_mb_s:.1f}")
            cells["write"].configure(text=f"{t.write_mb_s:.1f}")
            cells["r_iops"].configure(text=f"{t.read_iops:.0f}" if t.read_iops else "—")
            cells["w_iops"].configure(text=f"{t.write_iops:.0f}" if t.write_iops else "—")

        ok_tests = [t for t in result.tests if t.ok and t.name in self._result_labels]
        if result.cancelled:
            self.status_lbl.configure(text="Benchmark cancelled.")
        elif not ok_tests:
            err = next((t.error for t in result.tests if t.error), "Benchmark failed.")
            self.status_lbl.configure(text=err)
            for cells in self._result_labels.values():
                for lbl in cells.values():
                    if lbl.cget("text") == "…":
                        lbl.configure(text="—")
        else:
            self.status_lbl.configure(
                text=f"Done in {result.duration_s:.1f}s on {result.drive}"
            )

    def update_live(self) -> None:
        """Optional periodic refresh of free space — only when idle."""
        if not self._running:
            pass
