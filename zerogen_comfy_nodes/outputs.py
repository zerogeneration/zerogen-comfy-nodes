"""What a ZeroGen node returns: Library assets, local media decoded from their files, and a line of
info about a run.

`ZEROGEN_ASSET` values are tuples of `AssetRef`, so one socket carries every output of a run and
a node that takes assets gets them all at once, in order.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .money import usd


@dataclass(frozen=True)
class AssetRef:
    """A Library asset, as one item of a `ZEROGEN_ASSET` value."""

    id: str
    mime_type: str
    run_id: str | None = None
    output_index: int | None = None
    project_id: str | None = None
    """None when the node that made the ref didn't know it."""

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
        AssetRef(o.asset.id, o.asset.mime_type, run.id, o.index, run.project_id)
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
        # /v1 settles a run after it ends, so an ended run's read can still show the hold.
        hold = getattr(getattr(billing, "hold", None), "state", None)
        if hold == "ended":
            return f"{usd(billing.held_micro_usd)} held until it settles (a hold is not a charge)"
        if hold == "needs_attention":
            return f"{usd(billing.held_micro_usd)} held; ZeroGen is checking why it hasn't settled"
        return f"{usd(billing.held_micro_usd)} held (a hold is not a charge)"
    if billing.state == "released":
        return "nothing charged"
    return f"quote {usd(billing.quoted_micro_usd)}"


def money_short(billing: Any, *, reused: bool) -> str:
    """The run's money in a few words, for a status line; `billing_text` says it in full."""
    if reused:
        return "reused, no new charge"
    if billing.mode == "test":
        return "test"
    if billing.mode == "byok":
        return "provider key"
    if billing.state == "charged":
        return f"charged {usd(billing.charged_micro_usd)}"
    if billing.state == "held":
        return f"{usd(billing.held_micro_usd)} held"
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


def decode_image(path: Path) -> tuple[Any, Any]:
    """An image file as ComfyUI's Load Image reads it: an `IMAGE` batch with one frame per frame
    of the file (skipping frames of another size), EXIF orientation applied, and a `MASK` batch
    of one minus alpha, zeros where the file has no alpha."""
    import numpy as np
    from PIL import Image, ImageOps, ImageSequence

    frames, masks = [], []
    with Image.open(path) as opened:
        for page in ImageSequence.Iterator(opened):
            frame = ImageOps.exif_transpose(page)
            if frame.mode == "I":  # 16-bit greyscale, as Load Image scales it
                frame = frame.point(lambda value: value * (1 / 255))
            rgb = frame.convert("RGB")
            if frames and frames[0].shape[:2] != (rgb.height, rgb.width):
                continue
            frames.append(np.asarray(rgb, dtype=np.float32) / 255.0)
            if "A" in frame.getbands() or "transparency" in frame.info:
                alpha = frame.convert("RGBA").getchannel("A")
                masks.append(1.0 - np.asarray(alpha, dtype=np.float32) / 255.0)
            else:
                masks.append(np.zeros((rgb.height, rgb.width), dtype=np.float32))
    if not frames:
        raise ValueError(f"{path.name} has no image to decode.")
    return np.stack(frames), np.stack(masks)


def decode_audio(path: Path) -> tuple[Any, int]:
    """An audio file's first audio stream, as ComfyUI's Load Audio reads it with PyAV: float32
    samples shaped [C, T] from -1 to 1, and the sample rate."""
    import av  # ComfyUI's
    import numpy as np

    chunks = []
    with av.open(str(path)) as container:
        if not container.streams.audio:
            raise ValueError(f"{path.name} has no audio.")
        stream = container.streams.audio[0]
        rate, channels = stream.codec_context.sample_rate, stream.channels
        for frame in container.decode(stream):
            samples = frame.to_ndarray()
            if samples.shape[0] != channels:  # interleaved
                samples = samples.reshape(-1, channels).T
            chunks.append(_float_samples(samples))
    if not chunks:
        raise ValueError(f"{path.name} has no audio to decode.")
    return np.concatenate(chunks, axis=1), rate


def _float_samples(samples: Any) -> Any:
    import numpy as np

    if np.issubdtype(samples.dtype, np.floating):
        return samples.astype(np.float32)
    if samples.dtype == np.uint8:
        return (samples.astype(np.float32) - 128.0) / 128.0
    return samples.astype(np.float32) / float(-np.iinfo(samples.dtype).min)
