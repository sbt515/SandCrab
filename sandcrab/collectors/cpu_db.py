"""Static CPU metadata lookup (TDP, lithography, platform) by model name."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class CPUMeta:
    tdp_w: int | None = None
    lithography: str | None = None
    platform: str | None = None
    tj_max: int | None = None
    codename: str | None = None
    release_year: int | None = None


# Patterns matched against brand string (case-insensitive). First match wins.
# Approximate public specs — good enough for diagnostic UI.
_CPU_DB: list[tuple[str, CPUMeta]] = [
    # Intel 14th gen
    (r"i9-14900k", CPUMeta(253, "10 nm", "LGA 1700", 100, "Raptor Lake Refresh", 2023)),
    (r"i9-14900", CPUMeta(125, "10 nm", "LGA 1700", 100, "Raptor Lake Refresh", 2023)),
    (r"i7-14700k", CPUMeta(253, "10 nm", "LGA 1700", 100, "Raptor Lake Refresh", 2023)),
    (r"i7-14700", CPUMeta(125, "10 nm", "LGA 1700", 100, "Raptor Lake Refresh", 2023)),
    (r"i5-14600k", CPUMeta(181, "10 nm", "LGA 1700", 100, "Raptor Lake Refresh", 2023)),
    (r"i5-14600", CPUMeta(125, "10 nm", "LGA 1700", 100, "Raptor Lake Refresh", 2023)),
    (r"i5-14400", CPUMeta(148, "10 nm", "LGA 1700", 100, "Raptor Lake Refresh", 2024)),
    (r"i3-14100", CPUMeta(60, "10 nm", "LGA 1700", 100, "Raptor Lake Refresh", 2024)),
    # Intel 13th gen
    (r"i9-13900k", CPUMeta(253, "10 nm", "LGA 1700", 100, "Raptor Lake", 2022)),
    (r"i9-13900", CPUMeta(125, "10 nm", "LGA 1700", 100, "Raptor Lake", 2023)),
    (r"i7-13700k", CPUMeta(253, "10 nm", "LGA 1700", 100, "Raptor Lake", 2022)),
    (r"i7-13700", CPUMeta(125, "10 nm", "LGA 1700", 100, "Raptor Lake", 2023)),
    (r"i5-13600k", CPUMeta(181, "10 nm", "LGA 1700", 100, "Raptor Lake", 2022)),
    (r"i5-13600", CPUMeta(125, "10 nm", "LGA 1700", 100, "Raptor Lake", 2023)),
    (r"i5-13400", CPUMeta(148, "10 nm", "LGA 1700", 100, "Raptor Lake", 2023)),
    (r"i3-13100", CPUMeta(60, "10 nm", "LGA 1700", 100, "Raptor Lake", 2023)),
    # Intel 12th gen
    (r"i9-12900k", CPUMeta(241, "10 nm", "LGA 1700", 100, "Alder Lake", 2021)),
    (r"i9-12900", CPUMeta(65, "10 nm", "LGA 1700", 100, "Alder Lake", 2022)),
    (r"i7-12700k", CPUMeta(190, "10 nm", "LGA 1700", 100, "Alder Lake", 2021)),
    (r"i7-12700", CPUMeta(65, "10 nm", "LGA 1700", 100, "Alder Lake", 2022)),
    (r"i5-12600k", CPUMeta(150, "10 nm", "LGA 1700", 100, "Alder Lake", 2021)),
    (r"i5-12600", CPUMeta(65, "10 nm", "LGA 1700", 100, "Alder Lake", 2022)),
    (r"i5-12400", CPUMeta(65, "10 nm", "LGA 1700", 100, "Alder Lake", 2022)),
    (r"i3-12100", CPUMeta(60, "10 nm", "LGA 1700", 100, "Alder Lake", 2022)),
    # Intel 11th / 10th
    (r"i9-11900k", CPUMeta(125, "14 nm", "LGA 1200", 100, "Rocket Lake", 2021)),
    (r"i7-11700k", CPUMeta(125, "14 nm", "LGA 1200", 100, "Rocket Lake", 2021)),
    (r"i5-11600k", CPUMeta(125, "14 nm", "LGA 1200", 100, "Rocket Lake", 2021)),
    (r"i9-10900k", CPUMeta(125, "14 nm", "LGA 1200", 100, "Comet Lake", 2020)),
    (r"i7-10700k", CPUMeta(125, "14 nm", "LGA 1200", 100, "Comet Lake", 2020)),
    (r"i5-10600k", CPUMeta(125, "14 nm", "LGA 1200", 100, "Comet Lake", 2020)),
    (r"i5-10400", CPUMeta(65, "14 nm", "LGA 1200", 100, "Comet Lake", 2020)),
    # Intel 9th / 8th
    (r"i9-9900k", CPUMeta(95, "14 nm", "LGA 1151", 100, "Coffee Lake", 2018)),
    (r"i7-9700k", CPUMeta(95, "14 nm", "LGA 1151", 100, "Coffee Lake", 2018)),
    (r"i5-9600k", CPUMeta(95, "14 nm", "LGA 1151", 100, "Coffee Lake", 2018)),
    (r"i7-8700k", CPUMeta(95, "14 nm", "LGA 1151", 100, "Coffee Lake", 2017)),
    (r"i5-8600k", CPUMeta(95, "14 nm", "LGA 1151", 100, "Coffee Lake", 2017)),
    (r"i5-8400", CPUMeta(65, "14 nm", "LGA 1151", 100, "Coffee Lake", 2017)),
    # AMD Ryzen 9000
    (r"ryzen 9 9950x", CPUMeta(170, "4 nm", "AM5", 95, "Granite Ridge", 2024)),
    (r"ryzen 9 9900x", CPUMeta(120, "4 nm", "AM5", 95, "Granite Ridge", 2024)),
    (r"ryzen 7 9700x", CPUMeta(65, "4 nm", "AM5", 95, "Granite Ridge", 2024)),
    (r"ryzen 5 9600x", CPUMeta(65, "4 nm", "AM5", 95, "Granite Ridge", 2024)),
    # AMD Ryzen 7000
    (r"ryzen 9 7950x3d", CPUMeta(120, "5 nm", "AM5", 89, "Raphael", 2023)),
    (r"ryzen 9 7950x", CPUMeta(170, "5 nm", "AM5", 95, "Raphael", 2022)),
    (r"ryzen 9 7900x3d", CPUMeta(120, "5 nm", "AM5", 89, "Raphael", 2023)),
    (r"ryzen 9 7900x", CPUMeta(170, "5 nm", "AM5", 95, "Raphael", 2022)),
    (r"ryzen 9 7900", CPUMeta(65, "5 nm", "AM5", 95, "Raphael", 2023)),
    (r"ryzen 7 7800x3d", CPUMeta(120, "5 nm", "AM5", 89, "Raphael", 2023)),
    (r"ryzen 7 7700x", CPUMeta(105, "5 nm", "AM5", 95, "Raphael", 2022)),
    (r"ryzen 7 7700", CPUMeta(65, "5 nm", "AM5", 95, "Raphael", 2023)),
    (r"ryzen 5 7600x", CPUMeta(105, "5 nm", "AM5", 95, "Raphael", 2022)),
    (r"ryzen 5 7600", CPUMeta(65, "5 nm", "AM5", 95, "Raphael", 2023)),
    # AMD Ryzen 5000
    (r"ryzen 9 5950x", CPUMeta(105, "7 nm", "AM4", 90, "Vermeer", 2020)),
    (r"ryzen 9 5900x", CPUMeta(105, "7 nm", "AM4", 90, "Vermeer", 2020)),
    (r"ryzen 7 5800x3d", CPUMeta(105, "7 nm", "AM4", 90, "Vermeer", 2022)),
    (r"ryzen 7 5800x", CPUMeta(105, "7 nm", "AM4", 90, "Vermeer", 2020)),
    (r"ryzen 7 5700x", CPUMeta(65, "7 nm", "AM4", 90, "Vermeer", 2022)),
    (r"ryzen 5 5600x", CPUMeta(65, "7 nm", "AM4", 90, "Vermeer", 2020)),
    (r"ryzen 5 5600", CPUMeta(65, "7 nm", "AM4", 90, "Vermeer", 2022)),
    (r"ryzen 5 5500", CPUMeta(65, "7 nm", "AM4", 90, "Cezanne", 2022)),
    # AMD Ryzen 3000
    (r"ryzen 9 3950x", CPUMeta(105, "7 nm", "AM4", 95, "Matisse", 2019)),
    (r"ryzen 9 3900x", CPUMeta(105, "7 nm", "AM4", 95, "Matisse", 2019)),
    (r"ryzen 7 3700x", CPUMeta(65, "7 nm", "AM4", 95, "Matisse", 2019)),
    (r"ryzen 5 3600", CPUMeta(65, "7 nm", "AM4", 95, "Matisse", 2019)),
    # AMD APUs / mobile-ish brand strings
    (r"ryzen 7 7735hs", CPUMeta(35, "6 nm", "FP7", 95, "Rembrandt-R", 2023)),
    (r"ryzen 5 7535hs", CPUMeta(35, "6 nm", "FP7", 95, "Rembrandt-R", 2023)),
    (r"ryzen 7 5800h", CPUMeta(45, "7 nm", "FP6", 105, "Cezanne", 2021)),
    (r"ryzen 5 5600h", CPUMeta(45, "7 nm", "FP6", 105, "Cezanne", 2021)),
]


def lookup_cpu_meta(brand: str) -> CPUMeta:
    if not brand:
        return CPUMeta()
    b = brand.lower().replace("intel(r)", "").replace("amd", "").strip()
    b = re.sub(r"\s+", " ", b)
    for pattern, meta in _CPU_DB:
        if re.search(pattern, b):
            return meta

    # Family-level guesses
    if re.search(r"i[3579]-\d{2}", b) or "core" in b:
        gen = None
        m = re.search(r"i[3579]-(\d{2})", b)
        if m:
            gen = int(m.group(1))
        if gen and gen >= 12:
            return CPUMeta(tdp_w=65, lithography="10 nm", platform="LGA 1700", tj_max=100)
        if gen and gen >= 10:
            return CPUMeta(tdp_w=65, lithography="14 nm", platform="LGA 1200", tj_max=100)
        return CPUMeta(tdp_w=65, lithography="14 nm", platform="LGA 1151", tj_max=100)
    if "ryzen" in b:
        if re.search(r"9[0-9]{3}", b):
            return CPUMeta(tdp_w=65, lithography="4 nm", platform="AM5", tj_max=95)
        if re.search(r"7[0-9]{3}", b):
            return CPUMeta(tdp_w=65, lithography="5 nm", platform="AM5", tj_max=95)
        if re.search(r"5[0-9]{3}", b):
            return CPUMeta(tdp_w=65, lithography="7 nm", platform="AM4", tj_max=90)
        return CPUMeta(tdp_w=65, lithography="7 nm", platform="AM4", tj_max=95)
    return CPUMeta()
