#!/usr/bin/env python3
"""Repository-level entry point for C-first refusal selection."""
from __future__ import annotations

from pathlib import Path
import sys


EVALUATION = Path(__file__).resolve().parent / "evaluation"
sys.path.insert(0, str(EVALUATION))

import c_blocked_selection


if __name__ == "__main__":
    try:
        raise SystemExit(c_blocked_selection.main())
    except c_blocked_selection.SelectionError as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(2)
