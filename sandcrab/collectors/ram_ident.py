"""Identify RAM kits from SPD / WMI manufacturer + part numbers.

WMI often stores JEDEC JEP-106 manufacturer IDs (e.g. ``04CD``) instead of
brand strings, and module part numbers encode series / speed / CAS.
"""

from __future__ import annotations

import re
from typing import Any


# Last significant byte of JEP-106 manufacturer ID → brand.
# WMI may report 2–4 hex digits, sometimes with continuation prefixes.
_JEDEC_BRANDS: dict[str, str] = {
    "2C": "Micron",
    "AD": "SK Hynix",
    "CE": "Samsung",
    "98": "Kingston",
    "B0": "Crucial",
    "CD": "G.Skill",
    "CB": "ADATA",
    "9E": "Corsair",
    "EF": "TeamGroup",
    "F1": "Wintec",
    "23": "Kingmax",
    "1C": "Mushkin",
    "25": "Kingston",  # older
    "4F": "Transcend",
    "7F": "Kingston",  # continuation-padded Kingston IDs
    "BA": "Patriot",
    "C1": "Super Talent",
    "9B": "Crucial",
    "02": "Micron",
}

_BRAND_ALIASES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"g\.?\s*skill", re.I), "G.Skill"),
    (re.compile(r"hyperx", re.I), "HyperX"),
    (re.compile(r"kingston", re.I), "Kingston"),
    (re.compile(r"corsair|cmi\b", re.I), "Corsair"),
    (re.compile(r"crucial", re.I), "Crucial"),
    (re.compile(r"samsung", re.I), "Samsung"),
    (re.compile(r"hynix|sk[- ]?hynix", re.I), "SK Hynix"),
    (re.compile(r"micron", re.I), "Micron"),
    (re.compile(r"adata|a-data", re.I), "ADATA"),
    (re.compile(r"team\s*group|teamgroup|\bteam\b", re.I), "TeamGroup"),
    (re.compile(r"patriot", re.I), "Patriot"),
    (re.compile(r"oloy", re.I), "OLOy"),
    (re.compile(r"pny", re.I), "PNY"),
    (re.compile(r"silicon[- ]?power", re.I), "Silicon Power"),
]


# G.Skill module suffix after the capacity ``G`` marker (longest first).
_GSKILL_SERIES: list[tuple[str, str]] = [
    ("VKB", "Ripjaws V"),
    ("VSB", "Ripjaws V"),
    ("VK", "Ripjaws V"),
    ("VR", "Ripjaws V"),
    ("TZR", "Trident Z RGB"),
    ("TZS", "Trident Z"),
    ("TZ", "Trident Z"),
    ("TRS", "Trident Z Royal"),
    ("TR5", "Trident Z5"),
    ("TZ5", "Trident Z5"),
    ("RS5", "Ripjaws S5"),
    ("FX5", "Flare X5"),
    ("RS", "Ripjaws"),
    ("BA", "Aegis"),
    ("NT", "NT"),
    ("SX", "Sniper X"),
    ("FX", "Flare X"),
    ("EO", "Flare X"),
    ("EK", "Flare X"),
]


def _clean_part_number(pn: str) -> str:
    return re.sub(r"\s+", "", (pn or "").strip())


def decode_jedec_manufacturer(raw: str) -> str:
    """Turn a WMI Manufacturer string or JEDEC hex id into a brand name."""
    s = (raw or "").strip()
    if not s:
        return ""
    for pat, brand in _BRAND_ALIASES:
        if pat.search(s):
            return brand
    hex_s = re.sub(r"[^0-9A-Fa-f]", "", s).upper()
    if hex_s and len(hex_s) % 2 == 0 and len(hex_s) <= 8:
        last = hex_s[-2:]
        if last in _JEDEC_BRANDS:
            return _JEDEC_BRANDS[last]
        # Continuation 0x7F padding: walk backwards for a real id
        for i in range(len(hex_s) - 2, -1, -2):
            byte = hex_s[i : i + 2]
            if byte != "7F" and byte in _JEDEC_BRANDS:
                return _JEDEC_BRANDS[byte]
    return s


def _gskill_series(suffix: str) -> str:
    su = (suffix or "").upper()
    for key, name in _GSKILL_SERIES:
        if su.startswith(key):
            return name
    if su.startswith("V"):
        return "Ripjaws V"
    if su.startswith("T"):
        return "Trident Z"
    return ""


