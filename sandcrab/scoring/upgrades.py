"""Upgrade recommendations ranked by UserBenchmark Effective Speed gain / $."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .parts_db import PartsDatabase
from .scorer import ScoreReport
from .ubm_db import UserBenchmarkDB, UBMPart


@dataclass
class UpgradeOption:
    tier: str  # cheap | average | expensive
    category: str
    part_name: str
    price: float
    score: float  # UBM Effective Speed %
    score_gain: float
    value_ratio: float  # score_gain / price
    reason: str
    rank: int | None = None
    url: str = ""
    part: dict[str, Any] = field(default_factory=dict)


@dataclass
class UpgradePlan:
    options: dict[str, list[UpgradeOption]]
    best_value: UpgradeOption | None = None
    notes: list[str] = field(default_factory=list)


class UpgradeAdvisor:
    def __init__(
        self,
        ubm: UserBenchmarkDB | None = None,
        price_db: PartsDatabase | None = None,
    ) -> None:
        self.ubm = ubm or UserBenchmarkDB()
        self.price_db = price_db or PartsDatabase()

    def recommend(self, report: ScoreReport) -> UpgradePlan:
        inv = report.inventory
        raw = inv.get("raw_scores") or {}
        current = {
            "cpu": float(raw.get("cpu") or 0),
            "gpu": float(raw.get("gpu") or 0),
            "ram": float(raw.get("ram") or 0),
            "storage": float(raw.get("storage") or 0),
        }
        socket = inv.get("cpu_socket")
        ram_type = inv.get("ram_type") or ""
        media = inv.get("storage") or ""

        options = {
            "cpu": self._cpu_upgrades(current["cpu"], socket),
            "gpu": self._gpu_upgrades(current["gpu"]),
            "ram": self._ram_upgrades(current["ram"], ram_type, float(inv.get("ram_gb") or 0)),
            "storage": self._storage_upgrades(current["storage"], media),
        }

        flat = [o for cat in options.values() for o in cat if o.price > 0]
        best = max(flat, key=lambda o: o.value_ratio) if flat else None

        notes = [
            "Effective Speed ranks come from UserBenchmark developer CSVs.",
            "Prices are approximate consumer street estimates — always verify on Amazon before buying.",
            "Storage picks are limited to common retail NVMe/SATA SSDs (Optane/enterprise excluded).",
            "CPU upgrades prefer same socket when possible; otherwise note a platform jump.",
            "See https://www.userbenchmark.com/PCBuilder for the online PC Builder.",
        ]
        if socket:
            notes.append(f"Inferred CPU socket: {socket}.")
        if best:
            notes.append(
                f"Best value pick: {best.part_name} (+{best.score_gain:.1f}% Effective Speed / ${best.price:.0f})."
            )

        return UpgradePlan(options=options, best_value=best, notes=notes)

    def _price_for(self, category: str, ubm_part: UBMPart) -> float | None:
        """Map UBM part to approximate retail street price (USD)."""
        name = ubm_part.display_name
        hit = None
        if category == "cpu":
            hit = self.price_db.find_cpu(name) or self.price_db.find_cpu(ubm_part.model)
        elif category == "gpu":
            hit = self.price_db.find_gpu(name) or self.price_db.find_gpu(ubm_part.model)
        elif category == "ram":
            for p in self.price_db.all("ram"):
                pn = _normalize(p.get("name", ""))
                nn = _normalize(name)
                if pn and (pn in nn or nn in pn):
                    hit = p
                    break
        elif category in ("storage", "ssd", "hdd"):
            # Never use the old loose "nvme/gen3" token match — it priced Optane at $60.
            hit = _match_storage_price_row(self.price_db, ubm_part)
            if hit and hit.get("price"):
                return float(hit["price"])
            return _estimate_ssd_price(ubm_part)

        if hit and hit.get("price"):
            return float(hit["price"])
        return _estimate_price(category, ubm_part)

    def _pick_tiers(
        self,
        candidates: list[tuple[UBMPart, float]],
        current: float,
        category: str,
        reason_fn,
    ) -> list[UpgradeOption]:
        """candidates: (ubm_part, price) sorted by price."""
        if not candidates:
            return []
        candidates = sorted(candidates, key=lambda x: x[1])
        n = len(candidates)
        third = max(1, n // 3)
        bands = {
            "cheap": candidates[:third],
            "average": candidates[third : 2 * third] or candidates[third:],
            "expensive": candidates[2 * third :] or candidates[-1:],
        }

        def value(item: tuple[UBMPart, float]) -> float:
            part, price = item
            gain = part.benchmark - current
            return gain / max(price, 1.0)

        out: list[UpgradeOption] = []
        seen: set[str] = set()
        for tier, band in bands.items():
            if not band:
                continue
            pool = [c for c in band if c[0].display_name not in seen] or [
                c for c in candidates if c[0].display_name not in seen
            ]
            if not pool:
                continue
            if tier == "expensive":
                pick = max(pool, key=lambda c: c[0].benchmark)
            elif tier == "cheap":
                pick = max(pool, key=value)
            else:
                pick = max(pool, key=lambda c: value(c) * 0.7 + (c[0].benchmark - current) / 200.0)
            part, price = pick
            if part.display_name in seen:
                continue
            seen.add(part.display_name)
            gain = part.benchmark - current
            out.append(
                UpgradeOption(
                    tier=tier,
                    category=category,
                    part_name=part.display_name,
                    price=price,
                    score=part.benchmark,
                    score_gain=gain,
                    value_ratio=gain / max(price, 1.0),
                    reason=reason_fn(part, gain, tier, price),
                    rank=part.rank,
                    url=part.url,
                    part={
                        "brand": part.brand,
                        "model": part.model,
                        "benchmark": part.benchmark,
                        "rank": part.rank,
                        "url": part.url,
                    },
                )
            )
        order = {"cheap": 0, "average": 1, "expensive": 2}
        out.sort(key=lambda o: order.get(o.tier, 9))
        return out[:3]

    def _cpu_upgrades(self, current: float, socket: str | None) -> list[UpgradeOption]:
        better = self.ubm.better_parts("CPU", current, limit=120)
        # Prefer desktop retail parts — exclude mobile suffixes
        desktopish = []
        for p in better:
            m = p.model
            if re.search(
                r"(HX|HK|HH|HS|H$|U$|G\d|Ultra \d \d{3}H|mobile|Laptop)",
                m,
                re.I,
            ) and not re.search(r"(X3D|^\s*Core i[3579]-\d{4,5}K|Ryzen \d \d{4}X)", m, re.I):
                # still allow if it's clearly a desktop K/X/X3D
                if not re.search(r"\d{4,5}K[FS]?$|\d{4}X3D|\d{4}X$|\d{4}XT$", m, re.I):
                    continue
            if re.search(r"\b(HX|HK)\b", m, re.I):
                continue
            desktopish.append(p)
        pool = desktopish or better

        def priced(parts: list[UBMPart]) -> list[tuple[UBMPart, float]]:
            out = []
            for p in parts:
                price = self._price_for("cpu", p)
                if price and price > 0:
                    out.append((p, price))
            return out

        # Socket filter is soft — we don't have socket in UBM CSV reliably
        same_first = pool
        if socket:
            # Use price DB socket metadata when available
            sock = socket.replace(" ", "").upper()
            tagged = []
            for p in pool:
                hit = self.price_db.find_cpu(p.model) or self.price_db.find_cpu(p.display_name)
                if hit:
                    hs = str(hit.get("socket", "")).replace(" ", "").upper()
                    if hs == sock or sock in hs or hs in sock:
                        tagged.append(p)
            if tagged:
                same_first = tagged + [p for p in pool if p not in tagged]

        candidates = priced(same_first[:80])
        if len(candidates) < 3:
            candidates = priced(pool[:100])

        def reason(part, gain, tier, price):
            hit = self.price_db.find_cpu(part.model)
            sock = (hit or {}).get("socket")
            board = f"Socket {sock}." if sock else "Check motherboard compatibility."
            return (
                f"{tier.title()} UBM upgrade: {part.benchmark:.1f}% Effective Speed "
                f"(+{gain:.1f} pts) · rank #{part.rank} · ~${price:.0f}. {board}"
            )

        return self._pick_tiers(candidates, current, "cpu", reason)

    def _gpu_upgrades(self, current: float) -> list[UpgradeOption]:
        better = self.ubm.better_parts("GPU", current, limit=150)
        # Prefer Nvidia/AMD reference-style rows; collapse AIB duplicates by chip
        by_chip: dict[str, UBMPart] = {}

        def rank_key(x: UBMPart) -> tuple:
            brand = x.brand.lower()
            brand_bonus = 2 if brand in ("nvidia", "amd", "intel") else 0
            # short clean model like "RTX 4070 Ti" beats long AIB names
            clean = 1 if len(x.model) < 28 and not re.search(
                r"ftw|ventus|gaming|trio|swift|eagle|nitro|pulse|challenger|amp|strix",
                x.model,
                re.I,
            ) else 0
            return (brand_bonus, clean, x.samples, -len(x.model), x.benchmark)

        for p in better:
            m = re.search(
                r"((?:rtx|gtx|rx)\s*-?\s*\d{3,4}(?:\s*-?\s*(?:ti|super|xtx|xt))?)",
                p.model,
                re.I,
            )
            if m:
                chip = re.sub(r"[\s\-]+", " ", m.group(1).lower()).strip()
            else:
                chip = _normalize(p.model)
            # Skip laptop SKUs for upgrade suggestions
            if re.search(r"laptop|mobile|max-q", p.model, re.I):
                continue
            prev = by_chip.get(chip)
            if prev is None or rank_key(p) > rank_key(prev):
                by_chip[chip] = p

        filtered = sorted(by_chip.values(), key=lambda p: p.benchmark)

        candidates = []
        for p in filtered:
            price = self._price_for("gpu", p)
            if price and price > 0:
                candidates.append((p, price))

        def reason(part, gain, tier, price):
            return (
                f"{tier.title()} GPU: UBM {part.benchmark:.1f}% Effective Speed "
                f"(+{gain:.1f}) · rank #{part.rank} · ~${price:.0f}."
            )

        return self._pick_tiers(candidates, current, "gpu", reason)

    def _ram_upgrades(self, current: float, ram_type: str, capacity: float) -> list[UpgradeOption]:
        better = self.ubm.better_parts("RAM", current, limit=80)
        mt = (ram_type or "").upper()
        if "DDR5" in mt:
            better = [p for p in better if "ddr5" in (p.model + p.brand).lower()] or better
        elif "DDR4" in mt:
            better = [p for p in better if "ddr4" in (p.model + p.brand).lower()] or better

        candidates = []
        for p in better:
            price = self._price_for("ram", p) or _estimate_price("ram", p)
            if price:
                candidates.append((p, price))

        def reason(part, gain, tier, price):
            return (
                f"{tier.title()} kit: UBM {part.benchmark:.1f}% (+{gain:.1f}) · "
                f"~${price:.0f}. Match DDR generation with your board."
            )

        return self._pick_tiers(candidates, current, "ram", reason)

    def _storage_upgrades(self, current: float, media: str) -> list[UpgradeOption]:
        """Recommend consumer NVMe/SATA upgrades — never rare Optane / enterprise SKUs."""
        better = self.ubm.better_parts("SSD", current, limit=200)
        # If user is still on HDD, any solid consumer SSD is an upgrade even if score is close
        if "hdd" in (media or "").lower() and "ssd" not in (media or "").lower():
            pool = [p for p in self.ubm.all("SSD") if _is_consumer_ssd(p)]
            pool = [p for p in pool if p.benchmark > max(40.0, current)]
            better = pool or better

        # Filter to buyable consumer retail drives, prefer popular capacities
        filtered: list[UBMPart] = []
        seen = set()
        for p in better:
            if not _is_consumer_ssd(p):
                continue
            key = _normalize(f"{p.brand} {p.model}")
            # Collapse near-duplicate rows (UBM often lists same drive twice)
            if key in seen:
                continue
            seen.add(key)
            cap = _capacity_from_name(p.model) or _capacity_from_name(p.display_name)
            # Practical upgrade sizes only (skip tiny + rare huge SKUs)
            if cap and cap < 900:
                continue  # skip 256/512 GB
            if cap and cap > 4200:
                continue  # skip 8 TB+ (poor value, hard to price)
            filtered.append(p)

        # Prefer higher sample counts (actually sold / tested widely)
        filtered.sort(key=lambda p: (p.benchmark, p.samples))

        candidates: list[tuple[UBMPart, float]] = []
        for p in filtered:
            price = self._price_for("storage", p)
            if not price or price <= 0:
                continue
            # Sanity: never treat multi-hundred-dollar-class rare tech as <$100
            if _looks_exotic_storage(p.display_name):
                continue
            candidates.append((p, price))

        def reason(part, gain, tier, price):
            cap = _capacity_from_name(part.model) or _capacity_from_name(part.display_name)
            cap_s = f"{cap/1000:.0f} TB" if cap >= 1000 else (f"{cap:.0f} GB" if cap else "SSD")
            return (
                f"{tier.title()} consumer {cap_s}: UBM {part.benchmark:.0f}% "
                f"(+{gain:.0f}) · est. street ~${price:.0f} (verify on Amazon)."
            )

        return self._pick_tiers(candidates, current, "storage", reason)


def _normalize(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _capacity_from_name(name: str) -> float:
    m = re.search(r"(\d+(?:\.\d+)?)\s*tb", name, re.I)
    if m:
        return float(m.group(1)) * 1000
    m = re.search(r"(\d+(?:\.\d+)?)\s*gb", name, re.I)
    if m:
        return float(m.group(1))
    return 0.0


# Exotic / discontinued / enterprise — high UBM scores, terrible buy advice
_STORAGE_EXCLUDE_RE = re.compile(
    r"optane|3d\s*xpoint|xpoint|u\.?2\b|u\.?3\b|hhhl|add[-\s]?in|aic\b|"
    r"enterprise|datacenter|\bdc\s|ultrastar|gold\s*\d|toshiba mg|"
    r"intel\s*900p|intel\s*905p|intel\s*p4|intel\s*p5|intel\s*p48|"
    r"p4800|p5800|p4600|d7[-\s]|d5[-\s]|pm9|pm17|solidigm|"
    r"industrial|oem\b|custom\b",
    re.I,
)

_CONSUMER_SSD_BRANDS = {
    "samsung",
    "wd",
    "western digital",
    "sandisk",
    "crucial",
    "micron",
    "kingston",
    "seagate",
    "sabrent",
    "team",
    "teamgroup",
    "lexar",
    "corsair",
    "pny",
    "adata",
    "xpg",
    "sk hynix",
    "hynix",
    "silicon power",
    "gigabyte",
    "msi",
    "patriot",
    "nextorage",
}


def _looks_exotic_storage(name: str) -> bool:
    return bool(_STORAGE_EXCLUDE_RE.search(name or ""))


def _is_consumer_ssd(part: UBMPart) -> bool:
    blob = f"{part.brand} {part.model}"
    if _looks_exotic_storage(blob):
        return False
    brand = (part.brand or "").lower().strip()
    if brand in _CONSUMER_SSD_BRANDS:
        return True
    # Brand field sometimes empty / model starts with brand
    n = blob.lower()
    return any(b in n for b in _CONSUMER_SSD_BRANDS)


def _ssd_generation(name: str) -> int:
    n = name.lower()
    if re.search(
        r"9100|sn8100|sn7100|t705|t700|t710|nm1090|gen\s*5|pcie\s*5|pcle\s*5|nvme 5",
        n,
    ):
        return 5
    if re.search(
        r"990\s*pro|980\s*pro|sn850|sn770|sn750|firecuda 530|firecuda 540|"
        r"t500|mp600|rocket 4|gen\s*4|pcie\s*4|7000\s*mb|nvme 4",
        n,
    ):
        return 4
    if re.search(r"970|980\b|sn550|sn570|sn500|gen\s*3|pcie\s*3", n):
        return 3
    # High UBM effective speed on modern consumer drives is usually Gen4+
    return 4


def _estimate_ssd_price(part: UBMPart) -> float | None:
    """Street-price estimate for consumer SSDs from capacity + generation.

    Does NOT scale with UBM Effective Speed (Optane scored 400%+ but costs thousands).
    """
    if _looks_exotic_storage(part.display_name):
        return None  # do not recommend / price as a bargain
    name = part.display_name
    cap = _capacity_from_name(part.model) or _capacity_from_name(name) or 1000.0
    gen = _ssd_generation(name)
    # Approx USD per TB retail (2025–2026 ballpark)
    per_tb = {3: 55.0, 4: 75.0, 5: 120.0}.get(gen, 80.0)
    # Flagship product premium
    if re.search(r"\bpro\b|black|sn850|sn8100|9100|t70|t71", name, re.I):
        per_tb *= 1.12
    price = (cap / 1000.0) * per_tb
    # Clamp to sane retail envelope for consumer M.2
    return float(max(45.0, min(650.0, price)))


def _match_storage_price_row(price_db: PartsDatabase, part: UBMPart) -> dict | None:
    """Match named consumer drives in the local price table by model tokens + capacity."""
    name = _normalize(part.display_name)
    cap = _capacity_from_name(part.model) or _capacity_from_name(part.display_name)
    gen = _ssd_generation(part.display_name)

    # Prefer explicit model hits in price DB names
    best = None
    best_score = 0
    for row in price_db.all("storage"):
        rn = _normalize(row.get("name", ""))
        score = 0
        # Shared strong tokens (990, sn850x, 9100, t705, …)
        tokens = set(re.findall(r"[a-z]+\d{2,4}[a-z]*|\d{3,4}|sn\d{3,4}", name))
        rtoks = set(re.findall(r"[a-z]+\d{2,4}[a-z]*|\d{3,4}|sn\d{3,4}", rn))
        shared = tokens & rtoks
        if shared:
            score += 50 * len(shared)
        rcap = float(row.get("capacity_gb") or 0)
        if cap and rcap:
            diff = abs(cap - rcap)
            if diff <= 50:
                score += 50
            elif diff <= 150:
                score += 15
            else:
                # Wrong capacity (e.g. 8 TB row vs 1 TB price) — reject
                score -= 100
        # gen hints in generic rows
        if gen == 5 and "gen5" in rn:
            score += 20
        if gen == 4 and "gen4" in rn:
            score += 15
        if gen == 3 and "gen3" in rn:
            score += 10
        if score > best_score:
            best_score = score
            best = row
    if best_score >= 50:
        return best
    # Generic fallback by capacity + gen only (strict capacity)
    for row in price_db.all("storage"):
        rn = _normalize(row.get("name", ""))
        rcap = float(row.get("capacity_gb") or 0)
        if not cap or not rcap or abs(cap - rcap) > 100:
            continue
        if gen == 5 and "gen5" in rn:
            return row
        if gen == 4 and "gen4" in rn:
            return row
        if gen == 3 and "gen3" in rn:
            return row
    return None


def _estimate_price(category: str, part: UBMPart) -> float | None:
    """Fallback price curves when local price DB misses."""
    b = part.benchmark
    if category == "cpu":
        return max(80.0, min(700.0, 40 + b * 3.5))
    if category == "gpu":
        return max(120.0, min(2000.0, 50 + b * 8.0))
    if category == "ram":
        return max(40.0, min(400.0, 20 + b * 1.2))
    if category in ("storage", "ssd", "hdd"):
        return _estimate_ssd_price(part)
    return None
