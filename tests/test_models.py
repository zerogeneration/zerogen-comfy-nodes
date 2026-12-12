from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from tests.support import TEST_KEY, wait_for_sign_in
from zerogen_comfy_nodes import models
from zerogen_comfy_nodes import stub as stub_module
from zerogen_comfy_nodes.account import Account
from zerogen_comfy_nodes.clients import ClientFactory, NotSignedIn
from zerogen_comfy_nodes.credentials import CredentialStore
from zerogen_comfy_nodes.models import ModelCatalog, check_model_id
from zerogen_comfy_nodes.stub import StubApi


@pytest.mark.parametrize(
    "value",
    [
        "openai/gpt-image-2/generate",
        "black-forest-labs/flux-2-pro/edit",
        "alibaba/happy-wan-prime/extend-video",
        "maker/model.v2/variant/op",
        " openai/gpt-image-2/generate ",
    ],
)
def test_model_ids_pass(value: str) -> None:
    assert check_model_id(value) is True


@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        None,
        3,
        "gpt-image-2",
        "openai/gpt-image-2",
        "OpenAI/GPT/Generate",
        "openai/gpt image/generate",
        "openai//generate",
        "a/b/" + "c" * 200,
    ],
)
def test_other_values_are_refused_with_a_reason(value: object) -> None:
    reason = check_model_id(value)
    assert isinstance(reason, str) and "model" in reason


def test_the_picker_key_matches_the_test_probe_and_the_front_end() -> None:
    root = Path(__file__).parent.parent
    assert models.PICKER == "zerogen_model_picker"
    assert f'"{models.PICKER}"' in (root / "tests/comfyui/probe_pack/__init__.py").read_text(
        "utf-8"
    )
    assert f'"{models.PICKER}"' in (root / "web/zerogen.js").read_text("utf-8")


def models_calls(stub: StubApi) -> int:
    return sum(path == "/v1/models" for _, path in stub.calls)


def test_the_catalog_reads_every_page_once(
    factory: ClientFactory,
    credentials: CredentialStore,
    stub: StubApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(models, "PAGE_SIZE", 2)
    credentials.store_api_key("default", TEST_KEY)
    catalog = ModelCatalog(factory)

    async def scenario() -> None:
        first = await catalog.list("default", "image")
        assert [m["id"] for m in first["models"]] == [
            "stub/still-1/generate",
            "stub/still-1/edit",
            "stub/still-0/generate",
        ]
        deprecated = first["models"][2]
        assert deprecated["status"] == "deprecated"
        assert deprecated["sunset_at"].startswith("2027-01-31")
        assert models_calls(stub) == 2  # two pages of two
        await catalog.list("default", "image")
        assert models_calls(stub) == 2  # cached
        await catalog.list("default", "image", fresh=True)
        assert models_calls(stub) == 4

    asyncio.run(scenario())


def test_requests_at_once_share_one_load(
    factory: ClientFactory, credentials: CredentialStore, stub: StubApi
) -> None:
    credentials.store_api_key("default", TEST_KEY)
    catalog = ModelCatalog(factory)

    async def scenario() -> None:
        lists = await asyncio.gather(*(catalog.list("default", "video") for _ in range(5)))
        assert len({len(listed["models"]) for listed in lists}) == 1
        assert models_calls(stub) == 1

    asyncio.run(scenario())


def test_without_a_credential_nothing_is_cached(
    factory: ClientFactory, credentials: CredentialStore
) -> None:
    catalog = ModelCatalog(factory)

    async def scenario() -> None:
        with pytest.raises(NotSignedIn):
            await catalog.list("default", "image")
        credentials.store_api_key("default", TEST_KEY)
        assert (await catalog.list("default", "image"))["models"]

    asyncio.run(scenario())


def test_a_change_of_organization_drops_the_user_s_catalog(account: Account) -> None:
    catalog = ModelCatalog(account.factory)
    account.on_change.append(catalog.forget)
    sign_in = account.start_sign_in("default", test=True)
    assert wait_for_sign_in(account, sign_in["id"])["state"] == "signed_in"

    async def scenario() -> None:
        ids = [m["id"] for m in (await catalog.list("default", "image"))["models"]]
        assert "stub/still-1/edit" in ids
        await account.set_organization("default", "org_stub_other")
        ids = [m["id"] for m in (await catalog.list("default", "image"))["models"]]
        assert "stub/still-1/edit" not in ids

    asyncio.run(scenario())


def test_account_changes_reach_listeners(account: Account) -> None:
    changed: list[str] = []
    account.on_change.append(changed.append)

    async def scenario() -> None:
        await account.store_key("alice_1", TEST_KEY)
        await account.sign_out("alice_1")

    asyncio.run(scenario())
    assert changed == ["alice_1", "alice_1"]


def test_a_load_a_refresh_replaced_can_t_overwrite_it(
    factory: ClientFactory,
    credentials: CredentialStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    credentials.store_api_key("default", TEST_KEY)
    catalog = ModelCatalog(factory)
    session = factory.session
    sessions = 0

    async def scenario() -> None:
        gate = asyncio.Event()

        @contextlib.asynccontextmanager
        async def slow_first(user: str | None, **options: Any) -> AsyncIterator[Any]:
            nonlocal sessions
            sessions += 1
            first = sessions == 1
            async with session(user, **options) as client:
                yield client
            if first:
                await gate.wait()  # the first load has read the catalog, and ends last

        monkeypatch.setattr(factory, "session", slow_first)
        stale = asyncio.ensure_future(catalog.list("default", "image"))
        await asyncio.sleep(0.05)
        monkeypatch.setattr(stub_module, "CATALOG", stub_module.CATALOG[:1])
        fresh = await catalog.list("default", "image", fresh=True)
        assert [m["id"] for m in fresh["models"]] == ["stub/still-1/generate"]
        gate.set()
        await stale
        cached = await catalog.list("default", "image")
        assert [m["id"] for m in cached["models"]] == ["stub/still-1/generate"]

    asyncio.run(scenario())
