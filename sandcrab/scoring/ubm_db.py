"""UserBenchmark Effective Speed database (official developer CSVs).

Data source (public developer resources):
  https://www.userbenchmark.com/page/developer
  CSV fields: Type, Part Number, Brand, Model, Rank, Benchmark, Samples, URL

PC Builder category weights (published FAQ):
  Gaming:      64% GPU + 24% CPU  + 7% RAM + 5% SSD
  Desktop:     73% DCPU + 14% GPU + 10% SSD + 3% RAM
  Workstation: 54% WCPU + 34% GPU + 7% RAM + 5% SSD

DCPU/WCPU are specialized CPU sub-indices on UBM. The public CSV exposes a
single Effective Speed per CPU, so SandCrab uses that value for CPU / DCPU /
WCPU (documented approximation).
"""

from __future__ import annotations

import csv
import logging
import re
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

UBM_CSV_URLS = {
    "CPU": "https://www.userbenchmark.com/resources/download/csv/CPU_UserBenchmarks.csv",
    "GPU": "https://www.userbenchmark.com/resources/download/csv/GPU_UserBenchmarks.csv",
    "SSD": "https://www.userbenchmark.com/resources/download/csv/SSD_UserBenchmarks.csv",
    "HDD": "https://www.userbenchmark.com/resources/download/csv/HDD_UserBenchmarks.csv",
    "RAM": "https://www.userbenchmark.com/resources/download/csv/RAM_UserBenchmarks.csv",
    "USB": "https://www.userbenchmark.com/resources/download/csv/USB_UserBenchmarks.csv",
}

# Auto-refresh when any required CSV is older than this (or missing).
DEFAULT_MAX_AGE_DAYS = 7

# Published PC Builder weights (UserBenchmark FAQ #93)
WEIGHTS = {
    "gaming": {"gpu": 0.64, "cpu": 0.24, "ram": 0.07, "ssd": 0.05},
    "desktop": {"cpu": 0.73, "gpu": 0.14, "ssd": 0.10, "ram": 0.03},
    "workstation": {"cpu": 0.54, "gpu": 0.34, "ram": 0.07, "ssd": 0.05},
}

# Classification hierarchy thresholds (score %, higher is better)
CLASSIFICATIONS = [
    (100, "UFO"),
    (90, "Nuclear submarine"),
    (80, "Aircraft carrier"),
    (70, "Battleship"),
    (65, "Battle cruiser"),
    (60, "Destroyer"),
    (55, "Gunboat"),
    (45, "Yacht"),
    (40, "Speed boat"),
    (35, "Jet ski"),
    (30, "Sail boat"),
    (25, "Raft"),
    (15, "Surfboard"),
    (0, "Tree trunk"),
]


@dataclass
class UBMPart:
    type: str
    part_number: str
    brand: str
    model: str
    rank: int
    benchmark: float  # Effective Speed %
    samples: int
    url: str

    @property
    def display_name(self) -> str:
        return f"{self.brand} {self.model}".strip()


def data_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "data" / "userbenchmark"


def classify(score: float) -> str:
    for threshold, name in CLASSIFICATIONS:
        if score >= threshold:
            return name
    return "Tree trunk"


