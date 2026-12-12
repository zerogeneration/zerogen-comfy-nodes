"""Runs one request in ZeroGen from inside a ComfyUI prompt (design section 5, with the probe's
recommendations 4 and 8).

- Every SDK call is awaited through a `Watcher`, which checks ComfyUI's interrupt flag four times
  a second, so Cancel stops a create, a wait or a download at once, the SDK's own retry sleeps
  included.
- The journal decides whether to reuse, resume or create (see `journal`).
- The create alone carries the cost cap. Creates and reads go out with `max_retries=0`: the
  engine waits out a `429` itself, as "waiting for a run slot", for up to an hour or until
  Cancel, and retries dropped connections and server errors, saying so on the node. A create is
  retried with the same idempotency key, so a lost response never starts a second run.
- On Cancel, a run in flight is cancelled in ZeroGen, or left to finish there when the settings
  say so. A run left to finish stays in the journal, so queuing the request again picks it up.
- A request that doesn't wait (submit mode, revision item 3) returns once its run has started, or
  once the journal's run for the same request and take is read. Its outputs land in the Library,
  and a Cancel from then on leaves the run alone.

Nothing here imports ComfyUI: `host` supplies the interrupt check and where progress goes.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypeVar

import zerogen
from zerogen import AsyncZeroGen, ZeroGenError

from .body import request_key
from .destinations import Destinations
from .journal import IN_FLIGHT, REUSED, Journal
from .money import usd
from .settings import Capability, OnCancel, Settings
from .uploads import Uploads

log = logging.getLogger("zerogen_comfy_nodes")
T = TypeVar("T")

WAIT_SECONDS = 20
"""How long each read may hold until the run ends: three reads a minute, well inside the
60-a-minute request limit, and fresh enough for the progress line."""
CHECK_SECONDS = 0.25
CANCEL_SECONDS = 15
SLOT_WAIT_SECONDS = 3600
"""How long to wait for a run slot before giving up, as ComfyUI's partner nodes wait at most an
hour for a run."""
TRANSIENT_RETRIES = 5
TRANSIENT = (zerogen.ZeroGenConnectionError,)


# ---------------------------------------------------------------------- interrupts
class Watcher:
    """Awaits SDK calls while watching for ComfyUI's Cancel."""

    def __init__(
        self,
        interrupted: Callable[[], bool],
        interrupt: Callable[[], None],
        interrupts: tuple[type[BaseException], ...],
        check_seconds: float = CHECK_SECONDS,
    ) -> None:
        self.interrupted = interrupted
        """Whether Cancel was pressed."""
        self.interrupt = interrupt
        """Raises ComfyUI's interrupt, clearing the flag."""
        self.interrupts = (asyncio.CancelledError, *interrupts)
        """What an interrupt raises. ComfyUI's is an Exception in 0.18 and a BaseException in
        0.48, so the host names it."""
        self.check_seconds = check_seconds

    async def __call__(self, awaitable: Awaitable[T]) -> T:
        task = asyncio.ensure_future(awaitable)
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=self.check_seconds)
                if done:
                    return task.result()
                if self.interrupted():
                    self.interrupt()
                    raise asyncio.CancelledError  # if the host's interrupt didn't raise
        except BaseException:
            if not task.done():
                task.cancel()
                with contextlib.suppress(BaseException):
                    await asyncio.wait({task}, timeout=1)
            raise

    async def sleep(self, seconds: float) -> None:
        await self(asyncio.sleep(seconds))


