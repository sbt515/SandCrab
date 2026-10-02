"""Main SandCrab window.

One collector thread owns WMI, NVML, and LibreHardwareMonitor. The UI thread
only builds widgets and applies finished snapshots. Tabs other than Summary
are created the first time they are opened.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
import traceback
from typing import Any

import customtkinter as ctk
from tkinter import messagebox

from sandcrab import __app_name__, __version__, theme as T
from sandcrab.collectors import hardware_monitor as lhm
from sandcrab.collectors.cpu import CPUCollector
from sandcrab.collectors.gpu import GPUCollector, GPUInfo
from sandcrab.collectors.storage import StorageCollector
from sandcrab.collectors.system import SystemCollector
from sandcrab.scoring.scorer import SystemScorer
from sandcrab.scoring.ubm_links import build_pcbuilder_url, fetch_virtual_benchmarks
from sandcrab.scoring.upgrades import UpgradeAdvisor
from sandcrab.ui.benchmark_tab import BenchmarkTab, part_from_component, score_inputs
from sandcrab.ui.cpu_tab import CPUTab
from sandcrab.ui.gpu_tab import GPUTab
from sandcrab.ui.storage_tab import StorageTab
from sandcrab.ui.summary_tab import SummaryTab

logger = logging.getLogger(__name__)

UI_PUMP_MS = 100
FAST_S = 0.5
LHM_FOCUS_S = 2.0
LHM_IDLE_S = 5.0
GPU_IDLE_S = 5.0
DISK_S = 30.0
SLOW_POLL_MS = 150.0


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

        self._lock = threading.Lock()
        self._tab_name = "Summary"
        self._pause_sensors = False
        self._reset_cpu = False
        self._reset_gpu = False
        self._force_disk = False
        self._force_score = False
        self._want_score = False
        self._reload_db = False
        self._ubm_note: dict[str, Any] | None = None

        self._cache: dict[str, Any] = {}
        self._latest: dict[str, Any] = {}
        self._identity_ready = False
        self._disk_meta_ready = False
        self._scorer: SystemScorer | None = None
        self._advisor: UpgradeAdvisor | None = None
        self._scored = False
        self._score_dirty = True
        self._vbench: dict[str, float] | None = None
        self._vbench_url = ""
        self._vbench_started = False
        self._pending_benchmark: tuple | None = None

        self._last_fast = 0.0
        self._last_gpu = 0.0
        self._last_disk = 0.0
        self._last_lhm_cpu = 0.0
        self._last_lhm_gpu = 0.0
        self._last_status = ""

        self._result_q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._wake = threading.Event()

        self.summary_tab: SummaryTab | None = None
        self.cpu_tab: CPUTab | None = None
        self.gpu_tab: GPUTab | None = None
        self.storage_tab: StorageTab | None = None
        self.benchmark_tab: BenchmarkTab | None = None

        self._build_chrome()
        self._build_tabs()
        self.after(1, self._start_collector)
        self.after(UI_PUMP_MS, self._ui_pump)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        # Map the shell before any WMI / LHM / CSV work.
        self.update()
        self.deiconify()

    def _start_collector(self) -> None:
        threading.Thread(target=self._collector_loop, name="sandcrab-collector", daemon=True).start()

    def _on_close(self) -> None:
        self._stop.set()
        self._wake.set()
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
            host = self.tabview.tab(name)
            host.grid_columnconfigure(0, weight=1)
            host.grid_rowconfigure(0, weight=1)
            host.configure(fg_color=T.BG_DARK)

        self.summary_tab = SummaryTab(self.tabview.tab("Summary"))
        self.summary_tab.grid(row=0, column=0, sticky="nsew")
        self.summary_tab.set_wheel_enabled(True)
        try:
            self.tabview.set("Summary")
        except Exception:
            pass

    def _ensure_tab(self, name: str) -> None:
        if name == "CPU" and self.cpu_tab is None:
            self.cpu_tab = CPUTab(
                self.tabview.tab("CPU"), self.cpu_c, on_reset=self._request_cpu_reset
            )
            self.cpu_tab.grid(row=0, column=0, sticky="nsew")
            if self._latest.get("cpu"):
                self.cpu_tab.update(self._latest["cpu"])
        elif name == "GPU" and self.gpu_tab is None:
            self.gpu_tab = GPUTab(
                self.tabview.tab("GPU"), self.gpu_c, on_reset=self._request_gpu_reset
            )
            self.gpu_tab.grid(row=0, column=0, sticky="nsew")
            if self._latest.get("gpu"):
                self.gpu_tab.update(self._latest["gpu"])
        elif name == "Storage" and self.storage_tab is None:
            self.storage_tab = StorageTab(
                self.tabview.tab("Storage"),
                self.storage_c,
                on_bench=self._set_bench_active,
                on_refresh=self._request_drive_refresh,
            )
            self.storage_tab.grid(row=0, column=0, sticky="nsew")
            if self._latest.get("drives"):
                self.storage_tab.set_drives(self._latest["drives"])
        elif name == "Benchmark" and self.benchmark_tab is None:
            self.benchmark_tab = BenchmarkTab(self.tabview.tab("Benchmark"))
            self.benchmark_tab.grid(row=0, column=0, sticky="nsew")
            self.benchmark_tab.set_recalc_callback(self._request_rescore)
            self.benchmark_tab.set_update_callback(self._request_ubm_refresh)
            if self._pending_benchmark:
                self.benchmark_tab.show_report(*self._pending_benchmark)
        self._set_wheel(name)

    def _set_wheel(self, name: str) -> None:
        widgets = {
            "Summary": self.summary_tab,
            "CPU": self.cpu_tab,
            "GPU": self.gpu_tab,
            "Storage": self.storage_tab,
            "Benchmark": self.benchmark_tab,
        }
        for tab_name, widget in widgets.items():
            if widget is not None:
                widget.set_wheel_enabled(tab_name == name)

    def _active_tab(self) -> str:
        try:
            return self.tabview.get() or "Summary"
        except Exception:
            return "Summary"

    def _on_tab_changed(self) -> None:
        name = self._active_tab()
        with self._lock:
            self._tab_name = name
            if name == "Benchmark":
                self._want_score = True
        self._ensure_tab(name)
        self._wake.set()

    def _request_cpu_reset(self) -> None:
        with self._lock:
            self._reset_cpu = True
        self._wake.set()

    def _request_gpu_reset(self) -> None:
        with self._lock:
            self._reset_gpu = True
        self._wake.set()

    def _request_drive_refresh(self) -> None:
        with self._lock:
            self._force_disk = True
        self._wake.set()

    def _request_rescore(self) -> None:
        with self._lock:
            self._want_score = True
            self._force_score = True
            self._score_dirty = True
        self._wake.set()

    def _set_bench_active(self, active: bool) -> None:
        with self._lock:
            self._pause_sensors = bool(active)
        self._wake.set()

    def _request_ubm_refresh(self) -> None:
        if self._scorer is None:
            messagebox.showinfo("UserBenchmark data", "Parts database is still loading.")
            return
        threading.Thread(
            target=self._download_ubm, kwargs={"force": True}, name="sandcrab-ubm", daemon=True
        ).start()
        messagebox.showinfo(
            "UserBenchmark data",
            "Downloading official CSVs in the background…\n"
            "(App also auto-refreshes if files are older than 7 days.)",
        )

    def _ui_pump(self) -> None:
        if self._stop.is_set():
            return
        try:
            while True:
                data, err = self._result_q.get_nowait()
                self._apply(data, err)
        except queue.Empty:
            pass
        self.after(UI_PUMP_MS, self._ui_pump)

    def _post(self, data: dict[str, Any], err: str | None = None) -> None:
        if self._stop.is_set():
            return
        self._result_q.put((data, err))

    def _remember(self, cpu=None, gpu=None, system=None, drives=None) -> None:
        if cpu is not None:
            self._cache["cpu"] = cpu
        if gpu is not None:
            self._cache["gpu"] = gpu
        if system is not None:
            self._cache["system"] = system
        if drives is not None:
            self._cache["drives"] = drives

    def _collector_loop(self) -> None:
        try:
            self._publish_fast()
            self._publish_identity()
            self._publish_lhm()
            self._load_score_db()
        except Exception:
            logger.exception("startup collection failed")
            self._post({}, f"startup failed\n{traceback.format_exc()}")
        while not self._stop.is_set():
            with self._lock:
                paused = self._pause_sensors
            if paused:
                # Disk benchmark owns the disk and the GIL. Do not touch LHM or NVML.
                self._wake.wait(0.25)
                self._wake.clear()
                continue
            self._wake.clear()
            t0 = time.perf_counter()
            data: dict[str, Any] = {}
            err = None
            try:
                data = self._poll_once()
            except Exception:
                err = traceback.format_exc()
                logger.exception("sensor poll failed")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if elapsed_ms > SLOW_POLL_MS:
                logger.info("slow poll %.0f ms tab=%s", elapsed_ms, self._tab_name)
            if data or err:
                data["_elapsed_ms"] = elapsed_ms
                self._post(data, err)
            if self._stop.is_set():
                break
            self._wake.wait(self._next_wait())

    def _publish_fast(self) -> None:
        """psutil only, so the Summary tab can paint before WMI and LHM."""
        t0 = time.perf_counter()
        cpu = self.cpu_c.sample(include_sensors=False, light=True, per_core=False)
        system = self.system_c.sample_fast()
        drives = self.storage_c.list_usage()
        self._remember(cpu=cpu, system=system, drives=drives)
        self._last_fast = time.monotonic()
        self._last_disk = self._last_fast
        elapsed = (time.perf_counter() - t0) * 1000.0
        self._post(
            {
                "cpu": cpu,
                "system": system,
                "drives": drives,
                "_phase": "fast",
                "_elapsed_ms": elapsed,
            }
        )
        try:
            gpu = self.gpu_c.sample(
                include_sensors=False,
                light=True,
                load_identity=False,
                allow_smi=False,
            )
            self._remember(gpu=gpu)
            self._last_gpu = time.monotonic()
            self._post({"gpu": gpu, "_phase": "fast-gpu"})
        except Exception:
            logger.exception("fast GPU read failed")

    def _publish_identity(self) -> None:
        t0 = time.perf_counter()
        self.cpu_c.get_static()
        self.cpu_c.capture_spec_freq()
        self.storage_c.load_meta()
        self._disk_meta_ready = True
        self.system_c.load_static()
        cpu = self.cpu_c.sample(include_sensors=False, light=True, per_core=False)
        gpu = self.gpu_c.sample(
            include_sensors=False, light=False, load_identity=True, allow_smi=True
        )
        system = self.system_c.sample_fast()
        drives = self.storage_c.list_usage()
        self._remember(cpu=cpu, gpu=gpu, system=system, drives=drives)
        self._identity_ready = True
        now = time.monotonic()
        self._last_fast = now
        self._last_gpu = now
        self._last_disk = now
        elapsed = (time.perf_counter() - t0) * 1000.0
        if elapsed > SLOW_POLL_MS:
            logger.info("slow identity collect %.0f ms", elapsed)
        self._post(
            {
                "cpu": cpu,
                "gpu": gpu,
                "system": system,
                "drives": drives,
                "_phase": "identity",
                "_elapsed_ms": elapsed,
            }
        )

    def _publish_lhm(self) -> None:
        if not lhm.is_available():
            return
        t0 = time.perf_counter()
        if not lhm.open_monitor():
            return
        from sandcrab.collectors import nvml

        include = {"cpu"}
        if not nvml.is_available():
            include.add("gpu")
        snap = lhm.snapshot(include=include, max_age_s=0)
        cpu = self.cpu_c.sample(snap=snap, include_sensors=True, light=True, per_core=False)
        data: dict[str, Any] = {"cpu": cpu, "_phase": "lhm"}
        self._cache["cpu"] = cpu
        if "gpu" in include:
            gpu = self.gpu_c.sample(
                snap=snap,
                include_sensors=True,
                light=False,
                load_identity=True,
                allow_smi=False,
            )
            data["gpu"] = gpu
            self._cache["gpu"] = gpu
        now = time.monotonic()
        self._last_lhm_cpu = now
        self._last_lhm_gpu = now
        elapsed = (time.perf_counter() - t0) * 1000.0
        if elapsed > SLOW_POLL_MS:
            logger.info("slow LHM open %.0f ms", elapsed)
        data["_elapsed_ms"] = elapsed
        self._post(data)

    def _load_score_db(self) -> None:
        t0 = time.perf_counter()
        self._scorer = SystemScorer()
        self._advisor = UpgradeAdvisor(ubm=self._scorer.db)
        elapsed = (time.perf_counter() - t0) * 1000.0
        logger.info("UBM database ready in %.0f ms", elapsed)
        if self._scorer.db.needs_refresh():
            threading.Thread(
                target=self._download_ubm,
                kwargs={"force": False},
                name="sandcrab-ubm",
                daemon=True,
            ).start()

    def _download_ubm(self, force: bool) -> None:
        if self._scorer is None:
            return
        try:
            db = self._scorer.db
            if not force and not db.needs_refresh():
                self._post(
                    {
                        "_ubm_refresh": {
                            "action": "skipped",
                            "reason": "CSVs are fresh",
                            "status": {},
                            "force_ui": False,
                        }
                    }
                )
                return
            status = db.download_files()
            errors = [k for k, v in status.items() if str(v).startswith("error")]
            ok = any(not str(v).startswith("error") for v in status.values())
            with self._lock:
                self._reload_db = True
                self._ubm_note = {
                    "action": "downloaded" if ok else "failed",
                    "reason": "forced refresh" if force else "stale or missing CSVs",
                    "status": status,
                    "errors": errors,
                    "force_ui": force,
                }
            self._wake.set()
        except Exception as exc:
            logger.warning("UBM download failed: %s", exc)
            self._post(
                {
                    "_ubm_refresh": {
                        "action": "failed",
                        "reason": str(exc),
                        "status": {},
                        "force_ui": force,
                    }
                }
            )

    def _apply_db_reload(self) -> None:
        with self._lock:
            if not self._reload_db:
                return
            self._reload_db = False
            note = self._ubm_note
            self._ubm_note = None
        if self._scorer is None:
            return
        try:
            self._scorer.db.load()
            self._score_dirty = True
        except Exception:
            logger.exception("UBM reload failed")
            return
        if note is None:
            note = {"action": "downloaded", "reason": "reloaded", "status": {}, "force_ui": False}
        note["counts"] = {k: len(v) for k, v in self._scorer.db.parts.items()}
        self._post({"_ubm_refresh": note})

    def _poll_once(self) -> dict[str, Any]:
        self._apply_db_reload()
        now = time.monotonic()
        with self._lock:
            tab = self._tab_name
            reset_cpu = self._reset_cpu
            reset_gpu = self._reset_gpu
            force_disk = self._force_disk
            self._reset_cpu = False
            self._reset_gpu = False
            self._force_disk = False
        if reset_cpu:
            self.cpu_c.reset_minmax()
        if reset_gpu:
            self.gpu_c.reset_minmax()

        cpu_iv = LHM_FOCUS_S if tab == "CPU" else LHM_IDLE_S
        cpu_lhm = (now - self._last_lhm_cpu) >= cpu_iv
        gpu_lhm = tab == "GPU" and (now - self._last_lhm_gpu) >= LHM_FOCUS_S
        snap = None
        if cpu_lhm or gpu_lhm:
            if lhm.is_available():
                include: set[str] = set()
                if cpu_lhm:
                    include.add("cpu")
                if gpu_lhm:
                    include.add("gpu")
                snap = lhm.snapshot(include=include, max_age_s=0)
            if cpu_lhm:
                self._last_lhm_cpu = now
            if gpu_lhm:
                self._last_lhm_gpu = now

        data: dict[str, Any] = {}
        cpu = self.cpu_c.sample(
            snap=snap if cpu_lhm else None,
            include_sensors=bool(cpu_lhm and snap is not None and snap.available),
            light=tab != "CPU",
            per_core=tab == "CPU",
        )
        data["cpu"] = cpu
        self._cache["cpu"] = cpu
        self._last_fast = now

        gpu_iv = FAST_S if tab == "GPU" else GPU_IDLE_S
        gpu_due = "gpu" not in self._cache or gpu_lhm or (now - self._last_gpu) >= gpu_iv
        if gpu_due:
            gpu = self.gpu_c.sample(
                snap=snap if gpu_lhm else None,
                include_sensors=bool(gpu_lhm and snap is not None and snap.available),
                light=tab != "GPU",
                load_identity=self._identity_ready,
                allow_smi=self._identity_ready,
            )
            data["gpu"] = gpu
            self._cache["gpu"] = gpu
            self._last_gpu = now

        system = self.system_c.sample_fast()
        data["system"] = system
        self._cache["system"] = system

        if force_disk or "drives" not in self._cache or (now - self._last_disk) >= DISK_S:
            if force_disk or not self._disk_meta_ready:
                drives = self.storage_c.list_drives(force_meta=force_disk)
                self._disk_meta_ready = True
            else:
                drives = self.storage_c.list_usage()
            data["drives"] = drives
            self._cache["drives"] = drives
            self._last_disk = now

        scored = self._maybe_score()
        if scored:
            data["benchmark"] = scored
        return data

    def _next_wait(self) -> float:
        now = time.monotonic()
        with self._lock:
            tab = self._tab_name
        gpu_iv = FAST_S if tab == "GPU" else GPU_IDLE_S
        cpu_iv = LHM_FOCUS_S if tab == "CPU" else LHM_IDLE_S
        due = [
            self._last_fast + FAST_S,
            self._last_gpu + gpu_iv,
            self._last_disk + DISK_S,
            self._last_lhm_cpu + cpu_iv,
        ]
        if tab == "GPU":
            due.append(self._last_lhm_gpu + LHM_FOCUS_S)
        return max(0.05, min(due) - now)

    def _maybe_score(self):
        if self._scorer is None or self._advisor is None or not self._identity_ready:
            return None
        with self._lock:
            want = self._want_score or self._force_score
            force = self._force_score
            dirty = self._score_dirty or force
            self._force_score = False
        if not want:
            return None
        if self._scored and not dirty:
            return None
        cpu = self._cache.get("cpu")
        gpu = self._cache.get("gpu")
        system = self._cache.get("system")
        drives = self._cache.get("drives")
        if not cpu or not gpu or not system or not drives:
            return None
        kwargs = score_inputs(cpu, gpu, system, drives)
        extra = dict(kwargs.get("extra") or {})
        if self._vbench:
            extra["virtual_benchmarks"] = self._vbench
            extra["pcbuilder_url"] = self._vbench_url
        kwargs["extra"] = extra
        report = self._scorer.score(**kwargs)
        plan = self._advisor.recommend(report)
        self._scored = True
        self._score_dirty = False
        if self._vbench is None and not self._vbench_started:
            self._start_vbench(report, system)
        return report, plan, cpu, gpu, system, drives

    def _start_vbench(self, report, system) -> None:
        self._vbench_started = True
        parts = {
            "cpu": part_from_component(report, "CPU"),
            "gpu": part_from_component(report, "GPU"),
            "storage": part_from_component(report, "Storage"),
            "ram": part_from_component(report, "RAM"),
        }
        board = system.motherboard or ""
        product = system.model or ""

        def work() -> None:
            url = ""
            vb = None
            try:
                url = build_pcbuilder_url(
                    cpu=parts.get("cpu"),
                    gpu=parts.get("gpu"),
                    ssd=parts.get("storage"),
                    ram=parts.get("ram"),
                    motherboard_name=board,
                    motherboard_product=product,
                    tab=None,
                )
                vb = fetch_virtual_benchmarks(url)
            except Exception:
                logger.exception("virtual benchmark fetch failed")
                vb = None
            if not vb:
                return
            self._vbench = vb
            self._vbench_url = url
            with self._lock:
                self._score_dirty = True
                self._want_score = True
            self._wake.set()

        threading.Thread(target=work, name="sandcrab-vbench", daemon=True).start()

    def _apply(self, data: dict[str, Any], err: str | None) -> None:
        if "_ubm_refresh" in data and "cpu" not in data and "benchmark" not in data:
            self._handle_ubm_refresh(data["_ubm_refresh"])
            return
        if err and self._last_status != "Sensor error — see console":
            self._last_status = "Sensor error — see console"
            self.status.configure(text=self._last_status)
            logger.error(err)

        tab = self._active_tab()
        if "cpu" in data:
            self._latest["cpu"] = data["cpu"]
            if self.cpu_tab is not None and (tab == "CPU" or not self.cpu_tab._static_ready):
                self.cpu_tab.update(data["cpu"])
        if "gpu" in data:
            self._latest["gpu"] = data["gpu"]
            if self.gpu_tab is not None and (tab == "GPU" or not self.gpu_tab._static_ready):
                self.gpu_tab.update(data["gpu"])
        if "system" in data:
            self._latest["system"] = data["system"]
        if "drives" in data:
            self._latest["drives"] = data["drives"]
            if self.storage_tab is not None:
                self.storage_tab.set_drives(data["drives"])

        if "benchmark" in data:
            self._pending_benchmark = data["benchmark"]
            if self.benchmark_tab is not None:
                self.benchmark_tab.show_report(*data["benchmark"])

        cpu = self._latest.get("cpu")
        gpu = self._latest.get("gpu") or GPUInfo()
        system = self._latest.get("system")
        drives = self._latest.get("drives")
        if (
            self.summary_tab is not None
            and cpu is not None
            and system is not None
            and drives is not None
            and (tab == "Summary" or not self.summary_tab._ready)
        ):
            self.summary_tab.refresh(cpu, gpu, system, drives)

        self._paint_status(cpu, self._latest.get("gpu"), data.get("_elapsed_ms"))

    def _paint_status(self, cpu, gpu, elapsed) -> None:
        if cpu and gpu:
            ct = cpu.package_temp_c
            gt = gpu.temp_c
            gl = gpu.load_pct if gpu.load_pct is not None else 0
            ct_s = f"{ct:.0f}" if ct is not None else "—"
            gt_s = f"{gt:.0f}" if gt is not None else "—"
            status = (
                f"CPU {cpu.overall_load_pct:.0f}%  "
                f"{ct_s}°C  ·  "
                f"GPU {gl:.0f}%  {gt_s}°C"
            )
            if isinstance(elapsed, (int, float)) and elapsed > 0:
                status += f"  ·  poll {elapsed:.0f}ms"
        elif cpu:
            status = f"CPU {cpu.overall_load_pct:.0f}%"
        else:
            status = "Live"
        if status != self._last_status:
            self._last_status = status
            self.status.configure(text=status)

    def _handle_ubm_refresh(self, result: dict[str, Any]) -> None:
        action = result.get("action")
        reason = result.get("reason") or ""
        force_ui = bool(result.get("force_ui"))
        if action == "skipped":
            logger.info("UBM data: %s", reason)
            return
        if action == "downloaded":
            with self._lock:
                self._score_dirty = True
                if self._tab_name == "Benchmark":
                    self._want_score = True
            self._wake.set()
            counts = result.get("counts") or {}
            msg = (
                f"UBM parts DB updated  ·  "
                f"CPU {counts.get('CPU', '?')}  GPU {counts.get('GPU', '?')}  "
                f"SSD {counts.get('SSD', '?')}"
            )
            if not force_ui and self._last_status != msg:
                self._last_status = msg
                self.status.configure(text=msg)
            logger.info("UBM data refreshed: %s | %s", reason, counts)
            if force_ui:
                lines = [f"{k}: {v}" for k, v in (result.get("status") or {}).items()]
                if counts:
                    lines.append("")
                    lines.append(
                        "Loaded — " + ", ".join(f"{k}: {n}" for k, n in counts.items() if n)
                    )
                body = "\n".join(lines) if lines else reason
                messagebox.showinfo(
                    "UserBenchmark data",
                    f"Refresh finished.\n\n{body}\n\nScores will use the new CSVs.",
                )
            return
        if action == "failed":
            logger.warning("UBM refresh failed: %s | %s", reason, result.get("status"))
            if force_ui:
                messagebox.showerror("UserBenchmark data", reason or "Download failed.")
