from __future__ import annotations

import asyncio

import pytest

from tests.support import TEST_KEY, wait_for_sign_in
from zerogen_comfy_nodes.account import Account
from zerogen_comfy_nodes.clients import ClientFactory, NotSignedIn, PromptClients, SignedOut
from zerogen_comfy_nodes.credentials import CredentialStore
from zerogen_comfy_nodes.stub import StubApi
from zerogen_comfy_nodes.version import USER_AGENT


def test_no_credential_is_not_signed_in(factory: ClientFactory) -> None:
    with pytest.raises(NotSignedIn):
        factory.options("default")


def test_a_key_client_sends_the_key_and_names_the_pack(
    factory: ClientFactory, credentials: CredentialStore, stub: StubApi
) -> None:
    credentials.store_api_key("default", TEST_KEY)
    seen: list[str] = []
    handle = stub.handle

    def spy(request):  # type: ignore[no-untyped-def]
        seen.append(request.headers["User-Agent"])
        return handle(request)

    stub.handle = spy  # type: ignore[method-assign]

    async def main() -> str:
        async with factory.session("default") as client:
            return (await client.me()).organization.id

    assert asyncio.run(main()) == "org_stub"
    assert seen[0].startswith(USER_AGENT + " zerogen-python/0.6.")


def test_a_prompt_shares_one_client_and_closes_it_after_the_last_node(
    factory: ClientFactory, credentials: CredentialStore
) -> None:
    credentials.store_api_key("default", TEST_KEY)
    clients = PromptClients(factory)

    async def node(results: list[object]) -> None:
        async with clients.lease("prompt-1", "default") as client:
            await client.me()
            results.append(client)
            await asyncio.sleep(0.01)

    async def main() -> list[object]:
        results: list[object] = []
        await asyncio.gather(*(node(results) for _ in range(5)))
        return results

    results = asyncio.run(main())
    assert len(results) == 5
    assert len({id(c) for c in results}) == 1
    assert clients.open_count() == 0


def test_each_prompt_gets_a_new_client_on_its_own_loop(
    factory: ClientFactory, credentials: CredentialStore
) -> None:
    credentials.store_api_key("default", TEST_KEY)
    clients = PromptClients(factory)

    async def prompt(prompt_id: str) -> str:
        async with clients.lease(prompt_id, "default") as client:
            return (await client.me()).organization.id

    # ComfyUI runs each prompt under its own asyncio.run; a client kept across them would fail.
    assert asyncio.run(prompt("p1")) == asyncio.run(prompt("p2")) == "org_stub"
    assert clients.open_count() == 0


def test_users_in_one_prompt_get_their_own_clients(
    factory: ClientFactory, credentials: CredentialStore
) -> None:
    credentials.store_api_key("alice_1", TEST_KEY)
    credentials.store_api_key("bob_2", TEST_KEY)
    clients = PromptClients(factory)

    async def main() -> bool:
        async with clients.lease("p", "alice_1") as a, clients.lease("p", "bob_2") as b:
            return a is not b and clients.open_count() == 2

    assert asyncio.run(main())


def test_a_failed_open_reaches_every_waiting_node(factory: ClientFactory) -> None:
    clients = PromptClients(factory)

    async def node() -> None:
        async with clients.lease("p", "default"):
            pass

    async def main() -> list[object]:
        return await asyncio.gather(node(), node(), return_exceptions=True)

    assert all(isinstance(r, NotSignedIn) for r in asyncio.run(main()))
    assert clients.open_count() == 0


def test_a_cancelled_node_still_releases_the_client(
    factory: ClientFactory, credentials: CredentialStore
) -> None:
    credentials.store_api_key("default", TEST_KEY)
    clients = PromptClients(factory)

    async def node() -> None:
        async with clients.lease("p", "default"):
            await asyncio.sleep(10)

    async def main() -> None:
        task = asyncio.create_task(node())
        await asyncio.sleep(0.5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    assert clients.open_count() == 0


def test_a_node_that_ends_at_once_leaves_the_client_open_for_the_others(
    factory: ClientFactory, credentials: CredentialStore
) -> None:
    credentials.store_api_key("default", TEST_KEY)
    clients = PromptClients(factory)

    async def node(work: bool) -> str | None:
        async with clients.lease("p", "default") as client:
            return (await client.me()).organization.id if work else None

    async def main() -> list[str | None]:
        # The first node to open the client ends before the others resume from waiting for it.
        return await asyncio.gather(node(False), node(True), node(True))

    assert asyncio.run(main()) == [None, "org_stub", "org_stub"]
    assert clients.open_count() == 0


@pytest.mark.parametrize("ending", ["end_sign_ins", "withdraw_sign_ins"])
def test_a_node_whose_sign_in_ended_says_it_s_signed_out(
    account: Account, factory: ClientFactory, stub: StubApi, ending: str
) -> None:
    # end_sign_ins: /v1 answers invalid_token. withdraw_sign_ins: the refresh fails.
    started = account.start_sign_in("default", test=True)
    assert wait_for_sign_in(account, started["id"])["state"] == "signed_in"
    getattr(stub, ending)()
    clients = PromptClients(factory)

    shown: list[str] = []

    async def node() -> None:
        async with clients.lease("prompt-1", "default") as client:
            try:
                await client.me()
            except Exception as error:
                shown.append(str(error))  # a node's line says the error inside its lease
                raise

    with pytest.raises(SignedOut):
        asyncio.run(node())
    assert shown == [
        "Signed out of ZeroGen. Open the ZeroGen account dialog in ComfyUI and sign in again."
    ]
    assert clients.open_count() == 0
