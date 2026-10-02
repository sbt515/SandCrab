"""CrystalDiskMark-style sequential / random disk benchmarks.

Tests:
  - SEQ1M Q8T1  — sequential 1 MiB blocks, queue depth 8
  - SEQ1M Q1T1  — sequential 1 MiB, QD1
  - RND4K Q32T1 — random 4 KiB, QD32
  - RND4K Q1T1  — random 4 KiB, QD1

Uses Win32 overlapped, unbuffered I/O with real queue depth. If that
open fails before a measurement starts, the pure-Python engine runs
instead. Results are MB/s and IOPS for random tests. Not identical to
CDM, but the same profiles for relative comparison.
"""

from __future__ import annotations

import ctypes
import logging
import os
import random
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)


ProgressCB = Callable[["BenchmarkProgress"], None]


class _NativeUnsupported(OSError):
    """Unbuffered overlapped I/O cannot start, so the Python engine should run."""


_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_FILE_SHARE_READ = 0x00000001
_CREATE_ALWAYS = 2
_OPEN_EXISTING = 3
_FILE_ATTRIBUTE_NORMAL = 0x80
_FILE_FLAG_NO_BUFFERING = 0x20000000
_FILE_FLAG_OVERLAPPED = 0x40000000
_FILE_FLAG_WRITE_THROUGH = 0x80000000
_FILE_BEGIN = 0
_ERROR_IO_PENDING = 997
_ERROR_HANDLE_EOF = 38
_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 0x102
_WAIT_FAILED = 0xFFFFFFFF
_INFINITE = 0xFFFFFFFF
_MEM_COMMIT = 0x1000
_MEM_RESERVE = 0x2000
_PAGE_READWRITE = 0x04
_MEM_RELEASE = 0x8000

_k32_dll = None


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


class _Slot:
    __slots__ = ("event", "ov", "buf", "active")

    def __init__(self, event, ov: _OVERLAPPED, buf) -> None:
        self.event = event
        self.ov = ov
        self.buf = buf
        self.active = False


def _k32():
    global _k32_dll
    if _k32_dll is not None:
        return _k32_dll
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    k.CreateFileW.restype = wintypes.HANDLE
    k.SetFilePointerEx.argtypes = [
        wintypes.HANDLE,
        ctypes.c_longlong,
        ctypes.POINTER(ctypes.c_longlong),
        wintypes.DWORD,
    ]
    k.SetFilePointerEx.restype = wintypes.BOOL
    k.SetEndOfFile.argtypes = [wintypes.HANDLE]
    k.SetEndOfFile.restype = wintypes.BOOL
    k.WriteFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(_OVERLAPPED),
    ]
    k.WriteFile.restype = wintypes.BOOL
    k.ReadFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(_OVERLAPPED),
    ]
    k.ReadFile.restype = wintypes.BOOL
    k.GetOverlappedResult.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_OVERLAPPED),
        ctypes.POINTER(wintypes.DWORD),
        wintypes.BOOL,
    ]
    k.GetOverlappedResult.restype = wintypes.BOOL
    k.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    k.CreateEventW.restype = wintypes.HANDLE
    k.ResetEvent.argtypes = [wintypes.HANDLE]
    k.ResetEvent.restype = wintypes.BOOL
    k.WaitForMultipleObjects.argtypes = [
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
        wintypes.BOOL,
        wintypes.DWORD,
    ]
    k.WaitForMultipleObjects.restype = wintypes.DWORD
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL
    k.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
    k.VirtualAlloc.restype = ctypes.c_void_p
    k.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD]
    k.VirtualFree.restype = wintypes.BOOL
    k.GetDiskFreeSpaceW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
    ]
    k.GetDiskFreeSpaceW.restype = wintypes.BOOL
    _k32_dll = k
    return k


def _handle_value(handle) -> int | None:
    if handle is None:
        return None
    value = handle.value if isinstance(handle, ctypes.c_void_p) else handle
    if value is None:
        return None
    return int(value)


