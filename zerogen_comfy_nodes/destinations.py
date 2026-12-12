"""Where a node's work goes in the Library: a project, and a folder in it by path.

One `Destinations` per node execution reads what it needs once: whether the credential is a test
one (the API sandbox, which has no folders), the organization's default project when a node names
none, and each folder path, created with `folders.ensure_path` as needed. Run outputs, run inputs,
saves and Organize all resolve their destination here. Find Assets looks a path up with
`existing_folder`, which never creates one.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from zerogen import ZeroGenError

from .library import PAGE_SIZE, folder_paths

if TYPE_CHECKING:
    from zerogen import AsyncZeroGen

    from .engine import Watcher
    from .settings import Settings


class Destinations:
    def __init__(self, client: AsyncZeroGen, watch: Watcher) -> None:
        self._client = client
        self._watch = watch
        self._lock = asyncio.Lock()
        self._sandboxed: bool | None = None
        self._default_project: str | None = None
        self._names: dict[str, str] = {}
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
                self._names[project.id] = project.name
                return project.id
        raise RuntimeError("The organization has no default project.")

    async def place(
        self, project: str, folder: str, settings: Settings
    ) -> tuple[str | None, str | None]:
        """The project and folder IDs for a node's `project` and `folder` inputs. A blank
        project is the settings' default project, with its default folder when the folder is
        blank too; else the organization's default project. A test credential gets its sandbox,
        unfiled."""
        named = project.strip()
        project_id = await self.project(named or settings.project)
        if folder.strip():
            return project_id, await self.folder(named or settings.project, folder.strip())
        if named or await self.sandboxed():
            return project_id, None
        return project_id, settings.folder

    async def describe(self, project: str, folder: str, settings: Settings) -> str:
        """Where `place` puts a node's work, as the Library shows it: a folder path in a project
        named as the artist knows it."""
        if await self.sandboxed():
            return "your test sandbox"
        named = project.strip()
        project_id = await self.project(named or settings.project)
        assert project_id is not None
        if folder.strip():
            where = folder.strip()
        elif not named and settings.folder:
            where = "your default folder"
        else:
            where = "Unfiled"
        return f"{where} in {await self._name(project_id)}"

    async def _name(self, project_id: str) -> str:
        """The project's name, or its ID when this account can't read it."""
        if project_id not in self._names:
            try:
                project = await self._watch(self._client.projects.get(project_id))
            except ZeroGenError:
                return project_id
            self._names[project_id] = project.name
        return self._names[project_id]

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

    async def existing_folder(self, project_id: str | None, path: str) -> str:
        """The folder at `path` in the project, without making it. Raises `LookupError` when
        it isn't there, and for a test credential, whose sandbox has no folders."""
        if await self.sandboxed():
            raise LookupError("Your test sandbox has no folders, so there's no folder to search.")
        project = await self.project(project_id)
        assert project is not None
        path = "/".join(name.strip() for name in path.split("/"))
        async with self._lock:
            key = (project, path)
            if key not in self._folders:
                listed = await self._watch(self._list_folders(project))
                for folder in folder_paths(listed)[0]:
                    self._folders.setdefault((project, folder["path"]), folder["id"])
            if key not in self._folders:
                raise LookupError(f"There's no folder {path} in project {project}.")
            return self._folders[key]

    async def _list_folders(self, project_id: str) -> list:
        return [f async for f in self._client.folders.list(project_id, limit=PAGE_SIZE)]
