"""Local media into the Library, so a run can use it as an input. Every upload goes through here.

A run node's socket takes local media (`IMAGE` and `MASK` as PNGs, `VIDEO` as MP4, `AUDIO` as
WAV) and uploads it before building the run's body (design section 5). The SDK's
`uploads.upload` sends the SHA-256 first, so an identical file the project already has is reused
without sending its bytes again; encoding is deterministic so a re-run of the same frame hits
that.

Where inputs go is decided here and nowhere else (`Destinations` resolves the IDs): the run's
project (the organization's default when the node names none), filed into the user's inputs
folder (`Settings.inputs_folder`, default `ComfyUI inputs`) so a depth pass or a frame fed to a
video model stays out of Unfiled. When the API can mark an upload as a hidden run input (design
section 7, gap 2), switch it here. The API sandbox has no folders, so a test credential's inputs
go to the sandbox unfiled.

Save to Library uploads its media through `Uploads.upload` too, named by the artist's prefix
(`saved_media`), into the destination it was given, with a declaration of how it was made.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import mimetypes
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from zerogen import AsyncZeroGen
    from zerogen.resources.uploads import ReadyUpload
    from zerogen.types import DeclareUploadRequest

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


VIDEO_FORMAT = "mp4"
"""ComfyUI's `VideoContainer.MP4`, as the string its `save_to` takes on every supported version."""


def mp4_video(video: Any) -> Media:
    """A ComfyUI `VIDEO` (a `VideoInput`) as an MP4. An MP4 file is copied stream by stream,
    which keeps its exact bytes from one run to the next; anything else, such as a trimmed or
    generated video, is encoded by ComfyUI."""
    out = io.BytesIO()
    video.save_to(out, format=VIDEO_FORMAT)
    data = out.getvalue()
    if not data:
        raise ValueError("The VIDEO input encoded to an empty file.")
    name = f"comfyui-input-{hashlib.sha256(data).hexdigest()[:12]}.mp4"
    return Media(data, name, "video/mp4")


def wav_clips(audio: Any) -> list[Media]:
    """Each clip of a ComfyUI `AUDIO` (`{"waveform": [B, C, T] floats from -1 to 1,
    "sample_rate": int}`) as a 16-bit PCM WAV."""
    import wave

    import numpy as np

    waveform, rate = audio["waveform"], int(audio["sample_rate"])
    batch = waveform.detach().cpu().numpy() if hasattr(waveform, "detach") else np.asarray(waveform)
    if batch.ndim == 2:
        batch = batch[None]
    if batch.ndim != 3 or 0 in batch.shape:
        raise ValueError(f"An AUDIO waveform is shaped [B, C, T]; got {batch.shape}.")
    clips = []
    for clip in batch:
        samples = (np.clip(clip, -1.0, 1.0) * 32767.0).round().astype("<i2")
        out = io.BytesIO()
        with wave.open(out, "wb") as file:
            file.setnchannels(clip.shape[0])
            file.setsampwidth(2)
            file.setframerate(rate)
            file.writeframes(samples.T.tobytes())  # interleaved by sample
        data = out.getvalue()
        name = f"comfyui-input-{hashlib.sha256(data).hexdigest()[:12]}.wav"
        clips.append(Media(data, name, "audio/wav"))
    return clips


VIDEO_TYPES = ("video/mp4", "video/quicktime", "video/webm")
"""Video files Save to Library uploads as they are."""
MAX_PREFIX = 100
_UNSAFE = re.compile(r"[\x00-\x1f/:\\]")
"""What a name can't hold: control characters and path separators."""


def original_video(video: Any) -> Media | None:
    """A `VIDEO` that is still the file it was loaded from, untrimmed and uncropped, as that
    file's bytes; None for any other."""
    source = getattr(video, "get_stream_source", lambda: None)()
    if not isinstance(source, str):
        return None
    trim = getattr(video, "get_active_trim_window", None)
    if trim is not None and tuple(trim()) != (0.0, 0.0):
        return None
    crop = getattr(video, "get_active_crop_rect", None)
    if crop is not None and crop() is not None:
        return None
    mime_type = mimetypes.guess_type(source)[0]
    if mime_type not in VIDEO_TYPES:
        return None
    path = Path(source)
    return Media(path.read_bytes(), path.name, mime_type)


def saved_media(value: Any, prefix: str) -> list[Media]:
    """An `IMAGE`, `VIDEO` or `AUDIO` as files to save, each named `{prefix}_{sha256[:12]}`: a
    PNG per frame, a video file as it is (else an MP4), or a WAV per clip."""
    if isinstance(value, Mapping) and "waveform" in value:
        files = wav_clips(value)
    elif hasattr(value, "save_to") and hasattr(value, "get_components"):
        files = [original_video(value) or mp4_video(value)]
    else:
        files = png_frames(value)
    stem = _UNSAFE.sub("_", prefix.strip())[:MAX_PREFIX] or "ComfyUI"
    named = []
    for media in files:
        extension = Path(media.filename).suffix or mimetypes.guess_extension(media.mime_type) or ""
        named.append(replace(media, filename=f"{stem}_{media.sha256[:12]}{extension}"))
    return named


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
        folder_id = await self._destinations.folder(self._project_id, self._inputs_folder)
        return (await self.upload(media, folder_id)).input_asset_id

    async def upload(
        self,
        media: Media,
        folder_id: str | None,
        declaration: DeclareUploadRequest | None = None,
    ) -> ReadyUpload:
        """Uploads `media` into the project and `folder_id`, or finds the identical file already
        in the project. `declaration` records what it was made from and with."""
        project_id = await self._destinations.project(self._project_id)
        self._progress.update("uploading", media.filename)
        return await self._watch(
            self._client.uploads.upload(
                media.data,
                filename=media.filename,
                mime_type=media.mime_type,
                sha256=media.sha256,
                project_id=project_id,
                folder_id=folder_id,
                declaration=declaration,
            )
        )

    async def images(self, images: Any) -> list[str]:
        """Each frame of an `IMAGE` batch, uploaded in order; one asset ID per frame."""
        return [await self.media(frame) for frame in await self._encode(png_frames, images)]

    async def masks(self, masks: Any) -> list[str]:
        """Each mask of a `MASK` batch, uploaded in order; one asset ID per mask."""
        return [await self.media(frame) for frame in await self._encode(png_masks, masks)]

    async def video(self, video: Any) -> str:
        """A `VIDEO`, uploaded as one MP4."""
        (mp4,) = await self._encode(lambda value: [mp4_video(value)], video)
        return await self.media(mp4)

    async def audio(self, audio: Any) -> list[str]:
        """Each clip of an `AUDIO` batch, uploaded in order; one asset ID per clip."""
        return [await self.media(clip) for clip in await self._encode(wav_clips, audio)]

    async def saving(self, value: Any, prefix: str) -> list[Media]:
        """Save to Library's `IMAGE`, `VIDEO` or `AUDIO` as files (`saved_media`)."""
        return await self._encode(lambda v: saved_media(v, prefix), value, "encoding")

    async def _encode(
        self, encode: Callable[[Any], list[Media]], value: Any, step: str = "encoding inputs"
    ) -> list[Media]:
        """Encodes off the event loop, watched, so Cancel needn't wait for a long batch."""
        self._progress.update(step)
        return await self._watch(asyncio.to_thread(encode, value))
