"""Find Assets and Load Asset against the stub without ComfyUI, and the decoders Load Asset uses."""

from __future__ import annotations

import asyncio
import io
import os
import wave
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, TypeVar

import numpy as np
import pytest
from PIL import Image

from tests.support import TEST_KEY
from zerogen_comfy_nodes import library, run_node
from zerogen_comfy_nodes.clients import ClientFactory
from zerogen_comfy_nodes.credentials import CredentialStore
from zerogen_comfy_nodes.engine import NodeSession, Progress, Watcher
from zerogen_comfy_nodes.journal import Journal
from zerogen_comfy_nodes.library_node import (
    FindValues,
    LoadedAsset,
    asset_to_load,
    check_asset_id,
    check_find,
    find_assets,
    load_asset,
)
from zerogen_comfy_nodes.outputs import AssetRef, decode_audio, decode_image
from zerogen_comfy_nodes.run_node import RunValues, run_image
from zerogen_comfy_nodes.settings import DEFAULTS, Settings
from zerogen_comfy_nodes.stub import VIDEO, StubApi

LIVE_KEY = "zg_live_" + "r" * 24
T = TypeVar("T")


def run(
    factory: ClientFactory,
    tmp_path: Path,
    work: Callable[[NodeSession], Awaitable[T]],
    settings: Settings = DEFAULTS,
) -> T:
    async def main() -> T:
        async with factory.session("default") as client:
            session = NodeSession(
                user="default",
                client=client,
                settings=settings,
                journal=Journal(tmp_path / "journal.json"),
                watch=Watcher(lambda: False, lambda: None, (), check_seconds=0.01),
                progress=Progress(lambda line: None),
            )
            return await work(session)

    return asyncio.run(main())


def find(factory: ClientFactory, tmp_path: Path, **values: Any) -> list[str]:
    found = run(factory, tmp_path, lambda session: find_assets(session, FindValues(**values)))
    return [ref.id for ref in found]


def load(factory: ClientFactory, tmp_path: Path, asset_id: str) -> LoadedAsset:
    return run(factory, tmp_path, lambda session: load_asset(session, asset_id, tmp_path))


def folder(factory: ClientFactory, project: str, path: str) -> str:
    async def main() -> str:
        async with factory.session("default") as client:
            return (await client.folders.ensure_path(project, path)).id

    return asyncio.run(main())


@pytest.fixture
def live(credentials: CredentialStore) -> None:
    credentials.store_api_key("default", LIVE_KEY)


def test_the_picker_keys_match_the_front_end() -> None:
    script = (Path(__file__).parent.parent / "web/zerogen.js").read_text("utf-8")
    assert f'"{library.ASSET_PICKER}"' in script and f'"{library.LABELS_PICKER}"' in script


