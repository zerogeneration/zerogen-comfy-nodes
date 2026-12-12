"""The run engine against the stub, with a stand-in for ComfyUI's Cancel."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.support import LIVE_KEY, TEST_KEY
from zerogen_comfy_nodes import engine
from zerogen_comfy_nodes.body import request_key
from zerogen_comfy_nodes.clients import ClientFactory
from zerogen_comfy_nodes.credentials import CredentialStore
from zerogen_comfy_nodes.engine import (
    OverCap,
    Progress,
    RunRefused,
    RunRequest,
    RunResult,
    Watcher,
)
from zerogen_comfy_nodes.journal import Journal
from zerogen_comfy_nodes.money import usd
from zerogen_comfy_nodes.stub import StubApi

IMAGE = {"model": "stub/still-1/generate", "prompt": "a lighthouse", "output": {"count": 2}}


class Interrupted(BaseException):
    """Stands in for ComfyUI 0.48's InterruptProcessingException, a BaseException."""


class Cancel:
    def __init__(self) -> None:
        self.pressed = False

    def interrupt(self) -> None:
        self.pressed = False
        raise Interrupted

    def watcher(self) -> Watcher:
        return Watcher(lambda: self.pressed, self.interrupt, (Interrupted,), check_seconds=0.01)


@pytest.fixture
def journal(tmp_path: Path) -> Journal:
    return Journal(tmp_path / "journal.json")


@pytest.fixture
def signed_in(credentials: CredentialStore) -> None:
    credentials.store_api_key("default", TEST_KEY)


def request(body: dict[str, Any] = IMAGE, **changes: Any) -> RunRequest:
    fields = {"body": body, "take": 1, "cap_micro_usd": 2_000_000, "on_cancel": "cancel"}
    return RunRequest(**{**fields, **changes})


def go(
    factory: ClientFactory,
    journal: Journal,
    run_request: RunRequest,
    *,
    cancel: Cancel | None = None,
    lines: list[str] | None = None,
    meanwhile: Callable[[], Awaitable[None]] | None = None,
) -> RunResult:
    async def main() -> RunResult:
        async with factory.session("default") as client:
            progress = Progress((lines if lines is not None else []).append)
            work = engine.run(
                client,
                run_request,
                journal=journal,
                watch=(cancel or Cancel()).watcher(),
                progress=progress,
            )
            if meanwhile is None:
                return await work
            task = asyncio.ensure_future(work)
            await meanwhile()
            return await task

    return asyncio.run(main())


def creates(stub: StubApi) -> int:
    return stub.calls.count(("POST", "/v1/runs"))


@pytest.mark.usefixtures("signed_in")
def test_a_run_ends_and_the_same_take_is_reused(
    factory: ClientFactory, journal: Journal, stub: StubApi
) -> None:
    first = go(factory, journal, request())
    assert first.run.status == "succeeded" and not first.reused
    assert [o.status for o in first.run.outputs] == ["succeeded", "succeeded"]
    again = go(factory, journal, request())
    assert again.reused and again.run.id == first.run.id
    other = go(factory, journal, request(take=2))
    assert not other.reused and other.run.id != first.run.id
    assert creates(stub) == 2


@pytest.mark.usefixtures("signed_in")
def test_the_cap_refuses_before_anything_runs(
    factory: ClientFactory, journal: Journal, stub: StubApi
) -> None:
    with pytest.raises(OverCap) as refused:
        go(factory, journal, request(cap_micro_usd=10_000))
    assert refused.value.quoted_micro_usd == 80_000
    assert "$0.08" in refused.value.message and "$0.01" in refused.value.message
    assert stub.runs == {}
    entry = journal.get(request_key(IMAGE, 1))
    assert entry["status"] == "refused" and entry["idempotency_key"] is None
    assert go(factory, journal, request()).run.status == "succeeded"