def _normalize(s: str) -> str:
    s = s.lower()
    s = s.replace("intel(r)", " ").replace("intel®", " ")
    s = s.replace("core(tm)", " ").replace("core™", " ")
    s = s.replace("amd", " ").replace("nvidia", " ").replace("geforce", " ")
    s = s.replace("radeon", " ").replace("(r)", " ").replace("®", " ")
    s = s.replace("cpu @", " ").replace("cpu", " ")
    s = re.sub(r"[^a-z0-9.+]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _model_tokens(s: str) -> set[str]:
    n = _normalize(s)
    tokens = set(re.findall(r"[a-z]*\d{3,5}[a-z0-9]*", n))
    # keep multi-word product markers
    for extra in ("x3d", "ti", "super", "xtx", "xt", "pro", "evo", "nvme"):
        if extra in n:
            tokens.add(extra)
    return {t for t in tokens if len(t) >= 2}


class UserBenchmarkDB:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root or data_dir()
        self.parts: dict[str, list[UBMPart]] = {
            k: [] for k in ("CPU", "GPU", "SSD", "HDD", "RAM", "USB")
        }
        self.loaded = False
        self.load()

    def load(self) -> None:
        self.parts = {k: [] for k in self.parts}
        self.loaded = False
        if not self.root.exists():
            logger.warning("UserBenchmark data folder missing: %s", self.root)
            return
        for cat in self.parts:
            path = self.root / f"{cat}_UserBenchmarks.csv"
            if not path.exists():
                logger.warning("Missing UBM CSV: %s", path)
                continue
            try:
                with open(path, encoding="utf-8", errors="replace", newline="") as fh:
                    reader = csv.DictReader(fh)
                    for row in reader:
                        try:
                            bench = float(row.get("Benchmark") or 0)
                            rank = int(float(row.get("Rank") or 0))
                            samples = int(float(row.get("Samples") or 0))
                        except Exception:
                            continue
                        self.parts[cat].append(
                            UBMPart(
                                type=(row.get("Type") or cat).strip(),
                                part_number=(row.get("Part Number") or "").strip(),
                                brand=(row.get("Brand") or "").strip(),
                                model=(row.get("Model") or "").strip(),
                                rank=rank,
                                benchmark=bench,
                                samples=samples,
                                url=(row.get("URL") or "").strip(),
                            )
                        )
            except Exception as exc:
                logger.warning("Failed loading %s: %s", path, exc)
        self.loaded = any(self.parts.values())
        logger.info(
            "UserBenchmark DB loaded: %s",
            {k: len(v) for k, v in self.parts.items()},
        )

    def csv_path(self, category: str) -> Path:
        return self.root / f"{category}_UserBenchmarks.csv"

    def required_csv_paths(self) -> list[Path]:
        return [self.csv_path(cat) for cat in UBM_CSV_URLS]

    @staticmethod
    def file_age_days(path: Path) -> float | None:
        """Age of a file in days, or None if missing."""
        if not path.exists():
            return None
        try:
            mtime = path.stat().st_mtime
            return max(0.0, (time.time() - mtime) / 86400.0)
        except OSError:
            return None

    def csv_ages_days(self) -> dict[str, float | None]:
        """Per-category age in days (None = missing)."""
        return {cat: self.file_age_days(self.csv_path(cat)) for cat in UBM_CSV_URLS}

    def oldest_csv_age_days(self) -> float | None:
        """Oldest present CSV age in days. None if any required file is missing."""
        ages = self.csv_ages_days()
        if any(v is None for v in ages.values()):
            return None
        return max(ages.values())  # type: ignore[arg-type, return-value]

    def needs_refresh(self, max_age_days: float = DEFAULT_MAX_AGE_DAYS) -> bool:
        """True if any CSV is missing or older than max_age_days."""
        if max_age_days < 0:
            return False
        for age in self.csv_ages_days().values():
            if age is None or age >= max_age_days:
                return True
        if not self.loaded:
            return True
        return False

    def download_files(self, timeout: int = 60) -> dict[str, str]:
        """Download official CSVs. Does not reload the in-memory tables.

        The collector thread calls ``load()`` after this returns so a download
        thread never mutates ``self.parts`` while a score is running.
        """
        self.root.mkdir(parents=True, exist_ok=True)
        status: dict[str, str] = {}
        headers = {"User-Agent": "SandCrab/1.0 (UserBenchmark CSV refresh; local desktop app)"}
        for cat, url in UBM_CSV_URLS.items():
            dest = self.csv_path(cat)
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = resp.read()
                if not data or len(data) < 64:
                    raise RuntimeError("empty or tiny response")
                # Write atomically so a failed download doesn't wipe a good file
                tmp = dest.with_suffix(dest.suffix + ".tmp")
                tmp.write_bytes(data)
                tmp.replace(dest)
                status[cat] = f"ok ({dest.stat().st_size} bytes)"
            except Exception as exc:
                status[cat] = f"error: {exc}"
                logger.warning("UBM download failed for %s: %s", cat, exc)
        return status

    def download(self, timeout: int = 60) -> dict[str, str]:
        """Download/refresh official CSVs and reload them. Returns status per category."""
        status = self.download_files(timeout=timeout)
        self.load()
        return status

    def ensure_fresh(
        self,
        max_age_days: float = DEFAULT_MAX_AGE_DAYS,
        *,
        force: bool = False,
        timeout: int = 60,
    ) -> dict[str, Any]:
        """Refresh CSVs if missing/stale (or force=True). Reloads DB when downloading.

        Returns a result dict:
          action: "skipped" | "downloaded" | "failed"
          reason: human-readable
          max_age_days, oldest_age_days, status (per-file download messages)
        """
        ages = self.csv_ages_days()
        oldest = self.oldest_csv_age_days()
        missing = [cat for cat, age in ages.items() if age is None]

        if not force and not self.needs_refresh(max_age_days):
            return {
                "action": "skipped",
                "reason": f"CSVs are fresh (oldest ~{oldest:.1f} days; limit {max_age_days:g})",
                "max_age_days": max_age_days,
                "oldest_age_days": oldest,
                "ages_days": ages,
                "status": {},
            }

        if force:
            reason = "forced refresh"
        elif missing:
            reason = f"missing files: {', '.join(missing)}"
        else:
            reason = f"stale data (oldest ~{oldest:.1f} days ≥ {max_age_days:g})"

        logger.info("UserBenchmark CSV refresh: %s", reason)
        status = self.download(timeout=timeout)
        errors = [k for k, v in status.items() if str(v).startswith("error")]
        action = "failed" if errors and not self.loaded else "downloaded"
        if errors and self.loaded:
            # Partial success still usable
            action = "downloaded"
        return {
            "action": action,
            "reason": reason,
            "max_age_days": max_age_days,
            "oldest_age_days": self.oldest_csv_age_days(),
            "ages_days": self.csv_ages_days(),
            "status": status,
            "errors": errors,
            "counts": {k: len(v) for k, v in self.parts.items()},
        }

    def all(self, category: str) -> list[UBMPart]:
        return list(self.parts.get(category.upper(), []))

    def find(self, category: str, name: str) -> UBMPart | None:
        if not name:
            return None
        cat = category.upper()
        items = self.parts.get(cat) or []
        if not items:
            return None

        n = _normalize(name)
        name_tokens = _model_tokens(name)
        best: UBMPart | None = None
        best_score = 0.0

        for part in items:
            pn = _normalize(f"{part.brand} {part.model}")
            pm = _normalize(part.model)
            score = 0.0

            if pm == n or pn == n:
                score = 10_000
            elif pm and pm in n:
                # Prefer longer model substring matches
                score = 5_000 + len(pm) * 10
            elif n and n in pm:
                score = 3_000 + len(n) * 5
            else:
                part_tokens = _model_tokens(part.model)
                shared = name_tokens & part_tokens
                if not shared:
                    continue
                # Model number hits are strongest (e.g. 9900k, 2080ti)
                strong = {t for t in shared if re.search(r"\d{3,}", t)}
                score = 100 * len(shared) + 400 * len(strong)
                # Prefer generic models over AIB SKUs when tokens equal
                if part.brand.lower() in ("nvidia", "amd", "intel", "samsung", "wd", "seagate", "crucial", "kingston", "corsair", "g.skill", "team"):
                    score += 30
                # Prefer more samples as tie-breaker
                score += min(part.samples, 50_000) / 50_000.0

            # Prefer higher sample counts slightly when scores close
            score += min(part.samples, 100_000) / 1_000_000.0

            if score > best_score:
                best_score = score
                best = part

        # Require a meaningful match
        if best_score < 120:
            return None
        return best

    def find_cpu(self, name: str) -> UBMPart | None:
        return self.find("CPU", name)

    def find_gpu(self, name: str) -> UBMPart | None:
        # Prefer base chip name over vendor SKU noise
        cleaned = re.sub(r"\b(geforce|nvidia|amd|radeon)\b", " ", name, flags=re.I)
        hit = self.find("GPU", cleaned) or self.find("GPU", name)
        return hit

    def find_ssd(self, name: str) -> UBMPart | None:
        return self.find("SSD", name)

    def find_hdd(self, name: str) -> UBMPart | None:
        return self.find("HDD", name)

    def find_storage(self, name: str, media_type: str = "") -> UBMPart | None:
        media = (media_type or "").lower()
        if "hdd" in media or "hard" in media:
            cats = ("HDD", "SSD")
        elif "nvme" in media or "ssd" in media:
            cats = ("SSD", "HDD")
        else:
            cats = ("SSD", "HDD")

        # Prefer capacity-aware match
        cap = _capacity_gb_from_text(name)
        best: UBMPart | None = None
        best_score = -1.0
        for cat in cats:
            for part in self.parts.get(cat) or []:
                score = _name_match_score(name, part)
                if score < 120:
                    continue
                pcap = _capacity_gb_from_text(part.model)
                if cap and pcap:
                    # Strong bonus for same capacity class
                    if abs(cap - pcap) <= 50:
                        score += 2000
                    elif abs(cap - pcap) <= 600:
                        score += 200
                    else:
                        score -= 100
                score += min(part.samples, 100_000) / 1_000_000.0
                if score > best_score:
                    best_score = score
                    best = part
            if best and best_score >= 500:
                break
        return best

    def find_ram_by_part_number(self, part_number: str) -> UBMPart | None:
        pn = _normalize_part_number(part_number)
        if len(pn) < 6:
            return None
        items = self.parts.get("RAM") or []
        exact: list[UBMPart] = []
        fuzzy: list[tuple[int, UBMPart]] = []
        core = _part_number_core(pn)
        for part in items:
            ppn = _normalize_part_number(part.part_number)
            if not ppn:
                continue
            if ppn == pn:
                exact.append(part)
                continue
            pcore = _part_number_core(ppn)
            if len(core) < 8 or len(pcore) < 8:
                continue
            common = _common_prefix(core, pcore)
            # Stick vs kit SKUs share a long prefix (HX421C14FB / HX421C14FBK4/32).
            # Reject short prefixes like "F4-" matching every G.Skill DDR4 kit.
            if len(common) >= 10:
                fuzzy.append((len(common), part))
        if exact:
            exact.sort(key=lambda p: p.samples, reverse=True)
            return exact[0]
        if fuzzy:
            fuzzy.sort(key=lambda x: (x[0], x[1].samples), reverse=True)
            return fuzzy[0][1]
        return None

    def find_ram(
        self,
        capacity_gb: float,
        speed_mhz: int | None,
        mem_type: str,
        part_numbers: list[str] | None = None,
        manufacturer: str | None = None,
        hint_name: str | None = None,
    ) -> UBMPart | None:
        """Best-effort RAM kit match from SPD part numbers, then capacity / type / speed."""
        items = self.parts.get("RAM") or []
        if not items:
            return None

        # SPD part numbers are the strongest signal (WMI Speed is often JEDEC, not XMP).
        pn_hits: list[UBMPart] = []
        for pn in part_numbers or []:
            hit = self.find_ram_by_part_number(pn)
            if hit:
                pn_hits.append(hit)
        if pn_hits:
            cap = int(round(capacity_gb)) if capacity_gb else 0
            if cap:
                pn_hits.sort(
                    key=lambda p: (
                        -abs((_ram_kit_capacity(p) or cap) - cap),
                        p.samples,
                    ),
                    reverse=True,
                )
            return pn_hits[0]

        type_key = ""
        mt = (mem_type or "").upper()
        if "DDR5" in mt:
            type_key = "ddr5"
        elif "DDR4" in mt:
            type_key = "ddr4"
        elif "DDR3" in mt:
            type_key = "ddr3"

        cap = int(round(capacity_gb))
        mfr_n = _normalize(manufacturer or "")
        hint_n = _normalize(hint_name or "")
        candidates: list[tuple[float, UBMPart]] = []
        for part in items:
            blob = _normalize(f"{part.brand} {part.model}")
            score = 0.0
            if type_key and type_key in blob:
                score += 50
            elif type_key:
                score -= 30

            kit_cap = _ram_kit_capacity(part)
            if kit_cap:
                if kit_cap == cap:
                    score += 80
                elif abs(kit_cap - cap) <= 8:
                    score += 40
                else:
                    score -= abs(kit_cap - cap) / 4.0
            elif re.search(rf"\b{cap}\s*gb\b", blob):
                score += 50

            if speed_mhz:
                if str(int(speed_mhz)) in blob:
                    score += 40
                else:
                    for s in (speed_mhz - 200, speed_mhz + 200, speed_mhz - 400, speed_mhz + 400):
                        if s > 0 and str(int(s)) in blob:
                            score += 18
                            break
            if mfr_n and (mfr_n in _normalize(part.brand) or _normalize(part.brand) in mfr_n):
                score += 35
            if hint_n:
                # Token overlap with decoded product name (e.g. "gskill ripjaws v ddr4 3200")
                hint_toks = set(hint_n.split())
                blob_toks = set(blob.split())
                shared = hint_toks & blob_toks
                if shared:
                    score += 12 * len(shared)
                series = {"ripjaws", "trident", "fury", "vengeance", "predator", "dominator", "aegis", "flare", "ballistix"}
                if hint_toks & series & blob_toks:
                    score += 90
                elif hint_toks & series and not (series & blob_toks):
                    score -= 40
            score += min(part.samples, 20_000) / 20_000.0
            if score >= 50:
                candidates.append((score + part.benchmark / 1000.0, part))

        if not candidates:
            typed = [
                p
                for p in items
                if type_key in _normalize(p.model) or type_key in _normalize(p.brand)
            ]
            pool = typed or items
            pool = sorted(pool, key=lambda p: p.samples, reverse=True)
            return pool[0] if pool else None

        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]

    def better_parts(
        self,
        category: str,
        current_bench: float,
        limit: int = 80,
    ) -> list[UBMPart]:
        items = [p for p in self.all(category) if p.benchmark > current_bench + 0.5]
        # de-dupe by model, keep highest samples
        best_by_model: dict[str, UBMPart] = {}
        for p in items:
            key = _normalize(p.model)
            prev = best_by_model.get(key)
            if prev is None or p.samples > prev.samples or (
                p.samples == prev.samples and p.benchmark > prev.benchmark
            ):
                best_by_model[key] = p
        uniq = list(best_by_model.values())
        uniq.sort(key=lambda p: p.benchmark)
        return uniq[:limit] if limit else uniq


