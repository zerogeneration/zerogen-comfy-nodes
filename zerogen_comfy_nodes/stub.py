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

Runs end `run_seconds` after they start, or the request's `test.delaySeconds`, and make no
media. `Prefer: wait` holds a response without blocking, so only async clients may read runs.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import parse_qs

import httpx

from . import apps

API = httpx.URL(apps.STUB)
AUTH = "https://auth.zerogen.invalid"
_KEY = re.compile(r"zg_(test|live)_[A-Za-z0-9_]{8,}")
_CREATED_AT = "2026-12-01T00:00:00.000Z"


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
    run_cap: dict[str, int] = field(default_factory=lambda: {"test": 4, "live": 10})
    """Runs in progress an organization may have, by mode, as the API's limits."""
    retry_after: int = 1
    cancel_finds: Literal["running", "ended", "unstoppable"] = "running"
    """What a cancel finds a run doing, as the API's cancel can: `running` stops it, `ended` finds
    it already ended as its outputs say, and `unstoppable` leaves it running, as an output a
    vendor won't stop does."""
    cancel_keeps: int = 0
    """Outputs a vendor had already finished when a run is stopped: they're kept and charged."""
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

    # ------------------------------------------------------------------ transport
    def transport(self) -> httpx.MockTransport:
        """A transport for both `httpx.Client` and `httpx.AsyncClient`."""
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> Reply:
        with self._lock:
            self.calls.append((request.method, request.url.path))
            route = _ROUTES.get((request.method, request.url.host, request.url.path))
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
                "state": "held" if ended is None else ("charged" if succeeded else "released"),
                "hold": {"state": "running", "endedAt": None} if ended is None else None,
                "quotedMicroUsd": self.price,
                "heldMicroUsd": (0 if test else self.price) if ended is None else None,
                "chargedMicroUsd": None
                if ended is None
                else (0 if test else per_output * succeeded),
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
            "width": 64,
            "height": 64,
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
    model = next((m for m in CATALOG if m["id"] == body.get("model")), None)
    if model is None or (organization["id"] != "org_stub" and model["id"] == "stub/still-1/edit"):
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
    output = body.get("output") or {}
    count = int(output.get("count", 1))
    if model["capability"] == "video":
        price = _PRICES["video"] * int(output.get("durationSeconds", 5))
    else:
        price = _PRICES[model["capability"]] * count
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
    )
    if key:
        stub._idempotent[(organization["id"], key)] = run_id
    return stub._reply(run_id, request, created=True)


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


# ---------------------------------------------------------------------- helpers
_ROUTES: dict[tuple[str, str, str], Handler] = {
    ("GET", API.host, "/v1/me"): _me,
    ("GET", API.host, "/v1/models"): _models,
    ("POST", API.host, "/v1/runs"): _create_run,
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
