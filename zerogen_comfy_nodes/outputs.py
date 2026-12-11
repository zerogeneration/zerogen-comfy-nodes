"""What a run node returns: its outputs as Library assets, as local media, and as a line of info.

`ZEROGEN_ASSET` values are tuples of `AssetRef`, so one socket carries every output of a run and
a node that takes assets gets them all at once, in order.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Any

from .money import usd


@dataclass(frozen=True)
class AssetRef:
    """A Library asset, as one item of a `ZEROGEN_ASSET` value."""

    id: str
    mime_type: str
    run_id: str | None = None
    output_index: int | None = None

    @property
    def kind(self) -> str:
        """image, video or audio."""
        return self.mime_type.split("/", 1)[0]


class RunFailed(Exception):
    """A run ended with no output to return."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"ZeroGen: {message} ({code})")
        self.code = code
        self.message = message


def outputs_of(run: Any) -> tuple[AssetRef, ...]:
    """The run's succeeded outputs, in order. Raises `RunFailed` when there are none."""
    refs = tuple(
        AssetRef(o.asset.id, o.asset.mime_type, run.id, o.index)
        for o in run.outputs
        if o.status == "succeeded" and o.asset is not None
    )
    if refs:
        return refs
    if run.status == "cancelled":
        raise RunFailed("cancelled", f"Run {run.id} was cancelled in ZeroGen before any output.")
    failed = next((o.error for o in run.outputs if o.error is not None), None)
    error = run.error or failed
    if error is not None:
        raise RunFailed(error.code, f"Run {run.id} failed: {error.message}")
    raise RunFailed("no_outputs", f"Run {run.id} ended {run.status} with no outputs.")


def run_info(run: Any, *, reused: bool) -> str:
    """One line for the node's run info output and its text: the run, how it ended, what it
    cost, and each failed output's error."""
    done = sum(o.status == "succeeded" for o in run.outputs)
    parts = [run.id, run.status, f"{done} of {len(run.outputs)} outputs"]
    # A reused run's billing is the earlier queue's; this queue charged nothing.
    parts.append("reused an earlier take, no new charge" if reused else billing_text(run.billing))
    failures = [f"#{o.index} {o.error.code}" for o in run.outputs if o.error is not None]
    if failures:
        parts.append("failed: " + ", ".join(failures))
    return " · ".join(parts)


def billing_text(billing: Any) -> str:
    """The run's money as the billing page words it."""
    if billing.mode == "test":
        return "test: nothing charged"
    if billing.mode == "byok":
        return "on your provider key"
    if billing.state == "charged":
        return f"charged {usd(billing.charged_micro_usd)}"
    if billing.state == "held":
        return f"{usd(billing.held_micro_usd)} held (a hold is not a charge)"
    if billing.state == "released":
        return "nothing charged"
    return f"quote {usd(billing.quoted_micro_usd)}"


def decode_frames(blobs: list[bytes]) -> Any:
    """Image files as one ComfyUI `IMAGE` batch: a float32 array shaped [B, H, W, 3] from 0 to 1.
    A frame of another size is resized to the first frame's, since a batch has one size."""
    import numpy as np  # ComfyUI's
    from PIL import Image, ImageOps

    frames = []
    size: tuple[int, int] | None = None
    for blob in blobs:
        with Image.open(io.BytesIO(blob)) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
        if size is None:
            size = image.size
        elif image.size != size:
            image = image.resize(size, Image.Resampling.LANCZOS)
        frames.append(np.asarray(image, dtype=np.float32) / 255.0)
    if not frames:
        raise ValueError("No images to decode.")
    return np.stack(frames)
