"""Signing a ComfyUI user in to ZeroGen, storing a pasted key, and describing the result.

The pack's routes (`host.py`) call this; it doesn't import ComfyUI. Nothing it returns holds a key
or a token. The device code it returns is the person's to type, shown once in their dialog.

Sign-in waits for the person in a background thread, with its own in-memory store: the sign-in
reaches the user's file only once it succeeds and wasn't cancelled. Cancelling closes the
thread's transport, so it stops polling within a few seconds.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import zerogen
from zerogen import LoginError, ZeroGenError

from . import apps
from .backend import Backend
from .clients import ClientFactory, NotSignedIn, SignedOut
from .credentials import CredentialStore
from .redaction import redact_text

log = logging.getLogger("zerogen_comfy_nodes")

_SUMMARY_SECONDS = 60.0
_SESSION_SECONDS = 15 * 60.0


class AccountError(Exception):
    """A refusal to show the person, with an HTTP status for the route."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def describe(error: BaseException) -> tuple[str, str]:
    """A refusal's code and message, safe to show and log, with any credential removed."""
    if isinstance(error, (ZeroGenError, LoginError)):
        return error.code, redact_text(error.message)
    if isinstance(error, zerogen.ZeroGenConnectionError):
        return "connection_error", redact_text(str(error))
    return "error", redact_text(f"{type(error).__name__}: {error}")


class _MemoryStore:
    """A `zerogen.TokenStore` in memory, for a sign-in that isn't kept yet."""

    def __init__(self) -> None:
        self.value: str | None = None
        self._lock = threading.Lock()

    def load(self) -> str | None:
        return self.value

    def save(self, value: str) -> None:
        self.value = value

    def delete(self) -> None:
        self.value = None

    @contextlib.contextmanager
    def lock(self) -> Iterator[None]:
        with self._lock:
            yield


class _Stopped(httpx.TransportError):
    pass


class _StoppableTransport(httpx.BaseTransport):
    """Fails every request once stopped, which ends the SDK's polling loop."""

    def __init__(self, inner: httpx.BaseTransport) -> None:
        self.inner = inner
        self.stopped = threading.Event()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if self.stopped.is_set():
            raise _Stopped("The sign-in was cancelled.")
        return self.inner.handle_request(request)

    def close(self) -> None:
        self.inner.close()


@dataclass
class _SignIn:
    id: str
    user: str
    transport: _StoppableTransport
    state: str = "pending"  # pending | signed_in | cancelled | error
    error: dict[str, str] | None = None
    started: float = field(default_factory=time.time)


