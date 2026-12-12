"""What a run node does when it executes, apart from ComfyUI: turn its inputs into a request,
run it, and fetch what it made. `nodes.py` holds the ComfyUI side.

The order follows design section 5: upload local inputs (dedupe makes repeats cheap), build the
body, then let the engine check the journal and run it, then fetch the outputs.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from zerogen import ZeroGenError

from .body import InvalidRequest, build, check_number, parse_settings
from .engine import NodeSession, RunRefused
from .models import check_model_id
from .outputs import AssetRef, decode_frames, outputs_of, run_info
from .settings import Capability

AUTO = ("", "auto")
"""Values of a common setting that leave it to the model."""

IMAGE_ROLES = ("source", "reference", "mask")
MAX_COUNT = 16


@dataclass(frozen=True)
class RunValues:
    """A run node's values, as ComfyUI passes them."""

    model_id: str
    prompt: str = ""
    inputs: dict[str, Any] = field(default_factory=dict)
    """Role to socket value: None, a `ZEROGEN_ASSET` tuple, or local media."""
    aspect_ratio: str = ""
    resolution: str = ""
    count: int = 1
    take: int = 0
    settings: str = ""
    project: str = ""
    folder: str = ""


@dataclass(frozen=True)
class ImageResult:
    frames: Any
    """An `IMAGE` batch as a numpy array; the node makes it a tensor."""
    assets: tuple[AssetRef, ...]
    info: str


def output_fields(values: RunValues) -> dict[str, Any]:
    """The common output settings the node sets, leaving out each one left to the model."""
    fields: dict[str, Any] = {}
    if values.aspect_ratio.strip() not in AUTO:
        fields["aspectRatio"] = values.aspect_ratio.strip()
    if values.resolution.strip() not in AUTO:
        fields["resolution"] = values.resolution.strip()
    if values.count != 1:
        fields["count"] = values.count
    return fields


def check_values(values: RunValues, *, model: bool = True) -> bool | str:
    """What ComfyUI can check before queuing: the model ID's shape (unless `model` is False,
    for a wired ID not known yet), the settings JSON and the count. Everything else is the API's
    to check."""
    shape = check_model_id(values.model_id) if model else True
    if shape is not True:
        return shape
    try:
        parse_settings(values.settings)
        check_number("count", values.count, minimum=1, maximum=MAX_COUNT, integer=True)
    except InvalidRequest as error:
        return f"{error.param}: {error}"
    return True


async def run_image(session: NodeSession, values: RunValues) -> ImageResult:
    session.progress.update("preparing")
    schema = await _request_schema(session, values.model_id, "image")
    project = values.project.strip() or session.settings.project
    uploads = session.uploads(project)
    inputs: list[tuple[str, str]] = []
    for role in IMAGE_ROLES:
        value = values.inputs.get(role)
        if value is None:
            continue
        if _is_assets(value):
            inputs += [(role, ref.id) for ref in value]
        elif role == "mask":
            inputs += [(role, asset) for asset in await uploads.masks(value)]
        else:
            inputs += [(role, asset) for asset in await uploads.images(value)]
    seed = _seed(schema, values.take)
    folder_path = values.folder.strip()
    project_id = await session.destinations.project(project)
    if folder_path:
        folder_id = await session.destinations.folder(project, folder_path)
    elif not await session.destinations.sandboxed():
        folder_id = session.settings.folder if not values.project.strip() else None
    else:
        folder_id = None
    body = build(
        model=values.model_id,
        prompt=values.prompt or None,
        inputs=inputs,
        output=output_fields(values),
        settings=parse_settings(values.settings),
        seed=seed,
        project_id=project_id,
        folder_id=folder_id,
    )
    result = await session.run("image", body, take=values.take)
    assets = outputs_of(result.run)
    blobs = []
    for index, ref in enumerate(assets, 1):
        session.progress.update("downloading", f"{index} of {len(assets)}")
        download = await session.watch(session.client.assets.download(ref.id))
        blobs.append(download.content)
    frames = await asyncio.to_thread(decode_frames, blobs)
    return ImageResult(frames, assets, run_info(result.run, reused=result.reused))


def _is_assets(value: Any) -> bool:
    return isinstance(value, Sequence) and all(isinstance(item, AssetRef) for item in value)


async def _request_schema(
    session: NodeSession, model_id: str, capability: Capability
) -> dict[str, Any]:
    """The model's request schema, which says whether it takes a seed. A model the
    organization's catalog doesn't list, or one that makes something other than `capability`,
    is refused here, before anything is uploaded or run."""
    try:
        model = await session.watch(session.client.models.get(model_id.strip()))
    except ZeroGenError as error:
        if error.status == 404:
            raise RunRefused(
                "model_unavailable",
                f"{model_id.strip()} isn't in this organization's ZeroGen catalog. Pick a model "
                "with the same operation (the last part of the ID) from the model picker.",
            ) from error
        raise
    if model.capability != capability:
        raise RunRefused(
            "wrong_capability",
            f"{model_id.strip()} makes {model.capability}, not {capability}. Use the ZeroGen "
            f"node for {model.capability}, or pick a {capability} model.",
        )
    return model.request_schema


def _seed(schema: dict[str, Any], take: int) -> int | None:
    """`take` as the seed, for a model whose schema takes one (revision item 1)."""
    seed = schema.get("properties", {}).get("seed")
    if seed is None:
        return None
    maximum = seed.get("maximum")
    return take % (int(maximum) + 1) if maximum is not None else take
