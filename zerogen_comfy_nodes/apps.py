"""The ComfyUI app's OAuth client IDs for Sign in with ZeroGen, by API address.

The SDK picks ZeroGen's own apps from a map keyed by API address, live and test, and signs in
with the test app when asked for test mode (`zerogen.start_login(test=True)`). Its map is empty in
0.6.0, so the pack keeps the same shape here and passes the chosen `client_id` itself. An app's
registration sets its mode, so the pack never passes `test` together with a `client_id`.
"""

from __future__ import annotations

from typing import Literal

Mode = Literal["live", "test"]

PRODUCTION = "https://api.zerogen.com/v1"
STAGING = "https://api.zerogen-staging.com/v1"
STUB = "https://api.zerogen.invalid/v1"
"""The pack's offline stand-in for `/v1` (`stub.py`). `.invalid` never resolves."""

APPS: dict[str, dict[Mode, str]] = {
    PRODUCTION: {
        "live": "client_01M9HXZHXMGB1KCXS63AJNM48N",
        "test": "client_01M9HXZJ32C2X0ACKMTCDRX2XZ",
    },
    STAGING: {
        "live": "client_01M9H2R9E1VSVGSDGTRBBBWPHW",
        "test": "client_01M9H2R9HZ60V78HNRXRCVZJVW",
    },
    STUB: {"live": "client_stub_live", "test": "client_stub_test"},
}

SCOPES = (
    "models:read",
    "runs:read",
    "runs:create",
    "runs:cancel",
    "uploads:create",
    "library:read",
    "library:organize",
    "account:read",
)
"""What the pack asks for when signing in (design section 6). Nothing destructive, and not the
SDK's default, which adds the bucket scopes the pack doesn't use."""


def client_id(base_url: str, mode: Mode) -> str | None:
    """The ComfyUI app for `base_url` in `mode`, or None when that address has none."""
    return APPS.get(base_url.rstrip("/"), {}).get(mode)
