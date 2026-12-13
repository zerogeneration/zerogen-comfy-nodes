"""The pack's routes on ComfyUI's server, for its dialogs and pickers. None returns a key or a
token.

ComfyUI refuses cross-site requests to them while it's reached on a loopback address, but anyone
who can reach the server can call them, so they stay to the account and, later, reads.
"""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx
import zerogen
from aiohttp import web

from . import previews
from .account import Account, AccountError, describe
from .body import InvalidRequest
from .clients import NotSignedIn
from .credentials import UnknownUser
from .fields import describe as describe_fields
from .library import ASSET_TYPES, LibraryPickers
from .models import CAPABILITIES, ModelCatalog, check_model_id
from .quotes import QuoteBook, inputs_from_json, values_from_json
from .run_node import SAFE_ID
from .settings import CAPABILITIES as RUN_CAPABILITIES
from .settings import DEFAULTS, InvalidSettings, SettingsStore

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


@dataclass(frozen=True)
class RouteContext:
    account: Account
    settings: SettingsStore
    models: ModelCatalog
    quotes: QuoteBook
    library: LibraryPickers
    request_user: Callable[[web.Request], str]
    """The ComfyUI user a request comes from; raises `UnknownUser`."""
    warnings: Callable[[web.Request], list[str]]
    """What to tell the person about who else can reach ComfyUI."""


def error(status: int, code: str, message: str) -> web.Response:
    return web.json_response({"error": {"code": code, "message": message}}, status=status)


