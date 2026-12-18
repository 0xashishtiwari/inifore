"""Shared helpers for scanner tests (not a test module)."""

from __future__ import annotations

import shutil
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def copy_fixture(tmp_path: Path, language: str) -> Path:
    """Copy a labelled fixture repo into a fresh workspace."""
    source = FIXTURES / language
    target = tmp_path / f"repo-{language}"
    shutil.copytree(source, target)
    return target


def line_of(content: str, needle: str) -> int:
    """1-based line number of the first line containing ``needle``."""
    for idx, line in enumerate(content.splitlines(), start=1):
        if needle in line:
            return idx
    raise AssertionError(f"needle not found in fixture: {needle!r}")


def scan_text(tmp_path: Path, name: str, content: str, *, subdir: str = ""):
    """Write one source file and scan its directory."""
    from app.scanner import RepositoryScanner

    workspace = tmp_path / "ws"
    target = workspace / subdir / name if subdir else workspace / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return RepositoryScanner().scan(workspace)
