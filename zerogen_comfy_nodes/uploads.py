"""Local media into the Library, so a run can use it as an input. Every upload goes through here.

A run node's socket takes local media (`IMAGE` now; `VIDEO` and `AUDIO` with their nodes) and
uploads it before building the run's body (design section 5). The SDK's `uploads.upload` sends
the SHA-256 first, so an identical file the project already has is reused without sending its
bytes again; encoding is deterministic so a re-run of the same frame hits that.

Where inputs go is decided here and nowhere else: the run's project (the organization's default
when the node names none), filed into the user's inputs folder (`Settings.inputs_folder`,
default `ComfyUI inputs`) so a depth pass or a frame fed to a video model stays out of Unfiled.
When the API can mark an upload as a hidden run input (design section 7, gap 2), switch it here.
The API sandbox has no folders, so a test credential's inputs go to the sandbox unfiled.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from zerogen import AsyncZeroGen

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


@dataclass(frozen=True)
class Destination:
    project_id: str | None
    """None: the API's default, which for a test credential is its sandbox."""
    folder_id: str | None


class Uploads:
    """Uploads for one node's run, into one project."""

    def __init__(
        self,
        client: AsyncZeroGen,
        watch: Watcher,
        progress: Progress,
        *,
        project_id: str | None,
        inputs_folder: str | None,
    ) -> None:
        self._client = client
        self._watch = watch
        self._progress = progress
        self._project_id = project_id
        self._inputs_folder = inputs_folder
        self._destination: Destination | None = None
        self._lock = asyncio.Lock()

    async def destination(self) -> Destination:
        """Where this node's inputs go, worked out once: a credential read, and for a live one,
        the default project when the node names none and the inputs folder."""
        async with self._lock:
            if self._destination is None:
                self._destination = await self._find_destination()
            return self._destination

    async def _find_destination(self) -> Destination:
        if self._inputs_folder is None:
            return Destination(self._project_id, None)
        me = await self._watch(self._client.me())
        if me.sandbox is not None:
            return Destination(None, None)  # the sandbox has no folders
        project_id = self._project_id or await self._default_project()
        self._progress.update("preparing inputs", f"folder {self._inputs_folder}")
        folder = await self._watch(
            self._client.folders.ensure_path(project_id, self._inputs_folder)
        )
        return Destination(project_id, folder.id)

    async def _default_project(self) -> str:
        async for project in self._client.projects.list():
            if project.default:
                return project.id
        raise RuntimeError("The organization has no default project.")

    async def media(self, media: Media) -> str:
        """Uploads `media`, or finds the identical file already in the project, and returns the
        Library asset to send as a run input."""
        destination = await self.destination()
        self._progress.update("uploading", media.filename)
        ready = await self._watch(
            self._client.uploads.upload(
                media.data,
                filename=media.filename,
                mime_type=media.mime_type,
                sha256=media.sha256,
                project_id=destination.project_id,
                folder_id=destination.folder_id,
            )
        )
        return ready.input_asset_id

    async def images(self, images: Any) -> list[str]:
        """Each frame of an `IMAGE` batch, uploaded in order; one asset ID per frame."""
        frames = await asyncio.to_thread(png_frames, images)
        return [await self.media(frame) for frame in frames]
