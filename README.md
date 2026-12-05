# SandCrab 🦀

**PC diagnostics, disk benchmarks, and upgrade advisor** for Windows.

SandCrab brings Core Temp–style CPU monitoring, GPU-Z–style graphics info, CrystalDiskMark–style storage tests, and a UserBenchmark-inspired scoring + upgrade recommender into one desktop app.

## Features

| Tab | What you get |
|-----|----------------|
| **Summary** | Windows About–style overview: RAM / CPU / GPU / storage cards, device specs (Device ID, Product ID, system type…), Windows edition/build, plus motherboard, BIOS, and memory modules |
| **CPU** | Model, cores/threads, platform/socket, frequency, VID, CPUID, lithography, TDP, package power, Tj.Max, per-core load %, temps (min/max/current) |
| **GPU** | Name, vendor, device IDs, driver/VBIOS, VRAM, clocks, temps, power, load, fan, PCIe, CUDA/shader specs |
| **Storage** | Drive inventory + SEQ1M Q8T1 / Q1T1 and RND4K Q32T1 / Q1T1 read/write benchmarks |
| **Benchmark** | UserBenchmark Effective Speed bars, composite scores (Overall / Gaming / Desktop / Workstation), cheap · average · expensive upgrades per part |

## Requirements

- Windows 10/11
- Python 3.10+
- Admin rights recommended for full live sensors (see below)
- **[PawnIO](https://pawnio.eu/)** (separate system install) for CPU package/core temps and related MSR-backed readings

## Install & Run

From the repository root:

```powershell
python -m pip install -r requirements.txt
python main.py
```

### Optional: PawnIO (CPU temps / real package power / VID)

LibreHardwareMonitorLib is **bundled** with SandCrab, but modern LHM reads many low-level sensors through **[PawnIO](https://pawnio.eu/)** — a **system-wide kernel driver**, not a DLL in this repo. It must be installed **separately** (same model as Fan Control / OpenRGB / LibreHardwareMonitor itself).

**Install (pick one):**

```powershell
winget install -e --id namazso.PawnIO
```

Or download the official setup from [pawnio.eu](https://pawnio.eu/) / [PawnIO.Setup releases](https://github.com/namazso/PawnIO.Setup/releases).

Then:

1. Finish the PawnIO installer (UAC / admin required).
2. Restart SandCrab.
3. Prefer running SandCrab **as Administrator** for best coverage.

PawnIO is **GPL-2.0** (© namazso); SandCrab does not vendor the driver binary — only documents the dependency. See [namazso/PawnIO](https://github.com/namazso/PawnIO).

## Sensors & accuracy

### What works without PawnIO

| Area | Source | Notes |
|------|--------|--------|
| CPU model, cores/threads, load %, base clocks | `psutil`, WMI, `py-cpuinfo` | Always |
| CPU package power | Estimated from TDP × load when real power is unavailable | Approximate |
| GPU name / driver | WMI | Always |
| **NVIDIA** live temp, clocks, power, utilization | `nvidia-smi` | Full live stats without PawnIO |
| RAM, motherboard name, BIOS, drives | WMI | Always |
| Disk benchmarks | Built-in Python I/O engine | Always |

Without PawnIO, CPU package/core temps and VID often show as `—`. AMD/Intel GPU live sensors are limited.

### Full live sensors (LHM + PawnIO + admin)

SandCrab ships [LibreHardwareMonitorLib](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) **v0.9.6** under `sandcrab/native/` (MPL-2.0) and loads it via `pythonnet`.

| Reading | Needs |
|---------|--------|
| CPU package & per-core temperatures (DTS / MSR) | LHM + **PawnIO** (+ admin recommended) |
| Real CPU package / cores power (RAPL etc.) | LHM + **PawnIO** (+ admin) |
| CPU VID / Vcore | LHM + **PawnIO** when the platform exposes it |
| Per-core clocks from LHM | LHM + **PawnIO** |
| AMD / Intel GPU temps, clocks, power, fans | LHM (+ **PawnIO** for some paths) |
| Motherboard Super I/O fans / voltages / board temps | LHM + **PawnIO** |
| NVIDIA GPU live stats | `nvidia-smi` (PawnIO not required) |

**Why PawnIO?** User-mode code cannot freely read CPU MSRs. Core Temp uses its own kernel driver; LibreHardwareMonitor uses PawnIO for that privileged layer. Bundling only the LHM DLL is not enough for those values.

License and source for the bundled library: `sandcrab/native/NOTICE.txt`, `LICENSE-LibreHardwareMonitor.txt`, upstream [v0.9.6](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/tree/v0.9.6).

### GPU notes
- **NVIDIA**: live temp, clocks, power, utilization via `nvidia-smi` (independent of PawnIO)
- **AMD / Intel**: name + driver from WMI; live sensors improve with LibreHardwareMonitor + PawnIO

## Disk benchmark notes

SandCrab’s storage tests follow CrystalDiskMark’s **profile names** (SEQ1M Q8T1, etc.) but use a different I/O engine. Numbers are useful for **relative** comparisons (before/after, drive A vs B), not for claiming parity with CDM marketing numbers.

- Prefer **1 GiB+** test size for steadier results  
- Close browsers / games while testing  
- Ensure enough free space for the temp file  

## Scores & upgrades (UserBenchmark)

### Component Effective Speed
Bars for CPU / GPU / SSD / RAM use **official UserBenchmark developer CSVs** (Effective Speed %). These should match the **Bench** column on the PC Builder page for the same parts.

### Game / Desktop / Workstation %
UserBenchmark’s website **Virtual Benchmarks** are **not** a simple linear blend of those CSV values. The [published FAQ weights](https://www.userbenchmark.com/Faq/What-are-the-UBM-performance-classifications/93) describe relative influence, but the live PC Builder numbers use a server-side model (including specialized DCPU/WCPU-style handling that the public CSV does not expose).

| Role | Published FAQ weights (for reference) |
|------|----------------------------------------|
| **Gaming** | 64% GPU · 24% CPU · 7% RAM · 5% SSD |
| **Desktop** | 73% CPU · 14% GPU · 10% SSD · 3% RAM |
| **Workstation** | 54% CPU · 34% GPU · 7% RAM · 5% SSD |

**SandCrab behavior:**
1. Instantly shows a **local FAQ-weight blend** of CSV Effective Speeds (offline-safe).
2. Then resolves the same **PC Builder deep-link** as **Open PC Builder** and scrapes `Baseline Bench: Game X%, Desk Y%, Work Z%` so the badges match the website when online.

Source docs:
- [Developer CSV downloads](https://www.userbenchmark.com/page/developer)
- [Performance classifications / weights](https://www.userbenchmark.com/Faq/What-are-the-UBM-performance-classifications/93)
- [PC Builder](https://www.userbenchmark.com/PCBuilder)

Data lives in `data/userbenchmark/*.csv`.

**Automatic refresh:** on startup SandCrab checks CSV ages and re-downloads from UserBenchmark if any file is **missing** or **≥ 7 days old** (background, non-blocking).

Manual refresh:

```powershell
python scripts/update_userbenchmark_data.py           # only if stale / missing
python scripts/update_userbenchmark_data.py --force   # always download
python scripts/update_userbenchmark_data.py --days 3  # custom max age
```

Or use **Update UBM data** on the Benchmark tab (always forces a re-download).

Upgrade picks: **cheap / average / expensive** per part, ranked by **UBM Effective Speed gain per dollar** (prices from `data/parts_database.json` estimates — verify before buying).

## Project layout

```
main.py
requirements.txt
data/parts_database.json
sandcrab/
  collectors/     # CPU, GPU, storage, system + LHM bridge
  benchmarks/     # disk benchmark engine
  scoring/        # scores + upgrade advisor
  ui/             # CustomTkinter tabs
  native/         # LibreHardwareMonitorLib.dll + MPL notices
                  # (PawnIO is a separate system install — not in this folder)
```

## License

Personal project — use and modify freely.

**Third-party**

- **LibreHardwareMonitorLib** — © contributors, **MPL-2.0**. See `sandcrab/native/NOTICE.txt` and `sandcrab/native/LICENSE-LibreHardwareMonitor.txt`.
- **PawnIO** — © namazso, **GPL-2.0**. Optional system driver; install from [pawnio.eu](https://pawnio.eu/). Not redistributed in this repository.
