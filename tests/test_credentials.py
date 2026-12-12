from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tests.support import TEST_KEY
from zerogen_comfy_nodes import apps
from zerogen_comfy_nodes.credentials import CredentialStore, UnknownUser, address_slug


def test_each_user_and_address_has_its_own_folder(tmp_path: Path) -> None:
    production = CredentialStore(tmp_path, apps.PRODUCTION)
    staging = CredentialStore(tmp_path, apps.STAGING)
    production.store_api_key("alice_0b5e", TEST_KEY)
    assert (tmp_path / "alice_0b5e" / "api.zerogen.com_v1" / "api-key").is_file()
    assert production.kind("alice_0b5e") == "api_key"
    assert production.kind("bob_77aa") is None
    assert staging.kind("alice_0b5e") is None


@pytest.mark.parametrize("user", ["", "../alice", "a/b", "__zerogen", "a b", "x" * 201])
def test_a_user_id_comfyui_couldnt_make_is_refused(tmp_path: Path, user: str) -> None:
    store = CredentialStore(tmp_path, apps.PRODUCTION)
    if user == "__zerogen":
        # ComfyUI refuses system users itself; the name is still a plain folder here.
        assert store.folder(user).parent.name == "__zerogen"
        return
    with pytest.raises(UnknownUser):
        store.folder(user)


def test_the_environment_key_comes_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = CredentialStore(tmp_path, apps.PRODUCTION)
    store.store_api_key("default", TEST_KEY)
    monkeypatch.setenv("ZEROGEN_API_KEY", "zg_live_fromtheenvironment")
    assert store.kind("default") == "env"
    assert store.read_api_key("default") == "zg_live_fromtheenvironment"


def test_a_stored_key_outranks_a_sign_in_file(tmp_path: Path) -> None:
    store = CredentialStore(tmp_path, apps.PRODUCTION)
    store.token_store("default").save("{}")
    assert store.kind("default") == "signin"
    store.store_api_key("default", f"  {TEST_KEY}\n")
    assert store.kind("default") == "api_key"
    assert store.read_api_key("default") == TEST_KEY
    assert store.forget_api_key("default")
    assert not store.forget_api_key("default")
    assert store.kind("default") == "signin"


def test_organization_choice(tmp_path: Path) -> None:
    store = CredentialStore(tmp_path, apps.PRODUCTION)
    assert store.organization("default") is None
    store.set_organization("default", "org_1")
    assert store.organization("default") == "org_1"
    store.set_organization("default", None)
    assert store.organization("default") is None


def test_address_slug() -> None:
    assert address_slug("https://api.zerogen-staging.com/v1") == "api.zerogen-staging.com_v1"
    assert address_slug("http://localhost:3000/v1") == "localhost_3000_v1"


def test_writes_from_two_requests_at_once_don_t_mix(credentials: CredentialStore) -> None:
    def switch(index: int) -> None:
        credentials.set_organization("default", f"org_{index % 2}")

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(switch, range(64)))
    assert credentials.organization("default") in ("org_0", "org_1")
    assert not list(credentials.folder("default").glob("*.partial"))
