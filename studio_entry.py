#!/usr/bin/env python3
"""Standalone entry point for Pickle Negatives Studio.

This file sits at the repository root so it can be invoked directly
without needing `python3 -m studio`. It imports the studio package
and runs the GTK application.
"""

import sys
from pathlib import Path

# Ensure the repo root is on the Python path
REPO_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT))

from studio.main import main

if __name__ == "__main__":
    sys.exit(main())
