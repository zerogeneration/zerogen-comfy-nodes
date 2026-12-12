"""Submit mode and ZeroGen Collect against the stub, without ComfyUI: numpy arrays stand in for
tensors."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, TypeVar

import numpy as np
import pytest

from tests.support import TEST_KEY
from zerogen_comfy_nodes.clients import ClientFactory
from zerogen_comfy_nodes.credentials import CredentialStore
from zerogen_comfy_nodes.engine import NodeSession, Progress, RunRefused, Watcher
from zerogen_comfy_nodes.journal import Journal
from zerogen_comfy_nodes.outputs import RunFailed, RunHandle
from zerogen_comfy_nodes.run_node import (
    Collected,
    RunValues,
    Submitted,
    collect,
    run_image,
    submit_run,
)
from zerogen_comfy_nodes.settings import DEFAULTS
from zerogen_comfy_nodes.stub import VIDEO, StubApi

LIVE_KEY = "zg_live_" + "c" * 24
STILL = "stub/still-1/generate"
MOTION = "stub/motion-1/text-to-video"
T = TypeVar("T")


def within(
    factory: ClientFactory, tmp_path: Path, work: Callable[[NodeSession], Awaitable[T]]
) -> T:
    """Runs `work` in a node session, as a node in a prompt does."""

    async def main() -> T:
        async with factory.session("default") as client:
            session = NodeSession(
                user="default",
                client=client,
                settings=DEFAULTS,
                journal=Journal(tmp_path / "journal.json"),
                watch=Watcher(lambda: False, lambda: None, (), check_seconds=0.01),
                progress=Progress(lambda line: None),
            )
            return await work(session)

    return asyncio.run(main())


def submit(factory: ClientFactory, tmp_path: Path, values: RunValues, kind: str) -> Submitted:
    return within(factory, tmp_path, lambda session: submit_run(session, values, kind))


def collected(factory: ClientFactory, tmp_path: Path, handle: RunHandle) -> Collected:
    return within(factory, tmp_path, lambda session: collect(session, handle, tmp_path))


def until_ended(stub: StubApi, run_id: str) -> None:
    deadline = time.time() + 10
    while stub.runs[run_id].ended(time.time()) is None:
        assert time.time() < deadline, "the run never ended"
        time.sleep(0.02)


def journaled(tmp_path: Path, run_id: str) -> str:
    """The journal's status for `run_id`."""
    runs = json.loads((tmp_path / "journal.json").read_text(encoding="utf-8"))["runs"]
    (status,) = [entry["status"] for entry in runs.values() if entry.get("run_id") == run_id]
    return status


def creates(stub: StubApi) -> int:
    return stub.calls.count(("POST", "/v1/runs"))


@pytest.fixture
def live(credentials: CredentialStore) -> None:
    credentials.store_api_key("default", LIVE_KEY)


@pytest.mark.usefixtures("live")
def test_submit_returns_at_once_and_collect_fetches_once_it_ends(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    stub.run_seconds = 0.5
    submitted = submit(factory, tmp_path, RunValues(STILL, "a", count=2, take=1), "image")
    assert submitted.run.capability == "image"
    assert "running · 0 of 2 outputs · $0.08 held" in submitted.info
    assert [path for _, path in stub.calls if path.startswith("/v1/runs/")] == []  # never waited
    early = collected(factory, tmp_path, submitted.run)
    assert not early.ended and early.assets == () and "running" in early.info
    until_ended(stub, submitted.run.id)
    done = collected(factory, tmp_path, submitted.run)
    assert done.ended and done.frames.shape == (2, 64, 64, 3) and done.frames.dtype == np.float32
    assert [ref.run_id for ref in done.assets] == [submitted.run.id] * 2
    assert "succeeded · 2 of 2 outputs · charged $0.08" in done.info


@pytest.mark.usefixtures("live")
def test_the_same_take_picks_up_its_run_and_another_submits_anew(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    stub.run_seconds = 30
    values = RunValues(STILL, "a", take=1)
    first = submit(factory, tmp_path, values, "image")
    again = submit(factory, tmp_path, values, "image")
    assert again.run == first.run and creates(stub) == 1
    other = submit(factory, tmp_path, replace(values, take=2), "image")
    assert other.run != first.run and creates(stub) == 2


@pytest.mark.usefixtures("live")
def test_collecting_again_reads_the_run_once_and_downloads_nothing(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    values = RunValues(STILL, "a", take=1)
    handle = submit(factory, tmp_path, values, "image").run
    first = collected(factory, tmp_path, handle)
    before = len(stub.calls)
    again = collected(factory, tmp_path, handle)
    assert again.assets == first.assets and np.array_equal(again.frames, first.frames)
    assert stub.calls[before:] == [("GET", f"/v1/runs/{handle.id}")]
    # Collect recorded the run as succeeded, so the same take is reused, as in wait mode.
    reused = within(factory, tmp_path, lambda session: run_image(session, values))
    assert reused.run == handle and "reused an earlier take, no new charge" in reused.info
    assert creates(stub) == 1


@pytest.mark.usefixtures("live")
def test_a_video_run_collects_as_files(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    submitted = submit(factory, tmp_path, RunValues(MOTION, "waves", take=1), "video")
    assert submitted.run.capability == "video"
    done = collected(factory, tmp_path, submitted.run)
    (path,) = done.files
    assert path.read_bytes() == VIDEO and path.name == f"{done.assets[0].id}.mp4"
    assert done.frames is None and list(tmp_path.glob("*.part")) == []


@pytest.mark.usefixtures("live")
def test_a_run_another_account_can_t_read_is_refused(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    handle = submit(factory, tmp_path, RunValues(STILL, "a", take=1), "image").run
    stub.runs[handle.id].organization = "org_stub_other"  # as after switching organization
    with pytest.raises(RunRefused) as refused:
        collected(factory, tmp_path, handle)
    assert refused.value.code == "run_unavailable" and handle.id in refused.value.message
    with pytest.raises(RunRefused):
        collected(factory, tmp_path, RunHandle("run_nothere", "image"))


@pytest.mark.usefixtures("live")
def test_a_journaled_run_out_of_reach_is_submitted_afresh(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    stub.run_seconds = 30
    values = RunValues(STILL, "a", take=1)
    first = submit(factory, tmp_path, values, "image")
    stub.runs[first.run.id].organization = "org_stub_other"
    again = submit(factory, tmp_path, values, "image")
    assert again.run != first.run and creates(stub) == 2


def test_a_failed_or_cancelled_run_is_collected_as_its_error(
    credentials: CredentialStore, factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    credentials.store_api_key("default", TEST_KEY)  # only test credentials rehearse failures
    failing = {"model": STILL, "prompt": "a", "test": {"outputs": ["provider_error"]}}
    slow = {"model": STILL, "prompt": "b", "test": {"delaySeconds": 30}}

    async def start(session: NodeSession, body: dict[str, Any]) -> RunHandle:
        result = await session.run("image", body, take=1, wait=False)
        return RunHandle(result.run.id, "image")

    failed = within(factory, tmp_path, lambda session: start(session, failing))
    with pytest.raises(RunFailed) as error:
        collected(factory, tmp_path, failed)
    assert error.value.code == "provider_error"
    assert journaled(tmp_path, failed.id) == "failed"  # so the same take isn't reused

    async def cancel(session: NodeSession) -> RunHandle:
        handle = await start(session, slow)
        await session.client.runs.cancel(handle.id)
        return handle

    cancelled = within(factory, tmp_path, cancel)
    with pytest.raises(RunFailed) as error:
        collected(factory, tmp_path, cancelled)
    assert error.value.code == "cancelled"
