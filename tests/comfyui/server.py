"""A real ComfyUI with the pack installed, on the offline stub, for the tests in this folder.

`COMFYUI_DIR` names the ComfyUI checkout; `COMFYUI_PYTHON` the Python with its requirements, else
this one; `COMFYUI_PORT` a fixed port, else a free one.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
PACK_FILES = ("__init__.py", "pyproject.toml", "requirements.txt", "LICENSE")
PACK_DIRS = ("zerogen_comfy_nodes", "web")
PROBE = Path(__file__).parent / "probe_pack"


@dataclass
class Comfy:
    url: str
    log: Path

    def http(self, user: str | None = None) -> httpx.Client:
        headers = {"comfy-user": user} if user else {}
        return httpx.Client(base_url=self.url, headers=headers, timeout=30)

    def log_text(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")

    def journal(self, user: str) -> dict[str, Any]:
        path = self.log.parent / "user/__zerogen" / user / "api.zerogen.invalid_v1/journal.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))["runs"]
        except FileNotFoundError:
            return {}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _install(base: Path, probe: bool) -> None:
    nodes = base / "custom_nodes"
    pack = nodes / "zerogen-comfy-nodes"
    pack.mkdir(parents=True)
    for name in PACK_FILES:
        shutil.copy2(ROOT / name, pack / name)
    for name in PACK_DIRS:
        shutil.copytree(ROOT / name, pack / name, ignore=shutil.ignore_patterns("__pycache__"))
    if probe:
        shutil.copytree(PROBE, nodes / "zerogen_probe")


@contextmanager
def run_comfyui(base: Path, *, multi_user: bool, probe: bool) -> Iterator[Comfy]:
    """ComfyUI on 127.0.0.1 with its own base folder and database, loading only the pack (and the
    test-only probe pack, with `probe`), with every ZeroGen request going to the stub."""
    comfyui_dir = os.environ["COMFYUI_DIR"]
    _install(base, probe)
    port = int(os.environ.get("COMFYUI_PORT") or 0) or _free_port()
    log = base / "comfyui.log"
    command = [
        os.environ.get("COMFYUI_PYTHON", sys.executable),
        str(Path(comfyui_dir) / "main.py"),
        "--cpu",
        "--listen", "127.0.0.1",
        "--port", str(port),
        "--base-directory", str(base),
        "--database-url", f"sqlite:///{(base / 'comfyui.db').as_posix()}",
        "--disable-auto-launch",
        "--disable-all-custom-nodes",
        "--whitelist-custom-nodes", "zerogen-comfy-nodes", "zerogen_probe",
    ]  # fmt: skip
    if multi_user:
        command.append("--multi-user")
    env = {k: v for k, v in os.environ.items() if not k.startswith("ZEROGEN_")}
    env["ZEROGEN_COMFY_BACKEND"] = "stub"
    env["PYTHONIOENCODING"] = "utf-8"
    with open(log, "w", encoding="utf-8") as out:
        process = subprocess.Popen(
            command, cwd=comfyui_dir, env=env, stdout=out, stderr=subprocess.STDOUT
        )
    comfy = Comfy(f"http://127.0.0.1:{port}", log)
    try:
        deadline = time.time() + 300
        while True:
            if process.poll() is not None:
                pytest.fail(
                    f"ComfyUI exited with {process.returncode}:\n{comfy.log_text()[-4000:]}"
                )
            try:
                if httpx.get(comfy.url + "/system_stats", timeout=2).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            if time.time() > deadline:
                pytest.fail(f"ComfyUI didn't start:\n{comfy.log_text()[-4000:]}")
            time.sleep(1)
        yield comfy
    finally:
        process.terminate()
        try:
            process.wait(30)
        except subprocess.TimeoutExpired:
            process.kill()
        print(comfy.log_text()[-6000:])  # shown by pytest when a test failed