def _invalid_handle(handle) -> bool:
    value = _handle_value(handle)
    if value is None or value == 0:
        return True
    return value in (-1, 0xFFFFFFFFFFFFFFFF)


def _volume_align(path: str) -> int:
    """Logical sector size, at least 4096, for FILE_FLAG_NO_BUFFERING."""
    root = Path(path).anchor
    if root and not root.endswith("\\"):
        root += "\\"
    if not root:
        return 4096
    sectors = wintypes.DWORD()
    bytes_per = wintypes.DWORD()
    free_clusters = wintypes.DWORD()
    total_clusters = wintypes.DWORD()
    ok = _k32().GetDiskFreeSpaceW(
        root,
        ctypes.byref(sectors),
        ctypes.byref(bytes_per),
        ctypes.byref(free_clusters),
        ctypes.byref(total_clusters),
    )
    if not ok or bytes_per.value <= 0:
        return 4096
    return max(int(bytes_per.value), 4096)


def _preallocate(path: Path, size_bytes: int) -> None:
    k = _k32()
    handle = k.CreateFileW(
        str(path),
        _GENERIC_WRITE,
        0,
        None,
        _CREATE_ALWAYS,
        _FILE_ATTRIBUTE_NORMAL,
        None,
    )
    if _invalid_handle(handle):
        raise _NativeUnsupported(f"preallocate open failed ({ctypes.get_last_error()})")
    try:
        moved = ctypes.c_longlong(0)
        if not k.SetFilePointerEx(handle, ctypes.c_longlong(size_bytes), ctypes.byref(moved), _FILE_BEGIN):
            raise _NativeUnsupported(f"SetFilePointerEx failed ({ctypes.get_last_error()})")
        if not k.SetEndOfFile(handle):
            raise _NativeUnsupported(f"SetEndOfFile failed ({ctypes.get_last_error()})")
    finally:
        k.CloseHandle(handle)


def _open_unbuffered(path: Path):
    flags = (
        _FILE_ATTRIBUTE_NORMAL
        | _FILE_FLAG_NO_BUFFERING
        | _FILE_FLAG_OVERLAPPED
        | _FILE_FLAG_WRITE_THROUGH
    )
    handle = _k32().CreateFileW(
        str(path),
        _GENERIC_READ | _GENERIC_WRITE,
        _FILE_SHARE_READ,
        None,
        _OPEN_EXISTING,
        flags,
        None,
    )
    if _invalid_handle(handle):
        raise _NativeUnsupported(f"unbuffered open failed ({ctypes.get_last_error()})")
    return handle


def _make_slots(count: int, block: int, write: bool) -> list[_Slot]:
    k = _k32()
    pattern = os.urandom(block) if write else None
    slots: list[_Slot] = []
    try:
        for _ in range(count):
            event = k.CreateEventW(None, True, False, None)
            if _invalid_handle(event):
                raise OSError(ctypes.get_last_error(), "CreateEventW failed")
            buf = k.VirtualAlloc(None, block, _MEM_COMMIT | _MEM_RESERVE, _PAGE_READWRITE)
            if not buf:
                k.CloseHandle(event)
                raise OSError(ctypes.get_last_error(), "VirtualAlloc failed")
            if pattern is not None:
                ctypes.memmove(buf, pattern, block)
            ov = _OVERLAPPED()
            ov.hEvent = event
            slots.append(_Slot(event, ov, buf))
        return slots
    except Exception:
        _close_slots(None, slots)
        raise


