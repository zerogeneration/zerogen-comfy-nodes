"""The pack's nodes, as ComfyUI sees them. The work happens in `run_node` and `library_node`; this
module turns ComfyUI's values into theirs and the results into ComfyUI's types.

An output a node can't fill yet, such as a submitted run's media, is ComfyUI's `ExecutionBlocker`
from `comfy_execution.graph_utils`, an internal the V3 API doesn't export and CI checks.
"""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import torch
from comfy_api.latest import InputImpl, io, ui
from comfy_execution.graph_utils import ExecutionBlocker

from . import host
from .library import ASSET_PICKER, FOLDER_PICKER, LABELS_PICKER, PROJECT_PICKER
from .library_node import (
    FAVORITES,
    MAX_FOUND,
    SORTS,
    TYPES,
    FindValues,
    SaveValues,
    asset_to_load,
    check_asset_id,
    check_find,
    find_assets,
    label_ids,
    label_names,
    load_asset,
    organize,
    save_to_library,
)
from .models import PICKER
from .outputs import AssetRef, decode_audio, decode_image
from .provenance import declaration
from .run_node import (
    IMAGE_ROLES,
    MAX_COUNT,
    MAX_DURATION_SECONDS,
    MODES,
    VIDEO_ROLES,
    RunValues,
    check_values,
    collect,
    run_image,
    run_video,
    submit_run,
)
from .settings import Capability

Asset = io.Custom("ZEROGEN_ASSET")
"""A tuple of `outputs.AssetRef`: a run's outputs, or assets from the Library."""
Run = io.Custom("ZEROGEN_RUN")
"""An `outputs.RunHandle`: a run a run node started, for ZeroGen Collect."""

MAX_TAKE = 2**31 - 1
TAKE = "take"
"""The name of a run node's take number, which is also the seed for models that take one."""

ASSETS_UI = "zerogen_assets"
"""The node's output assets by ID, in its executed message, so the front end can price a node they
feed before it runs."""


def with_assets(preview: Any, assets: Sequence[AssetRef]) -> dict[str, Any]:
    """`preview`'s UI output with the IDs of `assets`."""
    return {**preview.as_dict(), ASSETS_UI: [ref.id for ref in assets]}


def _role(widget: io.Input, tooltip: str) -> io.MultiType.Input:
    """A socket that takes local media, which the node uploads, or Library assets by ID."""
    return io.MultiType.Input(widget, types=[Asset], tooltip=tooltip)


def _take() -> io.Int.Input:
    return io.Int.Input(
        TAKE,
        default=0,
        min=0,
        max=MAX_TAKE,
        control_after_generate=io.ControlAfterGenerate.increment,
        tooltip=(
            "Counts up each queue to make a new take; the same take reuses its result. The "
            "seed, for models that take one."
        ),
    )


def _mode() -> io.Combo.Input:
    return io.Combo.Input(
        "mode",
        options=list(MODES),
        default="wait",
        tooltip="wait holds the queue until the run ends; submit starts it and goes on.",
    )


def _held() -> ExecutionBlocker:
    """An output that isn't there yet: the nodes that take it don't run, and say nothing."""
    return ExecutionBlocker(None)


async def _submit(node_id: str, values: RunValues, capability: Capability) -> io.NodeOutput:
    """A run node in submit mode: the run's handle and info, with its media held back for
    ZeroGen Collect."""
    async with host.node_session(node_id) as session:
        try:
            submitted = await submit_run(session, values, capability)
        except BaseException as error:
            session.report(error)
            raise
        session.progress.end(f"ZeroGen: {submitted.info}; ZeroGen Collect fetches the results.")
    return io.NodeOutput(_held(), _held(), submitted.info, submitted.run)


def _destination(example: str) -> list[io.Input]:
    """The project and folder inputs, with their pickers; `example` is a folder path."""
    return [
        io.String.Input(
            "project",
            default="",
            tooltip=(
                "A project ID; Pick project… lists yours. Blank uses your ZeroGen setting, else "
                "your organization's default project."
            ),
            extra_dict={PROJECT_PICKER: True},
        ),
        io.String.Input(
            "folder",
            default="",
            tooltip=(
                f"A folder path in the project, such as {example}, made if needed; Pick folder… "
                "lists the project's folders. Blank files nothing."
            ),
            extra_dict={FOLDER_PICKER: "project"},
        ),
    ]


