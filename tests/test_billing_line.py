"""What a run node's last line says about money, against the stub: /v1 settles a run's billing
after the run ends."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_submit import LIVE_KEY, STILL, within
from zerogen_comfy_nodes.clients import ClientFactory
from zerogen_comfy_nodes.credentials import CredentialStore
from zerogen_comfy_nodes.engine import NodeSession
from zerogen_comfy_nodes.outputs import billing_text
from zerogen_comfy_nodes.run_node import RunValues, _final_info, run_image
from zerogen_comfy_nodes.stub import StubApi

LANDED = "; it landed in Unfiled in Default"


@pytest.fixture(autouse=True)
def live(credentials: CredentialStore) -> None:
    credentials.store_api_key("default", LIVE_KEY)


def held(hold: str | None) -> SimpleNamespace:
    return SimpleNamespace(
        mode="platform",
        state="held",
        held_micro_usd=9_100,
        hold=None if hold is None else SimpleNamespace(state=hold),
    )


def test_a_hold_says_where_its_settling_stands() -> None:
    assert billing_text(held("running")) == "$0.0091 held (a hold is not a charge)"
    assert billing_text(held(None)) == "$0.0091 held (a hold is not a charge)"
    assert billing_text(held("ended")) == "$0.0091 held until it settles (a hold is not a charge)"
    assert billing_text(held("needs_attention")) == (
        "$0.0091 held; ZeroGen is checking why it hasn't settled"
    )


def test_a_run_settled_by_the_downloads_ends_on_its_charge(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    stub.settle_seconds = 3600

    async def work(session: NodeSession) -> tuple[str, str]:
        result = await session.run("image", {"model": STILL, "prompt": "a"}, take=1)
        assert result.run.billing.state == "held"  # read as it ended
        stub.runs[result.run.id].settle_seconds = 0  # settled meanwhile
        return result.run.id, await _final_info(session, RunValues(STILL, "a"), result)

    run_id, info = within(factory, tmp_path, work)
    assert info == f"{run_id} · succeeded · 1 of 1 outputs · charged $0.04{LANDED}"


def test_a_run_not_settled_yet_says_so(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    stub.settle_seconds = 3600
    result = within(factory, tmp_path, lambda session: run_image(session, RunValues(STILL, "a")))
    assert result.info.endswith(
        "succeeded · 1 of 1 outputs · $0.04 held until it settles (a hold is not a charge)" + LANDED
    )
    run_id = result.assets[0].run_id
    assert stub.calls.count(("GET", f"/v1/runs/{run_id}")) == 1  # once more, after the downloads


def test_a_reused_or_settled_run_isn_t_read_again(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    values = RunValues(STILL, "a", take=1)
    first = within(factory, tmp_path, lambda session: run_image(session, values))
    assert first.info.endswith("charged $0.04" + LANDED)
    run_id = first.assets[0].run_id
    reads = stub.calls.count(("GET", f"/v1/runs/{run_id}"))
    again = within(factory, tmp_path, lambda session: run_image(session, values))
    assert "reused an earlier take" in again.info
    assert stub.calls.count(("GET", f"/v1/runs/{run_id}")) == reads + 1  # the journal's one read