# ---------------------------------------------------------------------- progress
class Progress:
    """The line under the node, said once a second: what the run is doing, for how long, how
    many outputs are ready, and the quote."""

    def __init__(self, say: Callable[[str], None]) -> None:
        self.say = say
        self.started = time.monotonic()
        self.status = "starting"
        self.detail = ""
        self.money = ""
        self.run_id: str | None = None
        self.create: _Create | None = None
        """The create in flight, if any: whether it may have started a run."""
        self.ended = False
        self._ticker: asyncio.Task[None] | None = None

    def update(self, status: str, detail: str = "") -> None:
        self.status, self.detail = status, detail

    def line(self) -> str:
        seconds = int(time.monotonic() - self.started)
        parts = [f"ZeroGen: {self.status}", f"{seconds // 60}:{seconds % 60:02d}"]
        parts += [part for part in (self.detail, self.money) if part]
        return " · ".join(parts)

    def end(self, text: str) -> None:
        """The node's last line, which stays: the ticker says nothing after it."""
        self.ended = True
        self.say(text)

    def stopped(self) -> None:
        """The last line after a Cancel, unless the run's cancel already said one."""
        if self.ended:
            return
        if self.run_id is not None:
            self.end(f"ZeroGen: stopped; {self.run_id} had already ended.")
        elif self.create is not None and self.create.sent:
            self.end(
                "ZeroGen: stopped while starting the run, which may have started and be "
                "charged; queuing it again picks it up."
            )
        else:
            self.end("ZeroGen: stopped before a run started; nothing charged.")

    def from_run(self, run: Any) -> None:
        self.run_id = run.id
        ready = sum(output.status == "succeeded" for output in run.outputs)
        self.update(run.status, f"{ready} of {len(run.outputs)} outputs ready")
        billing = run.billing
        if billing.mode == "test":
            self.money = "test: nothing charged"
        elif billing.quoted_micro_usd is not None:
            self.money = f"quote {usd(billing.quoted_micro_usd)}"

    async def __aenter__(self) -> Progress:
        async def tick() -> None:
            while True:
                if self.ended:
                    return
                with contextlib.suppress(Exception):
                    self.say(self.line())
                await asyncio.sleep(1)

        self._ticker = asyncio.ensure_future(tick())
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._ticker is not None:
            self._ticker.cancel()
            with contextlib.suppress(BaseException):
                await self._ticker


# ---------------------------------------------------------------------- refusals
class RunRefused(Exception):
    """The API refused to start the run: nothing ran and nothing was charged."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class OverCap(RunRefused):
    def __init__(self, quoted_micro_usd: int | None, cap_micro_usd: int) -> None:
        super().__init__(
            "cost_limit_exceeded",
            f"The quote, {usd(quoted_micro_usd)}, is over this run's cap of "
            f"{usd(cap_micro_usd)}. Nothing ran and nothing was charged. Raise the cap in "
            "ZeroGen: Settings.",
        )
        self.quoted_micro_usd = quoted_micro_usd
        self.cap_micro_usd = cap_micro_usd


# ---------------------------------------------------------------------- the run
@dataclass(frozen=True)
class RunRequest:
    body: dict[str, Any]
    """From `body.build`; without the cap."""
    take: int
    cap_micro_usd: int
    on_cancel: OnCancel
    wait: bool = True
    """False returns as soon as the run has started, without waiting for it to end."""


@dataclass(frozen=True)
class RunResult:
    run: Any
    """The ended run, whatever its status: a failed or cancelled run can hold outputs too. For
    a request that doesn't wait, the run as it was when it started or was read."""
    reused: bool
    """True when the journal's earlier run for the same request and take was returned."""


def has_ended(run: Any) -> bool:
    return run.ended_at is not None


@dataclass
class _Create:
    """A create in flight: its body and idempotency key, and whether the last attempt may have
    started a run, so a Cancel can learn which."""

    body: dict[str, Any]
    idempotency_key: str
    sent: bool = False


async def run(
    client: AsyncZeroGen,
    request: RunRequest,
    *,
    journal: Journal,
    watch: Watcher,
    progress: Progress,
) -> RunResult:
    key = request_key(request.body, request.take)
    entry = journal.get(key) or {}
    run_id: str | None = None
    create: _Create | None = None
    ended = False
    try:
        if entry.get("run_id") and entry.get("status") in REUSED:
            reused = await _read(
                client, entry["run_id"], watch, progress, "reusing", "the same request and take"
            )
            if reused is not None:
                progress.run_id = reused.id
                return RunResult(reused, reused=True)
            journal.forget(key)
            entry = {}
        if entry.get("run_id") and entry.get("status") in IN_FLIGHT and not request.wait:
            current = await _read(client, entry["run_id"], watch, progress, "picking up")
            if current is not None:
                journal.status(current.id, current.status)
                progress.from_run(current)
                return RunResult(current, reused=False)
            journal.forget(key)
            entry = {}
        if entry.get("run_id") and entry.get("status") in IN_FLIGHT:
            run_id = entry["run_id"]
            progress.update("resuming", f"{run_id}, started earlier")
            try:
                resumed = await _wait(client, run_id, journal, watch, progress)
            except ZeroGenError as error:
                if error.status not in (403, 404):
                    raise
                # Another organization's now, or gone: create afresh, as a reuse does.
                journal.forget(key)
                run_id = None
            else:
                ended = True
                return RunResult(resumed, reused=False)
        create = progress.create = _Create(
            body={**request.body, "maxCostMicroUsd": request.cap_micro_usd},
            idempotency_key=journal.begin(key, request.body["model"]),
        )
        started = await _create(client, request, create, key, journal, watch, progress)
        run_id = started.id
        journal.started(key, started.id, started.status)
        progress.from_run(started)
        if has_ended(started) or not request.wait:
            ended = True  # a Cancel from here leaves the run alone
            return RunResult(started, reused=False)
        ended_run = await _wait(client, run_id, journal, watch, progress)
        ended = True
        return RunResult(ended_run, reused=False)
    except BaseException as error:
        if not ended and isinstance(error, watch.interrupts):
            uncertain = run_id is None and create is not None and create.sent
            if uncertain and request.on_cancel == "cancel":
                run_id = await _recover(client, create, key, journal)
            if run_id:
                await _on_cancel(client, run_id, request.on_cancel, journal, progress)
        raise


