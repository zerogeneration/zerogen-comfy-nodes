"""ZeroGen clients for a ComfyUI user: one `AsyncZeroGen` per prompt, and short-lived ones for
the pack's routes.

ComfyUI runs each prompt on a fresh event loop, apart from its HTTP server's loop, and an
`AsyncZeroGen` belongs to the loop it first sends on: a client kept across prompts fails with
"Event loop is closed". So every ZeroGen node in a prompt shares one client, opened by the first
node that asks and closed when the last one lets go. Never keep a client at module level.
"""

from __future__ import annotations

import asyncio
import contextlib
import weakref
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx
from zerogen import AsyncZeroGen, LoginError, ZeroGenError

from .backend import Backend
from .credentials import CredentialStore
from .version import USER_AGENT


class NotSignedIn(Exception):
    """This ComfyUI user has no ZeroGen credential."""

    def __init__(self) -> None:
        super().__init__(
            "Not signed in to ZeroGen. Open the ZeroGen account dialog in ComfyUI and sign in, "
            "or set ZEROGEN_API_KEY for headless use."
        )


class SignedOut(NotSignedIn):
    """This ComfyUI user's sign-in ended in ZeroGen: signed out there, or its authorization
    withdrawn."""

    def __init__(self) -> None:
        Exception.__init__(
            self,
            "Signed out of ZeroGen. Open the ZeroGen account dialog in ComfyUI and sign in again.",
        )


def _ended(error: BaseException) -> bool:
    """Whether `error` means the sign-in ended: `/v1` refused its token even after the SDK
    refreshed it, or the sign-in server refused the refresh."""
    if isinstance(error, ZeroGenError):
        return error.code == "invalid_token"
    return isinstance(error, LoginError) and error.code == "login_ended"


class _Client(AsyncZeroGen):
    """An `AsyncZeroGen` that raises `SignedOut` for an error that means the sign-in ended, as
    the request fails, so every caller and every line that shows the error sees it. Every
    `/v1` request, and the refresh before it, goes through the SDK's `_request`."""

    async def _request(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return await super()._request(*args, **kwargs)
        except (ZeroGenError, LoginError) as error:
            if _ended(error):
                raise SignedOut() from error
            raise


class ClientFactory:
    def __init__(self, backend: Backend, credentials: CredentialStore) -> None:
        self.backend = backend
        self.credentials = credentials

    def options(self, user: str, *, chosen_organization: bool = True) -> dict[str, Any]:
        """The `AsyncZeroGen` arguments for `user`'s credential: a sign-in acts in the
        organization the user chose, unless `chosen_organization` is False. Reads files; call it
        off the event loop."""
        kind = self.credentials.kind(user)
        if kind in ("env", "api_key"):
            return self._options(api_key=self.credentials.read_api_key(user))
        if kind == "signin":
            organization = self.credentials.organization(user) if chosen_organization else None
            return self._options(
                token_store=self.credentials.token_store(user), organization=organization
            )
        raise NotSignedIn()

    def _options(self, **credential: Any) -> dict[str, Any]:
        return {"base_url": self.backend.base_url, "user_agent": USER_AGENT, **credential}

    def new(
        self, user: str | None, *, api_key: str | None = None, chosen_organization: bool = True
    ) -> AsyncZeroGen:
        """A client for `user`'s credential, or for `api_key` alone, sending through its own
        HTTP client. Close it with `close`. Blocking: it reads the credential and loads TLS
        settings, about 0.4 s."""
        if api_key is not None:
            options = self._options(api_key=api_key)
        elif user is not None:
            options = self.options(user, chosen_organization=chosen_organization)
        else:
            raise NotSignedIn()
        http = self.backend.async_http()
        try:
            client = _Client(http_client=http, **options)
        except ValueError:  # the stored sign-in went away since `kind` looked
            raise NotSignedIn() from None
        _HTTP[client] = http
        return client

    @contextlib.asynccontextmanager
    async def session(
        self, user: str | None, *, api_key: str | None = None, chosen_organization: bool = True
    ) -> AsyncIterator[AsyncZeroGen]:
        """A client for one task on the current loop, such as a route's request."""
        client = await asyncio.to_thread(
            self.new, user, api_key=api_key, chosen_organization=chosen_organization
        )
        try:
            yield client
        finally:
            await close(client)


_HTTP: weakref.WeakKeyDictionary[AsyncZeroGen, httpx.AsyncClient] = weakref.WeakKeyDictionary()
"""Each client's own HTTP client, which the SDK doesn't close because it was given one."""


async def close(client: AsyncZeroGen) -> None:
    """Closes a client from `ClientFactory.new` and its HTTP client."""
    await client.aclose()
    http = _HTTP.pop(client, None)
    if http is not None:
        await http.aclose()


@dataclass
class _Shared:
    ready: asyncio.Future[AsyncZeroGen]
    """The client, once the first node to ask has opened it."""
    users: int = 0
    """Leases held or waiting for `ready`: the client closes when the last one ends."""


@dataclass
class PromptClients:
    """One client per running prompt and ComfyUI user, shared by that prompt's ZeroGen nodes.

    A list input runs a node once per item, concurrently, so several nodes can ask at once; the
    first opens the client and the others wait for it.
    """

    factory: ClientFactory
    _shared: dict[tuple[str, str], _Shared] = field(default_factory=dict)

    @contextlib.asynccontextmanager
    async def lease(self, prompt_id: str, user: str) -> AsyncIterator[AsyncZeroGen]:
        key = (prompt_id, user)
        shared = await self._acquire(key)
        try:
            yield shared.ready.result()
        finally:
            # Under an interrupt this runs as the task is cancelled; shield the close so the
            # client isn't left half open.
            await asyncio.shield(self._release(key, shared))

    async def _acquire(self, key: tuple[str, str]) -> _Shared:
        # Each lease counts before it waits, so a lease that ends first can't close the client
        # under the others.
        shared = self._shared.get(key)
        if shared is None:
            shared = self._shared[key] = _Shared(asyncio.get_running_loop().create_future())
            shared.users += 1
            try:
                client = await asyncio.to_thread(self.factory.new, key[1])
            except BaseException as error:
                del self._shared[key]
                if isinstance(error, asyncio.CancelledError):
                    shared.ready.cancel()
                else:
                    shared.ready.set_exception(error)
                    shared.ready.exception()  # retrieved, so a lone opener logs no warning
                raise
            shared.ready.set_result(client)
            return shared
        shared.users += 1
        try:
            await asyncio.shield(shared.ready)
        except BaseException:
            await asyncio.shield(self._release(key, shared))
            raise
        return shared

    async def _release(self, key: tuple[str, str], shared: _Shared) -> None:
        shared.users -= 1
        if shared.users > 0:
            return
        if self._shared.get(key) is shared:
            del self._shared[key]
        ready = shared.ready
        if ready.done() and not ready.cancelled() and ready.exception() is None:
            await close(ready.result())

    def open_count(self) -> int:
        return len(self._shared)
