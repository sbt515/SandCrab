"""Load and query the local parts performance/price database."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def _default_path() -> Path:
    # project_root/data/parts_database.json
    return Path(__file__).resolve().parents[2] / "data" / "parts_database.json"


class PartsDatabase:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or _default_path()
        self.data: dict[str, Any] = {"cpu": [], "gpu": [], "ram": [], "storage": []}
        self.reload()

    def reload(self) -> None:
        if self.path.exists():
            with open(self.path, encoding="utf-8") as f:
                self.data = json.load(f)
        else:
            self.data = {"cpu": [], "gpu": [], "ram": [], "storage": []}

    def all(self, category: str) -> list[dict[str, Any]]:
        return list(self.data.get(category, []))

    def find_cpu(self, name: str) -> dict[str, Any] | None:
        return self._fuzzy_find("cpu", name)

    def find_gpu(self, name: str) -> dict[str, Any] | None:
        return self._fuzzy_find("gpu", name)

    def _fuzzy_find(self, category: str, name: str) -> dict[str, Any] | None:
        if not name:
            return None
        n = _normalize(name)
        # Strong model tokens e.g. 9900k, 2080 ti, 7800x3d
        name_models = set(re.findall(r"\b\d{3,5}x?3d?\b|\b\d{3,5}\s*ti\b", n))
        name_models = {m.replace(" ", "") for m in name_models}
        best: dict[str, Any] | None = None
        best_score = 0
        for part in self.all(category):
            pn = _normalize(part.get("name", ""))
            score = 0
            if pn == n:
                score = 1000
            else:
                part_models = set(re.findall(r"\b\d{3,5}x?3d?\b|\b\d{3,5}\s*ti\b", pn))
                part_models = {m.replace(" ", "") for m in part_models}
                # Exact model number intersection is strongest signal
                shared = name_models & part_models
                if shared:
                    score = 800 + 20 * max(len(m) for m in shared)
                elif pn in n or n in pn:
                    score = 500 + min(len(pn), len(n))
                else:
                    tokens = re.findall(r"[a-z]+\d{3,5}[a-z]*|\d{3,5}[a-z]*", pn)
                    hits = sum(1 for t in tokens if t and t in n and len(t) >= 4)
                    score = hits * 80
                    for key in ("rtx", "gtx", "rx", "ryzen"):
                        if key in pn and key in n:
                            score += 5
            if score > best_score:
                best_score = score
                best = part
        if best_score < 80:
            return None
        return best

    def estimate_cpu_score(self, name: str, cores: int, threads: int) -> tuple[float, dict | None]:
        hit = self.find_cpu(name)
        if hit:
            return float(hit["score"]), hit
        # heuristic fallback
        base = cores * 12 + threads * 4
        n = name.lower()
        if "x3d" in n:
            base *= 1.25
        if re.search(r"i9|ryzen 9", n):
            base *= 1.15
        elif re.search(r"i7|ryzen 7", n):
            base *= 1.05
        # gen boost from first two model digits (e.g. 9900 -> gen 9, 14700 -> gen 14)
        m = re.search(r"i[3579]-(\d{2})", n)
        if m:
            try:
                gen = int(m.group(1))
                base *= 1.0 + max(0, gen - 9) * 0.05
            except Exception:
                pass
        m = re.search(r"ryzen \d (\d)\d{3}", n)
        if m:
            try:
                series = int(m.group(1))
                base *= 1.0 + max(0, series - 3) * 0.08
            except Exception:
                pass
        return float(min(300, max(20, base))), None

    def estimate_gpu_score(self, name: str, vram_mb: float | None) -> tuple[float, dict | None]:
        hit = self.find_gpu(name)
        if hit:
            return float(hit["score"]), hit
        n = name.lower()
        score = 40.0
        if "4090" in n:
            score = 320
        elif "4080" in n:
            score = 250
        elif "4070 ti" in n:
            score = 210
        elif "4070" in n:
            score = 180
        elif "4060 ti" in n:
            score = 145
        elif "4060" in n:
            score = 125
        elif "3090" in n:
            score = 200
        elif "3080" in n:
            score = 190
        elif "3070" in n:
            score = 155
        elif "3060 ti" in n:
            score = 135
        elif "3060" in n:
            score = 110
        elif "2080 ti" in n:
            score = 125
        elif "2080" in n:
            score = 105
        elif "2070" in n:
            score = 95
        elif "2060" in n:
            score = 85
        elif "1660" in n:
            score = 70
        elif "1080 ti" in n:
            score = 85
        elif "1080" in n:
            score = 75
        elif "1060" in n:
            score = 50
        elif "7900 xtx" in n:
            score = 270
        elif "7900 xt" in n:
            score = 235
        elif "7800 xt" in n:
            score = 195
        elif "7700 xt" in n:
            score = 165
        elif "7600" in n and "rx" in n:
            score = 130
        elif "6800 xt" in n:
            score = 180
        elif "6700 xt" in n:
            score = 145
        elif "6600" in n and "rx" in n:
            score = 105
        if vram_mb and vram_mb >= 12000:
            score *= 1.05
        if any(x in n for x in ("uhd", "iris", "radeon graphics")):
            if "rx " not in n and "rtx" not in n and "gtx" not in n:
                score = min(score, 25)
        return float(score), None

    def estimate_ram_score(self, capacity_gb: float, speed_mhz: int | None, mem_type: str) -> tuple[float, dict | None]:
        # find closest
        best = None
        best_d = 1e9
        for p in self.all("ram"):
            if mem_type and mem_type != "—" and p.get("type") and p["type"].lower() not in mem_type.lower():
                # allow if type unknown
                if mem_type.upper() not in ("DDR4", "DDR5") or p["type"].upper() != mem_type.upper().split("/")[0]:
                    if "DDR" in mem_type.upper() and p["type"].upper() not in mem_type.upper():
                        continue
            d = abs(p.get("capacity_gb", 0) - capacity_gb)
            if speed_mhz:
                d += abs(p.get("speed", 0) - speed_mhz) / 500.0
            if d < best_d:
                best_d = d
                best = p
        if best and best_d < 40:
            return float(best["score"]), best

        score = min(200.0, capacity_gb * 2.5)
        if speed_mhz:
            score += min(40, speed_mhz / 200.0)
        if "DDR5" in (mem_type or "").upper():
            score *= 1.15
        return float(score), None

    def estimate_storage_score(self, media_type: str, capacity_gb: float) -> tuple[float, dict | None]:
        m = (media_type or "").lower()
        if "nvme" in m:
            base = 130
            iface = "NVMe"
        elif "ssd" in m:
            base = 70
            iface = "SATA"
        elif "hdd" in m:
            base = 25
            iface = "SATA"
        else:
            base = 50
            iface = "SATA"
        if capacity_gb >= 2000:
            base += 15
        elif capacity_gb >= 1000:
            base += 8
        # match db
        for p in self.all("storage"):
            if p.get("iface") == iface and abs(p.get("capacity_gb", 0) - capacity_gb) < 500:
                return float(p["score"]), p
        return float(base), None


def _normalize(s: str) -> str:
    s = s.lower()
    s = s.replace("intel(r)", " ").replace("amd", " ").replace("core(tm)", " ")
    s = s.replace("geforce", " ").replace("radeon", " ")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()
