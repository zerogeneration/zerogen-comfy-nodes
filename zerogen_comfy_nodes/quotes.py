"""The quote line on a run node: what the node's current values would cost, before queuing.

The front end sends the node's values about 1.5 seconds after the last change. The quote is
cached by the request's hash for ten minutes per user, and dropped when the user's credential
or organization changes. Library assets on a socket are priced by ID once the front end knows
them. Local media isn't uploaded until the node runs, and another node's assets aren't known
until it has run, so without them it says "from" (design section 6).
"""

from __future__ import annotations

import re
from typing import Any, Literal

from zerogen import ZeroGenError

from .body import InvalidRequest, build, parse_settings, request_key
from .catalog import UserCache
from .clients import ClientFactory
from .money import usd
from .run_node import IMAGE_ROLES, VIDEO_ROLES, RunValues, check_values, output_fields
from .settings import Capability, Settings

CACHE_SECONDS = 600
MAX_INPUTS = 32
ASSET_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")

SOCKETS = {"image": IMAGE_ROLES, "video": VIDEO_ROLES}
"""A run node's sockets by capability, to the API's roles."""

Pending = Literal["upload", "run"]
"""Why an input isn't in the quote: local media to upload, or assets from a node that hasn't
run yet."""


def values_from_json(body: dict[str, Any]) -> RunValues:
    """A run node's values as the front end sends them. Wrong types are refused."""

    def text(name: str) -> str:
        value = body.get(name, "")
        if not isinstance(value, str):
            raise InvalidRequest(name, f"{name} is text.")
        return value

    def number(name: str, default: float) -> Any:
        value = body.get(name, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise InvalidRequest(name, f"{name} is a number.")
        return value

    return RunValues(
        model_id=text("model_id"),
        prompt=text("prompt"),
        aspect_ratio=text("aspect_ratio"),
        resolution=text("resolution"),
        count=number("count", 1),
        duration_seconds=number("duration_seconds", 0),
        settings=text("settings"),
    )


def inputs_from_json(body: dict[str, Any]) -> tuple[list[tuple[str, str]], Pending | None]:
    """The Library assets on a node's sockets, socket by socket, and why any other input is
    left out. Wrong shapes are refused."""
    given = body.get("inputs") or {}
    if not isinstance(given, dict):
        raise InvalidRequest("inputs", "inputs maps a role to asset IDs.")
    inputs: list[tuple[str, str]] = []
    for socket, ids in given.items():
        if not isinstance(ids, list) or not all(
            isinstance(i, str) and ASSET_ID.fullmatch(i) for i in ids
        ):
            raise InvalidRequest(f"inputs.{socket}", f"inputs.{socket} is a list of asset IDs.")
        inputs += [(socket, asset_id) for asset_id in ids]
    if len(inputs) > MAX_INPUTS:
        raise InvalidRequest("inputs", f"A quote takes at most {MAX_INPUTS} inputs.")
    pending = body.get("pending")
    if pending not in (None, "upload", "run"):
        raise InvalidRequest("pending", "pending is upload, run or null.")
    return inputs, pending


class QuoteBook:
    def __init__(self, factory: ClientFactory) -> None:
        self.factory = factory
        # A quote read with a credential that has changed since isn't kept (`UserCache`).
        self._cache: UserCache[dict[str, Any]] = UserCache(None, CACHE_SECONDS)

    def forget(self, user: str) -> None:
        self._cache.forget(user)

    async def quote(
        self,
        user: str,
        capability: Capability,
        values: RunValues,
        settings: Settings,
        *,
        inputs: list[tuple[str, str]] | None = None,
        pending: Pending | None = None,
    ) -> dict[str, Any]:
        """The quote line for `values` with `inputs`, the assets known so far. Raises
        `InvalidRequest` for values the node itself would refuse, and the API's error for any
        other refusal, except one for missing inputs while some are `pending`."""
        checked = check_values(values)
        if checked is not True:
            raise InvalidRequest("values", str(checked))
        roles = SOCKETS[capability]
        for socket, _ in inputs or ():
            if socket not in roles:
                raise InvalidRequest(f"inputs.{socket}", f"The {capability} node has no {socket}.")
        body = build(
            model=values.model_id,
            prompt=values.prompt or None,
            inputs=[(roles[socket], asset_id) for socket, asset_id in inputs or ()],
            output=output_fields(values),
            settings=parse_settings(values.settings),
        )

        async def load() -> dict[str, Any]:
            async with self.factory.session(user) as client:
                quote = await client.runs.quote(body)
            return {"mode": quote.billing.mode, "quoted": quote.billing.quoted_micro_usd}

        try:
            _, billing = await self._cache.get(user, request_key(body, 0), load=load)
        except ZeroGenError as error:
            if pending and error.code == "validation_failed" and _about_inputs(error):
                return _unpriced(pending)
            raise
        cap = settings.cap_micro_usd(capability)
        return line(billing["mode"], billing["quoted"], cap, partial=pending is not None)


def line(mode: str, quoted: int, cap: int, *, partial: bool) -> dict[str, Any]:
    """The quote line's words, and whether the quote is over the cap."""
    over = mode == "platform" and quoted > cap
    if mode == "test":
        text = "Test: no charge"
    elif mode == "byok":
        text = "Your provider key"
    else:
        text = f"{'From' if partial else 'Quote'} {usd(quoted)}"
        if over:
            text += f", over the {usd(cap)} cap"
    return {
        "text": text,
        "mode": mode,
        "quoted_micro_usd": quoted,
        "cap_micro_usd": cap,
        "over_cap": over,
        "partial": partial,
    }


def _about_inputs(error: ZeroGenError) -> bool:
    return (error.param or "").startswith("inputs")


def _unpriced(pending: Pending) -> dict[str, Any]:
    why = (
        "its inputs aren't uploaded yet" if pending == "upload" else "an input node hasn't run yet"
    )
    return {
        "text": f"Priced when run: {why}",
        "mode": None,
        "quoted_micro_usd": None,
        "cap_micro_usd": None,
        "over_cap": False,
        "partial": True,
    }