@pytest.mark.usefixtures("signed_in")
def test_a_lost_response_gets_the_same_run_back(
    factory: ClientFactory, journal: Journal, stub: StubApi
) -> None:
    key = journal.begin(request_key(IMAGE, 1), IMAGE["model"])

    async def lost_response() -> None:  # the create arrived; its answer never did
        async with factory.session("default") as client:
            await client.runs.create(IMAGE, idempotency_key=key)

    asyncio.run(lost_response())
    (started,) = stub.runs
    assert go(factory, journal, request()).run.id == started
    assert len(stub.runs) == 1


@pytest.mark.usefixtures("signed_in")
def test_a_full_run_cap_waits_for_a_slot(
    factory: ClientFactory, journal: Journal, stub: StubApi
) -> None:
    stub.run_cap["test"] = 1
    slow = {**IMAGE, "test": {"delaySeconds": 1}}
    lines: list[str] = []

    async def occupy() -> None:
        async with factory.session("default") as client:
            await client.runs.create(slow)

    asyncio.run(occupy())
    result = go(factory, journal, request(), lines=lines)
    assert result.run.status == "succeeded"
    assert creates(stub) >= 3  # the occupying run, a 429, then the run once a slot freed


@pytest.mark.usefixtures("signed_in")
def test_cancel_cancels_the_run_in_zerogen(
    factory: ClientFactory, journal: Journal, stub: StubApi
) -> None:
    cancel = Cancel()
    slow = {**IMAGE, "test": {"delaySeconds": 30}}

    async def press() -> None:
        while not stub.runs:
            await asyncio.sleep(0.01)
        cancel.pressed = True

    with pytest.raises(Interrupted):
        go(factory, journal, request(slow), cancel=cancel, meanwhile=press)
    (run,) = stub.runs.values()
    assert run.cancelled is not None
    assert journal.get(request_key(slow, 1))["status"] == "cancelled"
    # A cancelled take isn't reused: queuing again starts another.
    quick = {**IMAGE, "test": {"delaySeconds": 0}}
    assert go(factory, journal, request(quick)).run.status == "succeeded"


def cancel_reports(
    factory: ClientFactory, journal: Journal, stub: StubApi, body: dict[str, Any] = IMAGE
) -> tuple[str, Any]:
    """Cancels a run while the node waits; the node's last line, and the stub's run."""
    cancel = Cancel()
    lines: list[str] = []

    async def press() -> None:
        while not stub.runs:
            await asyncio.sleep(0.01)
        cancel.pressed = True

    with pytest.raises(Interrupted):
        go(factory, journal, request(body), cancel=cancel, lines=lines, meanwhile=press)
    (run,) = stub.runs.values()
    return lines[-1], run


def live(credentials: CredentialStore, stub: StubApi) -> None:
    credentials.store_api_key("default", LIVE_KEY)
    stub.run_seconds = 30


def test_cancel_says_a_stopped_run_charged_nothing(
    factory: ClientFactory, journal: Journal, stub: StubApi, credentials: CredentialStore
) -> None:
    live(credentials, stub)
    line, run = cancel_reports(factory, journal, stub)
    assert line == f"ZeroGen: cancelled {run.id}."
    assert journal.get(request_key(IMAGE, 1))["status"] == "cancelled"


