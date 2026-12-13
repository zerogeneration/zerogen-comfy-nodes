"""The Image node's logic against the stub, without ComfyUI: numpy arrays stand in for tensors."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from tests.support import TEST_KEY
from zerogen_comfy_nodes.clients import ClientFactory
from zerogen_comfy_nodes.credentials import CredentialStore
from zerogen_comfy_nodes.engine import NodeSession, Progress, RunRefused, Watcher
from zerogen_comfy_nodes.journal import Journal
from zerogen_comfy_nodes.outputs import AssetRef, RunFailed, decode_frames
from zerogen_comfy_nodes.run_node import (
    ImageResult,
    RunValues,
    check_values,
    chosen,
    run_image,
)
from zerogen_comfy_nodes.settings import DEFAULTS, Settings
from zerogen_comfy_nodes.stub import StubApi

LIVE_KEY = "zg_live_" + "n" * 24
STILL = "stub/still-1/generate"


def execute(
    factory: ClientFactory, tmp_path: Path, values: RunValues, settings: Settings = DEFAULTS
) -> ImageResult:
    async def main() -> ImageResult:
        async with factory.session("default") as client:
            session = NodeSession(
                user="default",
                client=client,
                settings=settings,
                journal=Journal(tmp_path / "journal.json"),
                watch=Watcher(lambda: False, lambda: None, (), check_seconds=0.01),
                progress=Progress(lambda line: None),
            )
            return await run_image(session, values)

    return asyncio.run(main())


def last_body(stub: StubApi) -> dict[str, Any]:
    (run,) = [
        r for r in stub.runs.values() if r.created == max(x.created for x in stub.runs.values())
    ]
    return {"model": run.model["id"], "project": run.project_id, "size": run.size()}


@pytest.fixture
def live(credentials: CredentialStore) -> None:
    credentials.store_api_key("default", LIVE_KEY)


@pytest.fixture
def test_key(credentials: CredentialStore) -> None:
    credentials.store_api_key("default", TEST_KEY)


def test_common_settings_left_to_the_model_are_not_sent() -> None:
    assert chosen(RunValues(STILL)) == {}
    assert chosen(RunValues(STILL, aspect_ratio="auto", resolution=" ")) == {}
    values = RunValues(STILL, aspect_ratio=" 16:9 ", resolution="2K", count=3)
    assert chosen(values) == {"aspect_ratio": "16:9", "resolution": "2K", "count": 3}


def test_values_are_checked_before_queuing() -> None:
    assert check_values(RunValues(STILL)) is True
    assert "isn't a ZeroGen model ID" in str(check_values(RunValues("nope")))
    assert str(check_values(RunValues(STILL, settings="{"))).startswith("settings")
    assert str(check_values(RunValues(STILL, count=0))).startswith("count")


@pytest.mark.usefixtures("live")
def test_an_image_run_returns_frames_assets_and_info(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    result = execute(factory, tmp_path, RunValues(STILL, "a", aspect_ratio="16:9", count=2))
    assert result.frames.shape == (2, 36, 64, 3) and result.frames.dtype == np.float32
    assert len(result.assets) == 2 and result.assets[0].kind == "image"
    assert result.assets[0].run_id is not None and result.assets[1].output_index == 1
    assert "succeeded · 2 of 2 outputs · charged $0.08" in result.info
    assert last_body(stub)["project"] == "proj_default"


@pytest.mark.usefixtures("live")
def test_each_widget_goes_where_the_model_takes_it(
    factory: ClientFactory, tmp_path: Path, stub: StubApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[dict[str, Any]] = []
    from zerogen_comfy_nodes import run_node

    original = run_node.build
    monkeypatch.setattr(run_node, "build", lambda **kw: sent.append(original(**kw)) or sent[-1])
    values = RunValues(STILL, "a", aspect_ratio="16:9", resolution="2K")
    execute(factory, tmp_path, values)
    # Still 1 takes them as parameters, as Nano Banana 3 does; Still 0 takes neither.
    assert sent[0]["parameters"] == {"aspect_ratio": "16:9", "resolution": "2K"}
    assert last_body(stub)["size"] == (64, 36)
    execute(factory, tmp_path, replace(values, model_id="stub/still-0/generate"))
    assert "parameters" not in sent[1] and "output" not in sent[1]
    # Still 0 takes a size from its list, and Still 1 none.
    execute(factory, tmp_path, RunValues("stub/still-0/generate", "a", size="1424x800"))
    assert sent[2]["output"] == {"size": "1424x800"} and last_body(stub)["size"] == (64, 36)
    execute(factory, tmp_path, RunValues(STILL, "a", size="1424x800"))
    assert "output" not in sent[3]


@pytest.mark.usefixtures("live")
def test_take_is_the_seed_where_the_model_takes_one(
    factory: ClientFactory, tmp_path: Path, stub: StubApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[dict[str, Any]] = []
    from zerogen_comfy_nodes import run_node

    original = run_node.build

    def spy(**kwargs: Any) -> dict[str, Any]:
        body = original(**kwargs)
        sent.append(body)
        return body

    monkeypatch.setattr(run_node, "build", spy)
    execute(factory, tmp_path, RunValues(STILL, "a", take=7))
    execute(factory, tmp_path, RunValues("stub/still-0/generate", "a", take=7))
    assert sent[0]["seed"] == 7 and "seed" not in sent[1]


@pytest.mark.usefixtures("live")
def test_a_same_take_reuses_and_another_makes_a_new_take(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    values = RunValues(STILL, "a", take=1)
    first = execute(factory, tmp_path, values)
    again = execute(factory, tmp_path, values)
    other = execute(factory, tmp_path, replace(values, take=2))
    assert again.assets == first.assets and "reused an earlier take, no new charge" in again.info
    assert "charged" not in again.info.replace("no new charge", "")
    assert other.assets != first.assets and len(stub.runs) == 2


@pytest.mark.usefixtures("live")
def test_local_and_library_inputs_go_by_role(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    source = np.full((1, 8, 8, 3), 0.25, dtype=np.float32)
    mask = np.zeros((1, 8, 8), dtype=np.float32)
    reference = (AssetRef("asset_" + "ab" * 8, "image/png"),)
    values = RunValues(
        "stub/still-1/edit",
        "make it night",
        inputs={"source": source, "mask": mask, "reference": reference},
    )
    result = execute(factory, tmp_path, values)
    assert len(result.assets) == 1
    uploaded = list(stub.assets.values())
    assert len(uploaded) == 2  # the source and the mask; the reference was already an asset
    (folder,) = stub.folders.values()
    assert folder["name"] == "ComfyUI inputs"
    assert all(a.folders == {folder["id"]} for a in uploaded)


@pytest.mark.usefixtures("live")
def test_a_missing_input_is_the_api_s_refusal(factory: ClientFactory, tmp_path: Path) -> None:
    with pytest.raises(RunRefused) as refused:
        execute(factory, tmp_path, RunValues("stub/still-1/edit", "a"))
    assert refused.value.code == "validation_failed"


@pytest.mark.usefixtures("live")
def test_an_unlisted_model_is_refused_before_anything_is_uploaded(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    source = np.full((1, 8, 8, 3), 0.25, dtype=np.float32)
    values = RunValues("stub/gone-1/generate", "a", inputs={"source": source})
    with pytest.raises(RunRefused) as refused:
        execute(factory, tmp_path, values)
    assert refused.value.code == "model_unavailable" and "model picker" in refused.value.message
    assert stub.assets == {} and ("POST", "/v1/uploads") not in stub.calls


@pytest.mark.usefixtures("live")
def test_a_model_for_something_else_is_refused_before_anything_runs(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    with pytest.raises(RunRefused) as refused:
        execute(factory, tmp_path, RunValues("stub/motion-1/text-to-video", "a"))
    assert refused.value.code == "wrong_capability" and "makes video" in refused.value.message
    assert stub.runs == {}


@pytest.mark.usefixtures("live")
def test_the_destination_is_the_node_s_then_the_settings(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    settings = replace(DEFAULTS, project="proj_other")
    execute(factory, tmp_path, RunValues(STILL, "a", folder="SH010/stills"), settings)
    assert last_body(stub)["project"] == "proj_other"
    names = {f["name"]: f for f in stub.folders.values()}
    assert names["stills"]["projectId"] == "proj_other"


@pytest.mark.usefixtures("test_key")
def test_a_test_run_lands_in_the_sandbox_with_no_folder(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    result = execute(factory, tmp_path, RunValues(STILL, "a", project="proj_other", folder="x"))
    assert "test: nothing charged" in result.info
    assert last_body(stub)["project"] == "proj_sandbox" and stub.folders == {}


def test_frames_of_another_size_are_resized_to_the_first() -> None:
    from io import BytesIO

    from PIL import Image

    def png(size: tuple[int, int]) -> bytes:
        out = BytesIO()
        Image.new("RGB", size, (255, 0, 0)).save(out, format="PNG")
        return out.getvalue()

    frames = decode_frames([png((8, 4)), png((16, 16))])
    assert frames.shape == (2, 4, 8, 3)
    assert frames[1, 0, 0].tolist() == pytest.approx([1.0, 0.0, 0.0])


def test_a_run_with_no_outputs_fails_with_its_error() -> None:
    from types import SimpleNamespace as N

    from zerogen_comfy_nodes.outputs import outputs_of

    error = N(code="content_moderation", message="The provider refused it.")
    run = N(
        id="run_1",
        status="failed",
        error=None,
        outputs=[N(index=0, status="failed", asset=None, error=error)],
    )
    with pytest.raises(RunFailed) as failed:
        outputs_of(run)
    assert failed.value.code == "content_moderation"