def _issue(handle, slot: _Slot, offset: int, block: int, write: bool) -> None:
    slot.ov.Internal = None
    slot.ov.InternalHigh = None
    slot.ov.Offset = offset & 0xFFFFFFFF
    slot.ov.OffsetHigh = (offset >> 32) & 0xFFFFFFFF
    if not _k32().ResetEvent(slot.event):
        raise OSError(ctypes.get_last_error(), "ResetEvent failed")
    fn = _k32().WriteFile if write else _k32().ReadFile
    ok = fn(handle, slot.buf, block, None, ctypes.byref(slot.ov))
    if ok or ctypes.get_last_error() == _ERROR_IO_PENDING:
        slot.active = True
        return
    slot.active = False
    err = ctypes.get_last_error()
    raise OSError(err, f"{'WriteFile' if write else 'ReadFile'} failed ({err})")


def _wait_any(slots: list[_Slot], timeout_ms: int | None = None) -> _Slot | None:
    active = [slot for slot in slots if slot.active]
    if not active:
        return None
    if timeout_ms is None:
        timeout_ms = _INFINITE
    handles = (wintypes.HANDLE * len(active))(*(slot.event for slot in active))
    rc = int(_k32().WaitForMultipleObjects(len(active), handles, False, timeout_ms))
    if rc == _WAIT_TIMEOUT:
        return None
    index = rc - _WAIT_OBJECT_0
    if 0 <= index < len(active):
        return active[index]
    err = ctypes.get_last_error()
    raise OSError(err, f"WaitForMultipleObjects failed ({rc})")


def _finish(handle, slot: _Slot) -> int:
    transferred = wintypes.DWORD(0)
    ok = _k32().GetOverlappedResult(handle, ctypes.byref(slot.ov), ctypes.byref(transferred), True)
    slot.active = False
    if ok:
        return int(transferred.value)
    err = ctypes.get_last_error()
    if err == _ERROR_HANDLE_EOF:
        return int(transferred.value)
    raise OSError(err, f"GetOverlappedResult failed ({err})")


