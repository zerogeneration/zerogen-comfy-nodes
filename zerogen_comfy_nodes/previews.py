"""Asset previews for the asset picker, served through the pack.

The API gives an asset's previews as signed storage URLs that expire after about five minutes.
The browser never gets them: ComfyUI's CSP under `--offline` or `--disable-api-nodes` blocks
other hosts, and a signed URL in the page could end up in a log or a saved workflow. The picker
gets `/zerogen/preview/<token>` instead. The token is random and maps, on this server only, to the
URL for the ComfyUI user whose search read it, until the URL expires; the route streams that file
from storage for that user and refuses anything else. httpx's request log of the fetch leaves out
the URL's query, which holds the signature.
"""

from __future__ import annotations

import logging
import secrets
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass

import httpx

from .backend import Backend

ROUTE = "/zerogen/preview"
MAX_TOKENS = 5000
"""Tokens kept at once, the oldest dropped first: about a hundred pages of the picker."""
MEDIA_TYPES = ("image/", "video/")


@dataclass(frozen=True)
class _Preview:
    user: str
    url: str
    expires: float


class PreviewTokens:
    def __init__(self, backend: Backend, *, clock: Callable[[], float] = time.time) -> None:
        self.backend = backend
        self._clock = clock
        self._previews: dict[str, _Preview] = {}
        self._http: httpx.AsyncClient | None = None

    def issue(self, user: str, url: str, expires: float) -> str:
        """The picker's path for `url`, which `user` read and which expires at `expires`."""
        now = self._clock()
        for token in [t for t, p in self._previews.items() if p.expires <= now]:
            del self._previews[token]
        while len(self._previews) >= MAX_TOKENS:
            del self._previews[next(iter(self._previews))]
        token = secrets.token_urlsafe(18)
        self._previews[token] = _Preview(user, url, expires)
        return f"{ROUTE}/{token}"

    def forget(self, user: str) -> None:
        """Drops `user`'s previews, as when the credential or organization changes."""
        for token in [t for t, p in self._previews.items() if p.user == user]:
            del self._previews[token]

    async def open(self, user: str, token: str) -> httpx.Response | None:
        """Storage's streamed answer for `user`'s preview `token`, or None for a token that isn't
        `user`'s or has expired. The caller closes it."""
        preview = self._previews.get(token)
        if preview is None or preview.user != user or preview.expires <= self._clock():
            return None
        if self._http is None:
            self._http = self.backend.async_http()
        fetching = _fetching.set(True)
        try:
            request = self._http.build_request("GET", preview.url)
            return await self._http.send(request, stream=True)
        finally:
            _fetching.reset(fetching)


_fetching: ContextVar[bool] = ContextVar("zerogen_preview_fetch", default=False)


class _HideSignedQueries(logging.Filter):
    """Drops the query, which holds the signature, from httpx's log of a preview fetch."""

    def filter(self, record: logging.LogRecord) -> bool:
        if _fetching.get() and isinstance(record.args, tuple):
            record.args = tuple(
                str(arg).partition("?")[0] if isinstance(arg, httpx.URL) else arg
                for arg in record.args
            )
        return True


logging.getLogger("httpx").addFilter(_HideSignedQueries())