class ZeroGenImage(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ZeroGenImage",
            display_name="ZeroGen Image",
            category="ZeroGen",
            description=(
                "Runs a ZeroGen image model. Its outputs land in your ZeroGen Library and come "
                "back here as images. Runs are capped by your ZeroGen image setting."
            ),
            inputs=[
                io.String.Input(
                    "model_id",
                    default="",
                    tooltip="A ZeroGen image model ID; Pick model… lists your catalog.",
                    extra_dict={PICKER: "image"},
                ),
                io.String.Input("prompt", multiline=True, default=""),
                _role(
                    io.Image.Input("source", optional=True),
                    "The image to edit, for models that edit.",
                ),
                _role(
                    io.Image.Input("reference", optional=True),
                    "Reference images: each frame of a batch, or each asset, is one reference.",
                ),
                _role(
                    io.Mask.Input("mask", optional=True),
                    "Where to edit, white where selected, for models that take a mask.",
                ),
                io.String.Input(
                    "aspect_ratio",
                    default="auto",
                    tooltip="Such as 16:9; auto leaves it to the model.",
                ),
                io.String.Input(
                    "resolution", default="auto", tooltip="Such as 2K; auto leaves it to the model."
                ),
                io.Int.Input("count", default=1, min=1, max=MAX_COUNT, tooltip="Images to make."),
                _take(),
                io.String.Input(
                    "settings",
                    multiline=True,
                    default="",
                    tooltip='Other request fields as JSON, such as {"parameters": {"steps": 4}}.',
                ),
                *_destination("SH010/stills"),
                _mode(),
            ],
            outputs=[
                io.Image.Output("images"),
                Asset.Output("assets"),
                io.String.Output("run_info"),
                Run.Output("run", tooltip="The run, for ZeroGen Collect."),
            ],
            hidden=[io.Hidden.unique_id],
            is_output_node=True,
        )

    @classmethod
    def fingerprint_inputs(cls, **inputs: Any) -> str:
        return host.fingerprint()

    @classmethod
    def validate_inputs(
        cls,
        model_id: str | None = None,
        settings: str | None = None,
        count: int | None = None,
    ) -> bool | str:
        # A wired input's value isn't known yet; it's checked when the node runs.
        values = RunValues(
            model_id=model_id or "",
            settings=settings or "",
            count=1 if count is None else count,
        )
        return check_values(values, model=model_id is not None)

    @classmethod
    async def execute(cls, **inputs: Any) -> io.NodeOutput:
        values = RunValues(
            model_id=inputs["model_id"],
            prompt=inputs["prompt"],
            inputs={socket: inputs.get(socket) for socket in IMAGE_ROLES},
            aspect_ratio=inputs["aspect_ratio"],
            resolution=inputs["resolution"],
            count=inputs["count"],
            take=inputs[TAKE],
            settings=inputs["settings"],
            project=inputs["project"],
            folder=inputs["folder"],
        )
        check = check_values(values)
        if check is not True:
            raise ValueError(check)
        if inputs["mode"] == "submit":
            return await _submit(cls.hidden.unique_id, values, "image")
        async with host.node_session(cls.hidden.unique_id) as session:
            try:
                result = await run_image(session, values)
            except BaseException as error:
                session.report(error)
                raise
            session.progress.end(f"ZeroGen: {result.info}")
        images = torch.from_numpy(result.frames)
        return io.NodeOutput(
            images,
            result.assets,
            result.info,
            result.run,
            ui=with_assets(ui.PreviewImage(images, cls=cls), result.assets),
        )