def _close_slots(handle, slots: list[_Slot]) -> None:
    k = _k32()
    for slot in slots:
        if slot.active and handle is not None:
            try:
                _finish(handle, slot)
            except OSError:
                slot.active = False
        if slot.buf:
            k.VirtualFree(slot.buf, 0, _MEM_RELEASE)
            slot.buf = None
        if slot.event and not _invalid_handle(slot.event):
            k.CloseHandle(slot.event)
            slot.event = None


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
        self._emit_mono = 0.0
        self._emit_phase = ""

    def cancel(self) -> None:
        self._cancel.set()

    def _emit(self, phase: str, message: str, percent: float, mb_s: float | None = None, test: str = "") -> None:
        # About four UI updates a second. Phase changes and completion always pass.
        now = time.monotonic()
        if (
            phase == self._emit_phase
            and percent < 100
            and (now - self._emit_mono) < 0.25
        ):
            return
        self._emit_phase = phase
        self._emit_mono = now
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
        """A new file on the selected volume. The volume root is often locked."""
        root = Path(self.target_path)
        name = f"sandcrab_bench_{os.getpid()}_{threading.get_ident()}.tmp"
        drive = (root.drive or "").upper()
        folders = [root]
        temp = Path(tempfile.gettempdir())
        if drive and temp.drive.upper() == drive:
            folders.append(temp)
        if drive:
            public = Path(f"{drive}\\Users\\Public")
            if public.is_dir():
                folders.append(public)
        for folder in folders:
            probe = folder / f".sandcrab_probe_{os.getpid()}"
            try:
                with open(probe, "wb") as handle:
                    handle.write(b"ok")
                probe.unlink()
                return folder / name
            except OSError:
                try:
                    if probe.exists():
                        probe.unlink()
                except OSError:
                    pass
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
        try:
            return self._run_native()
        except _NativeUnsupported as exc:
            logger.warning(
                "Unbuffered overlapped IO unavailable (%s); using the Python I/O engine",
                exc,
            )
            return self._run_python()

    def _run_native(self) -> BenchmarkResult:
        """CrystalDiskMark-style queue depth via Win32 overlapped, unbuffered IO."""
        self._cancel.clear()
        align = _volume_align(self.target_path)
        size_bytes = self.test_size_mb * 1024 * 1024
        if size_bytes % align:
            size_bytes = ((size_bytes + align - 1) // align) * align
        block_seq = 1024 * 1024
        block_rnd = 4096
        if block_seq % align or block_rnd % align:
            raise _NativeUnsupported(f"block size is not a multiple of {align}")

        result = BenchmarkResult(drive=self.target_path, test_size_mb=self.test_size_mb)
        path = self._work_file()
        self._file_path = path
        t_all = time.perf_counter()
        handle = None
        try:
            free = psutil_free(self.target_path)
            if free is not None and free < size_bytes + 64 * 1024 * 1024:
                raise RuntimeError(
                    f"Not enough free space on {self.target_path}. "
                    f"Need ~{self.test_size_mb + 64} MB free."
                )
            self._emit("preparing", "Preparing test file…", 2)
            _preallocate(path, size_bytes)
            handle = _open_unbuffered(path)
            # Fill once so measured writes are not mostly file allocation.
            # A failure here is still before the timed profiles, so fall back.
            try:
                self._qd_sequential(
                    handle, size_bytes, block_seq, 4, True, "preparing", "Prepare", 2, 10
                )
            except InterruptedError:
                raise
            except OSError as exc:
                raise _NativeUnsupported(f"unbuffered prepare failed ({exc})") from exc

            profiles = [
                ("SEQ1M Q8T1", "seq_q8", 8, True),
                ("SEQ1M Q1T1", "seq_q1", 1, True),
                ("RND4K Q32T1", "rnd_q32", 32, False),
                ("RND4K Q1T1", "rnd_q1", 1, False),
            ]
            step = 0
            total_steps = 8
            for name, phase, qd, sequential in profiles:
                if self._cancel.is_set():
                    result.cancelled = True
                    break
                tr = TestResult(name=name)
                try:
                    base = 10 + (step / total_steps) * 90
                    span = 90 / total_steps
                    self._emit(phase, f"{name} Write…", base, test=name)
                    if sequential:
                        w_mb, w_el = self._qd_sequential(
                            handle, size_bytes, block_seq, qd, True, phase, name, base, base + span
                        )
                        tr.write_mb_s = w_mb
                        tr.write_iops = w_mb * (1024 * 1024) / block_seq
                    else:
                        w_mb, w_iops, w_el = self._qd_random(
                            handle, size_bytes, block_rnd, qd, True, 4.0, phase, name, base, base + span
                        )
                        tr.write_mb_s = w_mb
                        tr.write_iops = w_iops
                    step += 1
                    self._emit(
                        phase,
                        f"{name} Write {tr.write_mb_s:.1f} MB/s",
                        10 + (step / total_steps) * 90,
                        tr.write_mb_s,
                        name,
                    )
                    if self._cancel.is_set():
                        result.cancelled = True
                        result.tests.append(tr)
                        break
                    read_base = 10 + (step / total_steps) * 90
                    self._emit(phase, f"{name} Read…", read_base, test=name)
                    if sequential:
                        r_mb, r_el = self._qd_sequential(
                            handle,
                            size_bytes,
                            block_seq,
                            qd,
                            False,
                            phase,
                            name,
                            read_base,
                            read_base + span,
                        )
                        tr.read_mb_s = r_mb
                        tr.read_iops = r_mb * (1024 * 1024) / block_seq
                    else:
                        r_mb, r_iops, r_el = self._qd_random(
                            handle,
                            size_bytes,
                            block_rnd,
                            qd,
                            False,
                            4.0,
                            phase,
                            name,
                            read_base,
                            read_base + span,
                        )
                        tr.read_mb_s = r_mb
                        tr.read_iops = r_iops
                    step += 1
                    tr.elapsed_s = w_el + r_el
                    self._emit(
                        phase,
                        f"{name} Read {tr.read_mb_s:.1f} MB/s",
                        10 + (step / total_steps) * 90,
                        tr.read_mb_s,
                        name,
                    )
                except InterruptedError:
                    tr.ok = False
                    tr.error = "Cancelled"
                    result.cancelled = True
                    result.tests.append(tr)
                    break
                except _NativeUnsupported:
                    raise
                except Exception as exc:
                    tr.ok = False
                    tr.error = str(exc)
                result.tests.append(tr)

            result.duration_s = time.perf_counter() - t_all
            self._emit("done", "Benchmark complete" if not result.cancelled else "Cancelled", 100)
        except _NativeUnsupported:
            raise
        except InterruptedError:
            result.cancelled = True
            result.duration_s = time.perf_counter() - t_all
            self._emit("done", "Cancelled", 100)
        except Exception as exc:
            self._emit("error", str(exc), 100)
            result.tests.append(TestResult(name="error", ok=False, error=str(exc)))
            result.duration_s = time.perf_counter() - t_all
        finally:
            if handle:
                _k32().CloseHandle(handle)
            try:
                if path.exists():
                    path.unlink()
            except Exception:
                pass
        return result

    def _qd_sequential(
        self,
        handle,
        size: int,
        block: int,
        qd: int,
        write: bool,
        phase: str,
        test_name: str,
        pct0: float,
        pct1: float,
    ) -> tuple[float, float]:
        slots = _make_slots(max(1, qd), block, write)
        try:
            t0 = time.perf_counter()
            next_off = 0
            done = 0
            for slot in slots:
                if next_off >= size:
                    break
                _issue(handle, slot, next_off, block, write)
                next_off += block
            while any(slot.active for slot in slots):
                if self._cancel.is_set():
                    raise InterruptedError("cancelled")
                slot = _wait_any(slots)
                if slot is None:
                    continue
                done += _finish(handle, slot)
                frac = done / size if size else 1.0
                self._emit(
                    phase,
                    f"{test_name} {'Write' if write else 'Read'}…",
                    pct0 + (pct1 - pct0) * min(1.0, frac),
                    test=test_name,
                )
                if next_off < size and not self._cancel.is_set():
                    _issue(handle, slot, next_off, block, write)
                    next_off += block
            elapsed = max(time.perf_counter() - t0, 1e-9)
            return (done / (1024 * 1024)) / elapsed, elapsed
        finally:
            _close_slots(handle, slots)

    def _qd_random(
        self,
        handle,
        size: int,
        block: int,
        qd: int,
        write: bool,
        duration_s: float,
        phase: str,
        test_name: str,
        pct0: float,
        pct1: float,
    ) -> tuple[float, float, float]:
        max_off = size - block
        if max_off < 0:
            return 0.0, 0.0, 0.0
        slots = _make_slots(max(1, qd), block, write)
        try:
            t0 = time.perf_counter()
            deadline = t0 + duration_s
            for slot in slots:
                _issue(handle, slot, random.randrange(0, max_off + 1, block), block, write)
            ops = 0
            done = 0
            while True:
                if self._cancel.is_set():
                    raise InterruptedError("cancelled")
                slot = _wait_any(slots, timeout_ms=200)
                now = time.perf_counter()
                if slot is None:
                    if now >= deadline and not any(s.active for s in slots):
                        break
                    continue
                done += _finish(handle, slot)
                ops += 1
                frac = min(1.0, (now - t0) / duration_s) if duration_s else 1.0
                self._emit(
                    phase,
                    f"{test_name} {'Write' if write else 'Read'}…",
                    pct0 + (pct1 - pct0) * frac,
                    test=test_name,
                )
                if now < deadline:
                    _issue(handle, slot, random.randrange(0, max_off + 1, block), block, write)
                elif not any(s.active for s in slots):
                    break
            elapsed = max(time.perf_counter() - t0, 1e-9)
            return (done / (1024 * 1024)) / elapsed, ops / elapsed, elapsed
        finally:
            _close_slots(handle, slots)

    def _run_python(self) -> BenchmarkResult:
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
