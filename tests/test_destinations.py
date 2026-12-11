from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from tests.support import TEST_KEY
from zerogen_comfy_nodes.clients import ClientFactory
from zerogen_comfy_nodes.credentials import CredentialStore
from zerogen_comfy_nodes.destinations import Destinations
from zerogen_comfy_nodes.engine import Watcher
from zerogen_comfy_nodes.stub import StubApi

LIVE_KEY = "zg_live_" + "d" * 24


def resolve(factory: ClientFactory, work: Callable[[Destinations], Awaitable[Any]]) -> Any:
    async def main() -> Any:
        async with factory.session("default") as client:
            watch = Watcher(lambda: False, lambda: None, (), check_seconds=0.01)
            return await work(Destinations(client, watch))

    return asyncio.run(main())


def test_live_destinations_read_once(
    factory: ClientFactory, credentials: CredentialStore, stub: StubApi
) -> None:
    credentials.store_api_key("default", LIVE_KEY)

    async def work(destinations: Destinations) -> Any:
        return (
            await destinations.project(None),
            await destinations.project(None),
            await destinations.project("proj_other"),
            await destinations.folder(None, "SH010/anim"),
            await destinations.folder(None, "SH010/anim"),
            await destinations.folder("proj_other", None),
        )

    default, again, other, folder, same, none = resolve(factory, work)
    assert (default, again, other, none) == ("proj_default", "proj_default", "proj_other", None)
    assert folder == same and stub.folders[folder]["name"] == "anim"
    assert stub.calls.count(("GET", "/v1/me")) == 1
    assert stub.calls.count(("GET", "/v1/projects")) == 1
    assert stub.calls.count(("POST", "/v1/folders")) == 2  # SH010, then anim, once


def test_a_test_credential_has_only_its_sandbox(
    factory: ClientFactory, credentials: CredentialStore, stub: StubApi
) -> None:
    credentials.store_api_key("default", TEST_KEY)

    async def work(destinations: Destinations) -> Any:
        return await destinations.project("proj_other"), await destinations.folder(None, "a/b")

    assert resolve(factory, work) == (None, None)
    assert ("POST", "/v1/folders") not in stub.calls
