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
from zerogen import AsyncZeroGen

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


class ClientFactory:
    def __init__(self, backend: Backend, credentials: CredentialStore) -> None:
        self.backend = backend
        self.credentials = credentials

    def options(self, user: str) -> dict[str, Any]:
        """The `AsyncZeroGen` arguments for `user`'s credential. Reads files; call it off the
        event loop."""
        kind = self.credentials.kind(user)
        if kind in ("env", "api_key"):
            return self._options(api_key=self.credentials.read_api_key(user))
        if kind == "signin":
            return self._options(
                token_store=self.credentials.token_store(user),
                organization=self.credentials.organization(user),
            )
        raise NotSignedIn()

    def _options(self, **credential: Any) -> dict[str, Any]:
        return {"base_url": self.backend.base_url, "user_agent": USER_AGENT, **credential}

    def new(self, user: str | None, *, api_key: str | None = None) -> AsyncZeroGen:
        """A client for `user`'s credential, or for `api_key` alone, sending through its own
        HTTP client. Close it with `close`. Blocking: it reads the credential and loads TLS
        settings, about 0.4 s."""
        if api_key is not None:
            options = self._options(api_key=api_key)
        elif user is not None:
            options = self.options(user)
        else:
            raise NotSignedIn()
        http = self.backend.async_http()
        try:
            client = AsyncZeroGen(http_client=http, **options)
        except ValueError:  # the stored sign-in went away since `kind` looked
            raise NotSignedIn() from None
        _HTTP[client] = http
        return client

    @contextlib.asynccontextmanager
    async def session(
        self, user: str | None, *, api_key: str | None = None
    ) -> AsyncIterator[AsyncZeroGen]:
        """A client for one task on the current loop, such as a route's request."""
        client = await asyncio.to_thread(self.new, user, api_key=api_key)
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
    client: AsyncZeroGen
    users: int = 0


@dataclass
class PromptClients:
    """One client per running prompt and ComfyUI user, shared by that prompt's ZeroGen nodes.

    A list input runs a node once per item, concurrently, so several nodes can ask at once; the
    first opens the client and the others wait for it.
    """

    factory: ClientFactory
    _shared: dict[tuple[str, str], _Shared] = field(default_factory=dict)
    _opening: dict[tuple[str, str], asyncio.Future[_Shared]] = field(default_factory=dict)

    @contextlib.asynccontextmanager
    async def lease(self, prompt_id: str, user: str) -> AsyncIterator[AsyncZeroGen]:
        key = (prompt_id, user)
        shared = await self._acquire(key)
        try:
            yield shared.client
        finally:
            # Under an interrupt this runs as the task is cancelled; shield the close so the
            # client isn't left half open.
            await asyncio.shield(self._release(key, shared))

    async def _acquire(self, key: tuple[str, str]) -> _Shared:
        shared = self._shared.get(key)
        if shared is None:
            opening = self._opening.get(key)
            if opening is None:
                opening = self._opening[key] = asyncio.get_running_loop().create_future()
                try:
                    client = await asyncio.to_thread(self.factory.new, key[1])
                except BaseException as error:
                    if isinstance(error, asyncio.CancelledError):
                        opening.cancel()
                    else:
                        opening.set_exception(error)
                        opening.exception()  # retrieved, so a lone opener logs no warning
                    raise
                finally:
                    del self._opening[key]
                shared = self._shared[key] = _Shared(client)
                opening.set_result(shared)
            else:
                shared = await asyncio.shield(opening)
        shared.users += 1
        return shared

    async def _release(self, key: tuple[str, str], shared: _Shared) -> None:
        shared.users -= 1
        if shared.users == 0 and self._shared.get(key) is shared:
            del self._shared[key]
            await close(shared.client)

    def open_count(self) -> int:
        return len(self._shared)
