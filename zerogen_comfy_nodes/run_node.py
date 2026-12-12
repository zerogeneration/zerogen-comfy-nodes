"""What a run node does when it executes, apart from ComfyUI: turn its inputs into a request,
run it, and fetch what it made. `nodes.py` holds the ComfyUI side.

The order follows design section 5: upload local inputs (dedupe makes repeats cheap), build the
body, then let the engine check the journal and run it, then fetch the outputs.

A run node in submit mode stops once the run has started and hands on a `RunHandle`; ZeroGen
Collect fetches the outputs on a later queue (revision item 3).
"""

from __future__ import annotations

import asyncio
import mimetypes
import os
import re
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from zerogen import ZeroGenError

from .body import InvalidRequest, build, check_number, parse_settings
from .engine import NodeSession, RunRefused, has_ended
from .models import check_model_id
from .outputs import AssetRef, RunHandle, decode_frames, outputs_of, run_info
from .settings import Capability
from .uploads import Uploads

AUTO = ("", "auto")
"""Values of a common setting that leave it to the model."""

IMAGE_ROLES = {"source": "source", "reference": "reference", "mask": "mask"}
VIDEO_ROLES = {"start_frame": "start-frame", "end_frame": "end-frame", "reference": "reference"}
"""Each node's input sockets, and the API role each one sends its inputs as."""
MAX_COUNT = 16
MAX_DURATION_SECONDS = 120
MODES = ("wait", "submit")
"""A run node's modes: wait until the run ends, or submit it and go on."""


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
    duration_seconds: float = 0
    """0 leaves it to the model."""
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
    run: RunHandle


@dataclass(frozen=True)
class VideoResult:
    files: tuple[Path, ...]
    """Each output's file, in order; the node reads them as `VIDEO`s, which decode lazily."""
    assets: tuple[AssetRef, ...]
    info: str
    run: RunHandle


@dataclass(frozen=True)
class Submitted:
    run: RunHandle
    info: str


@dataclass(frozen=True)
class Collected:
    run: RunHandle
    info: str
    ended: bool
    """False while the run is still going: nothing else is set."""
    frames: Any = None
    """An image run's `IMAGE` batch."""
    files: tuple[Path, ...] = ()
    """A video run's files."""
    assets: tuple[AssetRef, ...] = ()


def output_fields(values: RunValues) -> dict[str, Any]:
    """The common output settings the node sets, leaving out each one left to the model."""
    fields: dict[str, Any] = {}
    if values.aspect_ratio.strip() not in AUTO:
        fields["aspectRatio"] = values.aspect_ratio.strip()
    if values.resolution.strip() not in AUTO:
        fields["resolution"] = values.resolution.strip()
    if values.count != 1:
        fields["count"] = values.count
    if values.duration_seconds:
        seconds = values.duration_seconds
        fields["durationSeconds"] = int(seconds) if seconds == int(seconds) else seconds
    return fields


def check_values(values: RunValues, *, model: bool = True) -> bool | str:
    """What ComfyUI can check before queuing: the model ID's shape (unless `model` is False,
    for a wired ID not known yet), the settings JSON, the count and the duration. Everything
    else is the API's to check."""
    shape = check_model_id(values.model_id) if model else True
    if shape is not True:
        return shape
    try:
        parse_settings(values.settings)
        check_number("count", values.count, minimum=1, maximum=MAX_COUNT, integer=True)
        check_number(
            "duration_seconds", values.duration_seconds, minimum=0, maximum=MAX_DURATION_SECONDS
        )
    except InvalidRequest as error:
        return f"{error.param}: {error}"
    return True


async def run_image(session: NodeSession, values: RunValues) -> ImageResult:
    body = await _body(session, values, "image", IMAGE_ROLES)
    result = await session.run("image", body, take=values.take)
    assets = outputs_of(result.run)
    blobs = []
    for index, ref in enumerate(assets, 1):
        session.progress.update("downloading", f"{index} of {len(assets)}")
        download = await session.watch(session.client.assets.download(ref.id))
        blobs.append(download.content)
    frames = await asyncio.to_thread(decode_frames, blobs)
    info = run_info(result.run, reused=result.reused)
    return ImageResult(frames, assets, info, RunHandle(result.run.id, "image"))


async def run_video(session: NodeSession, values: RunValues, folder: Path) -> VideoResult:
    """Runs a video model and downloads each output into `folder`, where ComfyUI previews it.
    The cap is always the user's video setting."""
    body = await _body(session, values, "video", VIDEO_ROLES)
    result = await session.run("video", body, take=values.take)
    assets = outputs_of(result.run)
    files = []
    for index, ref in enumerate(assets, 1):
        session.progress.update("downloading", f"{index} of {len(assets)}")
        files.append(await download_file(session, ref, folder))
    info = run_info(result.run, reused=result.reused)
    return VideoResult(tuple(files), assets, info, RunHandle(result.run.id, "video"))


