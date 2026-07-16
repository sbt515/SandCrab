#!/usr/bin/env python3
"""Download official UserBenchmark developer CSVs into data/userbenchmark/.

Usage:
  python scripts/update_userbenchmark_data.py           # refresh if older than 7 days
  python scripts/update_userbenchmark_data.py --force   # always re-download
  python scripts/update_userbenchmark_data.py --days 3  # custom max age
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sandcrab.scoring.ubm_db import DEFAULT_MAX_AGE_DAYS, UserBenchmarkDB  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh UserBenchmark CSV part database")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-download even if files are newer than the max age",
    )
    parser.add_argument(
        "--days",
        type=float,
        default=DEFAULT_MAX_AGE_DAYS,
        help=f"Refresh when oldest CSV is this many days old (default {DEFAULT_MAX_AGE_DAYS:g})",
    )
    args = parser.parse_args()

    db = UserBenchmarkDB()
    ages = db.csv_ages_days()
    print(f"Data dir: {db.root}")
    for cat, age in ages.items():
        if age is None:
            print(f"  {cat}: missing")
        else:
            print(f"  {cat}: {age:.2f} days old")

    result = db.ensure_fresh(max_age_days=args.days, force=args.force)
    print(f"\nAction: {result['action']} — {result['reason']}")
    for cat, msg in (result.get("status") or {}).items():
        print(f"  {cat}: {msg}")
    if result.get("counts"):
        print("Loaded counts:", result["counts"])
    return 0 if result["action"] != "failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
