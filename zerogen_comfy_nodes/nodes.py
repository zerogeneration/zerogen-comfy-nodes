"""The pack's nodes, as ComfyUI sees them. The work happens in `run_node`; this module turns
ComfyUI's values into `RunValues` and the results into ComfyUI's types.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import torch
from comfy_api.latest import InputImpl, io, ui

from . import host
from .library import FOLDER_PICKER, PROJECT_PICKER
from .models import PICKER
from .outputs import AssetRef
from .run_node import (
    IMAGE_ROLES,
    MAX_COUNT,
    MAX_DURATION_SECONDS,
    VIDEO_ROLES,
    RunValues,
    check_values,
    run_image,
    run_video,
)

Asset = io.Custom("ZEROGEN_ASSET")
"""A tuple of `outputs.AssetRef`: a run's outputs, or assets from the Library."""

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
            ],
            outputs=[
                io.Image.Output("images"),
                Asset.Output("assets"),
                io.String.Output("run_info"),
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
            ],
            outputs=[
                io.Video.Output("video", is_output_list=True, tooltip="One per output."),
                Asset.Output("assets"),
                io.String.Output("run_info"),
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
        folder = host.temp_folder()
        async with host.node_session(cls.hidden.unique_id) as session:
            try:
                result = await run_video(session, values, folder)
            except BaseException as error:
                session.report(error)
                raise
            session.progress.end(f"ZeroGen: {result.info}")
        videos = [InputImpl.VideoFromFile(str(path)) for path in result.files]
        previews = [
            ui.SavedResult(path.name, host.TEMP_SUBFOLDER, io.FolderType.temp)
            for path in result.files
        ]
        return io.NodeOutput(
            videos,
            result.assets,
            result.info,
            ui=with_assets(ui.PreviewVideo(previews), result.assets),
        )


NODES = [ZeroGenImage, ZeroGenVideo]
