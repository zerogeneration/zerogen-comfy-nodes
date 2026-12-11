from __future__ import annotations

from pathlib import Path

import pytest

from zerogen_comfy_nodes import apps
from zerogen_comfy_nodes.account import Account
from zerogen_comfy_nodes.backend import Backend
from zerogen_comfy_nodes.clients import ClientFactory
from zerogen_comfy_nodes.credentials import CredentialStore
from zerogen_comfy_nodes.stub import StubApi


@pytest.fixture(autouse=True)
def _no_ambient_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("ZEROGEN_API_KEY", "ZEROGEN_BASE_URL", "ZEROGEN_COMFY_BACKEND"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def stub() -> StubApi:
    return StubApi()


@pytest.fixture
def backend(stub: StubApi) -> Backend:
    return Backend(apps.STUB, stub)


@pytest.fixture
def credentials(tmp_path: Path, backend: Backend) -> CredentialStore:
    return CredentialStore(tmp_path / "__zerogen", backend.base_url)


@pytest.fixture
def factory(backend: Backend, credentials: CredentialStore) -> ClientFactory:
    return ClientFactory(backend, credentials)


@pytest.fixture
def account(backend: Backend, credentials: CredentialStore, factory: ClientFactory) -> Account:
    return Account(backend, credentials, factory)
