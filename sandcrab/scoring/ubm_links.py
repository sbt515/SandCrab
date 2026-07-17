"""UserBenchmark PC Builder deep-links and Amazon search URLs.

PC Builder URL shape (from UserBenchmark share links):
  /PCBuilder/Custom/S{motherboardId}-M{cpu}.{gpu}.{ssd}.{ram}vsS0-M?tab=MBD

When motherboard is unknown:
  /PCBuilder/Custom/S0-M{cpu}.{gpu}.{ssd}.{ram}vsS0-M?tab=CPU

Component M-ids are resolved from official UBM product pages / SpeedTest ids.
Motherboard S-ids are resolved via UserBenchmark search (cached).
"""

from __future__ import annotations

import json
import logging
import re
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Iterable

from .ubm_db import UBMPart, data_dir

logger = logging.getLogger(__name__)

PCBUILDER_BASE = "https://www.userbenchmark.com/PCBuilder"
PCBUILDER_CUSTOM = "https://www.userbenchmark.com/PCBuilder/Custom"
UBM_SEARCH = "https://www.userbenchmark.com/Search?searchTerm="

_UA = "SandCrab/1.0 (local desktop PC diagnostics; UserBenchmark link helper)"


def amazon_search_url(query: str) -> str:
    q = (query or "").strip()
    if not q:
        return "https://www.amazon.com/"
    return "https://www.amazon.com/s?k=" + urllib.parse.quote_plus(q)


def _cache_path() -> Path:
    return data_dir() / "builder_id_cache.json"


class BuilderIdCache:
    """Map keys → PC Builder ids (component M-ids or motherboard S-ids)."""

    def __init__(self) -> None:
        self._data: dict[str, str] = {}
        self.load()

    def load(self) -> None:
        path = _cache_path()
        if path.exists():
            try:
                self._data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                self._data = {}

    def save(self) -> None:
        path = _cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self._data, indent=2, sort_keys=True), encoding="utf-8")

    def get(self, key: str) -> str | None:
        return self._data.get(key)

    def set(self, key: str, builder_id: str) -> None:
        self._data[key] = builder_id


_cache = BuilderIdCache()


def extract_url_ids(url: str) -> tuple[str | None, str | None]:
    """Return (speedtest_id, rating_id) from a UBM product URL."""
    if not url:
        return None, None
    st = re.search(r"SpeedTest/(\d+)", url)
    rt = re.search(r"Rating/(\d+)", url)
    return (st.group(1) if st else None, rt.group(1) if rt else None)


def _fetch(url: str, timeout: float = 12.0) -> str | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _UA})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            html = resp.read().decode("utf-8", "replace")
        if "green human" in html.lower() or "not a robot" in html.lower():
            logger.info("UserBenchmark captcha on %s", url)
            return None
        return html
    except Exception as exc:
        logger.info("Fetch failed %s: %s", url, exc)
        return None


def resolve_builder_id(part: UBMPart | None, timeout: float = 12.0) -> str | None:
    """Resolve component model id used in ...-M{id}.{id}... PC Builder URLs."""
    if part is None:
        return None

    keys = [
        f"url:{part.url}",
        f"model:{part.type}:{part.brand}:{part.model}",
    ]
    for k in keys:
        hit = _cache.get(k)
        if hit:
            return hit

    st_id, _rt_id = extract_url_ids(part.url)
    candidates: list[str] = []
    if st_id:
        candidates.append(st_id)

    if part.url:
        html = _fetch(part.url, timeout=timeout)
        if html:
            found = re.findall(r"S0-M(\d+)", html)
            if found:
                builder_id = found[0]
                for k in keys:
                    _cache.set(k, builder_id)
                _cache.save()
                return builder_id
            page_st = re.findall(r"SpeedTest/(\d+)", html)
            if page_st:
                candidates.extend(page_st[:3])

    if candidates:
        builder_id = candidates[0]
        for k in keys:
            _cache.set(k, builder_id)
        try:
            _cache.save()
        except Exception:
            pass
        return builder_id
    return None


