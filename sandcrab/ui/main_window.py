"""Main SandCrab application window — adaptive, low-overhead sensor polling."""

from __future__ import annotations

import logging
import queue
import threading
import time
import traceback
from typing import Any

import customtkinter as ctk

from sandcrab import __app_name__, __version__, theme as T
from sandcrab.collectors import hardware_monitor as lhm
from sandcrab.collectors.cpu import CPUCollector
from sandcrab.collectors.gpu import GPUCollector
from sandcrab.collectors.storage import StorageCollector
from sandcrab.collectors.system import SystemCollector
from sandcrab.ui.benchmark_tab import BenchmarkTab
from sandcrab.ui.cpu_tab import CPUTab
from sandcrab.ui.gpu_tab import GPUTab
from sandcrab.ui.storage_tab import StorageTab
from sandcrab.ui.summary_tab import SummaryTab

logger = logging.getLogger(__name__)

# Poll cadence by focus (ms). Active hardware tabs refresh more often.
# CPU is slightly slower because LibreHardwareMonitor/PawnIO MSR walks are heavy.
POLL_MS = {
    "CPU": 2500,
    "GPU": 2000,
    "Storage": 8000,
    "Summary": 8000,
    "Benchmark": 10000,
}
DEFAULT_POLL_MS = 3000
UI_PUMP_MS = 100  # how often UI checks for finished sensor work


