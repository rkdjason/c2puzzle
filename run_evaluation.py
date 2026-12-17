#!/usr/bin/env python3
"""Repository-level entry point for controlled C/Puzzle evaluation."""
from __future__ import annotations

from pathlib import Path
import sys


EVALUATION = Path(__file__).resolve().parent / "evaluation"
sys.path.insert(0, str(EVALUATION))

import runner


if __name__ == "__main__":
    try:
        raise SystemExit(runner.main())
    except runner.RunnerError as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(2)
