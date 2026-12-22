"""An offline stand-in for ZeroGen's `/v1` and its sign-in server, as an httpx transport.

The pack's clients send to it through the real SDK, so tests and a stub-backed ComfyUI exercise
the same code that talks to ZeroGen; only the network is gone. It answers the routes the pack
uses, with the API's shapes, and invents its data. Start ComfyUI with
`ZEROGEN_COMFY_BACKEND=stub` to use it.

Credentials it accepts:

- any key shaped like `zg_test_…` or `zg_live_…` (at least 8 characters after the prefix) that
  hasn't been revoked;
- Sign in with ZeroGen with its own app IDs (`apps.APPS[apps.STUB]`). A device code is approved
  on the first poll unless `auto_approve` is off; tests then call `approve` or `deny`.

Runs end `run_seconds` after they start, or the request's `test.delaySeconds`. A live run's
billing stays held for `settle_seconds` after it ends, as `/v1` settles it then. Their outputs
download as placeholders: a solid PNG in the requested aspect ratio for an image model, and a
one-second MP4 (`VIDEO`) for a video model. `Prefer: wait` holds a response without blocking,
so only async clients may read runs.

An upload completes as `processing`, and the next read of it is `completed`, or `failed` with
`upload_error`.

The Library holds uploads and the outputs of ended runs, with names, labels and favorites to
search and change. `add_asset` puts an asset there directly, and `LABELS` are the organizations'
labels. An upload may declare what it was made from: a new file records the declaration as a run,
and the uploader may declare an identical file the project already had once, afterward.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import secrets
import struct
import threading
import time
import zlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import parse_qs

import httpx

from . import apps

API = httpx.URL(apps.STUB)
STORAGE = "storage.zerogen.invalid"
AUTH = "https://auth.zerogen.invalid"
_KEY = re.compile(r"zg_(test|live)_[A-Za-z0-9_]{8,}")
_CREATED_AT = "2026-12-01T00:00:00.000Z"

VIDEO = base64.b64decode(
    "AAAAIGZ0eXBpc29tAAACAGlzb21pc28yYXZjMW1wNDEAAAAIZnJlZQAAAyBtZGF0AAACRQYF//9B3EXpvebZSLeW"
    "LNgg2SPu73gyNjQgLSBjb3JlIDE2NSAtIEguMjY0L01QRUctNCBBVkMgY29kZWMgLSBDb3B5bGVmdCAyMDAzLTIw"
    "MjUgLSBodHRwOi8vd3d3LnZpZGVvbGFuLm9yZy94MjY0Lmh0bWwgLSBvcHRpb25zOiBjYWJhYz0wIHJlZj0xIGRl"
    "YmxvY2s9MDowOjAgYW5hbHlzZT0wOjAgbWU9ZGlhIHN1Ym1lPTAgcHN5PTEgcHN5X3JkPTEuMDA6MC4wMCBtaXhl"
    "ZF9yZWY9MCBtZV9yYW5nZT0xNiBjaHJvbWFfbWU9MSB0cmVsbGlzPTAgOHg4ZGN0PTAgY3FtPTAgZGVhZHpvbmU9"
    "MjEsMTEgZmFzdF9wc2tpcD0xIGNocm9tYV9xcF9vZmZzZXQ9MCB0aHJlYWRzPTEgbG9va2FoZWFkX3RocmVhZHM9"
    "MSBzbGljZWRfdGhyZWFkcz0wIG5yPTAgZGVjaW1hdGU9MSBpbnRlcmxhY2VkPTAgYmx1cmF5X2NvbXBhdD0wIGNv"
    "bnN0cmFpbmVkX2ludHJhPTAgYmZyYW1lcz0wIHdlaWdodHA9MCBrZXlpbnQ9MjUwIGtleWludF9taW49OCBzY2Vu"
    "ZWN1dD0wIGludHJhX3JlZnJlc2g9MCByYz1jcmYgbWJ0cmVlPTAgY3JmPTQwLjAgcWNvbXA9MC42MCBxcG1pbj0w"
    "IHFwbWF4PTY5IHFwc3RlcD00IGlwX3JhdGlvPTEuNDAgYXE9MACAAAAAEWWIhDoRigACA/HAALR8nXXgAAAAFEGa"
    "IDK8KVVVVVVVVVVVRw4nz+fwAAAAFkGaQDK8KVVVVVVVVVVVHY4HE6z6z+AAAAAWQZpgMrwpVVVVVVVVVVXjhxOL"
    "z4vP4AAAABhBmoAyvClVVVVVVVVVVR2OHE4pxeKbZ1wAAAAXQZqgMrgIAKVVVVVVVVVVV44cTrPrP4AAAAAYQZrA"
    "MrgIAKVVVVVVVVVVVHY4cTi8+Lz+AAAAF0Ga4DK4CAClVVVVVVVVVVeOBxOs+s/gAAADMW1vb3YAAABsbXZoZAAA"
    "AAAAAAAAAAAAAAAAA+gAAAPoAAEAAAEAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAAAAAQAAAAAAAAAAAAAAAAAA"
    "QAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAIAAAJcdHJhawAAAFx0a2hkAAAAAwAAAAAAAAAAAAAAAQAA"
    "AAAAAAPoAAAAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAAAAAQAAAAAAAAAAAAAAAAAAQAAAAAAgAAAAEgAA"
    "AAAAJGVkdHMAAAAcZWxzdAAAAAAAAAABAAAD6AAAAAAAAQAAAAAB1G1kaWEAAAAgbWRoZAAAAAAAAAAAAAAAAAAA"
    "QAAAAEAAVcQAAAAAAC1oZGxyAAAAAAAAAAB2aWRlAAAAAAAAAAAAAAAAVmlkZW9IYW5kbGVyAAAAAX9taW5mAAAA"
    "FHZtaGQAAAABAAAAAAAAAAAAAAAkZGluZgAAABxkcmVmAAAAAAAAAAEAAAAMdXJsIAAAAAEAAAE/c3RibAAAAKdz"
    "dHNkAAAAAAAAAAEAAACXYXZjMQAAAAAAAAABAAAAAAAAAAAAAAAAAAAAAAAgABIASAAAAEgAAAAAAAAAAQAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABj//wAAAC1hdmNDAULACv/hABVnQsAK2iX4iEAAAAMAQAAABAPE"
    "iagBAAVozgOcgAAAABRidHJ0AAAAAAAAGMAAAAAAAAAAGHN0dHMAAAAAAAAAAQAAAAgAAAgAAAAAFHN0c3MAAAAA"
    "AAAAAQAAAAEAAAAcc3RzYwAAAAAAAAABAAAAAQAAAAgAAAABAAAANHN0c3oAAAAAAAAAAAAAAAgAAAJeAAAAGAAA"
    "ABoAAAAaAAAAHAAAABsAAAAcAAAAGwAAABRzdGNvAAAAAAAAAAEAAAAwAAAAYXVkdGEAAABZbWV0YQAAAAAAAAAh"
    "aGRscgAAAAAAAAAAbWRpcmFwcGwAAAAAAAAAAAAAAAAsaWxzdAAAACSpdG9vAAAAHGRhdGEAAAABAAAAAExhdmY2"
    "My4xLjEwMg=="
)
"""A video model's placeholder output: one second of H.264 in MP4, 32 by 18 pixels at 8 frames a
second, whatever the request asked for. Made once with PyAV, so the stub needs no encoder."""
VIDEO_SIZE = (32, 18)


def _model(model_id: str, name: str, capability: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": model_id,
        "name": name,
        "capability": capability,
        "operation": model_id.rsplit("/", 1)[1],
        "status": "active",
        "sunsetAt": None,
        **extra,
    }


CATALOG = [
    _model("stub/still-1/generate", "Still 1", "image"),
    _model("stub/still-1/edit", "Still 1 Edit", "image"),
    _model(
        "stub/still-0/generate",
        "Still 0",
        "image",
        status="deprecated",
        sunsetAt="2027-01-31T00:00:00.000Z",
    ),
    _model("stub/motion-1/text-to-video", "Motion 1", "video"),
    _model("stub/motion-1/image-to-video", "Motion 1 from an image", "video"),
    _model("stub/voice-1/text-to-speech", "Voice 1", "speech"),
]
"""Invented models. The second organization can't run `stub/still-1/edit`."""

Reply = httpx.Response | Awaitable[httpx.Response]
Handler = Callable[["StubApi", httpx.Request], Reply]


@dataclass
class _Device:
    client_id: str
    scopes: list[str]
    user_code: str
    expires_at: float
    state: str = "pending"  # pending | approved | denied | used