class Account:
    def __init__(
        self, backend: Backend, credentials: CredentialStore, factory: ClientFactory
    ) -> None:
        self.backend = backend
        self.credentials = credentials
        self.factory = factory
        self._sign_ins: dict[str, _SignIn] = {}
        self._summaries: dict[str, tuple[float, dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self.on_change: list[Callable[[str], None]] = []
        self._generations: dict[str, int] = {}
        """Called with the user whenever their credential or organization changes."""

    # ------------------------------------------------------------------ what the dialog shows
    async def summary(self, user: str, *, fresh: bool = False) -> dict[str, Any]:
        base = {
            "api": self.backend.base_url,
            "stub": self.backend.is_stub,
            "sign_in_available": apps.client_id(self.backend.base_url, "live") is not None,
            "test_sign_in_available": apps.client_id(self.backend.base_url, "test") is not None,
        }
        kind = await asyncio.to_thread(self.credentials.kind, user)
        if kind is None:
            return {**base, "signed_in": False, "credential": None}
        cached = self._summaries.get(user)
        if cached is not None and not fresh and time.time() - cached[0] < _SUMMARY_SECONDS:
            return {**base, **cached[1]}
        try:
            async with self.factory.session(user) as client:
                me = await client.me()
        except SignedOut as ended:
            return {
                **base,
                "signed_in": False,
                "credential": await asyncio.to_thread(self.credentials.kind, user),
                "error": {"code": "signed_out", "message": str(ended)},
            }
        except NotSignedIn:
            return {**base, "signed_in": False, "credential": None}
        except (ZeroGenError, LoginError, zerogen.ZeroGenConnectionError) as error:
            code, message = describe(error)
            ended = {
                **base,
                "signed_in": False,
                "credential": kind,
                "error": {"code": code, "message": message},
            }
            if code == "organization_not_selected" and kind == "signin":
                # The chosen organization is out of reach now: list the ones the sign-in still
                # reaches, so the person can pick one without signing in again.
                ended["organizations"] = await self._reachable(user)
            return ended
        data = {"signed_in": True, "credential": kind, **_describe_me(me)}
        self._summaries[user] = (time.time(), data)
        return {**base, **data}

    async def _reachable(self, user: str) -> list[dict[str, str]]:
        try:
            async with self.factory.session(user, chosen_organization=False) as client:
                me = await client.me()
        except (NotSignedIn, ZeroGenError, LoginError, zerogen.ZeroGenConnectionError):
            return []
        return _describe_me(me)["organizations"]

    def changed(self, user: str) -> None:
        self._summaries.pop(user, None)
        with self._lock:
            self._generations[user] = self._generations.get(user, 0) + 1
        for listener in self.on_change:
            listener(user)

    def generation(self, user: str) -> int:
        """How many times the user's credential or organization has changed since ComfyUI
        started: what a run node's cache fingerprint holds in place of the credential."""
        with self._lock:
            return self._generations.get(user, 0)

    # ------------------------------------------------------------------ Sign in with ZeroGen
    def start_sign_in(self, user: str, *, test: bool) -> dict[str, Any]:
        """Starts a device-code sign-in and waits for the person in a thread. Blocking."""
        mode: apps.Mode = "test" if test else "live"
        client_id = apps.client_id(self.backend.base_url, mode)
        if client_id is None:
            raise AccountError(
                400,
                "login_unavailable",
                f"ZeroGen's ComfyUI app can't sign in to {self.backend.base_url}"
                + (" in test mode" if test else "")
                + ". Use an API key.",
            )
        self.credentials.folder(user)  # refuse an unknown user before any request
        transport = _StoppableTransport(self.backend.sync_transport())
        http = httpx.Client(transport=transport)
        staged = _MemoryStore()
        try:
            device = zerogen.start_login(
                base_url=self.backend.base_url,
                client_id=client_id,
                scopes=list(apps.SCOPES),
                token_store=staged,
                http_client=http,
            )
        except (LoginError, zerogen.ZeroGenConnectionError) as error:
            http.close()
            code, message = describe(error)
            raise AccountError(502, code, message) from error
        session = _SignIn(id=secrets.token_urlsafe(16), user=user, transport=transport)
        with self._lock:
            self._prune()
            self._cancel_pending(user)  # one sign-in at a time per user: a new one ends the last
            self._sign_ins[session.id] = session
        threading.Thread(
            target=self._wait,
            args=(session, device, staged, http),
            name="zerogen-sign-in",
            daemon=True,
        ).start()
        return {
            "id": session.id,
            "user_code": device.user_code,
            "verification_uri": device.verification_uri,
            "verification_uri_complete": device.verification_uri_complete,
            "expires_at": device.expires_at,
            "mode": mode,
        }

    def _wait(
        self,
        session: _SignIn,
        device: zerogen.DeviceLogin,
        staged: _MemoryStore,
        http: httpx.Client,
    ) -> None:
        try:
            device.wait()
        except BaseException as error:
            with self._lock:
                if session.state == "pending":
                    code, message = describe(error)
                    session.state, session.error = "error", {"code": code, "message": message}
            log.info("ZeroGen sign-in ended without signing in: %s", session.error)
            return
        finally:
            http.close()
        with self._lock:
            if session.state != "pending" or staged.value is None:
                return
            store = self.credentials.token_store(session.user)
            with store.lock():
                store.save(staged.value)
            # One credential per user: a fresh sign-in replaces a pasted key and its organization.
            self.credentials.forget_api_key(session.user)
            self.credentials.set_organization(session.user, None)
            session.state = "signed_in"
        self.changed(session.user)
        log.info("Signed in to ZeroGen.")

    def sign_in_status(self, sign_in_id: str, user: str) -> dict[str, Any]:
        with self._lock:
            session = self._sign_ins.get(sign_in_id)
            if session is None or session.user != user:
                raise AccountError(404, "not_found", "No such sign-in.")
            return {"state": session.state, "error": session.error}

    def cancel_sign_in(self, sign_in_id: str, user: str) -> None:
        with self._lock:
            session = self._sign_ins.get(sign_in_id)
            if session is None or session.user != user:
                raise AccountError(404, "not_found", "No such sign-in.")
            if session.state == "pending":
                session.state = "cancelled"
                session.transport.stopped.set()

    def _cancel_pending(self, user: str) -> None:
        """Ends the user's sign-ins still waiting for the person, so none can save itself after
        this. The caller holds `_lock`, which `_wait` saves under."""
        for session in self._sign_ins.values():
            if session.user == user and session.state == "pending":
                session.state = "cancelled"
                session.transport.stopped.set()

    def _prune(self) -> None:
        cutoff = time.time() - _SESSION_SECONDS
        for key in [k for k, s in self._sign_ins.items() if s.started < cutoff]:
            self._sign_ins[key].transport.stopped.set()
            del self._sign_ins[key]

    # ------------------------------------------------------------------ API keys
    async def store_key(self, user: str, key: str) -> dict[str, Any]:
        """Checks a pasted key with `/v1/me`, then keeps it in place of any sign-in."""
        key = key.strip()
        if not key.startswith("zg_") or len(key) < 12 or any(c.isspace() for c in key):
            raise AccountError(
                400, "invalid_key", "That isn't a ZeroGen API key. They start with zg_."
            )
        try:
            async with self.factory.session(None, api_key=key) as client:
                await client.me()
        except (ZeroGenError, zerogen.ZeroGenConnectionError) as error:
            code, message = describe(error)
            raise AccountError(400, code, message) from error
        await asyncio.to_thread(self._end_sign_in, user)
        await asyncio.to_thread(self.credentials.store_api_key, user, key)
        await asyncio.to_thread(self.credentials.set_organization, user, None)
        self.changed(user)
        return await self.summary(user, fresh=True)

    async def sign_out(self, user: str) -> dict[str, Any]:
        """Forgets the user's key and ends their sign-in here. Reports a revocation that the
        sign-in server didn't confirm, after forgetting it anyway."""
        await asyncio.to_thread(self.credentials.forget_api_key, user)
        await asyncio.to_thread(self.credentials.set_organization, user, None)
        warning = await asyncio.to_thread(self._end_sign_in, user)
        self.changed(user)  # after the sign-in is gone, so nothing cached can still use it
        summary = await self.summary(user, fresh=True)
        return {**summary, "warning": warning} if warning else summary

    def _end_sign_in(self, user: str) -> dict[str, str] | None:
        """Deletes the user's sign-in and revokes it, and ends one still waiting for the person,
        which would otherwise replace what comes next. Returns what to tell the person when the
        server didn't confirm the revocation."""
        with self._lock:
            self._cancel_pending(user)
        try:
            with httpx.Client(transport=self.backend.sync_transport()) as http:
                zerogen.logout(
                    base_url=self.backend.base_url,
                    token_store=self.credentials.token_store(user),
                    http_client=http,
                )
        except LoginError as error:
            code, message = describe(error)
            return {"code": code, "message": message}
        return None

    async def set_organization(self, user: str, organization: str) -> dict[str, Any]:
        """Acts in another organization the sign-in reaches."""
        if await asyncio.to_thread(self.credentials.kind, user) != "signin":
            raise AccountError(
                400, "not_signed_in", "Only a Sign in with ZeroGen can change organization."
            )
        summary = await self.summary(user, fresh=True)
        if organization not in {o["id"] for o in summary.get("organizations", [])}:
            raise AccountError(400, "invalid_organization", "This sign-in can't act there.")
        await asyncio.to_thread(self.credentials.set_organization, user, organization)
        self.changed(user)
        return await self.summary(user, fresh=True)


def _describe_me(me: Any) -> dict[str, Any]:
    """What the dialog shows about a credential: no person's name or email, no secret."""
    grant = me.app if me.app is not None else me.api_key
    return {
        "mode": grant.mode if grant is not None else "live",
        "app": {"name": me.app.name} if me.app is not None else None,
        "key_name": me.api_key.name if me.api_key is not None else None,
        "scopes": sorted(grant.scopes) if grant is not None else [],
        "organization": {"id": me.organization.id, "name": me.organization.name},
        "organizations": [{"id": o.id, "name": o.name} for o in me.organizations],
        "sandbox_project": me.sandbox.project_id if me.sandbox is not None else None,
    }
