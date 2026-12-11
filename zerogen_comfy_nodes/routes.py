"""The pack's routes on ComfyUI's server, for its account dialog. None returns a key or a token.

ComfyUI refuses cross-site requests to them while it's reached on a loopback address, but anyone
who can reach the server can call them, so they stay to the account and, later, reads.
"""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Awaitable, Callable
from typing import Any

from aiohttp import web

from .account import Account, AccountError
from .credentials import UnknownUser

RequestUser = Callable[[web.Request], str]
Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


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

    return wrapped


def add_routes(routes: web.RouteTableDef, account: Account, request_user: RequestUser) -> None:
    @routes.get("/zerogen/account")
    @_refusals
    async def get_account(request: web.Request) -> web.Response:
        fresh = request.rel_url.query.get("fresh") == "1"
        return web.json_response(await account.summary(request_user(request), fresh=fresh))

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
        return web.json_response(await account.store_key(request_user(request), key))

    @routes.post("/zerogen/signout")
    @_refusals
    async def sign_out(request: web.Request) -> web.Response:
        return web.json_response(await account.sign_out(request_user(request)))

    @routes.post("/zerogen/organization")
    @_refusals
    async def set_organization(request: web.Request) -> web.Response:
        organization = (await json_body(request)).get("id")
        if not isinstance(organization, str):
            return error(400, "invalid_organization", "Send id.")
        return web.json_response(
            await account.set_organization(request_user(request), organization)
        )
