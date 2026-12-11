"""The pack's registry metadata and the facts other files repeat."""

from __future__ import annotations

import re
import sys
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

from zerogen_comfy_nodes import version

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_registry_identity() -> None:
    assert PYPROJECT["project"]["name"] == "zerogen-comfy-nodes"
    comfy = PYPROJECT["tool"]["comfy"]
    assert comfy["PublisherId"] == "zerogen"
    assert comfy["DisplayName"] == "ZeroGen Nodes"


def test_version_is_kept_in_one_place() -> None:
    assert PYPROJECT["project"]["version"] == version.__version__
    assert re.fullmatch(r"\d+\.\d+\.\d+", version.__version__)


def test_requirements_match_the_project_dependencies() -> None:
    # ComfyUI-Manager installs requirements.txt; the registry reads pyproject.toml.
    lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").split()
    assert lines == PYPROJECT["project"]["dependencies"] == ["zerogen>=0.6.1,<0.7"]


def test_ci_runs_the_oldest_comfyui_the_pack_claims() -> None:
    floor = PYPROJECT["tool"]["comfy"]["requires-comfyui"].removeprefix(">=")
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert f"v{floor}" in ci


def test_the_entrypoint_is_v3_only() -> None:
    # ComfyUI never calls comfy_entrypoint when NODE_CLASS_MAPPINGS is defined too.
    source = (ROOT / "__init__.py").read_text(encoding="utf-8")
    assert "comfy_entrypoint" in source
    assert "NODE_CLASS_MAPPINGS" not in source.replace("no `NODE_CLASS_MAPPINGS`", "")


def test_only_host_and_nodes_import_comfyui() -> None:
    # Everything else runs in the unit tests, without ComfyUI.
    comfy_modules = re.compile(
        r"^\s*(from|import)\s+(comfy|comfy_api|comfy_execution|folder_paths|server|nodes)\b",
        re.MULTILINE,
    )
    package = ROOT / "zerogen_comfy_nodes"
    importers = {p.name for p in package.glob("*.py") if comfy_modules.search(p.read_text("utf-8"))}
    assert importers == {"host.py", "nodes.py"}
