"""Each ComfyUI user's ZeroGen credential, kept in ComfyUI's system user directory.

Layout, under `user/__zerogen` (ComfyUI never serves a `__` directory over HTTP):

    <comfy user>/<api address>/api-key        a pasted API key
    <comfy user>/<api address>/signin.json    a Sign in with ZeroGen (the SDK's FileTokenStore)
    <comfy user>/<api address>/account.json   the organization a sign-in acts in

A user holds at most one stored credential per API address: storing a key ends the sign-in, and
signing in forgets the key. `ZEROGEN_API_KEY` in ComfyUI's environment comes first, for everyone,
as it does in the SDK. Nothing here returns a secret except `read_api_key`, which only the client
factory calls, and nothing logs one.

`comfy-user` isn't authentication: anyone who can reach ComfyUI can send another user's ID. Per-user
credentials attribute work among trusted artists; they don't isolate them.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Literal

from zerogen import FileTokenStore

Kind = Literal["env", "api_key", "signin"]

_USER = re.compile(r"[A-Za-z0-9_-]{1,200}")
"""ComfyUI's user IDs: `default`, or a name reduced to these characters plus a UUID."""

ENV_KEY = "ZEROGEN_API_KEY"


class UnknownUser(ValueError):
    """A user ID that isn't one ComfyUI could have made, so it can't name a folder."""


def address_slug(base_url: str) -> str:
    """`https://api.zerogen.com/v1` becomes `api.zerogen.com_v1`, as the SDK names its files."""
    return re.sub(r"[^A-Za-z0-9.-]+", "_", base_url.partition("://")[2]).strip("_") or "_"


class CredentialStore:
    def __init__(self, root: str | os.PathLike[str], base_url: str) -> None:
        self.root = Path(root)
        self.base_url = base_url.rstrip("/")

    def folder(self, user: str) -> Path:
        """This user's folder for the API address, created on first use."""
        if not _USER.fullmatch(user):
            raise UnknownUser(f"Not a ComfyUI user ID: {user!r}")
        path = self.root / user / address_slug(self.base_url)
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        return path

    def kind(self, user: str) -> Kind | None:
        """Which credential this user's requests use, without reading a secret."""
        if os.environ.get(ENV_KEY):
            return "env"
        folder = self.folder(user)
        if (folder / "api-key").is_file():
            return "api_key"
        if (folder / "signin.json").is_file():
            return "signin"
        return None

    def read_api_key(self, user: str) -> str | None:
        """The key requests use: the environment's, else the stored one."""
        env = os.environ.get(ENV_KEY)
        if env:
            return env
        try:
            with _FILES:
                return (self.folder(user) / "api-key").read_text(encoding="utf-8").strip() or None
        except FileNotFoundError:
            return None

    def store_api_key(self, user: str, key: str) -> None:
        """Keeps a pasted key. The caller ends any sign-in first (`signin.SignIns.store_key`)."""
        _write_private(self.folder(user) / "api-key", key.strip())

    def forget_api_key(self, user: str) -> bool:
        path = self.folder(user) / "api-key"
        existed = path.is_file()
        path.unlink(missing_ok=True)
        return existed

    def token_store(self, user: str) -> FileTokenStore:
        """The SDK's store for this user's sign-in."""
        return FileTokenStore(self.folder(user) / "signin.json")

    def organization(self, user: str) -> str | None:
        """The organization a sign-in acts in; None for its default."""
        value = self._account(user).get("organization")
        return value if isinstance(value, str) and value else None

    def set_organization(self, user: str, organization: str | None) -> None:
        with _FILES:
            account = self._account(user)
            if organization:
                account["organization"] = organization
            else:
                account.pop("organization", None)
            _write_private(self.folder(user) / "account.json", json.dumps(account))

    def _account(self, user: str) -> dict[str, object]:
        try:
            with _FILES:
                text = (self.folder(user) / "account.json").read_text(encoding="utf-8")
            value = json.loads(text)
        except (FileNotFoundError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}


_FILES = threading.RLock()
"""Routes read and write these files from worker threads. One at a time: Windows refuses to
replace a file that another thread has open, and a change reads before it writes."""


def _write_private(path: Path, text: str) -> None:
    """Writes `text` readable only by its owner where the OS allows, replacing `path` at once.
    Each write has its own temporary file, so writes from two requests can't mix."""
    with _FILES:
        _replace(path, text)


def _replace(path: Path, text: str) -> None:
    handle, partial = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".partial")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
        with contextlib.suppress(OSError):
            os.chmod(partial, 0o600)
        os.replace(partial, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(partial)
        raise
