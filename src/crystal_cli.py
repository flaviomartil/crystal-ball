"""Top-level CLI wrapper for Crystal Ball (`crystal`)."""

from __future__ import annotations

import sys

from crystal_ball.cli import main


if __name__ == "__main__":
    sys.exit(main())
