"""The pack's ties to ComfyUI: its folders, the user who queued a prompt, and the pack's routes.

With `nodes.py`, the only module that imports ComfyUI. It relies on ComfyUI internals that the
pack's CI checks on the oldest and newest ComfyUI it supports:

- `folder_paths.get_system_user_directory`, a folder ComfyUI never serves over HTTP;
- `folder_paths.get_temp_directory`, for downloaded outputs that ComfyUI previews;
- `PromptServer.instance`: its routes, its aiohttp app's middlewares, its on-prompt handlers,
  its user manager, its prompt queue, and the running prompt's `client_id` with `send_sync`;
- `comfy_execution.utils.get_executing_context`, for the running prompt's ID.

ComfyUI gives node code no user. In multi-user mode the pack copies the `comfy-user` header of a
`POST /prompt` into the prompt's `extra_data` with a middleware and an on-prompt handler; that's
an unofficial hook. `comfy-user` isn't authentication (anyone who can reach ComfyUI can send
another user's ID), so per-user credentials give attribution among trusted artists, not isolation.
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import logging
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import comfy.model_management as model_management
import folder_paths
import nodes
from aiohttp import web
from comfy.cli_args import args
from comfy_execution.utils import get_executing_context
from server import PromptServer

from .account import Account
from .backend import Backend, from_environment
from .clients import ClientFactory, PromptClients
from .credentials import CredentialStore, UnknownUser
from .engine import NodeSession, Progress, Watcher
from .exposure import request_warnings, server_warnings
from .journal import Journal
from .library import LibraryPickers
from .models import ModelCatalog
from .quotes import QuoteBook
from .routes import RouteContext, add_routes
from .settings import SettingsStore

log = logging.getLogger("zerogen_comfy_nodes")

USER_KEY = "zerogen_user"
"""Where the queuing user goes in a prompt's `extra_data`."""

_request_user: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "zerogen_request_user", default=None
)


class Pack:
    """What the pack keeps for the life of the ComfyUI process."""

    def __init__(self, backend: Backend, root: str) -> None:
        self.backend = backend
        self.credentials = CredentialStore(root, backend.base_url)
        self.clients = ClientFactory(backend, self.credentials)
        self.prompt_clients = PromptClients(self.clients)
        self.account = Account(backend, self.credentials, self.clients)
        self.settings = SettingsStore(self.credentials)
        self.models = ModelCatalog(self.clients)
        self.quotes = QuoteBook(self.clients)
        self.library = LibraryPickers(self.clients)
        self.account.on_change += [self.models.forget, self.quotes.forget, self.library.forget]


_PACK: Pack | None = None


def pack() -> Pack:
    if _PACK is None:
        raise RuntimeError("ZeroGen Nodes isn't set up; ComfyUI calls setup() when it loads it.")
    return _PACK


def setup() -> Pack:
    """Called once when ComfyUI loads the pack, before its server starts."""
    global _PACK
    if _PACK is not None:
        return _PACK
    root = folder_paths.get_system_user_directory("zerogen")
    os.makedirs(root, mode=0o700, exist_ok=True)  # ComfyUI doesn't create it
    _PACK = Pack(from_environment(), root)
    _install_user_hook()
    started = server_warnings(args.listen, args.enable_cors_header)
    for warning in started:
        log.warning("ZeroGen Nodes: %s", warning)
    context = RouteContext(
        account=_PACK.account,
        settings=_PACK.settings,
        models=_PACK.models,
        quotes=_PACK.quotes,
        library=_PACK.library,
        request_user=request_user,
        warnings=lambda request: started + request_warnings(request.host, request.remote),
    )
    add_routes(PromptServer.instance.routes, context)
    where = "the offline stub" if _PACK.backend.is_stub else _PACK.backend.base_url
    log.info("ZeroGen Nodes: requests go to %s.", where)
    return _PACK


# ---------------------------------------------------------------------- users
def request_user(request: web.Request) -> str:
    """The ComfyUI user a route request comes from. Raises `UnknownUser`."""
    try:
        return PromptServer.instance.user_manager.get_request_user_id(request)
    except KeyError as error:
        raise UnknownUser("ComfyUI doesn't know that user.") from error


def prompt_user(prompt_id: str) -> str:
    """The ComfyUI user who queued the running prompt `prompt_id`."""
    if not args.multi_user:
        return "default"
    extra = _running_extra_data(prompt_id)
    user = extra.get(USER_KEY) if extra is not None else None
    if not isinstance(user, str) or not user:
        raise UnknownUser(
            "ComfyUI is in multi-user mode, and this prompt doesn't say which user queued it. "
            "Send the comfy-user header with POST /prompt."
        )
    return user


def watcher(prompt_id: str) -> Watcher:
    """Watches ComfyUI's Cancel for the prompt `prompt_id`."""

    # WORKAROUND (ComfyUI 0.48 Cancel). ComfyUI 0.18.1 runs one prompt at a time, and Cancel
    # sets the global flag `model_management.processing_interrupted()` reads. ComfyUI 0.48.2
    # runs prompts side by side: `POST /interrupt` marks each prompt's `PromptRun.interrupted`
    # but sets the global flag only for the prompt holding the turn, and a node awaiting
    # ZeroGen has given its turn up, so the global flag never comes and the wait runs to the
    # end. `_prompt_run` reads the prompt's own flag from the executor instead; it leaves the
    # global flag alone so it can't swallow another prompt's Cancel. Remove `_prompt_run` and go
    # back to the global flag alone once every supported ComfyUI tells an awaiting node about
    # Cancel: `test_cancel_cancels_the_run_in_zerogen` in tests/comfyui passing on the newest
    # ComfyUI with `_prompt_run` returning None shows it does.
    def interrupted() -> bool:
        run = _prompt_run(prompt_id)
        if run is not None:
            return bool(run.interrupted)
        return model_management.processing_interrupted()

    def interrupt() -> None:
        if _prompt_run(prompt_id) is None:
            model_management.throw_exception_if_processing_interrupted()
        raise model_management.InterruptProcessingException()

    return Watcher(interrupted, interrupt, (model_management.InterruptProcessingException,))