class ZeroGenVideo(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ZeroGenVideo",
            display_name="ZeroGen Video",
            category="ZeroGen",
            description=(
                "Runs a ZeroGen video model. Its outputs land in your ZeroGen Library and come "
                "back here as videos. Runs are capped by your ZeroGen video setting."
            ),
            inputs=[
                io.String.Input(
                    "model_id",
                    default="",
                    tooltip="A ZeroGen video model ID; Pick model… lists your catalog.",
                    extra_dict={PICKER: "video"},
                ),
                io.String.Input("prompt", multiline=True, default=""),
                _role(
                    io.Image.Input("start_frame", optional=True),
                    "The first frame, for models that start from an image.",
                ),
                _role(
                    io.Image.Input("end_frame", optional=True),
                    "The last frame, for models that end on an image.",
                ),
                io.MultiType.Input(
                    io.Image.Input("reference", optional=True),
                    types=[io.Video, io.Audio, Asset],
                    tooltip=(
                        "References: images (each frame of a batch is one), a video, audio, or "
                        "Library assets."
                    ),
                ),
                io.String.Input(
                    "aspect_ratio",
                    default="auto",
                    tooltip="Such as 16:9; auto leaves it to the model.",
                ),
                io.String.Input(
                    "resolution",
                    default="auto",
                    tooltip="Such as 1080p; auto leaves it to the model.",
                ),
                io.Float.Input(
                    "duration_seconds",
                    default=0.0,
                    min=0.0,
                    max=MAX_DURATION_SECONDS,
                    step=1.0,
                    tooltip="The video's length; 0 leaves it to the model.",
                ),
                _take(),
                io.String.Input(
                    "settings",
                    multiline=True,
                    default="",
                    tooltip=(
                        'Other request fields as JSON, such as {"output": {"includeAudio": true}}.'
                    ),
                ),
                *_destination("SH010/anim"),
                _mode(),
            ],
            outputs=[
                io.Video.Output("video", is_output_list=True, tooltip="One per output."),
                Asset.Output("assets"),
                io.String.Output("run_info"),
                Run.Output("run", tooltip="The run, for ZeroGen Collect."),
            ],
            hidden=[io.Hidden.unique_id],
            is_output_node=True,
        )

    @classmethod
    def fingerprint_inputs(cls, **inputs: Any) -> str:
        return host.fingerprint()

    @classmethod
    def validate_inputs(
        cls,
        model_id: str | None = None,
        settings: str | None = None,
        duration_seconds: float | None = None,
    ) -> bool | str:
        # A wired input's value isn't known yet; it's checked when the node runs.
        values = RunValues(
            model_id=model_id or "",
            settings=settings or "",
            duration_seconds=duration_seconds or 0,
        )
        return check_values(values, model=model_id is not None)

    @classmethod
    async def execute(cls, **inputs: Any) -> io.NodeOutput:
        values = RunValues(
            model_id=inputs["model_id"],
            prompt=inputs["prompt"],
            inputs={socket: inputs.get(socket) for socket in VIDEO_ROLES},
            aspect_ratio=inputs["aspect_ratio"],
            resolution=inputs["resolution"],
            duration_seconds=inputs["duration_seconds"],
            take=inputs[TAKE],
            settings=inputs["settings"],
            project=inputs["project"],
            folder=inputs["folder"],
        )
        check = check_values(values)
        if check is not True:
            raise ValueError(check)
        if inputs["mode"] == "submit":
            return await _submit(cls.hidden.unique_id, values, "video")
        folder = host.temp_folder()
        async with host.node_session(cls.hidden.unique_id) as session:
            try:
                result = await run_video(session, values, folder)
            except BaseException as error:
                session.report(error)
                raise
            session.progress.end(f"ZeroGen: {result.info}")
        videos, previews = _videos(result.files)
        return io.NodeOutput(
            videos,
            result.assets,
            result.info,
            result.run,
            ui=with_assets(previews, result.assets),
        )


def _videos(files: tuple[Path, ...]) -> tuple[list[Any], ui.PreviewVideo]:
    """Downloaded videos as `VIDEO`s, which decode lazily, and their previews."""
    videos = [InputImpl.VideoFromFile(str(path)) for path in files]
    previews = [
        ui.SavedResult(path.name, host.TEMP_SUBFOLDER, io.FolderType.temp) for path in files
    ]
    return videos, ui.PreviewVideo(previews)


_STILL_RUNNING: dict[tuple[str, str], int] = {}
"""How often each Collect node, for each account, found its run still going. It's part of the
node's fingerprint, so the next queue reads the run again instead of taking "still running"
from ComfyUI's cache."""


