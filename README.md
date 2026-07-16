# SandCrab 🦀

**PC diagnostics, disk benchmarks, and upgrade advisor** for Windows.

SandCrab brings Core Temp–style CPU monitoring, GPU-Z–style graphics info, CrystalDiskMark–style storage tests, and a UserBenchmark-inspired scoring + upgrade recommender into one desktop app.

## Features

| Tab | What you get |
|-----|----------------|
| **CPU** | Model, cores/threads, platform/socket, frequency, VID, CPUID, lithography, TDP, package power, Tj.Max, per-core load %, temps (min/max/current) |
| **GPU** | Name, vendor, device IDs, driver/VBIOS, VRAM, clocks, temps, power, load, fan, PCIe, CUDA/shader specs |
| **Storage** | Drive inventory + SEQ1M Q8T1 / Q1T1 and RND4K Q32T1 / Q1T1 read/write benchmarks |
| **Summary** | Component inventory, composite scores (Overall / Gaming / Desktop / Workstation), cheap · average · expensive upgrades per part |

## Requirements

- Windows 10/11
- Python 3.10+
- Admin rights optional (some sensors need elevated access)

## Install & Run

```powershell
cd "."
python -m pip install -r requirements.txt
python main.py
```

## Sensors & accuracy

### Always available
- CPU model, cores, threads, load, frequency (via `psutil`, WMI, `py-cpuinfo`)
- GPU name/driver (WMI); full live stats on **NVIDIA** via `nvidia-smi`
- RAM, motherboard, drives (WMI)
- Disk benchmarks (pure Python I/O engine)

### Optional — LibreHardwareMonitor (recommended for temps / VID / package power)

1. Download [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases)
2. Copy `LibreHardwareMonitorLib.dll` (and dependencies if prompted) to:

   ```
   sandcrab/native/LibreHardwareMonitorLib.dll
   ```

3. Install pythonnet:

   ```powershell
   pip install pythonnet
   ```

4. Run SandCrab **as Administrator** for the best sensor coverage.

Without the DLL, CPU package temps and VID often show as `—`. Load %, clocks, and static specs still work. Power may be **estimated** from TDP × load.

### GPU notes
- **NVIDIA**: live temp, clocks, power, utilization via `nvidia-smi`
- **AMD / Intel**: name + driver from WMI; live sensors improve with LibreHardwareMonitor

## Disk benchmark notes

SandCrab’s storage tests follow CrystalDiskMark’s **profile names** (SEQ1M Q8T1, etc.) but use a different I/O engine. Numbers are useful for **relative** comparisons (before/after, drive A vs B), not for claiming parity with CDM marketing numbers.

- Prefer **1 GiB+** test size for steadier results  
- Close browsers / games while testing  
- Ensure enough free space for the temp file  

## Scores & upgrades (UserBenchmark)

SandCrab uses **official UserBenchmark developer CSVs** and the published **PC Builder** weights:

| Role | Weights |
|------|---------|
| **Gaming** | 64% GPU · 24% CPU · 7% RAM · 5% SSD |
| **Desktop** | 73% CPU · 14% GPU · 10% SSD · 3% RAM |
| **Workstation** | 54% CPU · 34% GPU · 7% RAM · 5% SSD |

Source docs:
- [Developer CSV downloads](https://www.userbenchmark.com/page/developer)
- [Performance classifications / weights](https://www.userbenchmark.com/Faq/What-are-the-UBM-performance-classifications/93)
- [PC Builder](https://www.userbenchmark.com/PCBuilder)

Component values are **Effective Speed %** from the CSVs (e.g. i9-9900K ≈ 100% CPU baseline historically).  
DCPU/WCPU specialized CPU sub-indices are **approximated** with the single published CPU Effective Speed (the public CSV has one CPU index).

Data lives in `data/userbenchmark/*.csv`.

**Automatic refresh:** on startup SandCrab checks CSV ages and re-downloads from UserBenchmark if any file is **missing** or **≥ 7 days old** (background, non-blocking).

Manual refresh:

```powershell
python scripts/update_userbenchmark_data.py           # only if stale / missing
python scripts/update_userbenchmark_data.py --force   # always download
python scripts/update_userbenchmark_data.py --days 3  # custom max age
```

Or use **Update UBM data** on the Summary tab (always forces a re-download).

Upgrade picks: **cheap / average / expensive** per part, ranked by **UBM Effective Speed gain per dollar** (prices from `data/parts_database.json` estimates — verify before buying).

## Project layout

```
main.py
requirements.txt
data/parts_database.json
sandcrab/
  collectors/     # CPU, GPU, storage, system + optional LHM bridge
  benchmarks/     # disk benchmark engine
  scoring/        # scores + upgrade advisor
  ui/             # CustomTkinter tabs
  native/         # optional LibreHardwareMonitorLib.dll
```

## License

Personal project — use and modify freely.