class SandCrabApp(ctk.CTk):
    def __init__(self) -> None:
        T.apply_theme()
        super().__init__()
        self.title(f"{__app_name__}  ·  PC Diagnostics v{__version__}")
        self.geometry("1100x760")
        self.minsize(960, 640)
        self.configure(fg_color=T.BG_DARK)

        self.cpu_c = CPUCollector()
        self.gpu_c = GPUCollector()
        self.storage_c = StorageCollector()
        self.system_c = SystemCollector()

        self._poll_count = 0
        self._busy = False
        self._latest: dict[str, Any] = {}
        self._last_status = ""
        self._benchmark_dirty = True
        self._force_benchmark = False
        self._last_benchmark_mono = 0.0
        self._next_poll_mono = 0.0
        self._job_q: queue.Queue = queue.Queue(maxsize=2)
        self._result_q: queue.Queue = queue.Queue()
        self._stop = threading.Event()

        self._build_chrome()
        self._build_tabs()

        self._worker = threading.Thread(
            target=self._worker_loop, name="sandcrab-sensors", daemon=True
        )
        self._worker.start()
        # Warm static identity + LHM off the UI thread (was blocking first paint ~3s+)
        self.after(50, self._start_background_warmup)
        self.after(UI_PUMP_MS, self._ui_pump)
        # Background UBM CSV refresh if files are missing or older than 7 days
        self.after(800, self._start_ubm_auto_refresh)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _start_background_warmup(self) -> None:
        def work() -> None:
            try:
                self.cpu_c.get_static()
                self.gpu_c._build_base()
                self.storage_c.list_drives()
                self.system_c.sample()
                # Open LHM once so first CPU-tab poll is not a cold Open()+walk
                if lhm.is_available():
                    lhm.snapshot(max_age_s=0, include={"cpu", "gpu", "memory"})
            except Exception:
                logger.exception("startup sensor warm-up failed")
            if not self._stop.is_set():
                self._next_poll_mono = 0.0

        threading.Thread(target=work, name="sandcrab-warmup", daemon=True).start()

    def _start_ubm_auto_refresh(self) -> None:
        """Refresh UserBenchmark CSVs in the background when stale/missing."""
        from sandcrab.scoring.ubm_db import DEFAULT_MAX_AGE_DAYS

        def work() -> None:
            try:
                db = self.benchmark_tab.scorer.db
                result = db.ensure_fresh(max_age_days=DEFAULT_MAX_AGE_DAYS, force=False)
                if not self._stop.is_set():
                    self._result_q.put(({"_ubm_refresh": result}, None))
            except Exception as exc:
                logger.warning("UBM auto-refresh failed: %s", exc)
                if not self._stop.is_set():
                    self._result_q.put(
                        (
                            {
                                "_ubm_refresh": {
                                    "action": "failed",
                                    "reason": str(exc),
                                    "status": {},
                                }
                            },
                            None,
                        )
                    )

        threading.Thread(target=work, name="sandcrab-ubm-refresh", daemon=True).start()

    def _handle_ubm_refresh(self, result: dict[str, Any]) -> None:
        action = result.get("action")
        reason = result.get("reason") or ""
        if action == "skipped":
            logger.info("UBM data: %s", reason)
            return
        if action == "downloaded":
            # Advisor shares the same db instance; mark benchmark to rescore with new ranks
            self._benchmark_dirty = True
            self._last_benchmark_mono = 0.0
            counts = result.get("counts") or {}
            msg = (
                f"UBM parts DB updated  ·  "
                f"CPU {counts.get('CPU', '?')}  GPU {counts.get('GPU', '?')}  "
                f"SSD {counts.get('SSD', '?')}"
            )
            if self._last_status != msg:
                # Brief non-destructive status pulse; next poll overwrites
                self._last_status = msg
                self.status.configure(text=msg)
            logger.info("UBM data refreshed: %s | %s", reason, counts)
            return
        if action == "failed":
            logger.warning("UBM refresh failed: %s | %s", reason, result.get("status"))

    def _on_close(self) -> None:
        self._stop.set()
        try:
            self._job_q.put_nowait(None)
        except Exception:
            pass
        self.destroy()

    def _build_chrome(self) -> None:
        top = ctk.CTkFrame(self, fg_color=T.BG_PANEL, height=56, corner_radius=0)
        top.pack(fill="x", side="top")
        top.pack_propagate(False)

        brand = ctk.CTkFrame(top, fg_color="transparent")
        brand.pack(side="left", padx=16, pady=8)
        ctk.CTkLabel(
            brand,
            text="🦀 SandCrab",
            font=T.FONTS["title"],
            text_color=T.CORAL,
        ).pack(side="left")
        ctk.CTkLabel(
            brand,
            text="PC Specs · Temps · Benchmarks · Upgrades",
            font=T.FONTS["small"],
            text_color=T.TEXT_MUTED,
        ).pack(side="left", padx=(12, 0))

        self.status = ctk.CTkLabel(
            top, text="Starting…", font=T.FONTS["small"], text_color=T.TEXT_MUTED
        )
        self.status.pack(side="right", padx=16)

    def _build_tabs(self) -> None:
        self.tabview = ctk.CTkTabview(
            self,
            fg_color=T.BG_DARK,
            segmented_button_fg_color=T.BG_PANEL,
            segmented_button_selected_color=T.CORAL,
            segmented_button_selected_hover_color=T.CORAL_DIM,
            segmented_button_unselected_color=T.BG_PANEL,
            segmented_button_unselected_hover_color=T.BG_HOVER,
            text_color=T.TEXT,
            corner_radius=12,
            command=self._on_tab_changed,
        )
        self.tabview.pack(fill="both", expand=True, padx=12, pady=(8, 12))

        for name in ("Summary", "CPU", "GPU", "Storage", "Benchmark"):
            self.tabview.add(name)

        sum_host = self.tabview.tab("Summary")
        cpu_host = self.tabview.tab("CPU")
        gpu_host = self.tabview.tab("GPU")
        sto_host = self.tabview.tab("Storage")
        ben_host = self.tabview.tab("Benchmark")
        for host in (sum_host, cpu_host, gpu_host, sto_host, ben_host):
            host.grid_columnconfigure(0, weight=1)
            host.grid_rowconfigure(0, weight=1)
            host.configure(fg_color=T.BG_DARK)

        self.summary_tab = SummaryTab(sum_host)
        self.summary_tab.grid(row=0, column=0, sticky="nsew")
        self.cpu_tab = CPUTab(cpu_host, self.cpu_c)
        self.cpu_tab.grid(row=0, column=0, sticky="nsew")
        self.gpu_tab = GPUTab(gpu_host, self.gpu_c)
        self.gpu_tab.grid(row=0, column=0, sticky="nsew")
        self.storage_tab = StorageTab(sto_host, self.storage_c)
        self.storage_tab.grid(row=0, column=0, sticky="nsew")
        self.benchmark_tab = BenchmarkTab(ben_host)
        self.benchmark_tab.grid(row=0, column=0, sticky="nsew")
        self.benchmark_tab.set_recalc_callback(self._force_benchmark_refresh)

        # Open on Summary (first tab)
        try:
            self.tabview.set("Summary")
        except Exception:
            pass

    def _active_tab(self) -> str:
        try:
            return self.tabview.get() or "Summary"
        except Exception:
            return "Summary"

    def _poll_ms(self) -> int:
        return POLL_MS.get(self._active_tab(), DEFAULT_POLL_MS)

    def _on_tab_changed(self) -> None:
        # Pull fresh data soon after switching tabs
        self._next_poll_mono = 0.0

    def _force_benchmark_refresh(self) -> None:
        self._force_benchmark = True
        self._benchmark_dirty = True
        self._next_poll_mono = 0.0

    def _ui_pump(self) -> None:
        """Main-thread pump: apply finished work + schedule new sensor jobs."""
        if self._stop.is_set():
            return

        # Drain completed sensor jobs (thread-safe queue → UI apply on main thread)
        try:
            while True:
                data, err = self._result_q.get_nowait()
                self._apply(data, err)
        except queue.Empty:
            pass

        now = time.monotonic()
        if not self._busy and now >= self._next_poll_mono:
            self._submit_job()

        self.after(UI_PUMP_MS, self._ui_pump)

    def _submit_job(self) -> None:
        tab = self._active_tab()
        force = self._force_benchmark
        self._force_benchmark = False
        job = {"tab": tab, "force_benchmark": force, "poll_count": self._poll_count}
        try:
            # Keep queue short — discard backlog
            while self._job_q.qsize() > 0:
                try:
                    self._job_q.get_nowait()
                except queue.Empty:
                    break
            self._busy = True
            self._job_q.put_nowait(job)
        except queue.Full:
            self._busy = False
            self._next_poll_mono = time.monotonic() + self._poll_ms() / 1000.0

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                job = self._job_q.get(timeout=0.5)
            except queue.Empty:
                continue
            if job is None:
                break
            data: dict[str, Any] = {}
            err = None
            t0 = time.perf_counter()
            try:
                data = self._collect(job)
            except Exception as exc:
                err = f"{exc}\n{traceback.format_exc()}"
                logger.exception("sensor poll failed")
            data["_elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
            data["_job"] = job
            self._result_q.put((data, err))

    def _collect(self, job: dict[str, Any]) -> dict[str, Any]:
        tab = job.get("tab") or "Summary"
        force = bool(job.get("force_benchmark"))
        poll_count = int(job.get("poll_count") or 0)
        data: dict[str, Any] = {}

        if tab == "CPU":
            snap = lhm.snapshot(include={"cpu", "memory"})
            data["cpu"] = self.cpu_c.sample(snap=snap, include_sensors=True, light=False)
            data["gpu"] = self.gpu_c.sample(light=True, include_sensors=False)
        elif tab == "GPU":
            snap = lhm.snapshot(include={"gpu"})
            data["gpu"] = self.gpu_c.sample(snap=snap, include_sensors=True, light=False)
            data["cpu"] = self.cpu_c.sample(include_sensors=False, light=True)
        elif tab == "Storage":
            data["cpu"] = self.cpu_c.sample(include_sensors=False, light=True)
            data["gpu"] = self.gpu_c.sample(light=True, include_sensors=False)
            if force or poll_count % 2 == 0:
                data["drives"] = self.storage_c.list_drives()
        elif tab == "Summary":
            data["cpu"] = self.cpu_c.sample(include_sensors=False, light=True)
            data["gpu"] = self.gpu_c.sample(light=True, include_sensors=False)
            data["system"] = self.system_c.sample()
            data["drives"] = self.storage_c.list_drives()
        elif tab == "Benchmark":
            # Scoring uses static identity + UBM CSVs — skip full LHM walks here.
            data["cpu"] = self.cpu_c.sample(include_sensors=False, light=True)
            data["gpu"] = self.gpu_c.sample(light=True, include_sensors=False)
            data["system"] = self.system_c.sample()
            data["drives"] = self.storage_c.list_drives()
        else:
            data["cpu"] = self.cpu_c.sample(include_sensors=False, light=True)
            data["gpu"] = self.gpu_c.sample(light=True, include_sensors=False)

        if "system" not in self._latest and "system" not in data:
            data["system"] = self.system_c.sample()
        if "drives" not in self._latest and "drives" not in data:
            data["drives"] = self.storage_c.list_drives()

        return data

    def _apply(self, data: dict[str, Any], err: str | None) -> None:
        try:
            if "_ubm_refresh" in data:
                self._handle_ubm_refresh(data["_ubm_refresh"])
                return

            if err:
                if self._last_status != "Sensor error — see console":
                    self._last_status = "Sensor error — see console"
                    self.status.configure(text=self._last_status)
                logger.error(err)

            job = data.get("_job") or {}
            tab = job.get("tab") or self._active_tab()

            if "cpu" in data:
                self._latest["cpu"] = data["cpu"]
                if tab == "CPU" or not self.cpu_tab._static_ready:
                    self.cpu_tab.update(data["cpu"])
            if "gpu" in data:
                self._latest["gpu"] = data["gpu"]
                if tab == "GPU" or not self.gpu_tab._static_ready:
                    self.gpu_tab.update(data["gpu"])
            if "system" in data:
                self._latest["system"] = data["system"]
            if "drives" in data:
                self._latest["drives"] = data["drives"]

            self._poll_count += 1

            now = time.monotonic()
            force = bool(job.get("force_benchmark"))
            have = all(k in self._latest for k in ("cpu", "gpu", "system", "drives"))

            # Summary tab — lightweight overview refresh
            if have and (tab == "Summary" or not self.summary_tab._ready):
                self.summary_tab.refresh(
                    self._latest["cpu"],
                    self._latest["gpu"],
                    self._latest["system"],
                    self._latest["drives"],
                )

            # Benchmark tab — scoring / upgrades (throttled unless forced)
            run_benchmark = force or tab == "Benchmark"
            if run_benchmark and not force and self.benchmark_tab._last_report is not None:
                if (now - self._last_benchmark_mono) < 15.0:
                    run_benchmark = False
            if run_benchmark and have:
                self.benchmark_tab.refresh(
                    self._latest["cpu"],
                    self._latest["gpu"],
                    self._latest["system"],
                    self._latest["drives"],
                )
                self._last_benchmark_mono = now
                self._benchmark_dirty = False

            cpu = self._latest.get("cpu")
            gpu = self._latest.get("gpu")
            elapsed = data.get("_elapsed_ms")
            if cpu and gpu:
                ct = cpu.package_temp_c
                gt = gpu.temp_c
                gl = gpu.load_pct if gpu.load_pct is not None else 0
                status = (
                    f"CPU {cpu.overall_load_pct:.0f}%  "
                    f"{ct if ct is not None else '—'}°C  ·  "
                    f"GPU {gl:.0f}%  {gt if gt is not None else '—'}°C"
                )
                if isinstance(elapsed, (int, float)) and elapsed > 0:
                    status += f"  ·  poll {elapsed:.0f}ms"
            else:
                status = "Live"
            if status != self._last_status:
                self._last_status = status
                self.status.configure(text=status)
        finally:
            self._busy = False
            self._next_poll_mono = time.monotonic() + self._poll_ms() / 1000.0