class ZeroGenCollect(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ZeroGenCollect",
            display_name="ZeroGen Collect",
            category="ZeroGen",
            description=(
                "Fetches the results of a run a ZeroGen node started. While the run is still "
                "going, says so and holds back what's downstream; queue again to collect it."
            ),
            inputs=[Run.Input("run", tooltip="A run from a ZeroGen Image or Video node.")],
            outputs=[
                io.Image.Output("images", tooltip="Set for an image run."),
                io.Video.Output(
                    "video", is_output_list=True, tooltip="Set for a video run; one per output."
                ),
                Asset.Output("assets"),
                io.String.Output("run_info"),
            ],
            hidden=[io.Hidden.unique_id],
            is_output_node=True,
        )

    @classmethod
    def fingerprint_inputs(cls, **inputs: Any) -> Any:
        whom = host.fingerprint()
        return [whom, _STILL_RUNNING.get((whom, cls.hidden.unique_id), 0)]

    @classmethod
    async def execute(cls, run: Any) -> io.NodeOutput:
        folder = host.temp_folder()
        async with host.node_session(cls.hidden.unique_id) as session:
            try:
                collected = await collect(session, run, folder)
            except BaseException as error:
                session.report(error)
                raise
            if not collected.ended:
                key = (host.fingerprint(), cls.hidden.unique_id)
                _STILL_RUNNING[key] = _STILL_RUNNING.get(key, 0) + 1
                session.progress.end(
                    f"ZeroGen: {collected.info}; queue again with the same take to collect it."
                )
                return io.NodeOutput(_held(), _held(), _held(), collected.info)
            session.progress.end(f"ZeroGen: {collected.info}")
        if run.capability == "video":
            videos, previews = _videos(collected.files)
            return io.NodeOutput(
                _held(),
                videos,
                collected.assets,
                collected.info,
                ui=with_assets(previews, collected.assets),
            )
        images = torch.from_numpy(collected.frames)
        return io.NodeOutput(
            images,
            _held(),
            collected.assets,
            collected.info,
            ui=with_assets(ui.PreviewImage(images, cls=cls), collected.assets),
        )


class ZeroGenLoadAsset(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ZeroGenLoadAsset",
            display_name="ZeroGen Load Asset",
            category="ZeroGen",
            description=(
                "Loads an image, video or audio asset from your ZeroGen Library, with its name and "
                "the prompt that made it."
            ),
            inputs=[
                io.String.Input(
                    "asset_id",
                    default="",
                    tooltip="A ZeroGen asset ID; Pick asset… searches your Library.",
                    extra_dict={ASSET_PICKER: True},
                ),
                Asset.Input(
                    "asset",
                    optional=True,
                    tooltip="One asset from another ZeroGen node, in place of asset_id.",
                ),
            ],
            outputs=[
                io.Image.Output("image", tooltip="Set when the asset is an image."),
                io.Mask.Output("mask", tooltip="One minus the image's alpha."),
                io.Video.Output("video", tooltip="Set when the asset is a video."),
                io.Audio.Output("audio", tooltip="Set when the asset is audio."),
                Asset.Output("asset"),
                io.String.Output("name", tooltip="The asset's name in the Library; untrusted."),
                io.String.Output("prompt", tooltip="The prompt that made it, if any; untrusted."),
            ],
            hidden=[io.Hidden.unique_id],
        )

    @classmethod
    def fingerprint_inputs(cls, **inputs: Any) -> str:
        # Stable for one account: another user or credential loads again, which checks access.
        return host.fingerprint()

    @classmethod
    def validate_inputs(cls, asset_id: str | None = None) -> bool | str:
        return True if asset_id is None else check_asset_id(asset_id)

    @classmethod
    async def execute(cls, asset_id: str, asset: Any = None) -> io.NodeOutput:
        wanted = asset_to_load(asset_id, asset)
        folder = host.temp_folder()
        async with host.node_session(cls.hidden.unique_id) as session:
            try:
                loaded = await load_asset(session, wanted, folder)
                kind = loaded.ref.kind
                if kind == "image":
                    frames, masks = await asyncio.to_thread(decode_image, loaded.path)
                elif kind == "audio":
                    samples, rate = await asyncio.to_thread(decode_audio, loaded.path)
            except BaseException as error:
                session.report(error)
                raise
            session.progress.end(f"ZeroGen: loaded {loaded.ref.id}")
        found = (loaded.ref,)
        if kind == "image":
            image = torch.from_numpy(frames)
            return io.NodeOutput(
                image,
                torch.from_numpy(masks),
                None,
                None,
                found,
                loaded.name,
                loaded.prompt,
                ui=with_assets(ui.PreviewImage(image, cls=cls), found),
            )
        if kind == "video":
            preview = ui.SavedResult(loaded.path.name, host.TEMP_SUBFOLDER, io.FolderType.temp)
            video = InputImpl.VideoFromFile(str(loaded.path))
            return io.NodeOutput(
                None,
                None,
                video,
                None,
                found,
                loaded.name,
                loaded.prompt,
                ui=with_assets(ui.PreviewVideo([preview]), found),
            )
        audio = {"waveform": torch.from_numpy(samples)[None], "sample_rate": rate}
        return io.NodeOutput(
            None,
            None,
            None,
            audio,
            found,
            loaded.name,
            loaded.prompt,
            ui=with_assets(ui.PreviewAudio(audio, cls=cls), found),
        )