def _clean_board_tokens(name: str, product: str = "") -> list[str]:
    """Build useful motherboard search phrases from WMI strings."""
    raw = f"{name} {product}".strip()
    if not raw:
        return []

    # Drop noisy manufacturer legal text
    cleaned = raw
    for junk in (
        "Micro-Star International Co., Ltd.",
        "Micro-Star International Co., Ltd",
        "ASUSTeK COMPUTER INC.",
        "ASUSTeK COMPUTER INC",
        "Gigabyte Technology Co., Ltd.",
        "Gigabyte Technology Co., Ltd",
        "To Be Filled By O.E.M.",
        "System Product Name",
        "Default string",
        "Co., Ltd.",
        "Co., Ltd",
        "Inc.",
        "Ltd.",
    ):
        cleaned = re.sub(re.escape(junk), " ", cleaned, flags=re.I)

    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_")
    # Product code like MS-7B12, ROG STRIX Z790-E
    product_code = (product or "").strip()
    if product_code.lower() in {"system product name", "to be filled by o.e.m.", "default string"}:
        product_code = ""

    phrases: list[str] = []
    # Prefer short model-ish tokens: MEG Z390 ACE, ROG STRIX B550-F
    m = re.search(
        r"\b((?:MEG|MPG|MAG|ROG|TUF|PRIME|PRO|AORUS|GAMING|B\d{3}|X\d{3}|Z\d{3}|H\d{3}"
        r"|B\d{2}|X\d{2}|Z\d{2})[\w\s\-]{2,40})",
        cleaned,
        re.I,
    )
    if m:
        phrases.append(m.group(1).strip())

    # Parenthetical board code: (MS-7B12)
    for code in re.findall(r"\(([A-Z0-9][A-Z0-9\-]{3,})\)", raw, re.I):
        phrases.append(code)

    if product_code:
        phrases.append(product_code)

    # Whole cleaned string if short enough
    if 4 <= len(cleaned) <= 48:
        phrases.append(cleaned)

    # MSI MEG Z390 ACE style
    if "msi" in raw.lower() or "micro-star" in raw.lower():
        for p in list(phrases):
            if not p.lower().startswith("msi"):
                phrases.append(f"MSI {p}")

    # De-dupe preserve order
    out: list[str] = []
    seen: set[str] = set()
    for p in phrases:
        p = re.sub(r"\s+", " ", p).strip(" -_")
        key = p.lower()
        if len(p) < 4 or key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def _score_mb_candidate(text: str, queries: list[str]) -> int:
    t = text.lower()
    score = 0
    for q in queries:
        ql = q.lower()
        if ql in t:
            score += 20 + len(ql)
        for tok in re.findall(r"[a-z0-9]{3,}", ql):
            if tok in t:
                score += 3
    if "motherboard" in t or "/system/" in t:
        score += 5
    return score


# Seed map for common board product codes / marketing names → UBM S-id.
# Extended automatically when live search succeeds (builder_id_cache.json).
_KNOWN_MOTHERBOARDS: dict[str, str] = {
    # MSI
    "ms-7b12": "101263",  # MEG Z390 ACE
    "meg z390 ace": "101263",
    "msi meg z390 ace": "101263",
}


def _known_motherboard_id(phrases: list[str], product: str) -> str | None:
    keys = [p.lower() for p in phrases]
    if product:
        keys.append(product.lower().strip())
    for k in keys:
        if k in _KNOWN_MOTHERBOARDS:
            return _KNOWN_MOTHERBOARDS[k]
        # normalize hyphens/spaces
        kn = re.sub(r"[\s_]+", " ", k.replace("-", " ")).strip()
        for mk, mid in _KNOWN_MOTHERBOARDS.items():
            mn = re.sub(r"[\s_]+", " ", mk.replace("-", " ")).strip()
            if kn == mn or kn in mn or mn in kn:
                return mid
    return None


def resolve_motherboard_id(
    motherboard_name: str,
    product_code: str = "",
    timeout: float = 6.0,
    max_searches: int = 3,
) -> str | None:
    """Resolve UserBenchmark motherboard / system id used as S##### in PC Builder URLs."""
    name = (motherboard_name or "").strip()
    product = (product_code or "").strip()
    if not name and not product:
        return None

    cache_keys = [
        f"mbd:{name}|{product}",
        f"mbd:{name}",
        f"mbd-product:{product}" if product else "",
    ]
    for k in cache_keys:
        if k:
            hit = _cache.get(k)
            if hit:
                return hit

    phrases = _clean_board_tokens(name, product)
    if not phrases:
        return None

    # Fast path: known boards / product codes
    known = _known_motherboard_id(phrases, product)
    if known:
        for k in cache_keys:
            if k:
                _cache.set(k, known)
        try:
            _cache.save()
        except Exception:
            pass
        return known

    # Live search (limited) — UBM often captchas bots; keep this fast/fail-open
    searches: list[str] = []
    for p in phrases[:3]:
        searches.append(p)
        searches.append(f'+Category:"Motherboard" +{p}')
    searches = searches[:max_searches]

    best_id: str | None = None
    best_score = 0

    for q in searches:
        url = UBM_SEARCH + urllib.parse.quote(q)
        html = _fetch(url, timeout=timeout)
        if not html:
            continue

        for m in re.finditer(r"/System/([^/\"'\s]+)/(\d+)", html, re.I):
            slug, sid = m.group(1), m.group(2)
            score = _score_mb_candidate(f"{slug} {q}", phrases)
            start = max(0, m.start() - 120)
            end = min(len(html), m.end() + 120)
            score += _score_mb_candidate(html[start:end], phrases)
            if score > best_score:
                best_score = score
                best_id = sid

        for m in re.finditer(r"PCBuilder/Custom/S(\d+)-M", html):
            sid = m.group(1)
            if sid == "0":
                continue
            start = max(0, m.start() - 160)
            end = min(len(html), m.end() + 160)
            score = _score_mb_candidate(html[start:end], phrases) + 10
            if score > best_score:
                best_score = score
                best_id = sid

        for m in re.finditer(r"/SpeedTest/(\d+)", html):
            sid = m.group(1)
            start = max(0, m.start() - 160)
            end = min(len(html), m.end() + 160)
            score = _score_mb_candidate(html[start:end], phrases)
            if score >= 25 and score > best_score:
                best_score = score
                best_id = sid

        if best_id and best_score >= 25:
            break

    if best_id and best_score >= 15:
        for k in cache_keys:
            if k:
                _cache.set(k, best_id)
        try:
            _cache.save()
        except Exception:
            pass
        logger.info(
            "Resolved motherboard %r -> S%s (score=%s)",
            phrases[0] if phrases else name,
            best_id,
            best_score,
        )
        return best_id

    logger.info("Could not resolve motherboard id for %r / %r", name, product)
    return None