async def _read(
    client: AsyncZeroGen,
    run_id: str,
    watch: Watcher,
    progress: Progress,
    doing: str,
    why: str = "started earlier",
) -> Any:
    """The journal's run, read once; None when this account can't read it."""
    progress.update(doing, f"{run_id}, {why}")
    try:
        return await watch(client.runs.get(run_id))
    except ZeroGenError as error:
        if error.status in (403, 404):  # another organization's, or gone: create afresh
            return None
        raise


async def _create(
    client: AsyncZeroGen,
    request: RunRequest,
    create: _Create,
    key: str,
    journal: Journal,
    watch: Watcher,
    progress: Progress,
) -> Any:
    waiting_since: float | None = None
    failures = 0
    while True:
        progress.update("starting", f"cap {usd(request.cap_micro_usd)}")
        try:
            # Not held with `wait`, so a Cancel finds out the run's ID soon after it starts.
            create.sent = True
            return await watch(
                client.runs.create(
                    create.body, idempotency_key=create.idempotency_key, max_retries=0
                )
            )
        except TRANSIENT as error:
            # The create may have started a run; the same key gets it back.
            failures += 1
            if failures > TRANSIENT_RETRIES:
                raise
            delay = min(2**failures, 30)
            progress.update("reconnecting", f"{error}; retrying in {delay} s")
            await watch.sleep(delay)
        except ZeroGenError as error:
            if error.status == 429:
                create.sent = False  # refused: this attempt started nothing
                waiting_since = waiting_since or time.monotonic()
                if time.monotonic() - waiting_since > SLOT_WAIT_SECONDS:
                    raise
                delay = _retry_after(error)
                what = "a run slot" if error.reason == "running_cap" else "the request limit"
                progress.update(f"waiting for {what}", f"trying again in {int(delay)} s")
                await watch.sleep(delay)
                continue
            if error.status >= 500 or error.retryable:
                failures += 1
                if failures <= TRANSIENT_RETRIES:
                    delay = min(_retry_after(error), 2**failures)
                    progress.update("retrying", f"{error.code}; again in {int(delay)} s")
                    await watch.sleep(delay)
                    continue
                raise
            journal.refused(key, error.code)
            if error.code == "cost_limit_exceeded":
                quoted = (error.details or {}).get("quotedMicroUsd")
                raise OverCap(quoted, request.cap_micro_usd) from error
            raise RunRefused(error.code, error.message) from error


def _retry_after(error: ZeroGenError) -> float:
    try:
        seconds = float(error.headers.get("retry-after", "5"))
    except ValueError:
        seconds = 5
    return min(max(seconds, 1), 60)


async def _wait(
    client: AsyncZeroGen, run_id: str, journal: Journal, watch: Watcher, progress: Progress
) -> Any:
    """Reads the run until it ends. A long video outlasts a dropped connection or a busy minute;
    the run goes on in ZeroGen, so the wait retries, saying so on the node."""
    failures = 0
    while True:
        try:
            current = await watch(client.runs.get(run_id, wait=WAIT_SECONDS, max_retries=0))
        except TRANSIENT as error:
            failures += 1
            if failures > TRANSIENT_RETRIES:
                raise
            delay = min(2**failures, 30)
            progress.update("reconnecting", f"{error}; retrying in {delay} s")
            await watch.sleep(delay)
            continue
        except ZeroGenError as error:
            if error.status == 429:
                delay = _retry_after(error)
                progress.update("waiting for the request limit", f"reading again in {int(delay)} s")
                await watch.sleep(delay)
                continue
            if error.status < 500 and not error.retryable:
                raise
            failures += 1
            if failures > TRANSIENT_RETRIES:
                raise
            delay = min(2**failures, 30)
            progress.update("retrying", f"{error.code}; reading again in {delay} s")
            await watch.sleep(delay)
            continue
        failures = 0
        progress.from_run(current)
        journal.status(run_id, current.status)
        if has_ended(current):
            return current