async def json_body(request: web.Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _refusals(handler: Handler) -> Handler:
    @functools.wraps(handler)
    async def wrapped(request: web.Request) -> web.StreamResponse:
        try:
            return await handler(request)
        except UnknownUser as refusal:
            return error(403, "unknown_user", str(refusal))
        except AccountError as refusal:
            return error(refusal.status, refusal.code, refusal.message)
        except NotSignedIn as refusal:
            return error(401, "not_signed_in", str(refusal))
        except InvalidRequest as refusal:
            return web.json_response(
                {
                    "error": {
                        "code": "invalid_request",
                        "message": str(refusal),
                        "param": refusal.param,
                    }
                },
                status=400,
            )
        except (
            zerogen.ZeroGenError,
            zerogen.ZeroGenConnectionError,
            zerogen.LoginError,
        ) as failure:
            code, message = describe(failure)
            return error(502, code, message)
        except InvalidSettings as refusal:
            return web.json_response(
                {
                    "error": {
                        "code": "invalid_settings",
                        "message": refusal.message,
                        "param": refusal.param,
                    }
                },
                status=400,
            )

    return wrapped


def add_routes(routes: web.RouteTableDef, context: RouteContext) -> None:
    account, request_user = context.account, context.request_user

    def described(request: web.Request, summary: dict[str, Any]) -> web.Response:
        """An account summary for the dialog, which redraws from whichever route answered."""
        return web.json_response({**summary, "warnings": context.warnings(request)})

    @routes.get("/zerogen/account")
    @_refusals
    async def get_account(request: web.Request) -> web.Response:
        fresh = request.rel_url.query.get("fresh") == "1"
        return described(request, await account.summary(request_user(request), fresh=fresh))

    @routes.get("/zerogen/settings")
    @_refusals
    async def get_settings(request: web.Request) -> web.Response:
        settings = await asyncio.to_thread(context.settings.load, request_user(request))
        return web.json_response({"settings": settings.to_json(), "defaults": DEFAULTS.to_json()})

    @routes.post("/zerogen/settings")
    @_refusals
    async def update_settings(request: web.Request) -> web.Response:
        user = request_user(request)
        changes = await json_body(request)
        settings = await asyncio.to_thread(context.settings.update, user, changes)
        return web.json_response({"settings": settings.to_json(), "defaults": DEFAULTS.to_json()})

    @routes.get("/zerogen/models")
    @_refusals
    async def get_models(request: web.Request) -> web.Response:
        user = request_user(request)
        capability = request.rel_url.query.get("capability")
        if capability not in CAPABILITIES:
            return error(
                400, "invalid_capability", f"capability is one of {', '.join(CAPABILITIES)}."
            )
        fresh = request.rel_url.query.get("fresh") == "1"
        return web.json_response(await context.models.list(user, capability, fresh=fresh))

    @routes.get("/zerogen/model")
    @_refusals
    async def get_model(request: web.Request) -> web.Response:
        """Where the model takes each of a run node's common widgets, so the node can disable
        the ones it doesn't take."""
        model_id = request.rel_url.query.get("id", "")
        checked = check_model_id(model_id)
        if checked is not True:
            raise InvalidRequest("id", checked)
        detail = await context.models.detail(request_user(request), model_id)
        return web.json_response(
            {
                "id": detail["id"],
                "capability": detail["capability"],
                "fields": describe_fields(detail["schema"]),
            }
        )

    @routes.get("/zerogen/projects")
    @_refusals
    async def get_projects(request: web.Request) -> web.Response:
        fresh = request.rel_url.query.get("fresh") == "1"
        return web.json_response(await context.library.projects(request_user(request), fresh=fresh))

    @routes.get("/zerogen/folders")
    @_refusals
    async def get_folders(request: web.Request) -> web.Response:
        """The folders of `project`, or, when it's blank, of the project a node with a blank
        project runs in: the settings' default, else the organization's."""
        user = request_user(request)
        project = request.rel_url.query.get("project", "").strip()
        if not project:
            project = (await asyncio.to_thread(context.settings.load, user)).project or ""
        try:
            folders = await context.library.folders(user, project or None)
        except LookupError as missing:
            return error(404, "not_found", str(missing))
        return web.json_response(folders)

    @routes.get("/zerogen/assets")
    @_refusals
    async def get_assets(request: web.Request) -> web.Response:
        """A page of the Library for the asset picker: `project` (blank for every project), `q`
        (two characters or more), `type`, `favorite=1` and `cursor`."""
        query = request.rel_url.query
        asset_type = query.get("type") or None
        if asset_type is not None and asset_type not in ASSET_TYPES:
            return error(400, "invalid_type", f"type is one of {', '.join(ASSET_TYPES)}.")
        q = query.get("q", "").strip()
        page = await context.library.assets(
            request_user(request),
            project_id=query.get("project", "").strip() or None,
            q=q if len(q) >= 2 else None,
            asset_type=asset_type,
            favorite=query.get("favorite") == "1",
            cursor=query.get("cursor") or None,
        )
        return web.json_response(page)

    @routes.get("/zerogen/labels")
    @_refusals
    async def get_labels(request: web.Request) -> web.Response:
        """The organization's label names, for the labels picker."""
        return web.json_response(await context.library.labels(request_user(request)))

    @routes.get("/zerogen/asset")
    @_refusals
    async def get_asset(request: web.Request) -> web.Response:
        asset_id = request.rel_url.query.get("id", "").strip()
        if not SAFE_ID.fullmatch(asset_id):
            return error(400, "invalid_asset", "Send id, an asset ID.")
        return web.json_response(await context.library.asset(request_user(request), asset_id))

    @routes.get(previews.ROUTE + "/{token}")
    async def get_preview(request: web.Request) -> web.StreamResponse:
        """An asset preview the picker listed for this user, streamed from storage. Any other
        token, or one that has expired, is refused (`previews`)."""
        try:
            user = request_user(request)
        except UnknownUser:
            return web.Response(status=403)
        token = request.match_info["token"]
        try:
            upstream = await context.library.previews.open(user, token)
        except httpx.HTTPError:
            return web.Response(status=502)
        if upstream is None:
            return web.Response(status=404)
        try:
            media_type = upstream.headers.get("Content-Type", "")
            if upstream.status_code != 200 or not media_type.startswith(previews.MEDIA_TYPES):
                return web.Response(status=502)
            headers = {"Content-Type": media_type, "Cache-Control": "private, no-store"}
            if "Content-Length" in upstream.headers:
                headers["Content-Length"] = upstream.headers["Content-Length"]
            response = web.StreamResponse(headers=headers)
            await response.prepare(request)
            async for chunk in upstream.aiter_bytes():
                await response.write(chunk)
            await response.write_eof()
            return response
        except httpx.HTTPError:
            return web.Response(status=502)
        finally:
            await upstream.aclose()

    @routes.post("/zerogen/quote")
    @_refusals
    async def quote(request: web.Request) -> web.Response:
        user = request_user(request)
        body = await json_body(request)
        capability = body.get("capability")
        if capability not in RUN_CAPABILITIES:
            return error(
                400, "invalid_capability", f"capability is one of {', '.join(RUN_CAPABILITIES)}."
            )
        values = values_from_json(body)
        inputs, pending = inputs_from_json(body)
        line = await context.quotes.quote(user, capability, values, inputs=inputs, pending=pending)
        return web.json_response(line)

    @routes.post("/zerogen/signin/start")
    @_refusals
    async def start_sign_in(request: web.Request) -> web.Response:
        user = request_user(request)
        test = (await json_body(request)).get("test") is True
        started = await asyncio.to_thread(account.start_sign_in, user, test=test)
        return web.json_response(started)

    @routes.get("/zerogen/signin/status")
    @_refusals
    async def sign_in_status(request: web.Request) -> web.Response:
        sign_in_id = request.rel_url.query.get("id", "")
        return web.json_response(account.sign_in_status(sign_in_id, request_user(request)))

    @routes.post("/zerogen/signin/cancel")
    @_refusals
    async def cancel_sign_in(request: web.Request) -> web.Response:
        sign_in_id = str((await json_body(request)).get("id", ""))
        account.cancel_sign_in(sign_in_id, request_user(request))
        return web.json_response({"ok": True})

    @routes.post("/zerogen/key")
    @_refusals
    async def store_key(request: web.Request) -> web.Response:
        key = (await json_body(request)).get("api_key")
        if not isinstance(key, str):
            return error(400, "invalid_key", "Send api_key.")
        return described(request, await account.store_key(request_user(request), key))

    @routes.post("/zerogen/signout")
    @_refusals
    async def sign_out(request: web.Request) -> web.Response:
        return described(request, await account.sign_out(request_user(request)))

    @routes.post("/zerogen/organization")
    @_refusals
    async def set_organization(request: web.Request) -> web.Response:
        organization = (await json_body(request)).get("id")
        if not isinstance(organization, str):
            return error(400, "invalid_organization", "Send id.")
        return described(
            request, await account.set_organization(request_user(request), organization)
        )