# ---------------------------------------------------------------------- Find Assets
@pytest.mark.usefixtures("live")
def test_the_newest_favorites_with_a_label_in_a_folder(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    plates = folder(factory, "proj_default", "SH010/plates")
    approved = {"labels": ("lab_approved",), "folders": (plates,)}
    oldest = stub.add_asset("plate_0040.png", favorite=True, **approved)
    middle = stub.add_asset("plate_0041.png", favorite=True, **approved)
    stub.add_asset("plate_0042.png", **approved)  # not a favorite
    stub.add_asset("plate_0043.png", favorite=True, folders=(plates,))  # not approved
    stub.add_asset("other.png", favorite=True, labels=("lab_approved",))  # not in the folder
    newest = stub.add_asset("plate_0044.png", favorite=True, **approved)
    values = {"folder": " SH010 / plates ", "labels": "Approved", "favorite": "favorites"}
    assert find(factory, tmp_path, count=2, **values) == [newest, middle]
    assert find(factory, tmp_path, count=5, sort="oldest", **values) == [oldest, middle, newest]
    assert find(factory, tmp_path, index=3, **values) == [oldest]
    with pytest.raises(LookupError, match="Only 3 assets match, so there's no #4"):
        find(factory, tmp_path, index=4, **values)


@pytest.mark.usefixtures("live")
def test_type_name_and_project_narrow_the_search(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    still = stub.add_asset("hero still.png")
    clip = stub.add_asset("hero clip.mp4", "video/mp4")
    stub.add_asset("villain clip.mp4", "video/mp4")
    elsewhere = stub.add_asset("hero clip.mp4", "video/mp4", project_id="proj_other")
    assert find(factory, tmp_path, type="video", name="HERO", count=10) == [clip]
    assert find(factory, tmp_path, name="hero", count=10) == [clip, still]
    assert find(factory, tmp_path, project="proj_other", count=10) == [elsewhere]
    settings = Settings(project="proj_other")
    found = run(
        factory, tmp_path, lambda s: find_assets(s, FindValues(count=10)), settings=settings
    )
    assert [ref.id for ref in found] == [elsewhere]


@pytest.mark.usefixtures("live")
def test_a_read_never_makes_a_folder_or_a_label(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    stub.add_asset("a.png")
    with pytest.raises(LookupError, match="no folder SH999/plates"):
        find(factory, tmp_path, folder="SH999/plates")
    assert ("POST", "/v1/folders") not in stub.calls
    with pytest.raises(LookupError, match="no label named final, hero"):
        find(factory, tmp_path, labels="approved, final, hero")
    with pytest.raises(LookupError, match="No ZeroGen asset matches"):
        find(factory, tmp_path, name="nothing like it")


def test_a_test_credential_finds_in_its_sandbox(
    factory: ClientFactory, credentials: CredentialStore, tmp_path: Path, stub: StubApi
) -> None:
    credentials.store_api_key("default", TEST_KEY)
    stub.add_asset("live.png")
    sandboxed = stub.add_asset("test.png", project_id="proj_sandbox")
    assert find(factory, tmp_path, count=10) == [sandboxed]
    with pytest.raises(LookupError, match="sandbox has no folders"):
        find(factory, tmp_path, folder="SH010")


@pytest.mark.usefixtures("live")
def test_found_assets_feed_other_nodes_as_refs(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    run(factory, tmp_path, lambda s: run_image(s, RunValues("stub/still-1/generate", "a moon")))
    found = run(factory, tmp_path, lambda s: find_assets(s, FindValues(type="image")))
    (ref,) = found
    assert ref.mime_type == "image/png" and ref.run_id is not None and ref.output_index == 0


def test_find_values_are_checked_before_queuing() -> None:
    assert check_find(FindValues()) is True
    assert check_find(FindValues(name="ab")) is True
    assert str(check_find(FindValues(name=" a "))).startswith("name:")
    assert "count" in str(check_find(FindValues(count=0)))
    assert "doesn't know" in str(check_find(FindValues(sort="random")))


# ---------------------------------------------------------------------- Load Asset
@pytest.mark.usefixtures("live")
def test_access_is_checked_every_time_and_the_file_fetched_once(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    asset_id = stub.add_asset("plate.png", prompt="a harbour at dawn")
    first = load(factory, tmp_path, asset_id)
    again = load(factory, tmp_path, asset_id)
    assert first == again and first.name == "plate.png" and first.prompt == "a harbour at dawn"
    assert first.path == tmp_path / f"{asset_id}.png"
    assert first.path.read_bytes() == stub.assets[asset_id].data
    assert stub.calls.count(("GET", f"/v1/assets/{asset_id}")) == 2
    assert stub.calls.count(("GET", f"/v1/assets/{asset_id}/download")) == 1


@pytest.mark.usefixtures("live")
def test_two_loads_of_one_asset_at_once_share_its_file(
    factory: ClientFactory, tmp_path: Path, stub: StubApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two Load Asset nodes of one asset run at once in a prompt. On Windows, replacing a file
    another node has open fails; the later download keeps the file the earlier one wrote."""
    asset_id = stub.add_asset("plate.png")
    refused = []

    def replace_as_windows_does(source: Path, target: Path) -> None:
        if Path(target).exists():  # the other node has it open
            refused.append(target)
            raise PermissionError(13, "Access is denied", str(target))
        os.replace(source, target)

    monkeypatch.setattr(run_node, "os", SimpleNamespace(replace=replace_as_windows_does))

    async def both(session: NodeSession) -> list[LoadedAsset]:
        return list(
            await asyncio.gather(
                load_asset(session, asset_id, tmp_path), load_asset(session, asset_id, tmp_path)
            )
        )

    first, second = run(factory, tmp_path, both)
    assert stub.calls.count(("GET", f"/v1/assets/{asset_id}/download")) == 2  # they raced
    assert refused == [tmp_path / f"{asset_id}.png"]
    assert first.path == second.path and first.path.read_bytes() == stub.assets[asset_id].data
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".part"] == []


@pytest.mark.usefixtures("live")
def test_a_run_output_loads_with_its_prompt(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    made = run(factory, tmp_path, lambda s: run_image(s, RunValues("stub/still-1/generate", "fog")))
    loaded = load(factory, tmp_path, made.assets[0].id)
    assert loaded.prompt == "fog" and loaded.ref.run_id == made.assets[0].run_id
    video = stub.add_asset("clip.mp4", "video/mp4")
    assert load(factory, tmp_path, video).path.read_bytes() == VIDEO


@pytest.mark.usefixtures("live")
def test_an_asset_that_can_t_be_read_or_decoded_is_refused(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    theirs = stub.add_asset("theirs.png", organization="org_stub_other")
    with pytest.raises(LookupError, match="may have been deleted"):
        load(factory, tmp_path, theirs)
    mesh = stub.add_asset("chair.glb", "model/gltf-binary", data=b"glTF")
    with pytest.raises(ValueError, match="images, video and audio"):
        load(factory, tmp_path, mesh)
    assert list(tmp_path.glob("*.glb")) == []


def test_a_wired_asset_overrides_the_id() -> None:
    one = (AssetRef("asset_" + "a" * 16, "image/png"),)
    assert asset_to_load("asset_typed", one) == one[0].id
    assert asset_to_load(" asset_typed ", None) == "asset_typed"
    with pytest.raises(ValueError, match="Pick an asset"):
        asset_to_load("", None)
    with pytest.raises(ValueError, match="given 2"):
        asset_to_load("", one * 2)
    assert check_asset_id("") is True and check_asset_id("asset_ab-12") is True
    assert "isn't a ZeroGen asset ID" in str(check_asset_id("../etc/passwd"))


# ---------------------------------------------------------------------- decoding
def save(image: Image.Image, path: Path, **options: Any) -> Path:
    image.save(path, **options)
    return path


def test_an_image_decodes_with_orientation_and_mask(tmp_path: Path) -> None:
    rgba = Image.new("RGBA", (4, 2), (255, 0, 0, 255))
    rgba.putpixel((0, 0), (0, 0, 255, 0))  # transparent
    frames, masks = decode_image(save(rgba, tmp_path / "a.png"))
    assert frames.shape == (1, 2, 4, 3) and masks.shape == (1, 2, 4)
    assert frames[0, 0, 1].tolist() == [1.0, 0.0, 0.0] and masks[0, 0, 0] == 1.0
    assert masks[0, 1, 1] == 0.0

    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90° clockwise to view
    frames, masks = decode_image(save(Image.new("RGB", (4, 2)), tmp_path / "b.jpg", exif=exif))
    assert frames.shape == (1, 4, 2, 3) and not masks.any()


def test_an_animation_decodes_each_frame(tmp_path: Path) -> None:
    pages = [Image.new("RGB", (3, 3), color) for color in ("red", "green", "blue")]
    path = save(pages[0], tmp_path / "a.gif", save_all=True, append_images=pages[1:])
    frames, masks = decode_image(path)
    assert frames.shape == (3, 3, 3, 3) and masks.shape == (3, 3, 3)


def test_audio_decodes_to_float_channels(tmp_path: Path) -> None:
    pytest.importorskip("av")  # ComfyUI's; CI's ComfyUI job decodes audio in ComfyUI
    samples = np.zeros((100, 2), dtype="<i2")
    samples[:, 0] = 16384
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(2)
        file.setsampwidth(2)
        file.setframerate(24000)
        file.writeframes(samples.tobytes())
    path = tmp_path / "a.wav"
    path.write_bytes(out.getvalue())
    waveform, rate = decode_audio(path)
    assert rate == 24000 and waveform.shape == (2, 100) and waveform.dtype == np.float32
    assert waveform[0, 0] == 0.5 and waveform[1, 0] == 0.0