async def submit_run(session: NodeSession, values: RunValues, capability: Capability) -> Submitted:
    """Starts the run, or picks up the journal's run for the same request and take, and returns
    without waiting for it to end."""
    roles = IMAGE_ROLES if capability == "image" else VIDEO_ROLES
    body = await _body(session, values, capability, roles)
    result = await session.run(capability, body, take=values.take, wait=False)
    info = run_info(result.run, reused=result.reused)
    return Submitted(RunHandle(result.run.id, capability), info)


async def collect(session: NodeSession, handle: RunHandle, folder: Path) -> Collected:
    """The run's outputs once it has ended, downloaded into `folder` unless an earlier collect
    did. One read of the run, which also checks this account can read it; a run still going
    returns at once, unended."""
    session.progress.update("reading", handle.id)
    try:
        run = await session.watch(session.client.runs.get(handle.id))
    except ZeroGenError as error:
        if error.status in (403, 404):
            raise RunRefused(
                "run_unavailable",
                f"This account can't read {handle.id}: it's another organization's, or gone. "
                "Collect it with the account that started it.",
            ) from error
        raise
    session.progress.from_run(run)
    session.journal.status(run.id, run.status)
    info = run_info(run, reused=False)
    if not has_ended(run):
        return Collected(handle, info, ended=False)
    assets = outputs_of(run)
    files = []
    for index, ref in enumerate(assets, 1):
        session.progress.update("downloading", f"{index} of {len(assets)}")
        files.append(await download_file(session, ref, folder))
    if handle.capability == "video":
        return Collected(handle, info, ended=True, files=tuple(files), assets=assets)
    frames = await asyncio.to_thread(_decode_files, files)
    return Collected(handle, info, ended=True, frames=frames, assets=assets)


def _decode_files(files: list[Path]) -> Any:
    return decode_frames([path.read_bytes() for path in files])


async def _body(
    session: NodeSession, values: RunValues, capability: Capability, roles: Mapping[str, str]
) -> dict:
    """The create body: the model's schema read first, so an unlisted model is refused before
    anything is uploaded, then the inputs uploaded and the destination resolved."""
    session.progress.update("preparing")
    schema = await _request_schema(session, values.model_id, capability)
    project = values.project.strip() or session.settings.project
    uploads = session.uploads(project)
    inputs: list[tuple[str, str]] = []
    for socket, role in roles.items():
        value = values.inputs.get(socket)
        if value is not None:
            inputs += [(role, asset) for asset in await _input_assets(uploads, socket, value)]
    seed = _seed(schema, values.take)
    project_id, folder_id = await session.destinations.place(
        values.project, values.folder, session.settings
    )
    return build(
        model=values.model_id,
        prompt=values.prompt or None,
        inputs=inputs,
        output=output_fields(values),
        settings=parse_settings(values.settings),
        seed=seed,
        project_id=project_id,
        folder_id=folder_id,
    )


async def _input_assets(uploads: Uploads, socket: str, value: Any) -> list[str]:
    """A socket's value as Library asset IDs: assets pass by ID, and local media is uploaded."""
    if _is_assets(value):
        return [ref.id for ref in value]
    if socket == "mask":
        return await uploads.masks(value)
    if isinstance(value, Mapping) and "waveform" in value:
        return await uploads.audio(value)
    if hasattr(value, "save_to") and hasattr(value, "get_components"):
        return [await uploads.video(value)]
    return await uploads.images(value)


def _is_assets(value: Any) -> bool:
    return isinstance(value, Sequence) and all(isinstance(item, AssetRef) for item in value)


SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")


async def download_file(session: NodeSession, ref: AssetRef, folder: Path) -> Path:
    """The asset's file in `folder`, named by its ID, downloaded unless an earlier queue already
    did: an asset's bytes never change. A download stopped partway leaves nothing behind."""
    if not SAFE_ID.fullmatch(ref.id):
        raise ValueError(f"ZeroGen returned an asset ID that can't name a file: {ref.id!r}")
    path = folder / f"{ref.id}{mimetypes.guess_extension(ref.mime_type) or ''}"
    if path.exists():
        return path
    partial = folder / f"{path.name}.{secrets.token_hex(4)}.part"
    try:
        await session.watch(session.client.assets.download(ref.id, partial))
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)
    return path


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