@dataclass
class _Grant:
    """What a sign-in's tokens act as."""

    client_id: str
    scopes: list[str]


@dataclass
class StubApi:
    auto_approve: bool = True
    interval: float = 0.0
    """Seconds the device flow asks clients to wait between polls."""
    organizations: list[dict[str, str]] = field(
        default_factory=lambda: [
            {"id": "org_stub", "name": "Stub Studio"},
            {"id": "org_stub_other", "name": "Stub Other Studio"},
        ]
    )
    revoked_keys: set[str] = field(default_factory=set)
    run_seconds: float = 0.0
    """How long a run takes, unless the request's test.delaySeconds says otherwise."""
    settle_seconds: float = 0.0
    """How long a live run's billing stays held after the run ends."""
    run_cap: dict[str, int] = field(default_factory=lambda: {"test": 4, "live": 10})
    extra_projects: int = 0
    """More projects a live credential lists, after the stub's own, for pickers at scale."""
    """Runs in progress an organization may have, by mode, as the API's limits."""
    retry_after: int = 1
    cancel_finds: Literal["running", "ended", "unstoppable"] = "running"
    """What a cancel finds a run doing, as the API's cancel can: `running` stops it, `ended` finds
    it already ended as its outputs say, and `unstoppable` leaves it running, as an output a
    vendor won't stop does."""
    cancel_keeps: int = 0
    """Outputs a vendor had already finished when a run is stopped: they're kept and charged."""
    upload_error: dict[str, Any] | None = None
    """The `error` new uploads fail with while they process, or None to complete them."""
    preview_seconds: float = 300.0
    """How long an asset's preview URLs load, as the API's signed URLs."""
    calls: list[tuple[str, str]] = field(default_factory=list)
    """Each request's method and path, for tests. Never its headers or body."""

    def __post_init__(self) -> None:
        self._lock = threading.Lock()
        self._devices: dict[str, _Device] = {}
        self._refresh: dict[str, _Grant] = {}
        self._access: dict[str, _Grant] = {}
        self.revoked_refresh_tokens = 0
        self.sign_ins_ended = False
        self.runs: dict[str, _Run] = {}
        self._idempotent: dict[tuple[str, str], str] = {}
        self.folders: dict[str, dict[str, Any]] = {}
        self.assets: dict[str, _Asset] = {}
        """Uploaded assets, and those `add_asset` added."""
        self.outputs: dict[str, _Asset] = {}
        """Ended runs' outputs, added when the Library is next read."""
        self.uploads: dict[str, _Upload] = {}
        self.labels = {label_id: dict(label) for label_id, label in LABELS.items()}
        self._sequence = 0
        self.projects = dict(_PROJECTS)
        for number in range(1, self.extra_projects + 1):
            self.projects[f"proj_extra{number:04d}"] = {
                "name": f"Show {number:04d}",
                "slug": f"show-{number:04d}",
                "default": False,
                "apiSandbox": False,
            }

    # ------------------------------------------------------------------ transport
    def transport(self) -> httpx.MockTransport:
        """A transport for both `httpx.Client` and `httpx.AsyncClient`."""
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> Reply:
        with self._lock:
            self.calls.append((request.method, request.url.path))
            route = _ROUTES.get((request.method, request.url.host, request.url.path))
            if route is None and request.url.host == STORAGE:
                get = _get_preview if request.url.path.startswith(PREVIEWS) else _get_download
                route = {"PUT": _put_bytes, "GET": get}.get(request.method)
            if route is None and request.url.host == API.host:
                for (method, pattern), handler in _PATTERNS.items():
                    if method == request.method and pattern.fullmatch(request.url.path):
                        route = handler
                        break
            if route is None:
                return _error(404, "not_found", f"The stub has no {request.method} {request.url}")
            return route(self, request)

    # ------------------------------------------------------------------ test controls
    def approve(self, user_code: str) -> None:
        self._device_by_code(user_code).state = "approved"

    def deny(self, user_code: str) -> None:
        self._device_by_code(user_code).state = "denied"

    def expire_access_tokens(self) -> None:
        """Makes every access token invalid, as if each had expired early."""
        with self._lock:
            self._access.clear()

    def end_sign_ins(self) -> None:
        """Refuses every sign-in's access tokens on `/v1`, fresh ones too, while the sign-in
        server still refreshes them, as after ZeroGen signs a person out."""
        with self._lock:
            self.sign_ins_ended = True

    def withdraw_sign_ins(self) -> None:
        """Refuses every refresh and expires every access token, as once WorkOS withdraws the
        authorization."""
        with self._lock:
            self._refresh.clear()
            self._access.clear()

    def add_asset(
        self,
        name: str,
        mime_type: str = "image/png",
        *,
        project_id: str = "proj_default",
        organization: str = "org_stub",
        folders: tuple[str, ...] = (),
        labels: tuple[str, ...] = (),
        favorite: bool = False,
        prompt: str | None = None,
        data: bytes | None = None,
        previewed: bool = True,
    ) -> str:
        """Puts an asset in the Library, as if someone had uploaded it, and returns its ID.
        `folders` and `labels` are IDs; `data` defaults to a small PNG, or `VIDEO`. With
        `previewed` False its previews aren't made yet."""
        if data is None:
            data = VIDEO if mime_type.startswith("video/") else _png(4, 2, (200, 100, 50))
        with self._lock:
            asset = _Asset(
                id=f"asset_{secrets.token_hex(8)}",
                organization=organization,
                project_id=project_id,
                sha256=hashlib.sha256(data).hexdigest(),
                filename=name,
                mime_type=mime_type,
                data=data,
                folders=set(folders),
                labels=set(labels),
                favorite=favorite,
                prompt=prompt,
                previewed=previewed,
                sequence=self._next(),
            )
            self.assets[asset.id] = asset
            return asset.id

    def seed_library(self) -> None:
        """A few assets in the API sandbox, which a test credential reads, for the asset picker
        in a stub-backed ComfyUI: audio, an image whose previews aren't made yet, a video, and
        an image, newest last."""
        sandbox = "proj_sandbox"
        self.add_asset("Stub voice.mp3", "audio/mpeg", project_id=sandbox, data=b"ID3 stub")
        self.add_asset("Stub draft.png", project_id=sandbox, previewed=False)
        self.add_asset("Stub waves.mp4", "video/mp4", project_id=sandbox)
        self.add_asset("Stub harbour.png", project_id=sandbox, data=_png(64, 48, (40, 120, 200)))

    def _next(self) -> int:
        """The next asset's place in creation order; the lock is held."""
        self._sequence += 1
        return self._sequence

    def _device_by_code(self, user_code: str) -> _Device:
        with self._lock:
            return next(d for d in self._devices.values() if d.user_code == user_code)

    # ------------------------------------------------------------------ who's calling
    def _caller(self, request: httpx.Request) -> dict[str, Any] | httpx.Response:
        token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if token.startswith("zg_"):
            if not _KEY.fullmatch(token) or token in self.revoked_keys:
                return _error(401, "invalid_api_key", "The API key isn't valid.")
            mode = "test" if token.startswith("zg_test_") else "live"
            scopes = list(apps.SCOPES)
            return {
                "mode": mode,
                "scopes": scopes,
                "organizations": self.organizations[:1],
                "apiKey": {
                    "id": "key_stub",
                    "name": f"Stub {mode} key",
                    "mode": mode,
                    "scopes": scopes,
                    "createdAt": _CREATED_AT,
                    "expiresAt": None,
                },
                "app": None,
            }
        grant = self._access.get(token)
        if grant is None or self.sign_ins_ended:
            return _error(
                401,
                "invalid_token",
                "The access token is invalid, expired or signed out. Sign in again.",
            )
        mode = _app_mode(grant.client_id)
        return {
            "mode": mode,
            "scopes": grant.scopes,
            "organizations": self.organizations,
            "apiKey": None,
            "app": {
                "clientId": grant.client_id,
                "name": "ComfyUI (stub)" + (" test" if mode == "test" else ""),
                "mode": mode,
                "scopes": grant.scopes,
            },
        }

    def _organization(
        self, request: httpx.Request, caller: dict[str, Any]
    ) -> dict[str, str] | httpx.Response:
        wanted = request.headers.get("ZeroGen-Organization")
        allowed: list[dict[str, str]] = caller["organizations"]
        if wanted is None:
            return allowed[0]
        match = next((o for o in allowed if o["id"] == wanted), None)
        if match is None:
            return _error(
                403,
                "organization_not_selected",
                "An API key acts only in its own organization. Leave out ZeroGen-Organization, "
                "or name the key's."
                if caller["apiKey"] is not None
                else "This sign-in can't act in that organization. "
                "GET /v1/me lists the organizations it can.",
            )
        return match

    def _who(self, request: httpx.Request) -> tuple[dict[str, Any], str] | httpx.Response:
        """The caller and the organization it acts in, or the refusal."""
        caller = self._caller(request)
        if isinstance(caller, httpx.Response):
            return caller
        organization = self._organization(request, caller)
        if isinstance(organization, httpx.Response):
            return organization
        return caller, organization["id"]

    def _run_for(self, request: httpx.Request, run_id: str) -> _Run | httpx.Response:
        caller = self._caller(request)
        if isinstance(caller, httpx.Response):
            return caller
        organization = self._organization(request, caller)
        if isinstance(organization, httpx.Response):
            return organization
        found = self.runs.get(run_id)
        if found is None or found.organization != organization["id"]:
            return _error(404, "not_found", "No such run.")
        return found

    def _rate_limited(self, reason: str) -> httpx.Response:
        return _error(
            429,
            "rate_limited",
            "Too many runs in progress." if reason == "running_cap" else "Too many requests.",
            retryable=True,
            details={"reason": reason},
            headers={"Retry-After": str(self.retry_after)},
        )

    def _reply(self, run_id: str, request: httpx.Request, *, created: bool = False) -> Reply:
        """The run now, or, with `Prefer: wait=N`, once it ends or N seconds pass."""
        status = 201 if created else 200
        match = re.fullmatch(r"wait=(\d+)", request.headers.get("Prefer", ""))
        found = self.runs[run_id]
        hold = min(int(match.group(1)), max(found.ends - time.time(), 0)) if match else 0
        if hold <= 0 or found.ended(time.time()) is not None:
            return _json(found.to_json(time.time()), status)

        async def held() -> httpx.Response:
            deadline = time.time() + hold
            while time.time() < deadline:
                with self._lock:
                    if found.ended(time.time()) is not None:
                        break
                await asyncio.sleep(min(0.05, max(deadline - time.time(), 0)))
            with self._lock:
                return _json(found.to_json(time.time()), status)

        return held()