def build_pcbuilder_url(
    cpu: UBMPart | None = None,
    gpu: UBMPart | None = None,
    ssd: UBMPart | None = None,
    ram: UBMPart | None = None,
    hdd: UBMPart | None = None,
    motherboard_name: str = "",
    motherboard_product: str = "",
    motherboard_id: str | None = None,
    tab: str | None = None,
) -> str:
    """
    Build a PC Builder URL with parts (+ motherboard when resolved).

    Matches UserBenchmark share format, e.g.:
      S101263-M605967.586821.497261.45112vsS0-M?tab=MBD
    """
    # Component order used by UBM builds: CPU.GPU.SSD.[HDD.]RAM
    parts: list[tuple[str, UBMPart | None]] = [
        ("cpu", cpu),
        ("gpu", gpu),
        ("ssd", ssd),
        ("hdd", hdd),
        ("ram", ram),
    ]
    ids: list[str] = []
    for _name, part in parts:
        bid = resolve_builder_id(part)
        if bid:
            ids.append(bid)

    mb_id = motherboard_id
    if not mb_id and (motherboard_name or motherboard_product):
        mb_id = resolve_motherboard_id(motherboard_name, motherboard_product)

    if not ids and not mb_id:
        return PCBUILDER_BASE

    m_part = "M" + (".".join(ids) if ids else "")
    s_part = f"S{mb_id}" if mb_id else "S0"
    # Baseline on the left, empty alternative on the right (common share pattern)
    url = f"{PCBUILDER_CUSTOM}/{s_part}-{m_part}vsS0-M"

    if tab is None:
        tab = "MBD" if mb_id else "CPU"
    if tab:
        url += f"?tab={urllib.parse.quote(tab)}"
    return url


def fetch_virtual_benchmarks(
    url: str,
    *,
    timeout: float = 14.0,
) -> dict[str, float] | None:
    """Fetch Game / Desk / Work % from a PC Builder page (server Virtual Benchmarks).

    UserBenchmark's website composites are *not* a simple linear blend of the
    public CSV Effective Speeds (the FAQ weights alone yield different numbers).
    The PC Builder page embeds the authoritative values as:
      Baseline Bench: Game 68%, Desk 102%, Work 67%
    """
    if not url or "PCBuilder" not in url:
        return None
    cache_key = f"vbench:{url.split('?')[0]}"
    cached = _cache.get(cache_key)
    if cached:
        try:
            g, d, w = (float(x) for x in cached.split(","))
            return {"gaming": g, "desktop": d, "workstation": w}
        except Exception:
            pass

    html = _fetch(url, timeout=timeout)
    if not html:
        return None

    m = re.search(
        r"Baseline\s+Bench:\s*Game\s*([\d.]+)%\s*,\s*Desk\s*([\d.]+)%\s*,\s*Work\s*([\d.]+)%",
        html,
        re.I,
    )
    if not m:
        # Fall back to Virtual Benchmarks block labels
        mg = re.search(r">\s*Gaming\s*([\d.]+)%\s*<", html, re.I)
        md = re.search(r">\s*Desktop\s*([\d.]+)%\s*<", html, re.I)
        mw = re.search(r">\s*Workstation\s*([\d.]+)%\s*<", html, re.I)
        if not (mg and md and mw):
            return None
        g, d, w = float(mg.group(1)), float(md.group(1)), float(mw.group(1))
    else:
        g, d, w = float(m.group(1)), float(m.group(2)), float(m.group(3))

    if g <= 0 and d <= 0 and w <= 0:
        return None

    try:
        _cache.set(cache_key, f"{g},{d},{w}")
        _cache.save()
    except Exception:
        pass

    logger.info("UBM Virtual Benchmarks from PC Builder: Game %.0f Desk %.0f Work %.0f", g, d, w)
    return {"gaming": g, "desktop": d, "workstation": w}


def build_pcbuilder_url_from_ids(
    ids: Iterable[str],
    tab: str = "CPU",
    motherboard_id: str | None = None,
) -> str:
    cleaned = [i for i in ids if i]
    if not cleaned and not motherboard_id:
        return PCBUILDER_BASE
    m_part = "M" + (".".join(cleaned) if cleaned else "")
    s_part = f"S{motherboard_id}" if motherboard_id else "S0"
    url = f"{PCBUILDER_CUSTOM}/{s_part}-{m_part}vsS0-M"
    if tab:
        url += f"?tab={urllib.parse.quote(tab)}"
    return url
