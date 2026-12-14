"""The pack's nodes, as ComfyUI sees them. The work happens in `run_node`; this module turns
ComfyUI's values into `RunValues` and the results into ComfyUI's types.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import torch
from comfy_api.latest import io, ui

from . import host
from .library import FOLDER_PICKER, PROJECT_PICKER
from .models import PICKER
from .outputs import AssetRef
from .run_node import MAX_COUNT, RunValues, check_values, run_image

Asset = io.Custom("ZEROGEN_ASSET")
"""A tuple of `outputs.AssetRef`: a run's outputs, or assets from the Library."""

MAX_TAKE = 2**31 - 1

ASSETS_UI = "zerogen_assets"
"""The node's output assets by ID, in its executed message, so the front end can price a node they
feed before it runs."""


def with_assets(preview: Any, assets: Sequence[AssetRef]) -> dict[str, Any]:
    """`preview`'s UI output with the IDs of `assets`."""
    return {**preview.as_dict(), ASSETS_UI: [ref.id for ref in assets]}


def _role(widget: io.Input, tooltip: str) -> io.MultiType.Input:
    """A socket that takes local media, which the node uploads, or Library assets by ID."""
    return io.MultiType.Input(widget, types=[Asset], tooltip=tooltip)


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
                io.Int.Input(
                    "take",
                    default=0,
                    min=0,
                    max=MAX_TAKE,
                    control_after_generate=io.ControlAfterGenerate.increment,
                    tooltip=(
                        "Counts up each queue to make a new take; the same take reuses its "
                        "result. The seed, for models that take one."
                    ),
                ),
                io.String.Input(
                    "settings",
                    multiline=True,
                    default="",
                    tooltip='Other request fields as JSON, such as {"parameters": {"steps": 4}}.',
                ),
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
                        "A folder path in the project, such as SH010/stills, made if needed; "
                        "Pick folder… lists the project's folders. Blank files nothing."
                    ),
                    extra_dict={FOLDER_PICKER: "project"},
                ),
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
    async def execute(
        cls,
        model_id: str,
        prompt: str,
        aspect_ratio: str,
        resolution: str,
        count: int,
        take: int,
        settings: str,
        project: str,
        folder: str,
        source: Any = None,
        reference: Any = None,
        mask: Any = None,
    ) -> io.NodeOutput:
        values = RunValues(
            model_id=model_id,
            prompt=prompt,
            inputs={"source": source, "reference": reference, "mask": mask},
            aspect_ratio=aspect_ratio,
            resolution=resolution,
            count=count,
            take=take,
            settings=settings,
            project=project,
            folder=folder,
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


NODES = [ZeroGenImage]
