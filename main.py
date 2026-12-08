#!/usr/bin/env python3
"""Convenience launcher for running the package without installing it.

Equivalent to:

    PYTHONPATH=src python3 -m exit_registry.cli demo --out output
"""

from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from exit_registry.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