FIND_INPUTS = ("project", "folder", "labels", "favorite", "type", "name", "sort", "count", "index")


class ZeroGenFindAssets(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ZeroGenFindAssets",
            display_name="ZeroGen Find Assets",
            category="ZeroGen",
            description=(
                "Finds assets in your ZeroGen Library, such as the newest favorite in a folder. "
                "Searches on every queue; what's downstream runs again only when the result "
                "changes."
            ),
            inputs=[
                io.String.Input(
                    "project",
                    default="",
                    tooltip=(
                        "A project ID; Pick project… lists yours. Blank uses your ZeroGen "
                        "setting, else your organization's default project."
                    ),
                    extra_dict={PROJECT_PICKER: True},
                ),
                io.String.Input(
                    "folder",
                    default="",
                    tooltip=(
                        "Only assets directly in this folder, such as SH010/plates; Pick folder… "
                        "lists them. Blank searches the whole project."
                    ),
                    extra_dict={FOLDER_PICKER: "project"},
                ),
                io.String.Input(
                    "labels",
                    default="",
                    tooltip="Label names, separated by commas; assets with any of them match.",
                    extra_dict={LABELS_PICKER: True},
                ),
                io.Combo.Input("favorite", options=list(FAVORITES), default="any"),
                io.Combo.Input("type", options=list(TYPES), default="any"),
                io.String.Input(
                    "name",
                    default="",
                    tooltip="Words in the asset's name; blank matches any name.",
                ),
                io.Combo.Input("sort", options=list(SORTS), default="newest"),
                io.Int.Input(
                    "count", default=1, min=1, max=MAX_FOUND, tooltip="How many assets to find."
                ),
                io.Int.Input(
                    "index",
                    default=0,
                    min=0,
                    max=MAX_FOUND,
                    tooltip="0 returns them all; N returns only the Nth, such as 2 for the second.",
                ),
                io.Boolean.Input(
                    "as_list",
                    default=False,
                    tooltip=(
                        "On: one asset at a time, so the next node runs once for each. Off: all "
                        "of them in one value."
                    ),
                ),
            ],
            outputs=[Asset.Output("assets", is_output_list=True)],
            hidden=[io.Hidden.unique_id],
        )

    @classmethod
    def validate_inputs(cls, name: str | None = None) -> bool | str:
        # ComfyUI checks the rest. A wired name isn't known yet; it's checked when the node runs.
        return True if name is None else check_find(FindValues(name=name))

    @classmethod
    async def fingerprint_inputs(cls, **inputs: Any) -> Any:
        """The IDs found, for the account searching, so what's downstream runs again only when
        they change. A wired filter is known only when the node runs, so it then runs every
        queue."""
        if any(inputs.get(name) is None for name in FIND_INPUTS):
            return float("nan")
        values = FindValues(**{name: inputs[name] for name in FIND_INPUTS})
        if check_find(values) is not True:
            return float("nan")
        try:
            async with host.node_session(None) as session:
                found = await find_assets(session, values)
        except Exception:  # the node runs, and says what's wrong
            return float("nan")
        return [host.fingerprint(), *(ref.id for ref in found)]

    @classmethod
    async def execute(cls, **inputs: Any) -> io.NodeOutput:
        values = FindValues(**{name: inputs[name] for name in FIND_INPUTS})
        check = check_find(values)
        if check is not True:
            raise ValueError(check)
        async with host.node_session(cls.hidden.unique_id) as session:
            try:
                found = await find_assets(session, values)
            except BaseException as error:
                session.report(error)
                raise
            session.progress.end(f"ZeroGen: found {len(found)}")
        # A list feeds a node one asset at a time, so its first stands for each in a quote.
        shown = found[:1] if inputs["as_list"] else found
        return io.NodeOutput(
            [(ref,) for ref in found] if inputs["as_list"] else [found],
            ui={ASSETS_UI: [ref.id for ref in shown]},
        )


def _labels(tooltip: str) -> io.String.Input:
    return io.String.Input("labels", default="", tooltip=tooltip, extra_dict={LABELS_PICKER: True})


