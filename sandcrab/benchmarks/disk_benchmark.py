"""CrystalDiskMark-style sequential / random disk benchmarks.

Tests:
  - SEQ1M Q8T1  — sequential 1 MiB blocks, queue depth 8 (threaded)
  - SEQ1M Q1T1  — sequential 1 MiB, QD1
  - RND4K Q32T1 — random 4 KiB, QD32
  - RND4K Q1T1  — random 4 KiB, QD1

Runs pure-Python I/O with large pre-allocated files. Results are MB/s
and IOPS for random tests. Not identical to CDM (different engine) but
same test profile for relative comparison.
"""

from __future__ import annotations

import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable


ProgressCB = Callable[["BenchmarkProgress"], None]


@dataclass
class TestResult:
    name: str
    read_mb_s: float = 0.0
    write_mb_s: float = 0.0
    read_iops: float = 0.0
    write_iops: float = 0.0
    elapsed_s: float = 0.0
    ok: bool = True
    error: str = ""


@dataclass
class BenchmarkResult:
    drive: str
    test_size_mb: int
    tests: list[TestResult] = field(default_factory=list)
    duration_s: float = 0.0
    cancelled: bool = False


@dataclass
class BenchmarkProgress:
    phase: str  # preparing | seq_q8 | seq_q1 | rnd_q32 | rnd_q1 | done | error
    message: str
    percent: float  # 0-100 overall
    current_mb_s: float | None = None
    test_name: str = ""


