"""What the Library nodes do when they execute, apart from ComfyUI: Find Assets searches, and Load
Asset checks access and fetches the file. `nodes.py` holds the ComfyUI side.

- **Find Assets** runs `assets.search` with the node's filters (design section 3). A folder is a
  path, looked up and never made; labels are names, which must exist, since only owners and
  admins make labels. Its fingerprint is the IDs it finds, so ComfyUI re-runs what's downstream
  only when the result changes (design section 5).
- **Load Asset** reads the asset every time it executes, even when its file is already here, so
  a revoked key, a member who left or a deleted asset stops loading: the cache saves bytes, not
  permission (design section 4). An asset's bytes never change, so its file is fetched once.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from zerogen import ZeroGenError

from .engine import NodeSession
from .outputs import AssetRef
from .run_node import SAFE_ID, download_file

T = TypeVar("T")

FAVORITES = {"any": None, "favorites": True, "not favorites": False}
TYPES = ("any", "image", "video", "audio")
SORTS = ("newest", "oldest")
MAX_FOUND = 100
SEARCH_PAGE = 50
"""The API's largest page of assets."""
LABEL_PAGE = 100
LOADABLE = ("image", "video", "audio")


@dataclass(frozen=True)
class FindValues:
    """Find Assets' values, as ComfyUI passes them."""

    project: str = ""
    folder: str = ""
    labels: str = ""
    """Label names, separated by commas; an asset with any of them matches."""
    favorite: str = "any"
    type: str = "any"
    name: str = ""
    sort: str = "newest"
    count: int = 1
    index: int = 0
    """0 returns every asset found; N returns only the Nth."""


@dataclass(frozen=True)
class LoadedAsset:
    ref: AssetRef
    path: Path
    """The asset's file, in the folder Load Asset was given."""
    name: str
    """Untrusted text."""
    prompt: str
    """The prompt that made it, or ""; untrusted text."""


def label_names(text: str) -> list[str]:
    return [name.strip() for name in text.split(",") if name.strip()]


def check_find(values: FindValues) -> bool | str:
    """What ComfyUI can check before queuing; the API checks the rest."""
    if len(values.name.strip()) == 1:
        return "name: search with at least two characters, or leave it blank."
    if values.favorite not in FAVORITES or values.type not in TYPES or values.sort not in SORTS:
        return "favorite, type or sort has a value Find Assets doesn't know."
    if not 1 <= values.count <= MAX_FOUND or not 0 <= values.index <= MAX_FOUND:
        return f"count is 1 to {MAX_FOUND}, and index 0 to {MAX_FOUND}."
    return True


def check_asset_id(value: str) -> bool | str:
    """True for a blank ID (a wired asset may give one) or one shaped like an asset ID."""
    if value.strip() and not SAFE_ID.fullmatch(value.strip()):
        return f"{value!r} isn't a ZeroGen asset ID; Pick asset… finds one."
    return True


def asset_to_load(asset_id: str, assets: Sequence[AssetRef] | None) -> str:
    """The ID Load Asset loads: a wired asset's, else the typed or picked one."""
    if assets is not None:
        if len(assets) != 1:
            raise ValueError(
                f"Load Asset loads one asset, and was given {len(assets)}. Set Find Assets to a "
                "list, or pick one with its index."
            )
        return assets[0].id
    if not asset_id.strip():
        raise ValueError("Pick an asset, or wire one into asset.")
    return asset_id.strip()


async def find_assets(session: NodeSession, values: FindValues) -> tuple[AssetRef, ...]:
    """The assets matching `values`, in order. Raises `LookupError` when none match."""
    session.progress.update("searching")
    project = values.project.strip() or session.settings.project
    project_id = await session.destinations.project(project)
    folder_id = None
    if values.folder.strip():
        folder_id = await session.destinations.existing_folder(project, values.folder)
    labels = await label_ids(session, label_names(values.labels))
    wanted = values.index or values.count
    search = session.client.assets.search(
        project_id=project_id,
        folder_id=folder_id,
        favorite=FAVORITES[values.favorite],
        label_id=labels or None,
        q=values.name.strip() or None,
        type=None if values.type == "any" else values.type,  # type: ignore[arg-type]
        sort=values.sort,  # type: ignore[arg-type]
        limit=min(wanted, SEARCH_PAGE),
    )
    found = await session.watch(_first(search, wanted))
    if not found:
        raise LookupError("No ZeroGen asset matches Find Assets' filters.")
    if values.index:
        if len(found) < values.index:
            raise LookupError(f"Only {len(found)} assets match, so there's no #{values.index}.")
        found = found[values.index - 1 : values.index]
    return tuple(AssetRef(a.id, a.mime_type, a.run_id, a.output_index) for a in found)


async def label_ids(session: NodeSession, names: list[str]) -> list[str]:
    """The IDs of the organization's labels with these names, ignoring case. Raises
    `LookupError` for a name no label has: the pack never makes labels."""
    if not names:
        return []
    labels = await session.watch(_first(session.client.labels.list(limit=LABEL_PAGE), None))
    by_name: dict[str, list[str]] = {}
    for label in labels:
        by_name.setdefault(label.name.casefold(), []).append(label.id)
    missing = [name for name in names if name.casefold() not in by_name]
    if missing:
        raise LookupError(
            f"Your organization has no label named {', '.join(missing)}. Owners and admins make "
            "labels in ZeroGen."
        )
    ids = [label for name in names for label in by_name[name.casefold()]]
    return list(dict.fromkeys(ids))


async def load_asset(session: NodeSession, asset_id: str, folder: Path) -> LoadedAsset:
    """Reads the asset, which checks the credential may, then fetches its file into `folder`
    unless an earlier queue did."""
    session.progress.update("reading", asset_id)
    try:
        detail = await session.watch(session.client.assets.get(asset_id))
    except ZeroGenError as error:
        if error.status == 404:
            raise LookupError(
                f"ZeroGen has no asset {asset_id} that you can read; it may have been deleted."
            ) from error
        raise
    kind = detail.mime_type.split("/", 1)[0]
    if kind not in LOADABLE:
        raise ValueError(f"Load Asset loads images, video and audio; {asset_id} is {detail.type}.")
    ref = AssetRef(detail.id, detail.mime_type, detail.run_id, detail.output_index)
    session.progress.update("downloading", asset_id)
    path = await download_file(session, ref, folder)
    return LoadedAsset(ref, path, detail.name, detail.prompt or "")


async def _first(items: AsyncIterator[T], count: int | None) -> list[T]:
    """Up to `count` items, or all of them for None."""
    found: list[T] = []
    async for item in items:
        found.append(item)
        if count is not None and len(found) >= count:
            break
    return found
