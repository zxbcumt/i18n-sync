#!/usr/bin/env python3
"""Run the sync tool without installing the package."""

from __future__ import annotations

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from i18n_sync.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