class DiskBenchmark:
    """Run CDM-style profiles on a given mount path (e.g. C:\\)."""

    def __init__(
        self,
        target_path: str,
        test_size_mb: int = 1024,
        on_progress: ProgressCB | None = None,
    ) -> None:
        self.target_path = target_path
        self.test_size_mb = max(64, int(test_size_mb))
        self.on_progress = on_progress
        self._cancel = threading.Event()
        self._file_path: Path | None = None

    def cancel(self) -> None:
        self._cancel.set()

    def _emit(self, phase: str, message: str, percent: float, mb_s: float | None = None, test: str = "") -> None:
        if self.on_progress:
            self.on_progress(
                BenchmarkProgress(
                    phase=phase,
                    message=message,
                    percent=min(100.0, max(0.0, percent)),
                    current_mb_s=mb_s,
                    test_name=test,
                )
            )

    def _work_file(self) -> Path:
        root = Path(self.target_path)
        name = f"sandcrab_bench_{os.getpid()}_{threading.get_ident()}.tmp"
        return root / name

    def _prepare_file(self, path: Path, size_bytes: int) -> None:
        self._emit("preparing", "Preparing test file…", 2)
        chunk = os.urandom(min(8 * 1024 * 1024, size_bytes))
        written = 0
        with open(path, "wb", buffering=0) as f:
            while written < size_bytes:
                if self._cancel.is_set():
                    raise InterruptedError("cancelled")
                to_write = min(len(chunk), size_bytes - written)
                f.write(chunk[:to_write])
                written += to_write
                pct = 2 + 8 * (written / size_bytes)
                if written % (64 * 1024 * 1024) < len(chunk):
                    self._emit("preparing", f"Writing test data… {written / (1024**2):.0f} MB", pct)
            try:
                f.flush()
                os.fsync(f.fileno())
            except Exception:
                pass

    def _seq_write(self, path: Path, block: int, passes: int = 1) -> tuple[float, float]:
        size = path.stat().st_size
        data = os.urandom(block)
        total = 0
        t0 = time.perf_counter()
        with open(path, "r+b", buffering=0) as f:
            for _ in range(passes):
                f.seek(0)
                remaining = size
                while remaining > 0:
                    if self._cancel.is_set():
                        raise InterruptedError("cancelled")
                    n = min(block, remaining)
                    f.write(data[:n])
                    remaining -= n
                    total += n
        elapsed = max(time.perf_counter() - t0, 1e-9)
        mb_s = (total / (1024 * 1024)) / elapsed
        return mb_s, elapsed

    def _seq_read(self, path: Path, block: int, passes: int = 1) -> tuple[float, float]:
        size = path.stat().st_size
        total = 0
        t0 = time.perf_counter()
        with open(path, "rb", buffering=0) as f:
            for _ in range(passes):
                f.seek(0)
                while True:
                    if self._cancel.is_set():
                        raise InterruptedError("cancelled")
                    chunk = f.read(block)
                    if not chunk:
                        break
                    total += len(chunk)
        elapsed = max(time.perf_counter() - t0, 1e-9)
        mb_s = (total / (1024 * 1024)) / elapsed
        return mb_s, elapsed

    def _seq_q8_read(self, path: Path, block: int) -> tuple[float, float]:
        """Approximate QD8 sequential read with thread pool on file regions."""
        size = path.stat().st_size
        regions = 8
        region_size = size // regions
        total_lock = threading.Lock()
        total = 0

        def worker(idx: int) -> int:
            start = idx * region_size
            end = size if idx == regions - 1 else start + region_size
            nread = 0
            with open(path, "rb", buffering=0) as f:
                f.seek(start)
                pos = start
                while pos < end:
                    if self._cancel.is_set():
                        return nread
                    chunk = f.read(min(block, end - pos))
                    if not chunk:
                        break
                    nread += len(chunk)
                    pos += len(chunk)
            return nread

        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = [ex.submit(worker, i) for i in range(regions)]
            for fut in as_completed(futs):
                with total_lock:
                    total += fut.result()
        elapsed = max(time.perf_counter() - t0, 1e-9)
        return (total / (1024 * 1024)) / elapsed, elapsed

    def _seq_q8_write(self, path: Path, block: int) -> tuple[float, float]:
        size = path.stat().st_size
        regions = 8
        region_size = size // regions
        data = os.urandom(block)
        total = 0
        lock = threading.Lock()

        def worker(idx: int) -> int:
            start = idx * region_size
            end = size if idx == regions - 1 else start + region_size
            nwrite = 0
            with open(path, "r+b", buffering=0) as f:
                f.seek(start)
                pos = start
                while pos < end:
                    if self._cancel.is_set():
                        return nwrite
                    n = min(block, end - pos)
                    f.write(data[:n])
                    nwrite += n
                    pos += n
            return nwrite

        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = [ex.submit(worker, i) for i in range(regions)]
            for fut in as_completed(futs):
                with lock:
                    total += fut.result()
        elapsed = max(time.perf_counter() - t0, 1e-9)
        return (total / (1024 * 1024)) / elapsed, elapsed

    def _rnd_io(
        self,
        path: Path,
        block: int,
        queue_depth: int,
        write: bool,
        duration_s: float = 5.0,
    ) -> tuple[float, float, float]:
        """Random I/O; returns (MB/s, IOPS, elapsed)."""
        size = path.stat().st_size
        max_offset = max(0, size - block)
        if max_offset <= 0:
            return 0.0, 0.0, 0.0

        stop_at = time.perf_counter() + duration_s
        ops = 0
        bytes_done = 0
        lock = threading.Lock()
        data = os.urandom(block) if write else None

        def worker() -> tuple[int, int]:
            local_ops = 0
            local_bytes = 0
            mode = "r+b" if write else "rb"
            with open(path, mode, buffering=0) as f:
                while time.perf_counter() < stop_at:
                    if self._cancel.is_set():
                        break
                    off = random.randint(0, max_offset)
                    # align to block
                    off = (off // block) * block
                    f.seek(off)
                    if write:
                        f.write(data)  # type: ignore
                    else:
                        chunk = f.read(block)
                        if not chunk:
                            continue
                    local_ops += 1
                    local_bytes += block
            return local_ops, local_bytes

        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=max(1, queue_depth)) as ex:
            futs = [ex.submit(worker) for _ in range(max(1, queue_depth))]
            for fut in as_completed(futs):
                o, b = fut.result()
                with lock:
                    ops += o
                    bytes_done += b
        elapsed = max(time.perf_counter() - t0, 1e-9)
        mb_s = (bytes_done / (1024 * 1024)) / elapsed
        iops = ops / elapsed
        return mb_s, iops, elapsed

    def run(self) -> BenchmarkResult:
        self._cancel.clear()
        size_bytes = self.test_size_mb * 1024 * 1024
        result = BenchmarkResult(drive=self.target_path, test_size_mb=self.test_size_mb)
        path = self._work_file()
        self._file_path = path
        t_all = time.perf_counter()

        try:
            free = psutil_free(self.target_path)
            if free is not None and free < size_bytes + 64 * 1024 * 1024:
                raise RuntimeError(
                    f"Not enough free space on {self.target_path}. "
                    f"Need ~{self.test_size_mb + 64} MB free."
                )

            self._prepare_file(path, size_bytes)

            profiles = [
                ("SEQ1M Q8T1", "seq_q8", 8, True),
                ("SEQ1M Q1T1", "seq_q1", 1, True),
                ("RND4K Q32T1", "rnd_q32", 32, False),
                ("RND4K Q1T1", "rnd_q1", 1, False),
            ]
            # progress spans 10-100 across 4 tests * 2 directions
            step = 0
            total_steps = 8

            for name, phase, qd, sequential in profiles:
                if self._cancel.is_set():
                    result.cancelled = True
                    break
                tr = TestResult(name=name)
                try:
                    base_pct = 10 + (step / total_steps) * 90

                    # Write
                    self._emit(phase, f"{name} Write…", base_pct, test=name)
                    if sequential:
                        if qd >= 8:
                            w_mb, w_el = self._seq_q8_write(path, 1024 * 1024)
                        else:
                            w_mb, w_el = self._seq_write(path, 1024 * 1024)
                        tr.write_mb_s = w_mb
                        tr.write_iops = (w_mb * 1024) / 1024  # for 1M blocks ~ ops
                    else:
                        w_mb, w_iops, w_el = self._rnd_io(
                            path, 4096, qd, write=True, duration_s=4.0
                        )
                        tr.write_mb_s = w_mb
                        tr.write_iops = w_iops
                    step += 1
                    self._emit(phase, f"{name} Write {tr.write_mb_s:.1f} MB/s", 10 + (step / total_steps) * 90, tr.write_mb_s, name)

                    if self._cancel.is_set():
                        result.cancelled = True
                        result.tests.append(tr)
                        break

                    # Read
                    self._emit(phase, f"{name} Read…", 10 + (step / total_steps) * 90, test=name)
                    if sequential:
                        if qd >= 8:
                            r_mb, r_el = self._seq_q8_read(path, 1024 * 1024)
                        else:
                            r_mb, r_el = self._seq_read(path, 1024 * 1024)
                        tr.read_mb_s = r_mb
                        tr.read_iops = (r_mb * 1024) / 1024
                    else:
                        r_mb, r_iops, r_el = self._rnd_io(
                            path, 4096, qd, write=False, duration_s=4.0
                        )
                        tr.read_mb_s = r_mb
                        tr.read_iops = r_iops
                    step += 1
                    tr.elapsed_s = (w_el if sequential else 4.0) + (r_el if sequential else 4.0)
                    self._emit(phase, f"{name} Read {tr.read_mb_s:.1f} MB/s", 10 + (step / total_steps) * 90, tr.read_mb_s, name)
                except InterruptedError:
                    tr.ok = False
                    tr.error = "Cancelled"
                    result.cancelled = True
                    result.tests.append(tr)
                    break
                except Exception as exc:
                    tr.ok = False
                    tr.error = str(exc)
                result.tests.append(tr)

            result.duration_s = time.perf_counter() - t_all
            self._emit("done", "Benchmark complete" if not result.cancelled else "Cancelled", 100)
        except InterruptedError:
            result.cancelled = True
            self._emit("done", "Cancelled", 100)
        except Exception as exc:
            self._emit("error", str(exc), 100)
            result.tests.append(TestResult(name="error", ok=False, error=str(exc)))
        finally:
            try:
                if path.exists():
                    path.unlink()
            except Exception:
                pass

        return result


def psutil_free(path: str) -> int | None:
    try:
        import psutil

        return int(psutil.disk_usage(path).free)
    except Exception:
        return None