async def _recover(client: AsyncZeroGen, create: _Create, key: str, journal: Journal) -> str | None:
    """On a Cancel while a create was out, or between its retries: the API may have started the
    run without the node learning its ID. Its idempotency key returns that run, or starts the
    run, which the caller then cancels, so no run goes on unseen and charging."""
    try:
        started = await asyncio.shield(
            asyncio.wait_for(
                client.runs.create(
                    create.body, idempotency_key=create.idempotency_key, max_retries=0
                ),
                CANCEL_SECONDS,
            )
        )
    except BaseException as error:  # report it; the interrupt still propagates
        log.warning("ZeroGen Nodes: couldn't find the run a cancelled create started: %s", error)
        return None
    journal.started(key, started.id, started.status)
    return None if has_ended(started) else started.id


async def _on_cancel(
    client: AsyncZeroGen, run_id: str, on_cancel: OnCancel, journal: Journal, progress: Progress
) -> None:
    if on_cancel == "finish":
        progress.end(f"ZeroGen: stopped waiting; {run_id} finishes in ZeroGen.")
        return
    try:
        cancelled = await asyncio.shield(
            asyncio.wait_for(client.runs.cancel(run_id), CANCEL_SECONDS)
        )
    except BaseException as error:  # report it; the interrupt still propagates
        log.warning("ZeroGen Nodes: couldn't cancel run %s: %s", run_id, error)
        progress.end(f"ZeroGen: couldn't cancel {run_id}; it may still finish and be charged.")
        return
    journal.status(run_id, cancelled.status)
    progress.end(cancel_line(cancelled))


def cancel_line(run: Any) -> str:
    """What a cancel did, from the run the API returned: it stops a run that can stop, but a run
    that has ended comes back unchanged, outputs a vendor already finished are kept and charged,
    and an output a vendor won't stop keeps the run going until it's delivered and charged."""
    status, run_id = run.status, run.id
    if status == "cancelled":
        if not any(output.status == "succeeded" for output in run.outputs):
            return f"ZeroGen: cancelled {run_id}."
        kept = f"finished outputs are kept in the Library, {_charge(run)}"
        return f"ZeroGen: cancelled {run_id}; {kept}."
    if status in ("succeeded", "partial"):
        ended = f"ZeroGen: {run_id} finished before Cancel reached it"
        return f"{ended}; {_charge(run)}, results in the Library."
    if status in ("queued", "running"):
        charged = " (test: nothing charged)" if run.billing.mode == "test" else " and is charged"
        return f"ZeroGen: {run_id} couldn't be stopped; it finishes in ZeroGen{charged}."
    if status == "failed":
        return f"ZeroGen: {run_id} had already failed."
    return f"ZeroGen: asked to cancel {run_id}; it's {status}."


def _charge(run: Any) -> str:
    """What a run that delivered outputs costs, as far as its billing says yet."""
    billing = run.billing
    if billing.mode == "test":
        return "nothing charged (test)"
    if billing.state == "charged" and billing.charged_micro_usd is not None:
        return f"charged {usd(billing.charged_micro_usd)}"
    return "charged"


# ---------------------------------------------------------------------- what a node holds
@dataclass
class NodeSession:
    """One run node's execution: whose credential, the prompt's shared client, that user's
    settings and journal, and the node's watcher and progress line. `host.node_session` makes
    it."""

    user: str
    client: AsyncZeroGen
    settings: Settings
    journal: Journal
    watch: Watcher
    progress: Progress

    @functools.cached_property
    def destinations(self) -> Destinations:
        return Destinations(self.client, self.watch)

    def report(self, error: BaseException) -> None:
        """The node's last line when it stops on an error or a Cancel."""
        if isinstance(error, self.watch.interrupts):
            self.progress.stopped()
        else:
            self.progress.end(f"ZeroGen: {error}")

    def uploads(self, project_id: str | None) -> Uploads:
        """Uploads for this node's local inputs, into the run's project `project_id`."""
        return Uploads(
            self.client,
            self.watch,
            self.progress,
            self.destinations,
            project_id=project_id,
            inputs_folder=self.settings.inputs_folder,
        )

    async def run(
        self, capability: Capability, body: dict[str, Any], *, take: int, wait: bool = True
    ) -> RunResult:
        """Runs `body`, capped by the user's setting for `capability`. With `wait` False, returns
        once the run has started."""
        request = RunRequest(
            body=body,
            take=take,
            cap_micro_usd=self.settings.cap_micro_usd(capability),
            on_cancel=self.settings.on_cancel,
            wait=wait,
        )
        return await run(
            self.client, request, journal=self.journal, watch=self.watch, progress=self.progress
        )