# ---------------------------------------------------------------------- /v1
def _me(stub: StubApi, request: httpx.Request) -> httpx.Response:
    caller = stub._caller(request)
    if isinstance(caller, httpx.Response):
        return caller
    organization = stub._organization(request, caller)
    if isinstance(organization, httpx.Response):
        return organization
    return _json(
        {
            "apiKey": caller["apiKey"],
            "app": caller["app"],
            "organization": organization,
            "organizations": caller["organizations"],
            "user": {"id": "user_stub", "name": None},
            "sandbox": {"projectId": "proj_sandbox"} if caller["mode"] == "test" else None,
        }
    )


_RATIOS = ["1:1", "16:9", "9:16", "4:3", "3:4"]
_SIZES = ["1024x1024", "1424x800", "800x1424"]


def _schema(model: dict[str, Any]) -> dict[str, Any]:
    """A small request schema in the API's shape: the fields and roles each stub model takes.
    Its layouts follow real models': Still 1 takes its aspect ratio and resolution as
    `parameters`, as Nano Banana 3 does; Still 0 only a size from a list, as Seedream 5.5 does;
    and the video models take theirs as `output`, as Kling does."""
    capability, operation = model["capability"], model["operation"]
    output: dict[str, Any] = {}
    parameters: dict[str, Any] = {}
    if model["id"].startswith("stub/still-0/"):
        output |= {"count": {"enum": [1]}}
        output |= {"size": {"enum": ["auto", *_SIZES]}}
    elif capability == "image":
        output |= {"count": {"type": "integer", "minimum": 1, "maximum": 4}}
        parameters |= {"aspect_ratio": {"enum": ["auto", *_RATIOS]}}
        parameters |= {"resolution": {"enum": ["1K", "2K"]}}
    elif capability == "video":
        output |= {"aspectRatio": {"enum": _RATIOS}}
        output |= {"durationSeconds": {"type": "number", "minimum": 1, "maximum": 10}}
        output |= {"resolution": {"enum": ["720p", "1080p"]}}
    else:
        output |= {"aspectRatio": {"enum": _RATIOS}}
    roles = {
        "edit": {
            "source": {"minItems": 1, "maxItems": 1},
            "reference": {"maxItems": 3},
            "mask": {"maxItems": 1},
        },
        "text-to-video": {"reference": {"maxItems": 3}},
        "image-to-video": {
            "start-frame": {"minItems": 1, "maxItems": 1},
            "end-frame": {"maxItems": 1},
        },
    }.get(operation, {})
    properties: dict[str, Any] = {
        "model": {"const": model["id"]},
        "prompt": {"type": "string", "minLength": 1},
        "output": {"type": "object", "properties": output, "additionalProperties": False},
        "parameters": {"type": "object", "properties": parameters, "additionalProperties": False},
    }
    if roles:
        properties["inputs"] = {"type": "array", "x-roles": roles}
    if model["id"].startswith("stub/still-1/"):
        properties["seed"] = {"type": "integer", "minimum": 0, "maximum": 2_147_483_647}
    required = ["model", "prompt"] + (
        ["inputs"] if any(r.get("minItems") for r in roles.values()) else []
    )
    return {"type": "object", "properties": properties, "required": required}


def _model_detail(stub: StubApi, request: httpx.Request) -> httpx.Response:
    who = stub._who(request)
    if isinstance(who, httpx.Response):
        return who
    _, organization = who
    model_id = request.url.path.removeprefix("/v1/models/")
    model = _available(model_id, organization)
    if model is None:
        return _error(404, "not_found", "No such model in this organization's catalog.")
    return _json({**model, "requestSchema": _schema(model)})


def _available(model_id: Any, organization: str) -> dict[str, Any] | None:
    model = next((m for m in CATALOG if m["id"] == model_id), None)
    if model is None or (organization != "org_stub" and model["id"] == "stub/still-1/edit"):
        return None
    return model


def _models(stub: StubApi, request: httpx.Request) -> httpx.Response:
    caller = stub._caller(request)
    if isinstance(caller, httpx.Response):
        return caller
    organization = stub._organization(request, caller)
    if isinstance(organization, httpx.Response):
        return organization
    query = request.url.params
    try:
        limit = int(query.get("limit", "20"))
        start = int(query.get("cursor", "0"))
    except ValueError:
        return _error(400, "validation_failed", "limit and cursor are numbers in the stub.")
    if not 1 <= limit <= 50:
        return _error(400, "validation_failed", "limit is 1 to 50.")
    models = [
        m
        for m in CATALOG
        if query.get("capability") in (None, m["capability"])
        and not (organization["id"] != "org_stub" and m["id"] == "stub/still-1/edit")
    ]
    page = models[start : start + limit]
    more = start + limit < len(models)
    return _json({"data": page, "nextCursor": str(start + limit) if more else None})


_PRICES = {"image": 40_000, "video": 100_000, "speech": 10_000}
"""Micro-USD per image, per second of video, and per speech output."""


