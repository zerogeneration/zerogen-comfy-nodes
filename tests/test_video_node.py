"""The Video node's logic against the stub, without ComfyUI: numpy arrays stand in for tensors,
and a small class for ComfyUI's `VideoInput`."""

from __future__ import annotations

import asyncio
import io
import wave
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from zerogen_comfy_nodes.clients import ClientFactory
from zerogen_comfy_nodes.credentials import CredentialStore
from zerogen_comfy_nodes.engine import NodeSession, OverCap, Progress, RunRefused, Watcher
from zerogen_comfy_nodes.journal import Journal
from zerogen_comfy_nodes.outputs import AssetRef
from zerogen_comfy_nodes.run_node import (
    RunValues,
    VideoResult,
    check_values,
    output_fields,
    run_video,
)
from zerogen_comfy_nodes.settings import DEFAULTS, Settings
from zerogen_comfy_nodes.stub import VIDEO, StubApi
from zerogen_comfy_nodes.uploads import mp4_video, wav_clips

LIVE_KEY = "zg_live_" + "v" * 24
TEXT = "stub/motion-1/text-to-video"
IMAGE = "stub/motion-1/image-to-video"


class FakeVideo:
    """Enough of ComfyUI's `VideoInput` for an upload: `save_to` and `get_components`."""

    def __init__(self, data: bytes = VIDEO) -> None:
        self.data = data
        self.formats: list[Any] = []

    def save_to(self, path: Any, format: Any = "auto", **_: Any) -> None:
        self.formats.append(format)
        path.write(self.data)

    def get_components(self) -> Any:
        raise AssertionError("an upload never decodes the frames")


def execute(
    factory: ClientFactory, folder: Path, values: RunValues, settings: Settings = DEFAULTS
) -> VideoResult:
    async def main() -> VideoResult:
        async with factory.session("default") as client:
            session = NodeSession(
                user="default",
                client=client,
                settings=settings,
                journal=Journal(folder / "journal.json"),
                watch=Watcher(lambda: False, lambda: None, (), check_seconds=0.01),
                progress=Progress(lambda line: None),
            )
            return await run_video(session, values, folder)

    return asyncio.run(main())


@pytest.fixture(autouse=True)
def live(credentials: CredentialStore) -> None:
    credentials.store_api_key("default", LIVE_KEY)


def test_a_video_run_returns_files_assets_and_info(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    result = execute(factory, tmp_path, RunValues(TEXT, "a lighthouse", duration_seconds=4))
    (path,) = result.files
    assert path.parent == tmp_path and path.name == f"{result.assets[0].id}.mp4"
    assert path.read_bytes() == VIDEO
    assert result.assets[0].kind == "video" and result.assets[0].run_id is not None
    assert "succeeded · 1 of 1 outputs · charged $0.40" in result.info
    assert list(tmp_path.glob("*.part")) == []


def test_a_reused_take_reads_the_file_already_downloaded(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    values = RunValues(TEXT, "a", take=3)
    first = execute(factory, tmp_path, values)
    again = execute(factory, tmp_path, values)
    assert again.files == first.files and "reused an earlier take" in again.info
    downloads = [call for call in stub.calls if call[1].endswith("/download")]
    assert len(downloads) == 1
    other = execute(factory, tmp_path, replace(values, take=4))
    assert other.files != first.files and len(stub.runs) == 2


def test_the_cap_is_the_video_setting(factory: ClientFactory, tmp_path: Path) -> None:
    settings = replace(DEFAULTS, cap_usd={"image": 2.0, "video": 0.3})
    with pytest.raises(OverCap) as refused:
        execute(factory, tmp_path, RunValues(TEXT, "a", duration_seconds=5), settings)
    assert refused.value.cap_micro_usd == 300_000 and refused.value.quoted_micro_usd == 500_000


def test_frames_and_references_go_by_role(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    start = np.full((1, 8, 8, 3), 0.5, dtype=np.float32)
    end = (AssetRef("asset_" + "cd" * 8, "image/png"),)
    values = RunValues(IMAGE, "it moves", inputs={"start_frame": start, "end_frame": end})
    execute(factory, tmp_path, values)
    (uploaded,) = stub.assets.values()  # the start frame; the end frame was already an asset
    assert uploaded.mime_type == "image/png"

    video = FakeVideo()
    audio = {"waveform": np.zeros((1, 2, 800), dtype=np.float32), "sample_rate": 16000}
    execute(factory, tmp_path, RunValues(TEXT, "like this", inputs={"reference": video}))
    execute(factory, tmp_path, RunValues(TEXT, "to this", inputs={"reference": audio}))
    kinds = sorted(a.mime_type for a in stub.assets.values())
    assert kinds == ["audio/wav", "image/png", "video/mp4"] and video.formats == ["mp4"]


def test_a_missing_start_frame_is_the_api_s_refusal(factory: ClientFactory, tmp_path: Path) -> None:
    with pytest.raises(RunRefused) as refused:
        execute(factory, tmp_path, RunValues(IMAGE, "a"))
    assert refused.value.code == "validation_failed"


def test_an_image_model_is_refused_before_anything_runs(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    with pytest.raises(RunRefused) as refused:
        execute(factory, tmp_path, RunValues("stub/still-1/generate", "a"))
    assert refused.value.code == "wrong_capability" and "makes image" in refused.value.message
    assert stub.runs == {}


def test_duration_is_sent_only_when_set() -> None:
    assert output_fields(RunValues(TEXT)) == {}
    assert output_fields(RunValues(TEXT, duration_seconds=6.0)) == {"durationSeconds": 6}
    assert output_fields(RunValues(TEXT, duration_seconds=2.5)) == {"durationSeconds": 2.5}


def test_duration_is_checked_before_queuing() -> None:
    assert check_values(RunValues(TEXT, duration_seconds=0)) is True
    assert check_values(RunValues(TEXT, duration_seconds=7.5)) is True
    assert str(check_values(RunValues(TEXT, duration_seconds=500))).startswith("duration_seconds")
    assert str(check_values(RunValues(TEXT, duration_seconds=-1))).startswith("duration_seconds")


def test_a_video_input_uploads_its_exact_bytes() -> None:
    first, again = mp4_video(FakeVideo()), mp4_video(FakeVideo())
    assert first == again and first.data == VIDEO and first.mime_type == "video/mp4"
    with pytest.raises(ValueError):
        mp4_video(FakeVideo(b""))


def test_audio_uploads_as_one_wav_per_clip() -> None:
    waveform = np.zeros((2, 2, 100), dtype=np.float32)
    waveform[1, 0, :] = 0.5
    waveform[1, 1, :] = -2.0  # clipped
    clips = wav_clips({"waveform": waveform, "sample_rate": 24000})
    assert len(clips) == 2 and clips == wav_clips({"waveform": waveform, "sample_rate": 24000})
    with wave.open(io.BytesIO(clips[1].data)) as read:
        assert (read.getnchannels(), read.getsampwidth(), read.getframerate()) == (2, 2, 24000)
        samples = np.frombuffer(read.readframes(100), dtype="<i2").reshape(100, 2)
    assert samples[0].tolist() == [16384, -32767]
