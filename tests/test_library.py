"""The project and folder pickers' reads, against the stub."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace as N

import pytest
from zerogen import ZeroGenError

from tests.support import TEST_KEY
from zerogen_comfy_nodes import library
from zerogen_comfy_nodes.clients import ClientFactory
from zerogen_comfy_nodes.credentials import CredentialStore
from zerogen_comfy_nodes.library import LibraryPickers, folder_paths
from zerogen_comfy_nodes.stub import StubApi

LIVE_KEY = "zg_live_" + "l" * 24
EXTRA_PROJECTS = 250


@pytest.fixture
def stub() -> StubApi:
    return StubApi(extra_projects=EXTRA_PROJECTS)


def projects_calls(stub: StubApi) -> int:
    return sum(path == "/v1/projects" for _, path in stub.calls)


def make_folders(factory: ClientFactory, project: str, *paths: str) -> None:
    async def main() -> None:
        async with factory.session("default") as client:
            for path in paths:
                await client.folders.ensure_path(project, path)

    asyncio.run(main())


def test_the_picker_keys_match_the_front_end() -> None:
    script = (Path(__file__).parent.parent / "web/zerogen.js").read_text("utf-8")
    assert f'"{library.PROJECT_PICKER}"' in script and f'"{library.FOLDER_PICKER}"' in script


def test_folders_get_paths_from_the_root() -> None:
    folders = [
        N(id="f3", parent_id="f2", name="anim"),
        N(id="f1", parent_id=None, name="SH010"),
        N(id="f2", parent_id="f1", name="plates"),
        N(id="f4", parent_id=None, name="a/b"),  # can't be named by a path
        N(id="f5", parent_id="f4", name="inside"),
        N(id="f6", parent_id="gone", name="orphan"),
        N(id="f7", parent_id=None, name="comps"),
    ]
    named, unnamed = folder_paths(folders)
    assert [f["path"] for f in named] == ["comps", "SH010", "SH010/plates", "SH010/plates/anim"]
    assert named[3]["id"] == "f3" and unnamed == 3


def test_hundreds_of_projects_are_read_by_page_and_cached(
    factory: ClientFactory, credentials: CredentialStore, stub: StubApi
) -> None:
    credentials.store_api_key("default", LIVE_KEY)
    pickers = LibraryPickers(factory)

    async def scenario() -> None:
        listed = (await pickers.projects("default"))["projects"]
        assert len(listed) == EXTRA_PROJECTS + 2 and projects_calls(stub) == 3  # pages of 100
        assert listed[0] == {
            "id": "proj_default",
            "name": "Default",
            "slug": "default",
            "default": True,
            "sandbox": False,
        }
        await pickers.projects("default")
        assert projects_calls(stub) == 3  # cached
        await pickers.projects("default", fresh=True)
        assert projects_calls(stub) == 6
        pickers.forget("default")
        await pickers.projects("default")
        assert projects_calls(stub) == 9

    asyncio.run(scenario())


def test_a_project_s_folders_by_path(
    factory: ClientFactory, credentials: CredentialStore, stub: StubApi
) -> None:
    credentials.store_api_key("default", LIVE_KEY)
    make_folders(factory, "proj_default", "SH010/plates", "SH020")
    make_folders(factory, "proj_other", "elsewhere")
    pickers = LibraryPickers(factory)

    async def scenario() -> None:
        default = await pickers.folders("default", None)
        assert default["project"]["id"] == "proj_default" and default["sandbox"] is False
        assert [f["path"] for f in default["folders"]] == ["SH010", "SH010/plates", "SH020"]
        other = await pickers.folders("default", "proj_other")
        assert [f["path"] for f in other["folders"]] == ["elsewhere"]
        # A project made since the list was cached is read on its own.
        stub.projects["proj_new"] = {**stub.projects["proj_other"], "name": "New"}
        new = await pickers.folders("default", "proj_new")
        assert new["project"]["name"] == "New" and new["folders"] == []
        with pytest.raises(ZeroGenError) as missing:
            await pickers.folders("default", "proj_nope")
        assert missing.value.status == 404

    asyncio.run(scenario())


def test_a_test_credential_s_sandbox_has_no_folders(
    factory: ClientFactory, credentials: CredentialStore, stub: StubApi
) -> None:
    credentials.store_api_key("default", TEST_KEY)
    pickers = LibraryPickers(factory)

    async def scenario() -> None:
        projects = (await pickers.projects("default"))["projects"]
        assert [p["id"] for p in projects] == ["proj_sandbox"] and projects[0]["sandbox"]
        folders = await pickers.folders("default", None)
        assert folders == {"project": None, "sandbox": True, "folders": [], "unnamed": 0}
        assert ("GET", "/v1/folders") not in stub.calls

    asyncio.run(scenario())