def _iso(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    return (
        datetime.fromtimestamp(seconds, timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


@dataclass
class _Run:
    id: str
    organization: str
    mode: str
    model: dict[str, Any]
    project_id: str
    price: int
    created: float
    ends: float
    outcomes: list[str]
    cancelled: float | None = None
    kept: int = 0
    aspect_ratio: str | None = None
    prompt: str | None = None
    folder_id: str | None = None
    settle_seconds: float = 0.0

    def size(self) -> tuple[int, int]:
        """Placeholder images are 64 pixels on the long side, in the requested aspect ratio;
        placeholder videos are `VIDEO_SIZE`."""
        if self.model["capability"] == "video":
            return VIDEO_SIZE
        ratio = self.aspect_ratio if self.aspect_ratio not in (None, "auto") else "1:1"
        across, down = (int(n) for n in ratio.split(":"))
        if across >= down:
            return 64, max(1, round(64 * down / across))
        return max(1, round(64 * across / down)), 64

    def ended(self, now: float) -> float | None:
        if self.cancelled is not None:
            return self.cancelled
        return self.ends if now >= self.ends else None

    def to_json(self, now: float) -> dict[str, Any]:
        ended = self.ended(now)
        outputs = []
        for index, outcome in enumerate(self.outcomes):
            if self.cancelled is not None and self.cancelled < self.ends and index >= self.kept:
                status = "cancelled"
            elif ended is None:
                status = "running"
            else:
                status = "succeeded" if outcome == "succeeded" else "failed"
            outputs.append(
                {
                    "index": index,
                    "status": status,
                    "asset": self._asset(index) if status == "succeeded" else None,
                    "error": None
                    if status != "failed"
                    else {
                        "code": outcome,
                        "message": f"The stub rehearsed {outcome}.",
                        "param": None,
                        "retryable": False,
                        "details": None,
                    },
                    "warnings": [],
                    "draft": None,
                }
            )
        succeeded = sum(o["status"] == "succeeded" for o in outputs)
        if ended is None:
            status = "running"
        elif self.cancelled is not None and self.cancelled < self.ends:
            status = "cancelled"
        else:
            status = {len(outputs): "succeeded", 0: "failed"}.get(succeeded, "partial")
        per_output = self.price // max(len(outputs), 1)
        test = self.mode == "test"
        settling = not test and ended is not None and now < ended + self.settle_seconds
        held = ended is None or settling
        return {
            "id": self.id,
            "projectId": self.project_id,
            "kind": "generation",
            "model": self.model["id"],
            "modelVersion": None,
            "status": status,
            "outputs": outputs,
            "error": None,
            "billing": {
                "mode": self.mode if test else "platform",
                "state": "held" if held else ("charged" if succeeded else "released"),
                "hold": {"state": "ended" if settling else "running", "endedAt": _iso(ended)}
                if held
                else None,
                "quotedMicroUsd": self.price,
                "heldMicroUsd": (0 if test else self.price) if held else None,
                "chargedMicroUsd": None if held else (0 if test else per_output * succeeded),
            },
            "createdBy": {"id": "user_stub", "name": None},
            "createdVia": "api",
            "createdAt": _iso(self.created),
            "startedAt": _iso(self.created),
            "endedAt": _iso(ended),
            "request": None,
            "webUrl": None,
        }

    def _asset(self, index: int) -> dict[str, Any]:
        video = self.model["capability"] == "video"
        return {
            "id": f"asset_{self.id[4:]}_{index}",
            "mimeType": "video/mp4" if video else "image/png",
            "width": self.size()[0],
            "height": self.size()[1],
            "durationMs": 1000 if video else None,
            "preview": None,
        }


def _create_run(stub: StubApi, request: httpx.Request) -> Reply:
    caller = stub._caller(request)
    if isinstance(caller, httpx.Response):
        return caller
    organization = stub._organization(request, caller)
    if isinstance(organization, httpx.Response):
        return organization
    key = request.headers.get("Idempotency-Key")
    if key and (organization["id"], key) in stub._idempotent:
        return stub._reply(stub._idempotent[(organization["id"], key)], request, created=True)
    try:
        body = json.loads(request.content or b"{}")
    except ValueError:
        return _error(400, "invalid_json", "The body isn't JSON.")
    admitted = _admit(stub, caller, organization["id"], body)
    if isinstance(admitted, httpx.Response):
        return admitted
    model, price, count = admitted
    rehearsal = body.get("test") or {}
    cap = body.get("maxCostMicroUsd")
    if cap is not None and price > cap:
        return _error(
            402,
            "cost_limit_exceeded",
            "The quote is over maxCostMicroUsd.",
            details={"quotedMicroUsd": price, "maxCostMicroUsd": cap},
        )
    now = time.time()
    busy = sum(
        1
        for r in stub.runs.values()
        if r.organization == organization["id"]
        and r.mode == caller["mode"]
        and r.ended(now) is None
    )
    if busy >= stub.run_cap[caller["mode"]]:
        return stub._rate_limited("running_cap")
    outcomes = list(rehearsal.get("outputs") or [])
    outcomes += ["succeeded"] * (count - len(outcomes))
    run_id = f"run_{secrets.token_hex(8)}"
    seconds = float(rehearsal.get("delaySeconds", stub.run_seconds))
    stub.runs[run_id] = _Run(
        id=run_id,
        organization=organization["id"],
        mode=caller["mode"],
        model=model,
        project_id=body.get("projectId")
        or ("proj_sandbox" if caller["mode"] == "test" else "proj_default"),
        price=price,
        created=now,
        ends=now + seconds,
        outcomes=outcomes[:count],
        aspect_ratio=(body.get("output") or {}).get("aspectRatio")
        or (body.get("parameters") or {}).get("aspect_ratio")
        or _ratio_of((body.get("output") or {}).get("size")),
        prompt=body.get("prompt"),
        folder_id=body.get("folderId"),
        settle_seconds=stub.settle_seconds,
    )
    if key:
        stub._idempotent[(organization["id"], key)] = run_id
    return stub._reply(run_id, request, created=True)


def _ratio_of(size: Any) -> str | None:
    """A size such as 1424x800 as the ratio its placeholder is drawn in."""
    if isinstance(size, str) and re.fullmatch(r"\d+x\d+", size):
        return size.replace("x", ":")
    return None


def _admit(
    stub: StubApi, caller: dict[str, Any], organization: str, body: dict[str, Any]
) -> tuple[dict[str, Any], int, int] | httpx.Response:
    """What create and quote both check: the model, the request against its schema, and the
    rehearsal. Returns the model, the price and the output count."""
    model = _available(body.get("model"), organization)
    if model is None:
        return _error(
            400, "model_unavailable", "This organization can't run that model.", param="model"
        )
    rehearsal = body.get("test") or {}
    if rehearsal and caller["mode"] != "test":
        return _error(400, "validation_failed", "Only test credentials rehearse.", param="test")
    reject = rehearsal.get("reject")
    if reject == "rate_limited":
        return stub._rate_limited("request_limit")
    if reject == "insufficient_balance":
        return _error(402, "insufficient_balance", "The organization's balance is too low.")
    if reject == "model_unavailable":
        return _error(
            400, "model_unavailable", "The stub rehearsed model_unavailable.", param="model"
        )
    refused = _check_request(model, body)
    if refused is not None:
        return refused
    output = body.get("output") or {}
    count = int(output.get("count", 1))
    if model["capability"] == "video":
        price = _PRICES["video"] * int(output.get("durationSeconds", 5))
    else:
        price = _PRICES[model["capability"]] * count
    return model, price, count


def _check_request(model: dict[str, Any], body: dict[str, Any]) -> httpx.Response | None:
    schema = _schema(model)
    properties = schema["properties"]

    def invalid(param: str, message: str) -> httpx.Response:
        return _error(400, "validation_failed", message, param=param)

    for name in body:
        if name not in properties and name not in (
            "test",
            "maxCostMicroUsd",
            "projectId",
            "folderId",
        ):
            return invalid(name, f"{model['id']} doesn't take {name}.")
    for name in schema["required"]:
        if name not in body:
            return invalid(name, f"{model['id']} needs {name}.")
    for group in ("output", "parameters"):
        group_schema = properties[group]["properties"]
        for name, value in (body.get(group) or {}).items():
            field_schema = group_schema.get(name)
            if field_schema is None:
                return invalid(f"{group}.{name}", f"{model['id']} doesn't take {group}.{name}.")
            if "enum" in field_schema and value not in field_schema["enum"]:
                return invalid(
                    f"{group}.{name}", f"{group}.{name} is one of {field_schema['enum']}."
                )
            low, high = field_schema.get("minimum"), field_schema.get("maximum")
            if low is not None and not (low <= value <= high):
                return invalid(f"{group}.{name}", f"{group}.{name} is {low} to {high}.")
    roles = properties.get("inputs", {}).get("x-roles", {})
    given: dict[str, int] = {}
    for index, item in enumerate(body.get("inputs") or []):
        role = item.get("role")
        if role not in roles:
            return invalid(f"inputs[{index}].role", f"{model['id']} doesn't take a {role} input.")
        if not str(item.get("assetId", "")).startswith("asset_"):
            return invalid(f"inputs[{index}].assetId", "Inputs are Library assets.")
        given[role] = given.get(role, 0) + 1
    for role, limits in roles.items():
        if given.get(role, 0) < limits.get("minItems", 0):
            return invalid("inputs", f"{model['id']} needs a {role} input.")
        if given.get(role, 0) > limits.get("maxItems", 99):
            return invalid("inputs", f"{model['id']} takes at most {limits['maxItems']} {role}.")
    return None


def _quote_run(stub: StubApi, request: httpx.Request) -> httpx.Response:
    who = stub._who(request)
    if isinstance(who, httpx.Response):
        return who
    caller, organization = who
    body = json.loads(request.content or b"{}")
    admitted = _admit(stub, caller, organization, body)
    if isinstance(admitted, httpx.Response):
        return admitted
    model, price, _ = admitted
    inputs = [
        {"role": i["role"], "assetId": i["assetId"], "timeSeconds": None}
        for i in body.get("inputs") or []
    ]
    mode = "test" if caller["mode"] == "test" else "platform"
    return _json(
        {"model": model["id"], "inputs": inputs, "billing": {"mode": mode, "quotedMicroUsd": price}}
    )


def _asset_download(stub: StubApi, request: httpx.Request) -> httpx.Response:
    who = stub._who(request)
    if isinstance(who, httpx.Response):
        return who
    _, organization = who
    asset_id = request.url.path.split("/")[3]
    found = _asset_file(stub, organization, asset_id)
    if found is None:
        return _error(404, "not_found", "No such asset.")
    project_id, filename, mime_type, data = found
    return _json(
        {
            "assetId": asset_id,
            "projectId": project_id,
            "url": f"https://{STORAGE}/download/{asset_id}?signature=stub",
            "expiresAt": _iso(time.time() + 300),
            "filename": filename,
            "mimeType": mime_type,
            "sizeBytes": len(data),
        }
    )


def _asset_file(
    stub: StubApi, organization: str, asset_id: str
) -> tuple[str, str, str, bytes] | None:
    """An asset's project, filename, type and bytes: an upload's own, or a placeholder for a
    run output, as test mode's placeholder media."""
    asset = _library(stub).get(asset_id)
    if asset is None or asset.organization != organization:
        return None
    return asset.project_id, asset.filename, asset.mime_type, asset.data


def _library(stub: StubApi) -> dict[str, _Asset]:
    """Every asset, by ID: uploads, and each ended run's succeeded outputs."""
    now = time.time()
    for run in stub.runs.values():
        if run.ended(now) is None:
            continue
        for output in run.to_json(now)["outputs"]:
            asset_id = f"asset_{run.id[4:]}_{output['index']}"
            if output["status"] != "succeeded" or asset_id in stub.outputs:
                continue
            placeholder = _placeholder(run, output["index"])
            if placeholder is None:
                continue
            filename, mime_type, data = placeholder
            stub.outputs[asset_id] = _Asset(
                id=asset_id,
                organization=run.organization,
                project_id=run.project_id,
                sha256=hashlib.sha256(data).hexdigest(),
                filename=filename,
                mime_type=mime_type,
                data=data,
                folders={run.folder_id} if run.folder_id else set(),
                prompt=run.prompt,
                run_id=run.id,
                output_index=output["index"],
                origin="generated",
                sequence=stub._next(),
            )
    return {**stub.assets, **stub.outputs}


def _placeholder(run: _Run, index: int) -> tuple[str, str, bytes] | None:
    if run.model["capability"] == "video":
        return f"{run.id}-{index}.mp4", "video/mp4", VIDEO
    if run.model["capability"] != "image":
        return None  # speech placeholders come with its node
    width, height = run.size()
    shade = int(run.id[-2:], 16)
    data = _png(width, height, (shade, (index * 80) % 256, 128))
    return f"{run.id}-{index}.png", "image/png", data


def _get_download(stub: StubApi, request: httpx.Request) -> httpx.Response:
    asset_id = request.url.path.removeprefix("/download/")
    if request.url.params.get("signature") != "stub" or request.headers.get("Authorization"):
        return httpx.Response(403)
    for organization in {o["id"] for o in stub.organizations}:
        found = _asset_file(stub, organization, asset_id)
        if found is not None:
            return httpx.Response(200, content=found[3], headers={"Content-Type": found[2]})
    return httpx.Response(404)


PREVIEWS = "/previews/"
"""Where the stub's storage keeps previews: an image's PNG at both sizes, a shade for a video's
images, and `VIDEO` for its video. A preview URL stops loading at its `expires`."""


def _get_preview(stub: StubApi, request: httpx.Request) -> httpx.Response:
    asset_id, _, kind = request.url.path.removeprefix(PREVIEWS).partition("/")
    if request.url.params.get("signature") != "stub" or request.headers.get("Authorization"):
        return httpx.Response(403)
    try:
        expires = float(request.url.params.get("expires", ""))
    except ValueError:
        return httpx.Response(403)
    if expires < time.time():
        return httpx.Response(403)
    asset = _library(stub).get(asset_id)
    if asset is None or _preview_kind(asset) is None:
        return httpx.Response(403)
    if kind == "video" and asset.mime_type.startswith("video/"):
        return httpx.Response(200, content=VIDEO, headers={"Content-Type": "video/mp4"})
    if kind not in ("96", "512"):
        return httpx.Response(403)
    if asset.mime_type == "image/png":
        data = asset.data
    else:
        shade = hashlib.sha256(asset.id.encode()).digest()
        data = _png(16, 9, (shade[0], shade[1], shade[2]))
    return httpx.Response(200, content=data, headers={"Content-Type": "image/png"})


def _preview_kind(asset: _Asset) -> str | None:
    kind = asset.mime_type.split("/", 1)[0]
    return kind if kind in ("image", "video") and asset.previewed else None


def _preview_json(stub: StubApi, asset: _Asset) -> dict[str, Any] | None:
    """The asset's previews as the API gives them: null for audio and until they're made."""
    kind = _preview_kind(asset)
    if kind is None:
        return None
    expires = int(time.time() + stub.preview_seconds)
    url = f"https://{STORAGE}{PREVIEWS}{asset.id}/{{}}?expires={expires}&signature=stub"
    return {
        "image96Url": url.format("96"),
        "image512Url": url.format("512"),
        "videoUrl": url.format("video") if kind == "video" else None,
        "expiresAt": datetime.fromtimestamp(expires, timezone.utc)
        .isoformat()
        .replace("+00:00", "Z"),
    }


def _png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    """A solid-colour PNG, without an image library."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    row = b"\x00" + bytes(rgb) * width
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b"")
    )


def _get_run(stub: StubApi, request: httpx.Request) -> Reply:
    found = stub._run_for(request, request.url.path.rsplit("/", 1)[1])
    return found if isinstance(found, httpx.Response) else stub._reply(found.id, request)


def _cancel_run(stub: StubApi, request: httpx.Request) -> Reply:
    found = stub._run_for(request, request.url.path.split("/")[3])
    if isinstance(found, httpx.Response):
        return found
    now = time.time()
    if found.ended(now) is None:
        if stub.cancel_finds == "ended":
            found.ends = now
        elif stub.cancel_finds == "running":
            found.cancelled = now
            found.kept = stub.cancel_keeps
    return _json(found.to_json(now))


# ---------------------------------------------------------------------- sign-in server
def _protected_resource(stub: StubApi, request: httpx.Request) -> httpx.Response:
    return _json({"resource": apps.STUB, "authorization_servers": [AUTH]})


def _authorization_server(stub: StubApi, request: httpx.Request) -> httpx.Response:
    return _json(
        {
            "issuer": AUTH,
            "device_authorization_endpoint": f"{AUTH}/device",
            "token_endpoint": f"{AUTH}/token",
            "revocation_endpoint": f"{AUTH}/revoke",
        }
    )


def _device(stub: StubApi, request: httpx.Request) -> httpx.Response:
    form = _form(request)
    client_id = form.get("client_id", "")
    if not _app_mode(client_id):
        return _oauth_error(400, "invalid_client")
    device_code = secrets.token_urlsafe(16)
    user_code = "-".join(secrets.token_hex(2).upper() for _ in range(2))
    scopes = [s for s in form.get("scope", "").split() if s not in ("openid", "offline_access")]
    stub._devices[device_code] = _Device(client_id, scopes, user_code, time.time() + 600)
    return _json(
        {
            "device_code": device_code,
            "user_code": user_code,
            "verification_uri": f"{AUTH}/activate",
            "verification_uri_complete": f"{AUTH}/activate?user_code={user_code}",
            "expires_in": 600,
            "interval": stub.interval,
        }
    )


def _token(stub: StubApi, request: httpx.Request) -> httpx.Response:
    form = _form(request)
    grant_type = form.get("grant_type")
    if grant_type == "urn:ietf:params:oauth:grant-type:device_code":
        device = stub._devices.get(form.get("device_code", ""))
        if device is None or device.client_id != form.get("client_id"):
            return _oauth_error(400, "invalid_grant")
        if time.time() > device.expires_at:
            return _oauth_error(400, "expired_token")
        if device.state == "pending" and stub.auto_approve:
            device.state = "approved"
        if device.state == "pending":
            return _oauth_error(400, "authorization_pending")
        if device.state == "denied":
            return _oauth_error(400, "access_denied")
        if device.state == "used":
            return _oauth_error(400, "invalid_grant")
        device.state = "used"
        return _issue(stub, _Grant(device.client_id, device.scopes), for_api=False)
    if grant_type == "refresh_token":
        grant = stub._refresh.pop(form.get("refresh_token", ""), None)
        if grant is None or grant.client_id != form.get("client_id"):
            return _oauth_error(400, "invalid_grant")
        # Only a refresh that names the API's address gets a token the API takes, as in ZeroGen.
        return _issue(stub, grant, for_api=form.get("resource") == apps.STUB)
    return _oauth_error(400, "unsupported_grant_type")


def _revoke(stub: StubApi, request: httpx.Request) -> httpx.Response:
    if stub._refresh.pop(_form(request).get("token", ""), None) is not None:
        stub.revoked_refresh_tokens += 1
    return httpx.Response(200)


def _issue(stub: StubApi, grant: _Grant, *, for_api: bool) -> httpx.Response:
    refresh = "rt_" + secrets.token_urlsafe(16)
    access = "at_" + secrets.token_urlsafe(16)
    stub._refresh[refresh] = grant
    if for_api:
        stub._access[access] = grant
    return _json(
        {
            "access_token": access,
            "refresh_token": refresh,
            "token_type": "Bearer",
            "expires_in": 3600,
        }
    )


# ---------------------------------------------------------------------- Library
_PROJECTS = {
    "proj_default": {"name": "Default", "slug": "default", "default": True, "apiSandbox": False},
    "proj_other": {"name": "Other", "slug": "other", "default": False, "apiSandbox": False},
    "proj_sandbox": {
        "name": "API sandbox",
        "slug": "api-sandbox",
        "default": False,
        "apiSandbox": True,
    },
}
_MEDIA = re.compile(r"(image|video|audio)/[a-z0-9.+-]+")


def _projects_for(stub: StubApi, caller: dict[str, Any]) -> list[str]:
    if caller["mode"] == "test":
        return ["proj_sandbox"]
    return [p for p, project in stub.projects.items() if not project["apiSandbox"]]


def _project_json(stub: StubApi, project_id: str) -> dict[str, Any]:
    return {
        "id": project_id,
        **stub.projects[project_id],
        "createdAt": _CREATED_AT,
        "attachments": None,
    }


LABELS = {
    "lab_approved": {"name": "approved", "organization": "org_stub"},
    "lab_review": {"name": "needs-review", "organization": "org_stub"},
    "lab_other": {"name": "approved", "organization": "org_stub_other"},
}
"""Each organization's labels. Only owners and admins make labels, so the pack never does."""


@dataclass
class _Asset:
    id: str
    organization: str
    project_id: str
    sha256: str
    filename: str
    mime_type: str
    data: bytes
    folders: set[str] = field(default_factory=set)
    labels: set[str] = field(default_factory=set)
    favorite: bool = False
    prompt: str | None = None
    run_id: str | None = None
    output_index: int | None = None
    origin: str = "upload"
    previewed: bool = True
    sequence: int = 0
    """Creation order, for sorting."""
    declaration: dict[str, Any] | None = None

    def to_json(self, stub: StubApi, *, detail: bool = False) -> dict[str, Any]:
        found = {
            "id": self.id,
            "projectId": self.project_id,
            "name": self.filename,
            "type": self.mime_type.split("/", 1)[0],
            "origin": self.origin,
            "mimeType": self.mime_type,
            "sizeBytes": len(self.data),
            "sha256": self.sha256,
            "width": None,
            "height": None,
            "durationMs": 1000 if self.mime_type.startswith("video/") else None,
            "favorite": self.favorite,
            "labels": [
                {"id": label, "name": stub.labels[label]["name"]} for label in sorted(self.labels)
            ],
            "runId": self.run_id,
            "outputIndex": self.output_index,
            "createdBy": {"id": "user_stub", "name": None},
            "createdVia": "api",
            "declared": _declared(self.declaration),
            "createdAt": _CREATED_AT,
            "deletedAt": None,
            "webUrl": None,
            "attachmentCount": None,
            "preview": _preview_json(stub, self),
        }
        if detail:
            found |= {"prompt": self.prompt, "promptTruncated": False, "attachments": None}
        return found


def _declared(declaration: dict[str, Any] | None) -> dict[str, Any] | None:
    """A declaration as assets read it, with each field the API always sends."""
    if declaration is None:
        return None
    tool = declaration["tool"]
    integration = tool.get("integration")
    return {
        "tool": {
            "name": tool["name"],
            "version": tool.get("version"),
            "integration": None
            if integration is None
            else {"name": integration["name"], "version": integration.get("version")},
            "models": tool.get("models"),
        },
        "externalRef": declaration.get("externalRef"),
        "occurredAt": declaration.get("occurredAt"),
    }


@dataclass
class _Upload:
    id: str
    organization: str
    project_id: str
    sha256: str
    size: int
    filename: str
    mime_type: str
    folder_id: str | None
    data: bytes | None = None
    status: str = "upload_required"
    asset_id: str | None = None
    error: dict[str, Any] | None = None
    filed: dict[str, Any] | None = None
    declaration: dict[str, Any] | None = None
    run_id: str | None = None
    """The run recording the declaration, when a new file was declared."""

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "projectId": self.project_id,
            "runId": self.run_id,
            "status": self.status,
            "inputAssetId": self.asset_id,
            "upload": None
            if self.status != "upload_required"
            else {
                "method": "PUT",
                "url": f"https://{STORAGE}/{self.id}?signature=stub",
                "headers": {"Content-Type": self.mime_type},
                "expiresAt": _iso(time.time() + 900),
            },
            "error": self.error,
            "folder": self.filed,
        }


def _projects(stub: StubApi, request: httpx.Request) -> httpx.Response:
    who = stub._who(request)
    if isinstance(who, httpx.Response):
        return who
    caller, _ = who
    page = _page(request, _projects_for(stub, caller))
    if isinstance(page, httpx.Response):
        return page
    items, cursor = page
    return _json({"data": [_project_json(stub, p) for p in items], "nextCursor": cursor})


def _page(
    request: httpx.Request, items: list[Any]
) -> tuple[list[Any], str | None] | httpx.Response:
    """A page of `items` by the request's limit (at most 100, default 50) and numeric cursor."""
    try:
        limit = int(request.url.params.get("limit", "50"))
        start = int(request.url.params.get("cursor", "0"))
    except ValueError:
        return _error(400, "validation_failed", "limit and cursor are numbers in the stub.")
    if not 1 <= limit <= 100:
        return _error(400, "validation_failed", "limit is 1 to 100.", param="limit")
    more = start + limit < len(items)
    return items[start : start + limit], str(start + limit) if more else None


def _get_project(stub: StubApi, request: httpx.Request) -> httpx.Response:
    who = stub._who(request)
    if isinstance(who, httpx.Response):
        return who
    caller, _ = who
    project = request.url.path.rsplit("/", 1)[1]
    if project not in _projects_for(stub, caller):
        return _error(404, "not_found", "No such project.")
    return _json(_project_json(stub, project))


def _list_folders(stub: StubApi, request: httpx.Request) -> httpx.Response:
    who = stub._who(request)
    if isinstance(who, httpx.Response):
        return who
    caller, organization = who
    project = request.url.params.get("projectId")
    if project not in _projects_for(stub, caller):
        return _error(404, "not_found", "No such project.", param="projectId")
    folders = [
        _folder_json(f)
        for f in stub.folders.values()
        if f["projectId"] == project and f["organization"] == organization
    ]
    page = _page(request, folders)
    if isinstance(page, httpx.Response):
        return page
    items, cursor = page
    return _json({"data": items, "nextCursor": cursor})


def _project_for(
    stub: StubApi, caller: dict[str, Any], project_id: Any, param: str = "projectId"
) -> str | httpx.Response:
    if project_id is None:
        return _projects_for(stub, caller)[0]
    if project_id not in _projects_for(stub, caller):
        return _error(404, "not_found", "No such project.", param=param)
    return project_id


def _create_folder(stub: StubApi, request: httpx.Request) -> httpx.Response:
    who = stub._who(request)
    if isinstance(who, httpx.Response):
        return who
    caller, organization = who
    body = json.loads(request.content or b"{}")
    project = _project_for(stub, caller, body.get("projectId"))
    if isinstance(project, httpx.Response):
        return project
    if stub.projects[project]["apiSandbox"]:
        return _error(
            403,
            "permission_denied",
            "The API sandbox has no folders, so test keys can't create one.",
        )
    name, parent = body.get("name"), body.get("parentId")
    if not isinstance(name, str) or not name.strip() or "/" in name:
        return _error(400, "validation_failed", "A folder needs a name.", param="name")
    if parent is not None and stub.folders.get(parent, {}).get("projectId") != project:
        return _error(404, "not_found", "No such parent folder.", param="parentId")
    for folder in stub.folders.values():
        same = (folder["projectId"], folder["parentId"], folder["name"]) == (project, parent, name)
        if same and folder["organization"] == organization:
            if body.get("reuseExisting"):
                return _json(_folder_json(folder))
            return _error(409, "conflict", "A folder of that name is already there.", param="name")
    folder = {
        "id": f"fold_{secrets.token_hex(6)}",
        "organization": organization,
        "projectId": project,
        "parentId": parent,
        "name": name,
    }
    stub.folders[folder["id"]] = folder
    return _json(_folder_json(folder), 201)


def _folder_json(folder: dict[str, Any]) -> dict[str, Any]:
    return {
        **{k: v for k, v in folder.items() if k != "organization"},
        "createdAt": _CREATED_AT,
        "attachments": None,
        "attachmentCount": None,
    }


def _create_upload(stub: StubApi, request: httpx.Request) -> httpx.Response:
    who = stub._who(request)
    if isinstance(who, httpx.Response):
        return who
    caller, organization = who
    body = json.loads(request.content or b"{}")
    project = _project_for(stub, caller, body.get("projectId"))
    if isinstance(project, httpx.Response):
        return project
    sha, size, mime = body.get("sha256"), body.get("sizeBytes"), body.get("mimeType")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        return _error(
            400, "validation_failed", "sha256 is 64 lowercase hex digits.", param="sha256"
        )
    if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
        return _error(
            400, "validation_failed", "sizeBytes is a positive integer.", param="sizeBytes"
        )
    if not isinstance(mime, str) or not _MEDIA.fullmatch(mime):
        return _error(400, "validation_failed", "Upload images, video or audio.", param="mimeType")
    declaration = _declaration(stub, caller, organization, body)
    if isinstance(declaration, httpx.Response):
        return declaration
    folder_id = body.get("folderId")
    if folder_id is not None:
        folder = stub.folders.get(folder_id)
        if (
            folder is None
            or folder["projectId"] != project
            or folder["organization"] != organization
        ):
            return _error(404, "not_found", "No such folder in that project.", param="folderId")
    upload = _Upload(
        id=f"upl_{secrets.token_hex(8)}",
        organization=organization,
        project_id=project,
        sha256=sha,
        size=size,
        filename=str(body.get("filename")),
        mime_type=mime,
        folder_id=folder_id,
        declaration=declaration,
    )
    stub.uploads[upload.id] = upload
    existing = next(  # among uploads: placeholder outputs share their bytes
        (
            a
            for a in stub.assets.values()
            if (a.organization, a.project_id, a.sha256) == (organization, project, sha)
        ),
        None,
    )
    if existing is not None:
        _ready(upload, existing)
    return _json(upload.to_json(), 201)


def _ready(upload: _Upload, asset: _Asset) -> None:
    upload.status = "completed"
    upload.asset_id = asset.id
    if upload.folder_id is not None:
        asset.folders.add(upload.folder_id)
        upload.filed = {"id": upload.folder_id, "filed": True, "error": None}


def _put_bytes(stub: StubApi, request: httpx.Request) -> httpx.Response:
    upload = stub.uploads.get(request.url.path.strip("/"))
    if upload is None or request.url.params.get("signature") != "stub":
        return httpx.Response(403)
    if request.headers.get("Authorization"):
        return httpx.Response(400)  # storage never gets the API credential
    upload.data = request.content
    return httpx.Response(200)


def _upload_for(stub: StubApi, request: httpx.Request) -> _Upload | httpx.Response:
    who = stub._who(request)
    if isinstance(who, httpx.Response):
        return who
    _, organization = who
    upload = stub.uploads.get(request.url.path.split("/")[3])
    if upload is None or upload.organization != organization:
        return _error(404, "not_found", "No such upload.")
    return upload


def _complete_upload(stub: StubApi, request: httpx.Request) -> httpx.Response:
    upload = _upload_for(stub, request)
    if isinstance(upload, httpx.Response):
        return upload
    if upload.status == "upload_required":
        data = upload.data
        if (
            data is None
            or len(data) != upload.size
            or hashlib.sha256(data).hexdigest() != upload.sha256
        ):
            return _error(
                409, "invalid_state", "The uploaded bytes don't match sha256 and sizeBytes."
            )
        upload.status = "processing"
    return _json(upload.to_json(), 202 if upload.status == "processing" else 200)


def _get_upload(stub: StubApi, request: httpx.Request) -> httpx.Response:
    upload = _upload_for(stub, request)
    if isinstance(upload, httpx.Response):
        return upload
    if upload.status == "processing" and stub.upload_error is not None:
        upload.status, upload.error = "failed", stub.upload_error
    elif upload.status == "processing":
        assert upload.data is not None
        asset = _Asset(
            id=f"asset_{secrets.token_hex(8)}",
            organization=upload.organization,
            project_id=upload.project_id,
            sha256=upload.sha256,
            filename=upload.filename,
            mime_type=upload.mime_type,
            data=upload.data,
            sequence=stub._next(),
            declaration=upload.declaration,
        )
        if upload.declaration is not None:
            upload.run_id = asset.run_id = f"run_{secrets.token_hex(8)}"
            asset.prompt = upload.declaration.get("prompt")
        stub.assets[asset.id] = asset
        _ready(upload, asset)
    return _json(upload.to_json())


_TOOL_NAME = re.compile(r"[a-z][a-z0-9-]{0,39}")
_DECLARED = ("tool", "sources", "prompt", "workflow", "externalRef", "occurredAt")


def _declaration(
    stub: StubApi, caller: dict[str, Any], organization: str, body: dict[str, Any]
) -> dict[str, Any] | httpx.Response | None:
    """The declaration in an upload or declare body, checked as the API checks it; None when
    the body has none."""
    declared = {k: body[k] for k in _DECLARED if k in body}
    if not declared:
        return None
    tool = declared.get("tool")
    if not isinstance(tool, dict) or not _TOOL_NAME.fullmatch(str(tool.get("name"))):
        return _error(400, "validation_failed", "tool.name is a lowercase slug.", param="tool")
    if str(tool["name"]).startswith("zerogen") or tool["name"] == "external":
        return _error(400, "validation_failed", "tool.name is reserved.", param="tool")
    if len(tool.get("models", [])) > 32 or any(len(m) > 256 for m in tool.get("models", [])):
        return _error(400, "validation_failed", "At most 32 models.", param="tool")
    sources = declared.get("sources", [])
    if len(sources) > 32:
        return _error(400, "validation_failed", "At most 32 sources.", param="sources")
    library = _library(stub)
    for source in sources:
        asset = library.get(source.get("assetId"))
        if (
            asset is None
            or asset.organization != organization
            or asset.project_id not in _projects_for(stub, caller)
        ):
            return _error(404, "not_found", "No such source asset.", param="sources")
    workflow = declared.get("workflow")
    if workflow is not None and len(json.dumps(workflow, separators=(",", ":"))) > 262_144:
        return _error(400, "validation_failed", "workflow is at most 256 KiB.", param="workflow")
    if len(declared.get("prompt", "")) > 20_000:
        return _error(400, "validation_failed", "prompt is too long.", param="prompt")
    return declared


def _declare(stub: StubApi, request: httpx.Request) -> httpx.Response:
    asset = _asset_for(stub, request)
    if isinstance(asset, httpx.Response):
        return asset
    caller, organization = stub._who(request)  # type: ignore[misc]
    declaration = _declaration(stub, caller, organization, json.loads(request.content or b"{}"))
    if isinstance(declaration, httpx.Response):
        return declaration
    if declaration is None:
        return _error(400, "validation_failed", "Send tool.", param="tool")
    if asset.declaration is not None or asset.origin != "upload":
        return _error(409, "invalid_state", "The asset already has a record of how it was made.")
    if any(s["assetId"] == asset.id for s in declaration.get("sources", [])):
        return _error(400, "validation_failed", "An asset isn't its own source.", param="sources")
    asset.declaration = declaration
    asset.prompt = declaration.get("prompt")
    return _json(asset.to_json(stub))


def _update_asset(stub: StubApi, request: httpx.Request) -> httpx.Response:
    asset = _asset_for(stub, request)
    if isinstance(asset, httpx.Response):
        return asset
    body = json.loads(request.content or b"{}")
    if not body or set(body) - {"name", "favorite"}:
        return _error(400, "validation_failed", "Send name, favorite or both.")
    if "favorite" in body and not isinstance(body["favorite"], bool):
        return _error(400, "validation_failed", "favorite is a boolean.", param="favorite")
    if "name" in body:
        asset.filename = str(body["name"])
    if "favorite" in body:
        asset.favorite = body["favorite"]
    return _json(asset.to_json(stub, detail=True))


def _batch(stub: StubApi, request: httpx.Request) -> tuple[str, list[_Asset]] | httpx.Response:
    """The organization and the readable assets a batch request names; all or nothing."""
    who = stub._who(request)
    if isinstance(who, httpx.Response):
        return who
    caller, organization = who
    ids = json.loads(request.content or b"{}").get("assetIds")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 100:
        return _error(400, "validation_failed", "assetIds holds 1 to 100 IDs.", param="assetIds")
    library = _library(stub)
    assets = [library.get(i) for i in dict.fromkeys(ids)]
    if any(
        a is None
        or a.organization != organization
        or a.project_id not in _projects_for(stub, caller)
        for a in assets
    ):
        return _error(404, "not_found", "No such asset.", param="assetIds")
    return organization, assets  # type: ignore[return-value]


def _label_assets(stub: StubApi, request: httpx.Request) -> httpx.Response:
    batch = _batch(stub, request)
    if isinstance(batch, httpx.Response):
        return batch
    organization, assets = batch
    label_id = request.url.path.split("/")[3]
    if stub.labels.get(label_id, {}).get("organization") != organization:
        return _error(404, "not_found", "No such label.")
    changed = [a.id for a in assets if label_id not in a.labels]
    for asset in assets:
        asset.labels.add(label_id)
    return _json(
        {
            "updatedAssetIds": changed,
            "skippedAssetIds": [a.id for a in assets if a.id not in changed],
        }
    )


def _folder_assets(stub: StubApi, request: httpx.Request) -> httpx.Response:
    batch = _batch(stub, request)
    if isinstance(batch, httpx.Response):
        return batch
    organization, assets = batch
    folder = stub.folders.get(request.url.path.split("/")[3])
    if folder is None or folder["organization"] != organization:
        return _error(404, "not_found", "No such folder.")
    changed = [
        a.id
        for a in assets
        if a.project_id == folder["projectId"] and folder["id"] not in a.folders
    ]
    for asset in assets:
        if asset.id in changed:
            asset.folders.add(folder["id"])
    return _json(
        {
            "updatedAssetIds": changed,
            "skippedAssetIds": [a.id for a in assets if a.id not in changed],
        }
    )


def _search_assets(stub: StubApi, request: httpx.Request) -> httpx.Response:
    who = stub._who(request)
    if isinstance(who, httpx.Response):
        return who
    caller, organization = who
    query = request.url.params
    readable = _projects_for(stub, caller)
    project = query.get("projectId")
    if project is not None and project not in readable:
        return _error(404, "not_found", "No such project.", param="projectId")
    folder = query.get("folderId")
    if folder is not None and project is None:
        return _error(400, "validation_failed", "folderId needs projectId.", param="folderId")
    if folder not in (None, "unfiled") and stub.folders.get(folder, {}).get("projectId") != project:
        return _error(404, "not_found", "No such folder in that project.", param="folderId")
    words = (query.get("q") or "").casefold().split()[:8]
    if query.get("q") is not None and len(query["q"].strip()) < 2:
        return _error(400, "validation_failed", "q is at least two characters.", param="q")
    labels = set(query.get_list("labelId"))
    favorite = query.get("favorite")
    try:
        limit = int(query.get("limit", "20"))
        start = int(query.get("cursor", "0"))
    except ValueError:
        return _error(400, "validation_failed", "limit and cursor are numbers in the stub.")
    if not 1 <= limit <= 50:
        return _error(400, "validation_failed", "limit is 1 to 50.", param="limit")
    found = [
        a
        for a in _library(stub).values()
        if a.organization == organization
        and a.project_id in readable
        and project in (None, a.project_id)
        and (folder is None or (folder == "unfiled" and not a.folders) or folder in a.folders)
        and (favorite is None or a.favorite == (favorite == "true"))
        and (not labels or labels & a.labels)
        and query.get("type") in (None, a.mime_type.split("/", 1)[0])
        and all(word in a.filename.casefold() for word in words)
    ]
    found.sort(key=lambda a: a.sequence, reverse=query.get("sort", "newest") == "newest")
    page = found[start : start + limit]
    more = start + limit < len(found)
    return _json(
        {
            "data": [a.to_json(stub) for a in page],
            "nextCursor": str(start + limit) if more else None,
        }
    )


def _asset_for(stub: StubApi, request: httpx.Request) -> _Asset | httpx.Response:
    who = stub._who(request)
    if isinstance(who, httpx.Response):
        return who
    caller, organization = who
    asset = _library(stub).get(request.url.path.split("/")[3])
    if (
        asset is None
        or asset.organization != organization
        or asset.project_id not in _projects_for(stub, caller)
    ):
        return _error(404, "not_found", "No such asset.")
    return asset


def _get_asset(stub: StubApi, request: httpx.Request) -> httpx.Response:
    asset = _asset_for(stub, request)
    if isinstance(asset, httpx.Response):
        return asset
    return _json(asset.to_json(stub, detail=True))


def _list_labels(stub: StubApi, request: httpx.Request) -> httpx.Response:
    who = stub._who(request)
    if isinstance(who, httpx.Response):
        return who
    _, organization = who
    labels = [
        {
            "id": label_id,
            "name": label["name"],
            "description": None,
            "color": "#7c5cff",
            "assetCount": None,
            "archivedAt": None,
        }
        for label_id, label in stub.labels.items()
        if label["organization"] == organization
    ]
    page = _page(request, labels)
    if isinstance(page, httpx.Response):
        return page
    items, cursor = page
    return _json({"data": items, "nextCursor": cursor})


# ---------------------------------------------------------------------- helpers
_ROUTES: dict[tuple[str, str, str], Handler] = {
    ("GET", API.host, "/v1/me"): _me,
    ("GET", API.host, "/v1/models"): _models,
    ("POST", API.host, "/v1/runs"): _create_run,
    ("GET", API.host, "/v1/projects"): _projects,
    ("GET", API.host, "/v1/folders"): _list_folders,
    ("POST", API.host, "/v1/folders"): _create_folder,
    ("POST", API.host, "/v1/uploads"): _create_upload,
    ("POST", API.host, "/v1/runs/quote"): _quote_run,
    ("GET", API.host, "/v1/assets"): _search_assets,
    ("GET", API.host, "/v1/labels"): _list_labels,
    ("GET", API.host, "/.well-known/oauth-protected-resource/v1"): _protected_resource,
    ("GET", "auth.zerogen.invalid", "/.well-known/oauth-authorization-server"): (
        _authorization_server
    ),
    ("POST", "auth.zerogen.invalid", "/device"): _device,
    ("POST", "auth.zerogen.invalid", "/token"): _token,
    ("POST", "auth.zerogen.invalid", "/revoke"): _revoke,
}


_PATTERNS: dict[tuple[str, re.Pattern[str]], Handler] = {
    ("GET", re.compile(r"/v1/runs/run_[0-9a-f]+")): _get_run,
    ("POST", re.compile(r"/v1/runs/run_[0-9a-f]+/cancel")): _cancel_run,
    ("POST", re.compile(r"/v1/uploads/upl_[0-9a-f]+/complete")): _complete_upload,
    ("GET", re.compile(r"/v1/uploads/upl_[0-9a-f]+")): _get_upload,
    ("GET", re.compile(r"/v1/models/[a-z0-9][a-z0-9._/-]*")): _model_detail,
    ("GET", re.compile(r"/v1/projects/proj_[a-z0-9_]+")): _get_project,
    ("GET", re.compile(r"/v1/assets/asset_[0-9a-f_]+/download")): _asset_download,
    ("GET", re.compile(r"/v1/assets/asset_[0-9a-f_]+")): _get_asset,
    ("PATCH", re.compile(r"/v1/assets/asset_[0-9a-f_]+")): _update_asset,
    ("POST", re.compile(r"/v1/assets/asset_[0-9a-f_]+/declaration")): _declare,
    ("POST", re.compile(r"/v1/labels/lab_[a-z0-9_]+/assets")): _label_assets,
    ("POST", re.compile(r"/v1/folders/fold_[0-9a-f]+/assets")): _folder_assets,
}


def _app_mode(client_id: str) -> apps.Mode | None:
    for mode, app in apps.APPS[apps.STUB].items():
        if app == client_id:
            return mode  # type: ignore[return-value]
    return None


def _form(request: httpx.Request) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


def _json(body: Any, status: int = 200, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(
        status,
        content=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Request-Id": "req_stub", **(headers or {})},
    )


def _error(
    status: int,
    code: str,
    message: str,
    retryable: bool = False,
    *,
    param: str | None = None,
    details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    error = {
        "code": code,
        "message": message,
        "param": param,
        "retryable": retryable,
        "details": details,
    }
    return _json({"error": error}, status, headers)


def _oauth_error(status: int, error: str) -> httpx.Response:
    return _json({"error": error}, status)
