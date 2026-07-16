#!/usr/bin/env python3
"""SandCrab — PC diagnostics, disk benchmarks, and upgrade advisor."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

# Ensure project root is on path when launched as script
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    try:
        from sandcrab.ui.main_window import SandCrabApp
    except ImportError as exc:
        print("Missing dependencies. Install with:")
        print(f"  pip install -r \"{ROOT / 'requirements.txt'}\"")
        print(f"Import error: {exc}")
        return 1

    app = SandCrabApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