def composite(weights: dict[str, float], values: dict[str, float | None]) -> float:
    """Weighted average; renormalizes over components that have values."""
    present = {k: float(values[k]) for k in weights if values.get(k) is not None}
    if not present:
        return 0.0
    wsum = sum(weights[k] for k in present)
    if wsum <= 0:
        return 0.0
    return sum(weights[k] / wsum * present[k] for k in present)


def _common_prefix(a: str, b: str) -> str:
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return a[:i]


def _normalize_part_number(pn: str) -> str:
    return re.sub(r"\s+", "", (pn or "").strip()).upper()


def _part_number_core(pn: str) -> str:
    """Strip kit-size suffixes so HX421C14FBK4/32 matches HX421C14FB/8."""
    s = _normalize_part_number(pn)
    s = re.sub(r"/\d+$", "", s)
    s = re.sub(r"K\d+$", "", s)
    return s


def _ram_kit_capacity(part: UBMPart) -> float:
    blob = _normalize(f"{part.brand} {part.model} {part.part_number}")
    m = re.search(r"(\d+)\s*x\s*(\d+)\s*gb", blob)
    if m:
        return float(int(m.group(1)) * int(m.group(2)))
    return _capacity_gb_from_text(part.model)


_SHARED_DB: UserBenchmarkDB | None = None


