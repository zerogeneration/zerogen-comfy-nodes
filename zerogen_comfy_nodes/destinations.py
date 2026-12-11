"""Where a node's work goes in the Library: a project, and a folder in it by path.

One `Destinations` per node execution reads what it needs once: whether the credential is a test
one (the API sandbox, which has no folders), the organization's default project when a node names
none, and each folder path, created with `folders.ensure_path` as needed. Run outputs, run inputs
and (later) saves all resolve their destination here.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from zerogen import AsyncZeroGen

    from .engine import Watcher


class Destinations:
    def __init__(self, client: AsyncZeroGen, watch: Watcher) -> None:
        self._client = client
        self._watch = watch
        self._lock = asyncio.Lock()
        self._sandboxed: bool | None = None
        self._default_project: str | None = None
        self._folders: dict[tuple[str, str], str] = {}

    async def sandboxed(self) -> bool:
        """Whether the credential is a test one, confined to the API sandbox."""
        async with self._lock:
            if self._sandboxed is None:
                me = await self._watch(self._client.me())
                self._sandboxed = me.sandbox is not None
            return self._sandboxed

    async def project(self, project_id: str | None) -> str | None:
        """The project to send: `project_id`, or the default project's ID when it's None. None
        for a test credential, whose requests all go to its sandbox."""
        if await self.sandboxed():
            return None
        if project_id is not None:
            return project_id
        async with self._lock:
            if self._default_project is None:
                self._default_project = await self._watch(self._find_default_project())
            return self._default_project

    async def _find_default_project(self) -> str:
        async for project in self._client.projects.list():
            if project.default:
                return project.id
        raise RuntimeError("The organization has no default project.")

    async def folder(self, project_id: str | None, path: str | None) -> str | None:
        """The folder at `path` in the project, created if it isn't there; None for no path,
        and for a test credential, since the sandbox has no folders."""
        if not path or await self.sandboxed():
            return None
        project = await self.project(project_id)
        assert project is not None
        async with self._lock:
            key = (project, path)
            if key not in self._folders:
                folder = await self._watch(self._client.folders.ensure_path(project, path))
                self._folders[key] = folder.id
            return self._folders[key]