def _parse_gskill(pn: str) -> dict[str, Any] | None:
    """Parse G.Skill F3/F4 (DDR3/4) and F5 (DDR5) part numbers."""
    p = _clean_part_number(pn).upper()
    # F4-3200C16-16GVR  /  F4-3200C16D-32GVR
    m = re.match(
        r"^F([345])-(\d{3,5})C(\d{1,2})([DQ]?)-(\d{1,3})G([A-Z0-9]+)$",
        p,
    )
    if m:
        gen, speed, cas, kit, cap, series_code = m.groups()
        ddr = {"3": "DDR3", "4": "DDR4", "5": "DDR5"}[gen]
        series = _gskill_series(series_code)
        kit_n = {"D": 2, "Q": 4}.get(kit, 1)
        cap_gb = int(cap)
        per = cap_gb // kit_n if kit_n and cap_gb % kit_n == 0 else cap_gb
        return {
            "brand": "G.Skill",
            "series": series,
            "ddr": ddr,
            "speed": int(speed),
            "cas": int(cas),
            "module_gb": per if kit else cap_gb,
            "kit_modules": kit_n if kit else None,
        }
    # F5-6000J3038F16GX2-TZ5NR
    m = re.match(
        r"^F([45])-(\d{3,5})J\d+[A-Z]?(\d{1,3})G(?:X(\d+))?-([A-Z0-9]+)$",
        p,
    )
    if m:
        gen, speed, cap, kit, series_code = m.groups()
        ddr = {"4": "DDR4", "5": "DDR5"}[gen]
        series = _gskill_series(series_code) or "Trident Z5"
        return {
            "brand": "G.Skill",
            "series": series,
            "ddr": ddr,
            "speed": int(speed),
            "cas": None,
            "module_gb": int(cap),
            "kit_modules": int(kit) if kit else None,
        }
    return None


def _parse_hyperx_kingston(pn: str) -> dict[str, Any] | None:
    p = _clean_part_number(pn).upper()
    # HX421C14FBK4/32  HyperX Fury DDR4 2133 C14 4x8GB
    m = re.match(
        r"^HX([345])(\d{2})C(\d{2})([A-Z]+?)(?:K(\d+))?/(\d+)$",
        p,
    )
    if m:
        gen, spd_code, cas, flags, kit, total = m.groups()
        ddr = {"3": "DDR3", "4": "DDR4", "5": "DDR5"}[gen]
        # HX421 = 2133, HX418 = 1866, HX426 = 2666; other codes are MT/s / 100.
        _hx_speed = {16: 1600, 18: 1866, 21: 2133, 24: 2400, 26: 2666}
        code = int(spd_code)
        speed = _hx_speed.get(code, code * 100)
        series = "Fury"
        if "P" in flags:
            series = "Predator"
        elif "S" in flags and "F" not in flags:
            series = "Savage"
        return {
            "brand": "HyperX",
            "series": series,
            "ddr": ddr,
            "speed": speed,
            "cas": int(cas),
            "module_gb": None,
            "kit_modules": int(kit) if kit else 1,
            "kit_gb": int(total),
        }
    # KF556C40BBK2-32  Kingston Fury Beast DDR5 5600 C40 2x16
    m = re.match(
        r"^KF([345])(\d{2})C(\d{2})([A-Z]+)K(\d+)-(\d+)$",
        p,
    )
    if m:
        gen, spd_code, cas, flags, kit, total = m.groups()
        ddr = {"3": "DDR3", "4": "DDR4", "5": "DDR5"}[gen]
        series = "Fury"
        if "B" in flags:
            series = "Fury Beast"
        elif "R" in flags:
            series = "Fury Renegade"
        return {
            "brand": "Kingston",
            "series": series,
            "ddr": ddr,
            "speed": int(spd_code) * 100,
            "cas": int(cas),
            "module_gb": None,
            "kit_modules": int(kit),
            "kit_gb": int(total),
        }
    return None


