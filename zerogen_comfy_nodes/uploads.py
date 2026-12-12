"""Local media into the Library, so a run can use it as an input. Every upload goes through here.

A run node's socket takes local media (`IMAGE` now; `VIDEO` and `AUDIO` with their nodes) and
uploads it before building the run's body (design section 5). The SDK's `uploads.upload` sends
the SHA-256 first, so an identical file the project already has is reused without sending its
bytes again; encoding is deterministic so a re-run of the same frame hits that.

Where inputs go is decided here and nowhere else (`Destinations` resolves the IDs): the run's
project (the organization's default when the node names none), filed into the user's inputs
folder (`Settings.inputs_folder`, default `ComfyUI inputs`) so a depth pass or a frame fed to a
video model stays out of Unfiled. When the API can mark an upload as a hidden run input (design
section 7, gap 2), switch it here. The API sandbox has no folders, so a test credential's inputs
go to the sandbox unfiled.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from zerogen import AsyncZeroGen

    from .destinations import Destinations
    from .engine import Progress, Watcher

PNG_COMPRESS_LEVEL = 4
"""ComfyUI's Save Image level. Fixed, so the same frame encodes to the same bytes."""


@dataclass(frozen=True)
class Media:
    """A file to upload: its exact bytes, a name, and a MIME type."""

    data: bytes
    filename: str
    mime_type: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


def png_frames(images: Any) -> list[Media]:
    """Each frame of a ComfyUI `IMAGE` batch ([B, H, W, C] floats from 0 to 1) as an 8-bit PNG,
    converted the way ComfyUI's Save Image converts it, without metadata."""
    import numpy as np  # ComfyUI's; imported here so the pack loads without it in unit tests
    from PIL import Image

    batch = images.detach().cpu().numpy() if hasattr(images, "detach") else np.asarray(images)
    if batch.ndim == 3:
        batch = batch[None]
    if batch.ndim != 4 or batch.shape[-1] not in (1, 3, 4) or 0 in batch.shape:
        raise ValueError(f"An IMAGE is a batch of frames shaped [B, H, W, C]; got {batch.shape}.")
    frames = []
    for frame in batch:
        pixels = np.clip(255.0 * frame, 0, 255).astype(np.uint8)
        if pixels.shape[-1] == 1:
            pixels = pixels[..., 0]
        out = io.BytesIO()
        Image.fromarray(pixels).save(out, format="PNG", compress_level=PNG_COMPRESS_LEVEL)
        data = out.getvalue()
        name = f"comfyui-input-{hashlib.sha256(data).hexdigest()[:12]}.png"
        frames.append(Media(data, name, "image/png"))
    return frames


def png_masks(masks: Any) -> list[Media]:
    """Each mask of a ComfyUI `MASK` batch (B, H, W floats, 1 where selected) as a greyscale
    PNG, white where selected."""
    import numpy as np

    batch = masks.detach().cpu().numpy() if hasattr(masks, "detach") else np.asarray(masks)
    if batch.ndim == 2:
        batch = batch[None]
    if batch.ndim != 3:
        raise ValueError(f"A MASK is a batch of masks shaped [B, H, W]; got {batch.shape}.")
    return png_frames(batch[..., None])


class Uploads:
    """Uploads for one node's run, into one project."""

    def __init__(
        self,
        client: AsyncZeroGen,
        watch: Watcher,
        progress: Progress,
        destinations: Destinations,
        *,
        project_id: str | None,
        inputs_folder: str | None,
    ) -> None:
        self._client = client
        self._watch = watch
        self._progress = progress
        self._destinations = destinations
        self._project_id = project_id
        self._inputs_folder = inputs_folder

    async def media(self, media: Media) -> str:
        """Uploads `media`, or finds the identical file already in the project, and returns the
        Library asset to send as a run input."""
        project_id = await self._destinations.project(self._project_id)
        folder_id = await self._destinations.folder(self._project_id, self._inputs_folder)
        self._progress.update("uploading", media.filename)
        ready = await self._watch(
            self._client.uploads.upload(
                media.data,
                filename=media.filename,
                mime_type=media.mime_type,
                sha256=media.sha256,
                project_id=project_id,
                folder_id=folder_id,
            )
        )
        return ready.input_asset_id

    async def images(self, images: Any) -> list[str]:
        """Each frame of an `IMAGE` batch, uploaded in order; one asset ID per frame."""
        return [await self.media(frame) for frame in await self._encode(png_frames, images)]

    async def masks(self, masks: Any) -> list[str]:
        """Each mask of a `MASK` batch, uploaded in order; one asset ID per mask."""
        return [await self.media(frame) for frame in await self._encode(png_masks, masks)]

    async def _encode(self, encode: Callable[[Any], list[Media]], value: Any) -> list[Media]:
        """Encodes off the event loop, watched, so Cancel needn't wait for a long batch."""
        self._progress.update("encoding inputs")
        return await self._watch(asyncio.to_thread(encode, value))
