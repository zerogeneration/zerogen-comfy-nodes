"""The model catalog behind the search picker, and the check for a typed model ID.

Run nodes take the model as a STRING model ID, not a combo with remote options: the probe found
that ComfyUI's front end replaces a saved combo value the list doesn't contain when a workflow
loads, and the server rejects one it didn't list at startup. A string keeps any ID a workflow
saved. The pack's picker fills it from `/zerogen/models`, and `validate_inputs` checks only the
ID's shape, so a model this organization's catalog doesn't list fails when run, with the API's
own error, rather than when the workflow loads.
"""

from __future__ import annotations

import asyncio
import re
import threading
import time
from typing import Any, Literal

from .clients import ClientFactory

Capability = Literal["image", "video", "speech"]
CAPABILITIES: tuple[Capability, ...] = ("image", "video", "speech")

PICKER = "zerogen_model_picker"
"""The key in a model ID input's options that tells the front end which catalog to pick from."""

CACHE_SECONDS = 600
PAGE_SIZE = 50
"""The API's largest page. The default page size took 2 to 3.6 s for 48 image models."""

MODEL_ID = re.compile(r"[a-z0-9][a-z0-9._-]*(?:/[a-z0-9][a-z0-9._-]*){2,}")
"""A model ID's shape: maker, model and operation, such as `openai/gpt-image-2/generate`."""


def check_model_id(value: Any) -> bool | str:
    """For a run node's `validate_inputs`: True, or why the value can't be a model ID."""
    if not isinstance(value, str) or not value.strip():
        return "Pick a ZeroGen model, or type a model ID such as openai/gpt-image-2/generate."
    if len(value) > 200 or not MODEL_ID.fullmatch(value.strip()):
        return (
            f"{value!r} isn't a ZeroGen model ID. IDs look like openai/gpt-image-2/generate: "
            "maker, model and operation."
        )
    return True


def _describe(model: Any) -> dict[str, Any]:
    return {
        "id": model.id,
        "name": model.name,
        "operation": model.operation,
        "status": model.status,
        "sunset_at": model.sunset_at.isoformat() if model.sunset_at else None,
    }


class ModelCatalog:
    """Each ComfyUI user's catalog, by capability, cached for ten minutes. A user's entries are
    dropped when their credential or organization changes."""

    def __init__(self, factory: ClientFactory) -> None:
        self.factory = factory
        self._cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}
        self._loading: dict[tuple[str, str], asyncio.Task[list[dict[str, Any]]]] = {}
        self._generation: dict[str, int] = {}
        self._lock = threading.Lock()  # forget() also runs on the sign-in thread

    async def list(self, user: str, capability: Capability, *, fresh: bool = False) -> dict:
        key = (user, capability)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None and not fresh and time.time() - cached[0] < CACHE_SECONDS:
                return {"models": cached[1], "fetched_at": cached[0]}
            task = self._loading.get(key)
            if task is None or fresh:
                task = asyncio.ensure_future(self._load(user, capability))
                self._loading[key] = task
                task.add_done_callback(lambda done: self._done(key, done))
        models = await asyncio.shield(task)
        with self._lock:
            cached = self._cache.get(key) or (time.time(), models)
        return {"models": cached[1], "fetched_at": cached[0]}

    async def _load(self, user: str, capability: Capability) -> list[dict[str, Any]]:
        with self._lock:
            generation = self._generation.get(user, 0)
        async with self.factory.session(user) as client:
            listed = client.models.list(capability=capability, limit=PAGE_SIZE)
            models = [_describe(model) async for model in listed]
        with self._lock:
            # Only the latest load for the key keeps its result: not one from before the
            # credential changed, nor one a Refresh replaced.
            latest = self._loading.get((user, capability)) is asyncio.current_task()
            if latest and self._generation.get(user, 0) == generation:
                self._cache[(user, capability)] = (time.time(), models)
        return models

    def _done(self, key: tuple[str, str], task: asyncio.Task) -> None:
        with self._lock:
            if self._loading.get(key) is task:
                del self._loading[key]
        if not task.cancelled():
            task.exception()  # retrieved here; the awaiting request reports it

    def forget(self, user: str) -> None:
        with self._lock:
            self._generation[user] = self._generation.get(user, 0) + 1
            for key in [k for k in self._cache if k[0] == user]:
                del self._cache[key]
            for key in [k for k in self._loading if k[0] == user]:
                del self._loading[key]  # a later request starts again with the new credential