def _parse_corsair(pn: str) -> dict[str, Any] | None:
    p = _clean_part_number(pn).upper()
    # CMK32GX4M2B3200C16 / CMH32GX5M2B6000Z30
    m = re.match(
        r"^CM([A-Z])(\d+)GX([345])M(\d+)[A-Z]?(\d{4})[CZ](\d+)$",
        p,
    )
    if m:
        line, total, gen, sticks, speed, cas = m.groups()
        ddr = {"3": "DDR3", "4": "DDR4", "5": "DDR5"}[gen]
        series = {
            "K": "Vengeance LPX",
            "W": "Vengeance RGB PRO",
            "H": "Vengeance RGB",
            "T": "Dominator",
            "R": "Vengeance RGB",
            "G": "Vengeance",
        }.get(line, "Vengeance")
        if ddr == "DDR5" and line == "K":
            series = "Vengeance"
        return {
            "brand": "Corsair",
            "series": series,
            "ddr": ddr,
            "speed": int(speed),
            "cas": int(cas),
            "module_gb": None,
            "kit_modules": int(sticks),
            "kit_gb": int(total),
        }
    return None


def parse_part_number(part_number: str, manufacturer: str = "") -> dict[str, Any] | None:
    pn = _clean_part_number(part_number)
    if not pn:
        return None
    for parser in (_parse_gskill, _parse_hyperx_kingston, _parse_corsair):
        hit = parser(pn)
        if hit:
            return hit
    brand = decode_jedec_manufacturer(manufacturer)
    if brand:
        return {"brand": brand, "series": "", "ddr": "", "speed": None, "cas": None}
    return None


def format_kit_name(
    parsed: dict[str, Any],
    *,
    ddr_fallback: str = "",
    module_count: int | None = None,
    include_cas: bool = False,
    include_kit: bool = False,
) -> str:
    """Human kit label, e.g. ``G.Skill Ripjaws V DDR4 3200``."""
    brand = (parsed.get("brand") or "").strip()
    series = (parsed.get("series") or "").strip()
    ddr = (parsed.get("ddr") or ddr_fallback or "").strip()
    speed = parsed.get("speed")
    cas = parsed.get("cas")
    bits: list[str] = []
    if brand:
        bits.append(brand)
    if series and series.lower() not in (brand or "").lower():
        bits.append(series)
    if ddr and ddr.upper() not in " ".join(bits).upper():
        bits.append(ddr.upper() if ddr.upper().startswith("DDR") else ddr)
    if speed:
        bits.append(str(int(speed)))
    if include_cas and cas:
        bits.append(f"C{int(cas)}")
    if include_kit:
        n = parsed.get("kit_modules") or module_count
        per = parsed.get("module_gb")
        kit_gb = parsed.get("kit_gb")
        if n and per:
            bits.append(f"{n}x{int(per)}GB")
        elif n and kit_gb and n > 0 and kit_gb % n == 0:
            bits.append(f"{n}x{int(kit_gb // n)}GB")
    return " ".join(bits).strip()


def identify_ram_kit(
    modules: list[dict[str, Any]],
    mem_type: str = "",
    speed_mhz: int | None = None,
) -> str:
    """Best product name for the installed kit (summary-card subtitle)."""
    if not modules:
        return _type_speed_fallback(mem_type, speed_mhz)

    parsed_list: list[dict[str, Any]] = []
    for m in modules:
        pn = (m.get("part_number") or "").strip()
        mfr = (m.get("manufacturer") or "").strip()
        hit = parse_part_number(pn, mfr)
        if hit:
            parsed_list.append(hit)

    if parsed_list:
        primary = parsed_list[0]
        name = format_kit_name(
            primary,
            ddr_fallback=mem_type,
            module_count=len(modules),
        )
        if name:
            return name

    # Brand + type + speed when the part number is opaque
    mfr = decode_jedec_manufacturer(str(modules[0].get("manufacturer") or ""))
    bits = [b for b in (mfr, mem_type if mem_type not in ("", "—") else "") if b]
    if speed_mhz:
        bits.append(str(int(speed_mhz)))
    if bits:
        return " ".join(bits)
    return _type_speed_fallback(mem_type, speed_mhz)


def rated_speed_mhz(modules: list[dict[str, Any]]) -> int | None:
    """XMP/rated MT/s from part numbers when WMI only reports JEDEC."""
    for m in modules:
        hit = parse_part_number(m.get("part_number") or "", m.get("manufacturer") or "")
        if hit and hit.get("speed"):
            return int(hit["speed"])
    return None


def _type_speed_fallback(mem_type: str, speed_mhz: int | None) -> str:
    bits: list[str] = []
    if mem_type and mem_type != "—":
        bits.append(mem_type)
    if speed_mhz:
        bits.append(f"{int(speed_mhz)} MHz")
    return " · ".join(bits) if bits else "—"
