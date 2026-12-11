"""What the project and folder pickers list: the user's projects, and a project's folders by path.

As with the model picker (`models`), a run node's `project` and `folder` are STRING inputs, so a
wired value still works and a saved workflow keeps what it saved. The pack's front end fills them
from `/zerogen/projects` and `/zerogen/folders`:

- `project` holds a project ID. Blank uses the settings' default project, else the
  organization's default.
- `folder` holds a folder path, such as `SH010/stills`, made when the node runs if it isn't there
  (`destinations`). Blank files nothing. The picker lists the project's folders and takes a typed
  path too.

Projects are cached per user for ten minutes, as the catalog is, since the front end also reads
them to show a project's name on the node. Folders are read each time the picker opens, so a
folder a run just made is there.
"""

from __future__ import annotations

from typing import Any

from .catalog import CACHE_SECONDS, UserCache
from .clients import ClientFactory

PROJECT_PICKER = "zerogen_project_picker"
"""The key in a project input's options that gives it the project picker."""
FOLDER_PICKER = "zerogen_folder_picker"
"""The key in a folder input's options that gives it the folder picker; its value names the
node's project input."""
PAGE_SIZE = 100
"""The API's largest page of projects or folders."""


def _describe(project: Any) -> dict[str, Any]:
    return {
        "id": project.id,
        "name": project.name,
        "slug": project.slug,
        "default": project.default,
        "sandbox": project.api_sandbox,
    }


def folder_paths(folders: list[Any]) -> tuple[list[dict[str, str]], int]:
    """Each folder with its path from the project root, sorted by path, and how many folders
    can't be named by a path: those with a `/` in their name, and the folders inside them."""
    by_id = {folder.id: folder for folder in folders}
    paths: dict[str, str | None] = {}

    def path(folder: Any, seen: frozenset[str] = frozenset()) -> str | None:
        if folder.id in paths:
            return paths[folder.id]
        parent = by_id.get(folder.parent_id) if folder.parent_id else None
        if "/" in folder.name or folder.id in seen or (folder.parent_id and parent is None):
            result = None
        elif parent is None:
            result = folder.name
        else:
            above = path(parent, seen | {folder.id})
            result = None if above is None else f"{above}/{folder.name}"
        paths[folder.id] = result
        return result

    named = [{"id": f.id, "path": p} for f in folders if (p := path(f)) is not None]
    named.sort(key=lambda item: item["path"].casefold())
    return named, len(folders) - len(named)


class LibraryPickers:
    def __init__(self, factory: ClientFactory) -> None:
        self.factory = factory
        self._projects: UserCache[list[dict[str, Any]]] = UserCache(
            self._load_projects, CACHE_SECONDS
        )

    async def projects(self, user: str, *, fresh: bool = False) -> dict[str, Any]:
        fetched_at, projects = await self._projects.get(user, "", fresh=fresh)
        return {"projects": projects, "fetched_at": fetched_at}

    async def _load_projects(self, user: str, _: str) -> list[dict[str, Any]]:
        async with self.factory.session(user) as client:
            return [_describe(p) async for p in client.projects.list(limit=PAGE_SIZE)]

    async def folders(self, user: str, project_id: str | None) -> dict[str, Any]:
        """The folders of `project_id`, or of the default project for None. A test credential's
        sandbox has no folders."""
        projects = (await self.projects(user))["projects"]
        if projects and all(p["sandbox"] for p in projects):
            return {"project": None, "sandbox": True, "folders": [], "unnamed": 0}
        if project_id is None:
            project = next((p for p in projects if p["default"]), None)
            if project is None:
                raise LookupError("The organization has no default project.")
        else:
            project = next((p for p in projects if p["id"] == project_id), None)
        async with self.factory.session(user) as client:
            if project is None:  # not in the cached list: a new project, or one we can't read
                project = _describe(await client.projects.get(project_id))
            listed = client.folders.list(project["id"], limit=PAGE_SIZE)
            folders, unnamed = folder_paths([folder async for folder in listed])
        return {"project": project, "sandbox": False, "folders": folders, "unnamed": unnamed}

    def forget(self, user: str) -> None:
        self._projects.forget(user)
