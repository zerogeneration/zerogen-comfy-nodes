"""The uploads module against the stub: encoding, dedupe, and where inputs are filed."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import numpy as np
import pytest
from zerogen import UploadFailedError

from tests.support import TEST_KEY
from zerogen_comfy_nodes import uploads as uploads_module
from zerogen_comfy_nodes.clients import ClientFactory
from zerogen_comfy_nodes.credentials import CredentialStore
from zerogen_comfy_nodes.destinations import Destinations
from zerogen_comfy_nodes.engine import Progress, Watcher
from zerogen_comfy_nodes.stub import StubApi
from zerogen_comfy_nodes.uploads import Uploads, png_frames, png_masks

LIVE_KEY = "zg_live_" + "u" * 24


def frames(count: int = 2, shade: float = 0.5) -> np.ndarray:
    batch = np.zeros((count, 8, 6, 3), dtype=np.float32)
    for i in range(count):
        batch[i] = shade + i / 10
    return batch


def upload(
    factory: ClientFactory,
    images: Any,
    *,
    project_id: str | None = None,
    inputs_folder: str | None = "ComfyUI inputs",
) -> list[str]:
    async def main() -> list[str]:
        async with factory.session("default") as client:
            watch = Watcher(lambda: False, lambda: None, (), check_seconds=0.01)
            uploads = Uploads(
                client,
                watch,
                Progress(lambda line: None),
                Destinations(client, watch),
                project_id=project_id,
                inputs_folder=inputs_folder,
            )
            return await uploads.images(images)

    return asyncio.run(main())


def test_frames_encode_the_same_bytes_each_time() -> None:
    first, second = png_frames(frames()), png_frames(frames())
    assert [f.data for f in first] == [f.data for f in second]
    assert first[0].data != first[1].data
    assert first[0].data.startswith(b"\x89PNG") and first[0].mime_type == "image/png"
    assert first[0].filename == f"comfyui-input-{first[0].sha256[:12]}.png"


def test_frames_take_grey_rgb_and_rgba_and_refuse_other_shapes() -> None:
    for channels in (1, 3, 4):
        assert len(png_frames(np.ones((1, 4, 4, channels)))) == 1
    assert len(png_frames(np.ones((4, 4, 3)))) == 1  # a single frame without a batch
    for shape in ((1, 4, 4, 2), (4, 4), (0, 4, 4, 3)):
        with pytest.raises(ValueError):
            png_frames(np.ones(shape))


def test_masks_encode_as_greyscale_white_where_selected() -> None:
    from io import BytesIO

    from PIL import Image

    mask = np.zeros((2, 4, 4), dtype=np.float32)
    mask[:, :2] = 1.0
    encoded = png_masks(mask)
    assert len(encoded) == 2 and len(png_masks(mask[0])) == 1
    image = Image.open(BytesIO(encoded[0].data))
    assert image.mode == "L" and image.getpixel((0, 0)) == 255 and image.getpixel((0, 3)) == 0
    with pytest.raises(ValueError):
        png_masks(np.ones((1, 4, 4, 3)))


def test_live_inputs_are_filed_into_the_inputs_folder_and_deduped(
    factory: ClientFactory, credentials: CredentialStore, stub: StubApi
) -> None:
    credentials.store_api_key("default", LIVE_KEY)
    first = upload(factory, frames())
    assert len(first) == 2 and len(set(first)) == 2
    (folder,) = stub.folders.values()
    assert (folder["projectId"], folder["name"], folder["parentId"]) == (
        "proj_default",
        "ComfyUI inputs",
        None,
    )
    assert all(stub.assets[a].folders == {folder["id"]} for a in first)
    puts = sum(1 for method, _ in stub.calls if method == "PUT")
    again = upload(factory, frames())
    assert again == first
    assert sum(1 for method, _ in stub.calls if method == "PUT") == puts  # no bytes resent
    assert len(stub.folders) == 1  # the folder is reused, not duplicated


def test_an_input_is_used_only_once_it_finishes_processing(
    factory: ClientFactory, credentials: CredentialStore, stub: StubApi
) -> None:
    credentials.store_api_key("default", LIVE_KEY)
    (asset,) = upload(factory, frames(1))
    (created,) = stub.uploads.values()
    assert created.status == "completed" and created.asset_id == asset
    # Completing answers `processing`, without an asset; reading the upload brings it.
    assert stub.calls[-2:] == [
        ("POST", f"/v1/uploads/{created.id}/complete"),
        ("GET", f"/v1/uploads/{created.id}"),
    ]


def test_an_upload_that_fails_processing_says_why(
    factory: ClientFactory, credentials: CredentialStore, stub: StubApi
) -> None:
    credentials.store_api_key("default", LIVE_KEY)
    stub.upload_error = {
        "code": "validation_failed",
        "message": "The file isn't a readable image.",
        "param": None,
        "retryable": False,
        "details": None,
    }
    with pytest.raises(UploadFailedError, match=r"The file isn't a readable image\."):
        upload(factory, frames(1))
    assert stub.assets == {}


def test_inputs_go_to_the_runs_project_under_a_nested_folder(
    factory: ClientFactory, credentials: CredentialStore, stub: StubApi
) -> None:
    credentials.store_api_key("default", LIVE_KEY)
    (asset,) = upload(factory, frames(1), project_id="proj_other", inputs_folder="SH010/inputs")
    assert stub.assets[asset].project_id == "proj_other"
    names = {f["name"]: f for f in stub.folders.values()}
    assert names["inputs"]["parentId"] == names["SH010"]["id"]
    assert stub.assets[asset].folders == {names["inputs"]["id"]}
    assert ("GET", "/v1/projects") not in stub.calls  # the node named its project


def test_no_inputs_folder_leaves_them_unfiled(
    factory: ClientFactory, credentials: CredentialStore, stub: StubApi
) -> None:
    credentials.store_api_key("default", LIVE_KEY)
    (asset,) = upload(factory, frames(1), inputs_folder=None)
    assert stub.assets[asset].folders == set() and stub.folders == {}
    assert stub.assets[asset].project_id == "proj_default"


def test_a_test_credential_uploads_into_its_sandbox_unfiled(
    factory: ClientFactory, credentials: CredentialStore, stub: StubApi
) -> None:
    credentials.store_api_key("default", TEST_KEY)
    (asset,) = upload(factory, frames(1), project_id="proj_default")
    assert stub.assets[asset].project_id == "proj_sandbox"
    assert stub.folders == {} and ("POST", "/v1/folders") not in stub.calls
    # With no inputs folder too: the sandbox doesn't depend on filing.
    (asset,) = upload(factory, frames(1, shade=0.2), project_id="proj_default", inputs_folder=None)
    assert stub.assets[asset].project_id == "proj_sandbox"


def test_cancel_doesn_t_wait_for_a_long_batch_to_encode(
    factory: ClientFactory, credentials: CredentialStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    credentials.store_api_key("default", LIVE_KEY)

    def slow(images: Any) -> list[Any]:
        time.sleep(2)
        return []

    monkeypatch.setattr(uploads_module, "png_frames", slow)

    class Stopped(BaseException):
        pass

    def stop() -> None:
        raise Stopped

    async def main() -> None:
        async with factory.session("default") as client:
            watch = Watcher(lambda: True, stop, (Stopped,), check_seconds=0.01)
            uploads = Uploads(
                client,
                watch,
                Progress(lambda line: None),
                Destinations(client, watch),
                project_id=None,
                inputs_folder=None,
            )
            began = time.monotonic()
            with pytest.raises(Stopped):
                await uploads.images(frames(1))
            assert time.monotonic() - began < 1.5

    asyncio.run(main())
