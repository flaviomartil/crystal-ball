"""Reusable helper script to run Crystal Ball on a custom JSON event trace."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from crystal_ball.cli import main  # noqa: E402


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(main(["demo", "--format", "json"]))
    sys.exit(main(sys.argv[1:]))
