"""Submit mode against the stub, without ComfyUI."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import TypeVar

import pytest

from tests.support import TEST_KEY
from zerogen_comfy_nodes.clients import ClientFactory
from zerogen_comfy_nodes.credentials import CredentialStore
from zerogen_comfy_nodes.engine import NodeSession, Progress, Watcher
from zerogen_comfy_nodes.journal import Journal
from zerogen_comfy_nodes.run_node import RunValues, Submitted, run_image, submit_run
from zerogen_comfy_nodes.settings import DEFAULTS, Settings
from zerogen_comfy_nodes.stub import StubApi

LIVE_KEY = "zg_live_" + "c" * 24
STILL = "stub/still-1/generate"
MOTION = "stub/motion-1/text-to-video"
T = TypeVar("T")


def within(
    factory: ClientFactory,
    tmp_path: Path,
    work: Callable[[NodeSession], Awaitable[T]],
    settings: Settings = DEFAULTS,
) -> T:
    """Runs `work` in a node session, as a node in a prompt does."""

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


def submit(
    factory: ClientFactory, tmp_path: Path, values: RunValues, settings: Settings = DEFAULTS
) -> Submitted:
    return within(factory, tmp_path, lambda session: submit_run(session, values, "image"), settings)


def until_ended(stub: StubApi, run_id: str) -> None:
    deadline = time.time() + 10
    while stub.runs[run_id].ended(time.time()) is None:
        assert time.time() < deadline, "the run never ended"
        time.sleep(0.02)


def creates(stub: StubApi) -> int:
    return stub.calls.count(("POST", "/v1/runs"))


@pytest.fixture
def live(credentials: CredentialStore) -> None:
    credentials.store_api_key("default", LIVE_KEY)


@pytest.mark.usefixtures("live")
def test_submit_returns_once_the_run_starts_and_says_where_it_lands(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    stub.run_seconds = 0.5
    values = RunValues(STILL, "a", count=2, take=1, folder="SH010/stills")
    submitted = submit(factory, tmp_path, values)
    assert submitted.info.startswith(f"{submitted.run_id} · running · 0 of 2 outputs · $0.08 held")
    assert submitted.info.endswith(
        "; it lands in SH010/stills in Default, and Cancel leaves it running"
    )
    # The node's line says it in short; the full sentence is its tooltip and run_info.
    assert submitted.line == (
        f"{submitted.run_id} · running · $0.08 held · lands in SH010/stills in Default"
    )
    assert [path for _, path in stub.calls if path.startswith("/v1/runs/")] == []  # never waited
    # Waiting on the same take later picks the run up: nothing starts twice.
    until_ended(stub, submitted.run_id)
    waited = within(factory, tmp_path, lambda session: run_image(session, values))
    assert [ref.run_id for ref in waited.assets] == [submitted.run_id] * 2
    assert creates(stub) == 1
    # Wait mode says where it landed, in the same words.
    assert waited.info.endswith("; it landed in SH010/stills in Default")


@pytest.mark.usefixtures("live")
def test_a_wait_mode_run_says_where_it_landed(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    def landed(values: RunValues, settings: Settings = DEFAULTS) -> str:
        info = within(factory, tmp_path, lambda session: run_image(session, values), settings).info
        return info.split("; ", 1)[1]

    assert landed(RunValues(STILL, "a", take=1)) == "it landed in Unfiled in Default"
    assert landed(RunValues(STILL, "b", take=1, project="proj_other", folder="SH020")) == (
        "it landed in SH020 in Other"
    )
    settings = replace(DEFAULTS, project="proj_other", folder="fold_x")
    assert landed(RunValues(STILL, "c", take=1), settings) == (
        "it landed in your default folder in Other"
    )


@pytest.mark.usefixtures("live")
def test_where_a_run_lands_names_the_project_and_folder(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    def where(values: RunValues, settings: Settings = DEFAULTS) -> str:
        return submit(factory, tmp_path, values, settings).info.split("; ", 1)[1]

    assert where(RunValues(STILL, "a", take=1)).startswith("it's in Unfiled in Default")
    assert where(RunValues(STILL, "b", take=1, project="proj_other")).startswith(
        "it's in Unfiled in Other"
    )
    settings = replace(DEFAULTS, project="proj_other", folder="fold_x")
    assert where(RunValues(STILL, "c", take=1), settings).startswith(
        "it's in your default folder in Other"
    )


def test_a_test_credential_s_run_lands_in_its_sandbox(
    credentials: CredentialStore, factory: ClientFactory, tmp_path: Path
) -> None:
    credentials.store_api_key("default", TEST_KEY)
    submitted = submit(factory, tmp_path, RunValues(STILL, "a", take=1, folder="SH010"))
    assert submitted.info.endswith("; it's in your test sandbox")
    waited = within(factory, tmp_path, lambda s: run_image(s, RunValues(STILL, "b", take=1)))
    assert waited.info.endswith(" · test: nothing charged; it landed in your test sandbox")


@pytest.mark.usefixtures("live")
def test_the_same_take_picks_up_its_run_and_another_submits_anew(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    stub.run_seconds = 30
    values = RunValues(STILL, "a", take=1)
    first = submit(factory, tmp_path, values)
    again = submit(factory, tmp_path, values)
    assert again.run_id == first.run_id and creates(stub) == 1
    other = submit(factory, tmp_path, replace(values, take=2))
    assert other.run_id != first.run_id and creates(stub) == 2


@pytest.mark.usefixtures("live")
def test_a_journaled_run_out_of_reach_is_submitted_afresh(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    stub.run_seconds = 30
    values = RunValues(STILL, "a", take=1)
    first = submit(factory, tmp_path, values)
    stub.runs[first.run_id].organization = "org_stub_other"  # as after switching organization
    again = submit(factory, tmp_path, values)
    assert again.run_id != first.run_id and creates(stub) == 2
