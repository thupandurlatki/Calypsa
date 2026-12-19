"""Railway-compatible root entry point.

The application package lives under src/, but Railway may default to
running "python main.py" from the repository root.
"""
from __future__ import annotations

import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(SRC_DIR))

from main import main  # noqa: E402


if __name__ == "__main__":
    main()
