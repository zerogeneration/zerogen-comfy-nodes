"""The quote line on a run node: what the node's current values would cost, before queuing.

The front end sends the node's values about 1.5 seconds after the last change. The quote is
cached by the request's hash for ten minutes per user, and dropped when the user's credential
or organization changes. It can't price local inputs that aren't uploaded yet, so with a socket
connected it says "from" (design section 6).
"""

from __future__ import annotations

import time
from typing import Any

from zerogen import ZeroGenError

from .body import InvalidRequest, build, parse_settings, request_key
from .clients import ClientFactory
from .money import micro, usd
from .run_node import RunValues, check_values, output_fields
from .settings import Capability, Settings

CACHE_SECONDS = 600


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
        settings=text("settings"),
        max_cost_usd=number("max_cost_usd", 0.0),
    )


class QuoteBook:
    def __init__(self, factory: ClientFactory) -> None:
        self.factory = factory
        self._cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}

    def forget(self, user: str) -> None:
        for key in [k for k in self._cache if k[0] == user]:
            self._cache.pop(key, None)

    async def quote(
        self,
        user: str,
        capability: Capability,
        values: RunValues,
        settings: Settings,
        *,
        connected: bool,
    ) -> dict[str, Any]:
        """The quote line for `values`. Raises `InvalidRequest` for values the node itself would
        refuse, and the API's error for any other refusal."""
        checked = check_values(values)
        if checked is not True:
            raise InvalidRequest("values", str(checked))
        body = build(
            model=values.model_id,
            prompt=values.prompt or None,
            output=output_fields(values),
            settings=parse_settings(values.settings),
        )
        key = (user, request_key(body, 0))
        cached = self._cache.get(key)
        if cached is not None and time.time() - cached[0] < CACHE_SECONDS:
            billing = cached[1]
        else:
            try:
                async with self.factory.session(user) as client:
                    quote = await client.runs.quote(body)
            except ZeroGenError as error:
                if connected and error.code == "validation_failed" and _about_inputs(error):
                    return _unpriced()
                raise
            billing = {"mode": quote.billing.mode, "quoted": quote.billing.quoted_micro_usd}
            self._cache[key] = (time.time(), billing)
        if values.max_cost_usd:
            cap = micro(values.max_cost_usd)
        else:
            cap = settings.cap_micro_usd(capability)
        return line(billing["mode"], billing["quoted"], cap, connected=connected)


def line(mode: str, quoted: int, cap: int, *, connected: bool) -> dict[str, Any]:
    """The quote line's words, and whether the quote is over the cap."""
    over = mode == "platform" and quoted > cap
    if mode == "test":
        text = "Test: no charge"
    elif mode == "byok":
        text = "Your provider key"
    else:
        text = f"{'From' if connected else 'Quote'} {usd(quoted)}"
        if over:
            text += f", over the {usd(cap)} cap"
    return {
        "text": text,
        "mode": mode,
        "quoted_micro_usd": quoted,
        "cap_micro_usd": cap,
        "over_cap": over,
        "partial": connected,
    }


def _about_inputs(error: ZeroGenError) -> bool:
    return (error.param or "").startswith("inputs")


def _unpriced() -> dict[str, Any]:
    return {
        "text": "Priced when run: its inputs aren't uploaded yet",
        "mode": None,
        "quoted_micro_usd": None,
        "cap_micro_usd": None,
        "over_cap": False,
        "partial": True,
    }
