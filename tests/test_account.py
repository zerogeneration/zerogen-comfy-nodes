from __future__ import annotations

import asyncio
import json

import pytest

from tests.support import LIVE_KEY, TEST_KEY, wait_for_sign_in
from zerogen_comfy_nodes import apps
from zerogen_comfy_nodes.account import Account, AccountError
from zerogen_comfy_nodes.backend import Backend
from zerogen_comfy_nodes.clients import ClientFactory
from zerogen_comfy_nodes.credentials import CredentialStore
from zerogen_comfy_nodes.stub import StubApi


def sign_in(account: Account, *, test: bool = True, user: str = "default") -> dict:
    started = account.start_sign_in(user, test=test)
    assert wait_for_sign_in(account, started["id"], user)["state"] == "signed_in"
    return started


def test_signed_out(account: Account) -> None:
    summary = asyncio.run(account.summary("default"))
    assert summary["signed_in"] is False
    assert summary["sign_in_available"] and summary["test_sign_in_available"]
    assert summary["stub"] is True


def test_sign_in_with_the_test_app(account: Account, credentials: CredentialStore) -> None:
    started = sign_in(account, test=True)
    assert started["mode"] == "test"
    assert started["user_code"] and started["verification_uri"].startswith("https://")
    assert credentials.kind("default") == "signin"
    summary = asyncio.run(account.summary("default"))
    assert summary["signed_in"] and summary["credential"] == "signin"
    assert summary["mode"] == "test"
    assert summary["app"] == {"name": "ComfyUI (stub) test"}
    assert summary["sandbox_project"] == "proj_sandbox"


def test_sign_in_with_the_live_app(account: Account) -> None:
    sign_in(account, test=False)
    assert asyncio.run(account.summary("default", fresh=True))["mode"] == "live"


def test_the_sign_in_asks_for_the_pack_s_scopes(account: Account, stub: StubApi) -> None:
    sign_in(account)
    summary = asyncio.run(account.summary("default"))
    assert summary["scopes"] == sorted(apps.SCOPES)


def test_a_refused_sign_in_reports_why(account: Account, stub: StubApi) -> None:
    stub.auto_approve = False
    started = account.start_sign_in("default", test=True)
    stub.deny(started["user_code"])
    status = wait_for_sign_in(account, started["id"])
    assert status == {
        "state": "error",
        "error": {"code": "access_denied", "message": "The sign-in was refused."},
    }


def test_a_cancelled_sign_in_is_never_kept(
    account: Account, stub: StubApi, credentials: CredentialStore
) -> None:
    stub.auto_approve = False
    started = account.start_sign_in("default", test=True)
    account.cancel_sign_in(started["id"], "default")
    stub.approve(started["user_code"])  # too late: the person confirmed after Cancel
    assert wait_for_sign_in(account, started["id"])["state"] == "cancelled"
    assert credentials.kind("default") is None


def test_another_user_can_t_read_or_cancel_a_sign_in(account: Account, stub: StubApi) -> None:
    stub.auto_approve = False
    started = account.start_sign_in("alice_1", test=True)
    with pytest.raises(AccountError) as refused:
        account.sign_in_status(started["id"], "bob_2")
    assert refused.value.status == 404
    with pytest.raises(AccountError):
        account.cancel_sign_in(started["id"], "bob_2")
    account.cancel_sign_in(started["id"], "alice_1")


def test_an_address_without_the_comfyui_app_can_t_sign_in(tmp_path, stub: StubApi) -> None:
    backend = Backend("http://localhost:3000/v1", stub)
    credentials = CredentialStore(tmp_path, backend.base_url)
    account = Account(backend, credentials, ClientFactory(backend, credentials))
    with pytest.raises(AccountError) as refused:
        account.start_sign_in("default", test=True)
    assert refused.value.code == "login_unavailable"
    assert asyncio.run(account.summary("default"))["sign_in_available"] is False


def test_a_pasted_key_is_checked_then_kept(account: Account, credentials: CredentialStore) -> None:
    summary = asyncio.run(account.store_key("default", f" {LIVE_KEY} "))
    assert summary["credential"] == "api_key" and summary["mode"] == "live"
    assert summary["key_name"] == "Stub live key"
    assert credentials.read_api_key("default") == LIVE_KEY
    assert LIVE_KEY not in json.dumps(summary)


@pytest.mark.parametrize("key", ["", "sk-something-else", "zg_ short", "zg_test_revoked1"])
def test_a_bad_key_is_refused_and_not_kept(
    account: Account, stub: StubApi, credentials: CredentialStore, key: str
) -> None:
    stub.revoked_keys.add("zg_test_revoked1")
    with pytest.raises(AccountError) as refused:
        asyncio.run(account.store_key("default", key))
    assert refused.value.status == 400
    assert credentials.kind("default") is None


