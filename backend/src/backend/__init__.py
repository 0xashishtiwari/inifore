"""Console-script entry point for the ``backend`` / ``inifore`` commands.

The application package (``app/``) lives at the project root, while
this stub package is the installed distribution module — so the real
launcher in ``app/cli.py`` is imported after making the project root
importable.  Delegating here keeps ``uv run backend`` working from
the backend directory without changing the build layout.
"""

from __future__ import annotations

import sys
from pathlib import Path


def _ensure_app_importable() -> None:
    candidates = [Path.cwd(), Path(__file__).resolve().parents[2]]
    for candidate in candidates:
        if (candidate / "app" / "cli.py").is_file():
            path = str(candidate)
            if path not in sys.path:
                sys.path.insert(0, path)
            return


def main() -> None:
    _ensure_app_importable()
    from app.cli import main as cli_main

    raise SystemExit(cli_main())
