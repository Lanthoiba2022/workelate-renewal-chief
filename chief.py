#!/usr/bin/env python3
"""Command-line launcher: ``python3 chief.py run <folder>``."""

from __future__ import annotations

import sys

from chief.cli import main

if __name__ == "__main__":
    sys.exit(main())
