"""Module entry point: ``python3 -m chief run <folder>``."""

from __future__ import annotations

import sys

from chief.cli import main

if __name__ == "__main__":
    sys.exit(main())
