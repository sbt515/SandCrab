"""UserBenchmark-style system scoring using official Effective Speed CSVs."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .ubm_db import WEIGHTS, UserBenchmarkDB, UBMPart, classify, composite, get_shared_db


@dataclass
class ComponentScore:
    category: str
    detected_name: str
    score: float  # UBM Effective Speed %
    effective_pct: float  # same as score for UBM (already %)
    rank: int | None = None
    samples: int | None = None
    url: str = ""
    matched_name: str = ""
    matched_part: dict[str, Any] | None = None
    details: str = ""
    source: str = "userbenchmark"


@dataclass
class ScoreReport:
    overall: float
    gaming: float
    desktop: float
    workstation: float
    gaming_class: str = ""
    desktop_class: str = ""
    workstation_class: str = ""
    components: list[ComponentScore] = field(default_factory=list)
    summary_bits: list[str] = field(default_factory=list)
    inventory: dict[str, Any] = field(default_factory=dict)
    data_source: str = "UserBenchmark Effective Speed (developer CSVs)"
    weights_note: str = (
        "Game 64% GPU / 24% CPU / 7% RAM / 5% SSD · "
        "Desk 73% CPU / 14% GPU / 10% SSD / 3% RAM · "
        "Work 54% CPU / 34% GPU / 7% RAM / 5% SSD"
    )
    # local_linear = FAQ-weight blend of CSV Effective Speeds;
    # pcbuilder_virtual = scraped Baseline Bench from PC Builder page
    score_mode: str = "local_linear"
    pcbuilder_url: str = ""


class SystemScorer:
    def __init__(self, db: UserBenchmarkDB | None = None) -> None:
        self.db = db or get_shared_db()

    def score(
        self,
        cpu_name: str,
        cpu_cores: int,
        cpu_threads: int,
        gpu_name: str,
        gpu_vram_mb: float | None,
        ram_gb: float,
        ram_speed: int | None,
        ram_type: str,
        storage_media: str,
        storage_gb: float,
        storage_name: str = "",
        extra: dict[str, Any] | None = None,
    ) -> ScoreReport:
        extra = extra or {}
        ram_match_speed = extra.get("ram_rated_speed") or ram_speed
        cpu_part = self.db.find_cpu(cpu_name)
        gpu_part = self.db.find_gpu(gpu_name)
        ram_part = self.db.find_ram(
            ram_gb,
            ram_match_speed if isinstance(ram_match_speed, int) else ram_speed,
            ram_type,
            part_numbers=list(extra.get("ram_part_numbers") or []),
            manufacturer=str(extra.get("ram_manufacturer") or "") or None,
            hint_name=str(extra.get("ram_product_name") or "") or None,
        )
        sto_part = self.db.find_storage(storage_name or storage_media, storage_media)

        cpu_s = float(cpu_part.benchmark) if cpu_part else _estimate_cpu(cpu_name, cpu_cores, cpu_threads)
        gpu_s = float(gpu_part.benchmark) if gpu_part else _estimate_gpu(gpu_name, gpu_vram_mb)
        ram_s = float(ram_part.benchmark) if ram_part else _estimate_ram(ram_gb, ram_speed, ram_type)
        sto_s = float(sto_part.benchmark) if sto_part else _estimate_storage(storage_media, storage_gb)

        comps = [
            _comp("CPU", cpu_name, cpu_s, cpu_part),
            _comp("GPU", gpu_name, gpu_s, gpu_part),
            _comp(
                "RAM",
                f"{ram_gb:.0f} GB {ram_type} @ {ram_speed or '—'} MHz",
                ram_s,
                ram_part,
            ),
            _comp(
                "Storage",
                storage_name or f"{storage_media} ({storage_gb:.0f} GB)",
                sto_s,
                sto_part,
            ),
        ]

        values = {"cpu": cpu_s, "gpu": gpu_s, "ram": ram_s, "ssd": sto_s}
        # Local FAQ-weight blend (component Effective Speeds). Matches the published
        # weight table but NOT always the website Virtual Benchmarks numbers.
        gaming = composite(WEIGHTS["gaming"], values)
        desktop = composite(WEIGHTS["desktop"], values)
        workstation = composite(WEIGHTS["workstation"], values)
        score_mode = "local_linear"
        pcbuilder_url = ""

        # Prefer authoritative PC Builder Virtual Benchmarks when provided
        vb = extra.get("virtual_benchmarks")
        if isinstance(vb, dict):
            try:
                gaming = float(vb["gaming"])
                desktop = float(vb["desktop"])
                workstation = float(vb["workstation"])
                score_mode = "pcbuilder_virtual"
                pcbuilder_url = str(extra.get("pcbuilder_url") or "")
            except (KeyError, TypeError, ValueError):
                pass

        # Overall: balanced blend of the three UBM roles (SandCrab-only rollup)
        overall = 0.45 * gaming + 0.30 * desktop + 0.25 * workstation

        bits = [
            "Component bars use UserBenchmark Effective Speed from official developer CSVs.",
        ]
        if score_mode == "pcbuilder_virtual":
            bits.append(
                "Game / Desk / Work % match UserBenchmark PC Builder Virtual Benchmarks "
                "(scraped from the same deep-link as Open PC Builder)."
            )
        else:
            bits.append(
                "Game / Desk / Work % are a local FAQ-weight blend of CSV Effective Speeds. "
                "The website Virtual Benchmarks use a separate server model (DCPU/WCPU etc.) "
                "and may differ — use Open PC Builder for exact site numbers, or wait for "
                "network resolve to pull Virtual Benchmarks."
            )
        if not cpu_part:
            bits.append(f"CPU not found in UBM CSV — estimated Effective Speed ({cpu_s:.1f}%).")
        if not gpu_part:
            bits.append(f"GPU not found in UBM CSV — estimated Effective Speed ({gpu_s:.1f}%).")
        if not sto_part:
            bits.append("Storage kit matched loosely or estimated.")
        if gpu_s < cpu_s * 0.55:
            bits.append("GPU is the primary gaming bottleneck relative to CPU Effective Speed.")
        elif cpu_s < gpu_s * 0.55:
            bits.append("CPU Effective Speed may limit a much faster GPU in CPU-bound titles.")
        if ram_gb < 16:
            bits.append("Less than 16 GB RAM — strong upgrade candidate.")
        if "hdd" in (storage_media or "").lower():
            bits.append("Boot drive appears to be HDD — an SSD would transform snappiness.")

        return ScoreReport(
            overall=overall,
            gaming=gaming,
            desktop=desktop,
            workstation=workstation,
            gaming_class=classify(gaming),
            desktop_class=classify(desktop),
            workstation_class=classify(workstation),
            components=comps,
            summary_bits=bits,
            score_mode=score_mode,
            pcbuilder_url=pcbuilder_url,
            inventory={
                "cpu": cpu_name,
                "gpu": gpu_name,
                "ram_gb": ram_gb,
                "ram_speed": ram_speed,
                "ram_type": ram_type,
                "storage": storage_media,
                "storage_name": storage_name,
                "storage_gb": storage_gb,
                "cpu_socket": _guess_socket(cpu_name),
                "raw_scores": {
                    "cpu": cpu_s,
                    "gpu": gpu_s,
                    "ram": ram_s,
                    "storage": sto_s,
                },
                "ubm_matches": {
                    "cpu": cpu_part.display_name if cpu_part else None,
                    "gpu": gpu_part.display_name if gpu_part else None,
                    "ram": ram_part.display_name if ram_part else None,
                    "storage": sto_part.display_name if sto_part else None,
                },
                **{
                    k: v
                    for k, v in extra.items()
                    if k
                    not in (
                        "virtual_benchmarks",
                        "pcbuilder_url",
                        "ram_part_numbers",
                        "ram_manufacturer",
                        "ram_product_name",
                        "ram_rated_speed",
                    )
                },
            },
        )


def _comp(category: str, detected: str, score: float, part: UBMPart | None) -> ComponentScore:
    return ComponentScore(
        category=category,
        detected_name=detected,
        score=score,
        effective_pct=score,
        rank=part.rank if part else None,
        samples=part.samples if part else None,
        url=part.url if part else "",
        matched_name=part.display_name if part else "",
        matched_part=(
            {
                "brand": part.brand,
                "model": part.model,
                "rank": part.rank,
                "benchmark": part.benchmark,
                "samples": part.samples,
                "url": part.url,
            }
            if part
            else None
        ),
        details=f"UBM Effective Speed {score:.1f}%" + (f" · Rank #{part.rank}" if part else " · estimated"),
        source="userbenchmark" if part else "estimate",
    )


def _estimate_cpu(name: str, cores: int, threads: int) -> float:
    # Rough Effective Speed estimate if CSV miss (i9-9900K ≈ 100 historically)
    base = 40 + cores * 4 + threads * 1.5
    n = name.lower()
    if "x3d" in n:
        base *= 1.12
    if "i9" in n or "ryzen 9" in n:
        base *= 1.08
    return float(min(140, max(15, base)))


def _estimate_gpu(name: str, vram_mb: float | None) -> float:
    n = name.lower()
    score = 20.0
    mapping = [
        ("5090", 183), ("5080", 150), ("5070 ti", 120), ("5070", 100),
        ("4090", 160), ("4080", 125), ("4070 ti", 100), ("4070", 85),
        ("4060 ti", 70), ("4060", 55), ("3090", 95), ("3080", 90),
        ("3070", 75), ("3060 ti", 65), ("3060", 50),
        ("2080 ti", 64), ("2080", 55), ("2070", 48), ("2060", 40),
        ("1660", 32), ("1080 ti", 40), ("1080", 35),
        ("7900 xtx", 130), ("7900 xt", 115), ("7800 xt", 95),
        ("7700 xt", 80), ("7600", 55), ("6800 xt", 85), ("6700 xt", 70),
    ]
    for key, val in mapping:
        if key in n:
            score = float(val)
            break
    if vram_mb and vram_mb >= 12000:
        score *= 1.03
    return float(min(200, max(5, score)))


def _estimate_ram(capacity_gb: float, speed_mhz: int | None, mem_type: str) -> float:
    score = min(90.0, 30 + capacity_gb * 1.2)
    if speed_mhz:
        score += min(40, speed_mhz / 100.0)
    if "DDR5" in (mem_type or "").upper():
        score *= 1.1
    return float(min(200, max(20, score)))


def _estimate_storage(media: str, capacity_gb: float) -> float:
    m = (media or "").lower()
    if "nvme" in m:
        base = 200.0
    elif "ssd" in m:
        base = 90.0
    elif "hdd" in m:
        base = 40.0
    else:
        base = 70.0
    if capacity_gb >= 2000:
        base *= 1.05
    return float(base)


def _guess_socket(cpu_name: str) -> str | None:
    import re

    n = cpu_name.lower()
    if re.search(r"ryzen .+[79]\d{3}", n):
        return "AM5"
    if "ryzen" in n:
        return "AM4"
    m = re.search(r"i[3579]-(\d{2})", n)
    if m:
        gen = int(m.group(1))
        if gen >= 12:
            return "LGA1700"
        if gen >= 10:
            return "LGA1200"
        if gen >= 8:
            return "LGA1151"
    return None
