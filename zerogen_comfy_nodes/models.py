"""The model catalog behind the search picker, and the check for a typed model ID.

Run nodes take the model as a STRING model ID, not a combo with remote options: the probe found
that ComfyUI's front end replaces a saved combo value the list doesn't contain when a workflow
loads, and the server rejects one it didn't list at startup. A string keeps any ID a workflow
saved. The pack's picker fills it from `/zerogen/models`, and `validate_inputs` checks only the
ID's shape, so a model this organization's catalog doesn't list fails when run, with the API's
own error, rather than when the workflow loads.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from .catalog import UserCache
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
    """Each ComfyUI user's catalog, by capability, and each model's detail, cached for ten
    minutes."""

    def __init__(self, factory: ClientFactory) -> None:
        self.factory = factory
        self._cache: UserCache[list[dict[str, Any]]] = UserCache(self._load, CACHE_SECONDS)
        self._details: UserCache[dict[str, Any]] = UserCache(self._load_detail, CACHE_SECONDS)

    async def list(self, user: str, capability: Capability, *, fresh: bool = False) -> dict:
        fetched_at, models = await self._cache.get(user, capability, fresh=fresh)
        return {"models": models, "fetched_at": fetched_at}

    async def _load(self, user: str, capability: str) -> list[dict[str, Any]]:
        async with self.factory.session(user) as client:
            listed = client.models.list(capability=capability, limit=PAGE_SIZE)
            return [_describe(model) async for model in listed]

    async def detail(self, user: str, model_id: str) -> dict[str, Any]:
        """The model's capability and request schema. Raises the API's error for a model the
        catalog doesn't list."""
        _, detail = await self._details.get(user, model_id.strip())
        return detail

    async def _load_detail(self, user: str, model_id: str) -> dict[str, Any]:
        async with self.factory.session(user) as client:
            model = await client.models.get(model_id)
        return {"id": model.id, "capability": model.capability, "schema": model.request_schema}

    def forget(self, user: str) -> None:
        self._cache.forget(user)
        self._details.forget(user)
