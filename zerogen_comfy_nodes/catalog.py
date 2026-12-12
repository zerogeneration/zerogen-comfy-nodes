"""What the pickers read from ZeroGen, cached per ComfyUI user.

A credential belongs to one ComfyUI user at one API address (`credentials`), and so does what it
reads: the model catalog, the projects. Each picker keeps a `UserCache`, which `Account.on_change`
empties for a user whose credential or organization changes.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable
from typing import Generic, TypeVar

T = TypeVar("T")

CACHE_SECONDS = 600


class UserCache(Generic[T]):
    """Values loaded by `load(user, key)`, kept for `seconds`. Requests at once share one load,
    and only the latest load is kept: not one that started before `forget`, nor one a
    Refresh replaced."""

    def __init__(
        self, load: Callable[[str, str], Awaitable[T]] | None, seconds: float = CACHE_SECONDS
    ) -> None:
        self._load_value = load
        self.seconds = seconds
        self._cache: dict[tuple[str, str], tuple[float, T]] = {}
        self._loading: dict[tuple[str, str], asyncio.Task[T]] = {}
        self._generation: dict[str, int] = {}
        self._lock = threading.Lock()  # forget() also runs on the sign-in thread

    async def get(
        self,
        user: str,
        key: str,
        *,
        fresh: bool = False,
        load: Callable[[], Awaitable[T]] | None = None,
    ) -> tuple[float, T]:
        """When the value was read, and the value: from `load` when given, else from the
        cache's own loader."""
        entry = (user, key)
        with self._lock:
            cached = self._cache.get(entry)
            if cached is not None and not fresh and time.time() - cached[0] < self.seconds:
                return cached
            task = self._loading.get(entry)
            if task is None or fresh:
                task = asyncio.ensure_future(self._load(user, key, load))
                self._loading[entry] = task
                task.add_done_callback(lambda done: self._done(entry, done))
        value = await asyncio.shield(task)
        with self._lock:
            return self._cache.get(entry) or (time.time(), value)

    async def _load(self, user: str, key: str, load: Callable[[], Awaitable[T]] | None) -> T:
        with self._lock:
            generation = self._generation.get(user, 0)
        if load is not None:
            value = await load()
        else:
            assert self._load_value is not None, "a UserCache without a loader needs `load`"
            value = await self._load_value(user, key)
        with self._lock:
            # Only the latest load for the key keeps its result: not one from before the
            # credential changed, nor one a Refresh replaced.
            latest = self._loading.get((user, key)) is asyncio.current_task()
            if latest and self._generation.get(user, 0) == generation:
                self._cache[(user, key)] = (time.time(), value)
        return value

    def _done(self, entry: tuple[str, str], task: asyncio.Task[T]) -> None:
        with self._lock:
            if self._loading.get(entry) is task:
                del self._loading[entry]
        if not task.cancelled():
            task.exception()  # retrieved here; the awaiting request reports it

    def forget(self, user: str) -> None:
        with self._lock:
            self._generation[user] = self._generation.get(user, 0) + 1
            for entry in [e for e in self._cache if e[0] == user]:
                del self._cache[entry]
            for entry in [e for e in self._loading if e[0] == user]:
                del self._loading[entry]  # a later request starts again with the new credential