def test_a_key_replaces_a_sign_in_and_revokes_it(
    account: Account, stub: StubApi, credentials: CredentialStore
) -> None:
    sign_in(account)
    asyncio.run(account.store_key("default", TEST_KEY))
    assert not credentials.token_store("default").path.exists()
    assert stub.revoked_refresh_tokens == 1
    assert credentials.kind("default") == "api_key"


def test_a_sign_in_replaces_a_key(account: Account, credentials: CredentialStore) -> None:
    asyncio.run(account.store_key("default", TEST_KEY))
    sign_in(account)
    assert credentials.kind("default") == "signin"
    assert credentials.read_api_key("default") is None


def test_sign_out_forgets_and_revokes(
    account: Account, stub: StubApi, credentials: CredentialStore
) -> None:
    sign_in(account)
    summary = asyncio.run(account.sign_out("default"))
    assert summary["signed_in"] is False and "warning" not in summary
    assert stub.revoked_refresh_tokens == 1
    assert credentials.kind("default") is None


def test_the_environment_key_shows_as_such(
    account: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ZEROGEN_API_KEY", TEST_KEY)
    summary = asyncio.run(account.summary("default"))
    assert summary["credential"] == "env" and summary["mode"] == "test"


def test_switching_organization_sends_it_on_every_request(
    account: Account, credentials: CredentialStore
) -> None:
    sign_in(account)
    summary = asyncio.run(account.set_organization("default", "org_stub_other"))
    assert summary["organization"] == {"id": "org_stub_other", "name": "Stub Other Studio"}
    assert credentials.organization("default") == "org_stub_other"
    with pytest.raises(AccountError) as refused:
        asyncio.run(account.set_organization("default", "org_elsewhere"))
    assert refused.value.code == "invalid_organization"


def test_a_key_can_t_switch_organization(account: Account) -> None:
    asyncio.run(account.store_key("default", TEST_KEY))
    with pytest.raises(AccountError) as refused:
        asyncio.run(account.set_organization("default", "org_stub"))
    assert refused.value.code == "not_signed_in"


SIGNED_OUT = {
    "code": "signed_out",
    "message": "Signed out of ZeroGen. "
    "Open the ZeroGen account dialog in ComfyUI and sign in again.",
}


def test_a_withdrawn_sign_in_reads_as_signed_out(
    account: Account, stub: StubApi, credentials: CredentialStore
) -> None:
    sign_in(account)
    stub.withdraw_sign_ins()  # the refresh fails with invalid_grant
    summary = asyncio.run(account.summary("default", fresh=True))
    assert summary["signed_in"] is False
    assert summary["error"] == SIGNED_OUT
    assert credentials.kind("default") is None  # the SDK forgets a sign-in that can't refresh
    assert summary["credential"] is None


def test_a_sign_in_ended_in_zerogen_reads_as_signed_out(
    account: Account, stub: StubApi, credentials: CredentialStore
) -> None:
    sign_in(account)
    stub.end_sign_ins()  # /v1 answers invalid_token, even after a refresh
    summary = asyncio.run(account.summary("default", fresh=True))
    assert summary["signed_in"] is False
    assert summary["error"] == SIGNED_OUT
    assert summary["credential"] == "signin"


def test_an_expired_access_token_refreshes(account: Account, stub: StubApi) -> None:
    sign_in(account)
    stub.expire_access_tokens()
    assert asyncio.run(account.summary("default", fresh=True))["signed_in"] is True


def test_a_sign_in_left_waiting_can_t_replace_a_key_saved_after_it(
    account: Account, stub: StubApi, credentials: CredentialStore
) -> None:
    stub.auto_approve = False
    started = account.start_sign_in("default", test=True)
    asyncio.run(account.store_key("default", TEST_KEY))
    stub.approve(started["user_code"])
    assert wait_for_sign_in(account, started["id"])["state"] == "cancelled"
    assert credentials.kind("default") == "api_key"


def test_a_sign_in_out_of_reach_of_its_organization_can_pick_another(
    account: Account, stub: StubApi, credentials: CredentialStore
) -> None:
    sign_in(account)
    asyncio.run(account.set_organization("default", "org_stub_other"))
    stub.organizations[:] = [o for o in stub.organizations if o["id"] != "org_stub_other"]
    summary = asyncio.run(account.summary("default", fresh=True))
    assert summary["signed_in"] is False
    assert summary["error"] == {
        "code": "organization_not_selected",
        "message": "This sign-in can't act in that organization. "
        "GET /v1/me lists the organizations it can.",
    }
    assert [o["id"] for o in summary["organizations"]] == ["org_stub"]
    summary = asyncio.run(account.set_organization("default", "org_stub"))
    assert summary["signed_in"] and summary["organization"]["id"] == "org_stub"