def _prompt_run(prompt_id: str) -> Any:
    """ComfyUI 0.48's record of a running prompt, or None on a ComfyUI without one (0.18.1).
    Part of the ComfyUI 0.48 Cancel workaround in `watcher`."""
    interrupt_prompt = getattr(PromptServer.instance.prompt_queue, "interrupt_prompt", None)
    executor = getattr(interrupt_prompt, "__self__", None)
    for run in getattr(executor, "runs", ()):
        if getattr(run, "prompt_id", None) == prompt_id and hasattr(run, "interrupted"):
            return run
    return None


STATUS_EVENT = "zerogen.status"
"""The pack's own event for the line under a node; `web/zerogen.js` draws it. ComfyUI's progress
text would add a text box that grows the node and, on a run node, repeats the quote line."""


def progress(node_id: str) -> Progress:
    """The line under the node, sent to the browser that queued the prompt. A prompt queued
    without a client ID, from a script, gets its status from `run_info` instead."""

    def say(text: str) -> None:
        server = PromptServer.instance
        if server.client_id is not None:
            server.send_sync(STATUS_EVENT, {"node": node_id, "text": text}, server.client_id)

    return Progress(say)


TEMP_SUBFOLDER = "zerogen"


def temp_folder() -> Path:
    """Where run nodes keep the files they download for ComfyUI to preview and read: a folder in
    ComfyUI's temp directory, which ComfyUI empties when it starts, as it does for its own
    previews."""
    path = Path(folder_paths.get_temp_directory()) / TEMP_SUBFOLDER
    path.mkdir(parents=True, exist_ok=True)
    return path


def comfyui_version() -> str | None:
    """ComfyUI's version, which Save to Library declares; None where ComfyUI doesn't say."""
    try:
        from comfyui_version import __version__
    except ImportError:
        return None
    return str(__version__)


def node_definition(kind: str) -> dict[str, Any] | None:
    """A node type's `INPUT_TYPES()`, which names the settings a workflow saves by position; None
    for a type this ComfyUI doesn't define, or can't list."""
    node_class = nodes.NODE_CLASS_MAPPINGS.get(kind)
    if node_class is None:
        return None
    try:
        return node_class.INPUT_TYPES()
    except Exception:  # a node's own listing failed; its settings stay unnamed
        return None


def metadata_disabled() -> bool:
    """Whether ComfyUI runs with `--disable-metadata`, which keeps workflows out of saves."""
    return bool(getattr(args, "disable_metadata", False))


def journal(user: str) -> Journal:
    return Journal(pack().credentials.folder(user) / "journal.json")


@contextlib.asynccontextmanager
async def node_session(node_id: str | None) -> AsyncIterator[NodeSession]:
    """Everything a ZeroGen node needs while it executes, for the user who queued the prompt.
    With no `node_id`, as for a fingerprint, the node shows no progress."""
    prompt_id = running_prompt_id()
    if prompt_id is None:
        raise RuntimeError("ZeroGen nodes run only inside a ComfyUI prompt.")
    user = prompt_user(prompt_id)
    settings = pack().settings.load(user)
    line = progress(node_id) if node_id is not None else Progress(lambda text: None)
    async with pack().prompt_clients.lease(prompt_id, user) as client, line:
        yield NodeSession(user, client, settings, journal(user), watcher(prompt_id), line)


def fingerprint() -> str:
    """Whom a run node would run as, for ComfyUI's cache: the queuing user, which credential and
    organization (by `Account.generation`), and their settings. A cached result then never
    stands in for another user's or account's run; the journal decides reuse within one."""
    prompt_id = running_prompt_id()
    user = prompt_user(prompt_id) if prompt_id is not None else "default"
    settings = pack().settings.load(user)
    return json.dumps([user, pack().account.generation(user), settings.to_json()])


def running_prompt_id() -> str | None:
    context = get_executing_context()
    return context.prompt_id if context is not None else None


def _running_extra_data(prompt_id: str) -> dict[str, Any] | None:
    running, _ = PromptServer.instance.prompt_queue.get_current_queue_volatile()
    for item in running:
        if item[1] == prompt_id:
            return item[3] if isinstance(item[3], dict) else {}
    return None


@web.middleware
async def _remember_prompt_user(request: web.Request, handler: Any) -> web.StreamResponse:
    token = None
    if request.method == "POST" and request.path in ("/prompt", "/api/prompt"):
        try:
            user: str | None = request_user(request)
        except UnknownUser:
            user = None
        token = _request_user.set(user)
    try:
        return await handler(request)
    finally:
        if token is not None:
            _request_user.reset(token)


def _on_prompt(json_data: dict[str, Any]) -> dict[str, Any]:
    extra = json_data.setdefault("extra_data", {})
    if isinstance(extra, dict):
        # Always the header's user, never one the body names.
        extra.pop(USER_KEY, None)
        user = _request_user.get()
        if user:
            extra[USER_KEY] = user
    return json_data


def _install_user_hook() -> None:
    server = PromptServer.instance
    try:
        server.app.middlewares.append(_remember_prompt_user)
    except RuntimeError:  # the app is frozen: prompts in multi-user mode then fail clearly
        log.warning("ZeroGen Nodes couldn't see who queues prompts; multi-user mode won't work.")
    server.add_on_prompt_handler(_on_prompt)