class ZeroGenSaveToLibrary(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ZeroGenSaveToLibrary",
            display_name="ZeroGen Save to Library",
            category="ZeroGen",
            description=(
                "Saves images, a video or audio to your ZeroGen Library, with a record of how "
                "ComfyUI made them. A file the project already has is reused."
            ),
            inputs=[
                io.MultiType.Input(
                    io.Image.Input("media"),
                    types=[io.Video, io.Audio],
                    tooltip="Each frame of an image batch, and each audio clip, is one asset.",
                ),
                *_destination("SH010/comps"),
                io.String.Input(
                    "filename_prefix",
                    default="ComfyUI",
                    tooltip="Starts each asset's name; the file's hash ends it.",
                ),
                _labels("Label names to add, separated by commas."),
                io.Boolean.Input("favorite", default=False, tooltip="On marks each a favorite."),
                Asset.Input(
                    "sources",
                    optional=True,
                    tooltip=(
                        "Library assets this was made from, such as a run node's outputs. Load "
                        "Asset nodes upstream count without wiring."
                    ),
                ),
            ],
            outputs=[Asset.Output("assets")],
            hidden=[io.Hidden.unique_id, io.Hidden.prompt, io.Hidden.extra_pnginfo],
            is_output_node=True,
        )

    @classmethod
    def fingerprint_inputs(cls, **inputs: Any) -> str:
        # Another user or account saves again, into their own Library.
        return host.fingerprint()

    @classmethod
    async def execute(
        cls,
        media: Any,
        project: str,
        folder: str,
        filename_prefix: str,
        labels: str,
        favorite: bool,
        sources: Any = None,
    ) -> io.NodeOutput:
        extra = cls.hidden.extra_pnginfo
        declared = await asyncio.to_thread(  # node definitions may list model folders
            declaration,
            graph=cls.hidden.prompt,
            node_id=cls.hidden.unique_id,
            workflow=extra.get("workflow") if isinstance(extra, dict) else None,
            sources=sources,
            prompt_id=host.running_prompt_id(),
            comfyui_version=host.comfyui_version(),
            keep_workflow=not host.metadata_disabled(),
            definition=functools.cache(host.node_definition),
        )
        values = SaveValues(project, folder, filename_prefix, labels, favorite)
        async with host.node_session(cls.hidden.unique_id) as session:
            try:
                saved = await save_to_library(session, values, media, declared)
            except BaseException as error:
                session.report(error)
                raise
            session.progress.end(saved.summary())
        if isinstance(media, torch.Tensor):
            shown = with_assets(ui.PreviewImage(media, cls=cls), saved.assets)
        else:
            shown = {ASSETS_UI: [ref.id for ref in saved.assets]}
        return io.NodeOutput(saved.assets, ui=shown)


class ZeroGenOrganize(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ZeroGenOrganize",
            display_name="ZeroGen Organize",
            category="ZeroGen",
            description=(
                "Adds labels, a folder and the favorite to ZeroGen Library assets, and passes "
                "them on. Never removes any."
            ),
            inputs=[
                Asset.Input("assets"),
                _labels("Label names to add, separated by commas."),
                io.String.Input(
                    "folder",
                    default="",
                    tooltip=(
                        "A folder path, such as SH010/review, made if needed in each asset's "
                        "project. Pick folder… lists your default project's folders, else your "
                        "organization's default project's. Blank files nothing."
                    ),
                    extra_dict={FOLDER_PICKER: ""},
                ),
                io.Boolean.Input(
                    "favorite",
                    default=False,
                    tooltip="On marks each a favorite; off leaves it as it is.",
                ),
            ],
            outputs=[Asset.Output("assets")],
            hidden=[io.Hidden.unique_id],
            is_output_node=True,
        )

    @classmethod
    def fingerprint_inputs(cls, **inputs: Any) -> str:
        return host.fingerprint()

    @classmethod
    async def execute(cls, assets: Any, labels: str, folder: str, favorite: bool) -> io.NodeOutput:
        async with host.node_session(cls.hidden.unique_id) as session:
            try:
                ids = await label_ids(session, label_names(labels))
                await organize(session, assets, ids, folder, favorite)
            except BaseException as error:
                session.report(error)
                raise
            session.progress.end(f"ZeroGen: organized {len(assets)}")
        return io.NodeOutput(assets, ui={ASSETS_UI: [ref.id for ref in assets]})


NODES = [
    ZeroGenImage,
    ZeroGenVideo,
    ZeroGenCollect,
    ZeroGenLoadAsset,
    ZeroGenFindAssets,
    ZeroGenSaveToLibrary,
    ZeroGenOrganize,
]
