"""Where the pack's requests go: ZeroGen's API at an address, or the offline stub.

Chosen once, when ComfyUI starts:

- `ZEROGEN_COMFY_BACKEND=stub` sends everything to `stub.py`, with no network;
- otherwise `ZEROGEN_BASE_URL`, as the SDK reads it, else production.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

import httpx

from . import apps
from .stub import StubApi


@dataclass(frozen=True)
class Backend:
    base_url: str
    stub: StubApi | None = None

    @property
    def is_stub(self) -> bool:
        return self.stub is not None

    def async_http(self) -> httpx.AsyncClient:
        """An HTTP client for one `AsyncZeroGen`. Its owner closes it."""
        if self.stub is not None:
            return httpx.AsyncClient(transport=self.stub.transport())
        return httpx.AsyncClient()

    def sync_transport(self) -> httpx.BaseTransport:
        """The transport sign-in requests go through."""
        if self.stub is not None:
            return self.stub.transport()
        return httpx.HTTPTransport()


def from_environment(env: Mapping[str, str] | None = None) -> Backend:
    env = os.environ if env is None else env
    choice = (env.get("ZEROGEN_COMFY_BACKEND") or "api").strip().lower()
    if choice == "stub":
        stub = StubApi(interval=2.0)
        stub.seed_library()
        return Backend(apps.STUB, stub)
    if choice != "api":
        raise ValueError(f"ZEROGEN_COMFY_BACKEND must be api or stub, not {choice!r}")
    return Backend((env.get("ZEROGEN_BASE_URL") or apps.PRODUCTION).rstrip("/"))
