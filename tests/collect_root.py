"""The repository root is also the pack that ComfyUI imports, so its `__init__.py` needs
ComfyUI. Collect the root as a plain directory, not a package, so pytest never imports it."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.hookimpl(tryfirst=True)
def pytest_collect_directory(path: Path, parent: pytest.Collector) -> pytest.Collector | None:
    if path == ROOT:
        return pytest.Dir.from_parent(parent, path=path)
    return None
