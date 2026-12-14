"""A sign-in that ended in ZeroGen, along the path a ZeroGen Image node takes: its quote line,
then its run inside the prompt's lease, which ends its status line with the error."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient

from tests.support import wait_for_sign_in
from tests.test_routes import body, serve
from zerogen_comfy_nodes.account import Account
from zerogen_comfy_nodes.clients import ClientFactory, PromptClients, SignedOut
from zerogen_comfy_nodes.engine import NodeSession, Progress, Watcher
from zerogen_comfy_nodes.journal import Journal
from zerogen_comfy_nodes.run_node import RunValues, run_image
from zerogen_comfy_nodes.settings import DEFAULTS
from zerogen_comfy_nodes.stub import StubApi

SIGNED_OUT = "Signed out of ZeroGen. Open the ZeroGen account dialog in ComfyUI and sign in again."
ENDINGS = [
    "end_sign_ins",  # /v1 answers invalid_token, even after a refresh
    "withdraw_sign_ins",  # the refresh fails with invalid_grant: LoginError login_ended
]


def signed_in_then(account: Account, stub: StubApi, ending: str) -> None:
    started = account.start_sign_in("default", test=True)
    assert wait_for_sign_in(account, started["id"])["state"] == "signed_in"
    getattr(stub, ending)()


@pytest.mark.parametrize("ending", ENDINGS)
def test_the_quote_line_says_signed_out(account: Account, stub: StubApi, ending: str) -> None:
    signed_in_then(account, stub, ending)

    async def scenario(client: TestClient) -> None:
        image = {"capability": "image", "model_id": "stub/still-1/generate", "prompt": "a"}
        refused = await client.post("/zerogen/quote", json=image)
        assert refused.status == 401
        assert (await body(refused))["error"] == {
            "code": "not_signed_in",
            "message": SIGNED_OUT,
        }

    serve(account, scenario)


@pytest.mark.parametrize("ending", ENDINGS)
def test_the_run_s_line_says_signed_out(
    account: Account, factory: ClientFactory, stub: StubApi, tmp_path: Path, ending: str
) -> None:
    signed_in_then(account, stub, ending)
    clients = PromptClients(factory)
    said: list[str] = []

    async def node() -> None:
        async with clients.lease("prompt-1", "default") as client:
            session = NodeSession(
                user="default",
                client=client,
                settings=DEFAULTS,
                journal=Journal(tmp_path / "journal.json"),
                watch=Watcher(lambda: False, lambda: None, (), check_seconds=0.01),
                progress=Progress(said.append),
            )
            try:
                await run_image(session, RunValues("stub/still-1/generate", prompt="a"))
            except BaseException as error:
                session.report(error)  # as the node does
                raise

    with pytest.raises(SignedOut):
        asyncio.run(node())
    assert said[-1] == f"ZeroGen: {SIGNED_OUT}"