def test_cancel_says_finished_outputs_are_kept_and_charged(
    factory: ClientFactory, journal: Journal, stub: StubApi, credentials: CredentialStore
) -> None:
    live(credentials, stub)
    stub.cancel_keeps = 1
    line, run = cancel_reports(factory, journal, stub)
    charged = usd(run.price // 2)
    assert line == (
        f"ZeroGen: cancelled {run.id}; finished outputs are kept in the Library, charged {charged}."
    )


def test_cancel_says_a_run_that_had_finished_was_charged(
    factory: ClientFactory, journal: Journal, stub: StubApi, credentials: CredentialStore
) -> None:
    live(credentials, stub)
    stub.cancel_finds = "ended"
    line, run = cancel_reports(factory, journal, stub)
    assert line == (
        f"ZeroGen: {run.id} finished before Cancel reached it; charged {usd(run.price)}, "
        "results in the Library."
    )
    assert journal.get(request_key(IMAGE, 1))["status"] == "succeeded"


def test_cancel_says_a_run_that_couldn_t_stop_finishes_and_is_charged(
    factory: ClientFactory, journal: Journal, stub: StubApi, credentials: CredentialStore
) -> None:
    live(credentials, stub)
    stub.cancel_finds = "unstoppable"
    line, run = cancel_reports(factory, journal, stub)
    assert line == f"ZeroGen: {run.id} couldn't be stopped; it finishes in ZeroGen and is charged."
    assert run.cancelled is None


@pytest.mark.usefixtures("signed_in")
def test_cancel_says_a_run_had_already_failed(
    factory: ClientFactory, journal: Journal, stub: StubApi
) -> None:
    stub.cancel_finds = "ended"
    failing = {**IMAGE, "test": {"delaySeconds": 30, "outputs": ["provider_error"] * 2}}
    line, run = cancel_reports(factory, journal, stub, failing)
    assert line == f"ZeroGen: {run.id} had already failed."


@pytest.mark.usefixtures("signed_in")
def test_let_it_finish_leaves_the_run_and_resumes_it(
    factory: ClientFactory, journal: Journal, stub: StubApi
) -> None:
    cancel = Cancel()
    slow = {**IMAGE, "test": {"delaySeconds": 1}}

    async def press() -> None:
        while not stub.runs:
            await asyncio.sleep(0.01)
        cancel.pressed = True

    with pytest.raises(Interrupted):
        go(
            factory,
            journal,
            request(slow, on_cancel="finish"),
            cancel=cancel,
            meanwhile=press,
        )
    (run_id,) = stub.runs
    assert stub.runs[run_id].cancelled is None
    assert journal.get(request_key(slow, 1))["status"] == "running"
    resumed = go(factory, journal, request(slow, on_cancel="finish"))
    assert resumed.run.id == run_id and resumed.run.status == "succeeded"
    assert creates(stub) == 1


@pytest.mark.usefixtures("signed_in")
def test_a_failed_take_is_returned_but_never_reused(
    factory: ClientFactory, journal: Journal, stub: StubApi
) -> None:
    failing = {**IMAGE, "test": {"outputs": ["provider_error", "provider_error"]}}
    first = go(factory, journal, request(failing))
    assert first.run.status == "failed"
    assert first.run.outputs[0].error.code == "provider_error"
    second = go(factory, journal, request(failing))
    assert second.run.id != first.run.id and creates(stub) == 2


@pytest.mark.usefixtures("signed_in")
def test_a_refusal_is_reported_and_not_retried(
    factory: ClientFactory, journal: Journal, stub: StubApi
) -> None:
    with pytest.raises(RunRefused) as refused:
        go(factory, journal, request({**IMAGE, "model": "stub/nothing-like/it"}))
    assert refused.value.code == "model_unavailable"
    assert creates(stub) == 1


@pytest.mark.usefixtures("signed_in")
def test_waits_are_held_not_hammered(
    factory: ClientFactory, journal: Journal, stub: StubApi
) -> None:
    slow = {**IMAGE, "test": {"delaySeconds": 1}}
    lines: list[str] = []
    assert go(factory, journal, request(slow), lines=lines).run.status == "succeeded"
    reads = sum(method == "GET" and path.startswith("/v1/runs/") for method, path in stub.calls)
    assert reads <= 2


@pytest.mark.usefixtures("signed_in")
def test_a_dropped_connection_while_waiting_is_retried(
    factory: ClientFactory, journal: Journal, stub: StubApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine, "TRANSIENT_RETRIES", 3)
    sleeps: list[float] = []
    original = Watcher.sleep

    async def quick_sleep(self: Watcher, seconds: float) -> None:
        sleeps.append(seconds)
        await original(self, 0)

    monkeypatch.setattr(Watcher, "sleep", quick_sleep)
    handle = stub.handle
    dropped = {"count": 0}

    def flaky(request: httpx.Request) -> Any:
        if request.method == "GET" and dropped["count"] < 2:
            dropped["count"] += 1
            raise httpx.ConnectError("dropped")
        return handle(request)

    monkeypatch.setattr(stub, "handle", flaky)
    slow = {**IMAGE, "test": {"delaySeconds": 0.2}}
    assert go(factory, journal, request(slow)).run.status == "succeeded"
    assert dropped["count"] == 2 and len(sleeps) >= 2


def test_progress_reads_well() -> None:
    lines: list[str] = []
    progress = Progress(lines.append)
    progress.update("running", "1 of 2 outputs ready")
    progress.money = "quote $0.08"
    assert progress.line() == "ZeroGen: running · 0:00 · 1 of 2 outputs ready · quote $0.08"


@pytest.mark.usefixtures("signed_in")
def test_cancel_after_a_lost_create_response_cancels_the_run_it_started(
    factory: ClientFactory, journal: Journal, stub: StubApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    cancel = Cancel()
    slow = {**IMAGE, "test": {"delaySeconds": 30}}
    handle = stub.handle
    lost = {"count": 0}

    def lose_the_first_answer(request: httpx.Request) -> Any:
        reply = handle(request)
        if request.method == "POST" and request.url.path == "/v1/runs" and not lost["count"]:
            lost["count"] += 1
            cancel.pressed = True  # pressed while the node retries the create
            raise httpx.ConnectError("the answer never came")
        return reply

    monkeypatch.setattr(stub, "handle", lose_the_first_answer)
    with pytest.raises(Interrupted):
        go(factory, journal, request(slow), cancel=cancel)
    (run,) = stub.runs.values()
    assert run.cancelled is not None
    assert journal.get(request_key(slow, 1))["status"] == "cancelled"


@pytest.mark.usefixtures("signed_in")
def test_a_run_in_flight_that_s_out_of_reach_is_created_afresh(
    factory: ClientFactory, journal: Journal, stub: StubApi
) -> None:
    key = request_key(IMAGE, 1)
    journal.begin(key, IMAGE["model"])
    journal.started(key, "run_elsewhere", "running")  # say, in an organization left since
    result = go(factory, journal, request())
    assert result.run.status == "succeeded" and result.run.id != "run_elsewhere"
    assert journal.get(key)["run_id"] == result.run.id


def test_a_cancel_says_how_far_the_run_got_once() -> None:
    def stopped_at(status: str, run_id: str | None = None, sent: bool | None = None) -> list[str]:
        lines: list[str] = []
        progress = Progress(lines.append)
        progress.update(status)
        progress.run_id = run_id
        if sent is not None:
            progress.create = engine._Create(body={}, idempotency_key="k", sent=sent)
        progress.stopped()
        progress.stopped()
        return lines

    assert stopped_at("preparing") == ["ZeroGen: stopped before a run started; nothing charged."]
    # A create sent, its answer lost, waiting to retry: the run may have started.
    uncertain = stopped_at("reconnecting", sent=True)[0]
    assert "may have started and be charged" in uncertain and "picks it up" in uncertain
    # Refused with a 429 while waiting for a slot: nothing started.
    assert "nothing charged" in stopped_at("waiting for a run slot", sent=False)[0]
    assert stopped_at("downloading", "r1") == ["ZeroGen: stopped; r1 had already ended."]


@pytest.mark.usefixtures("signed_in")
def test_a_cancelled_run_keeps_its_cancel_line(
    factory: ClientFactory, journal: Journal, stub: StubApi
) -> None:
    cancel = Cancel()
    slow = {**IMAGE, "test": {"delaySeconds": 30}}
    lines: list[str] = []

    async def press() -> None:
        while not stub.runs:
            await asyncio.sleep(0.01)
        cancel.pressed = True

    with pytest.raises(Interrupted):
        go(factory, journal, request(slow), cancel=cancel, meanwhile=press, lines=lines)
    (run_id,) = stub.runs
    assert lines[-1] == f"ZeroGen: cancelled {run_id}."