def get_shared_db() -> UserBenchmarkDB:
    global _SHARED_DB
    if _SHARED_DB is None:
        _SHARED_DB = UserBenchmarkDB()
    return _SHARED_DB


def short_ram_label(name: str) -> str:
    """Drop kit geometry / CAS from a UBM display name for summary cards."""
    s = (name or "").strip()
    s = re.sub(r"\s+\d+\s*x\s*\d+\s*GB\b", "", s, flags=re.I)
    s = re.sub(r"\s+C\d+\b", "", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip()


def _capacity_gb_from_text(text: str) -> float:
    t = text.lower().replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*tb", t)
    if m:
        return float(m.group(1)) * 1000.0
    m = re.search(r"(\d+(?:\.\d+)?)\s*gb", t)
    if m:
        return float(m.group(1))
    return 0.0


def _name_match_score(query: str, part: UBMPart) -> float:
    n = _normalize(query)
    pm = _normalize(part.model)
    pn = _normalize(f"{part.brand} {part.model}")
    if not pm:
        return 0.0
    if pm == n or pn == n:
        return 10_000.0
    if pm in n:
        return 5_000.0 + len(pm) * 10
    if n and n in pm:
        return 3_000.0 + len(n) * 5
    name_tokens = _model_tokens(query)
    part_tokens = _model_tokens(part.model)
    shared = name_tokens & part_tokens
    if not shared:
        return 0.0
    strong = {t for t in shared if re.search(r"\d{3,}", t)}
    score = 100.0 * len(shared) + 400.0 * len(strong)
    if part.brand.lower() in (
        "nvidia",
        "amd",
        "intel",
        "samsung",
        "wd",
        "seagate",
        "crucial",
        "kingston",
        "corsair",
        "g.skill",
        "team",
    ):
        score += 30
    return score
