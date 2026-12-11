"""Builds a `POST /v1/runs` body from a run node's values, and checks what ComfyUI doesn't.

A run node has widgets for the settings most models share and a JSON `settings` value for the
rest (decision 1a). ComfyUI checks a widget's min, max and options, but not a wired value (probe
check 3: a `duration` with max 20 received 99), so the node checks every value here, before
anything is spent. The API still validates the whole body.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .models import check_model_id

OWNED = {
    "model": "model_id",
    "prompt": "prompt",
    "inputs": "the node's input sockets",
    "seed": "variation",
    "maxCostMicroUsd": "the cap in ZeroGen: Settings",
    "projectId": "the destination",
    "folderId": "the destination",
    "test": None,
    "upscaleDraft": None,
}
"""Body fields the node sets itself, which `settings` can't, and what sets each instead."""


class InvalidRequest(ValueError):
    def __init__(self, param: str, message: str) -> None:
        super().__init__(message)
        self.param = param
        self.message = message


def parse_settings(text: str | None) -> dict[str, Any]:
    """The node's `settings`: a JSON object of body fields, such as
    `{"parameters": {"guidance": 4}, "output": {"quality": "high"}}`."""
    if text is None or not text.strip():
        return {}
    try:
        value = json.loads(text)
    except json.JSONDecodeError as error:
        raise InvalidRequest(
            "settings",
            f"settings isn't valid JSON: {error.msg} (line {error.lineno}, column {error.colno}).",
        ) from None
    if not isinstance(value, dict):
        raise InvalidRequest(
            "settings", 'settings is a JSON object, such as {"parameters": {"guidance": 4}}.'
        )
    for key in value:
        if key in OWNED:
            instead = OWNED[key]
            raise InvalidRequest(
                f"settings.{key}",
                f"settings can't set {key}"
                + (
                    f"; use {instead} on the node." if instead else ", which the pack doesn't send."
                ),
            )
    for key in ("output", "parameters"):
        if key in value and not isinstance(value[key], dict):
            raise InvalidRequest(f"settings.{key}", f"settings.{key} is a JSON object.")
    return value


def check_number(
    param: str, value: Any, *, minimum: float, maximum: float, integer: bool = False
) -> float | int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise InvalidRequest(param, f"{param} is a number, not {value!r}.")
    if integer and value != int(value):
        raise InvalidRequest(param, f"{param} is a whole number, not {value!r}.")
    if not minimum <= value <= maximum:
        raise InvalidRequest(param, f"{param} is {minimum:g} to {maximum:g}, not {value:g}.")
    return int(value) if integer else value


def check_choice(param: str, value: Any, choices: Iterable[str]) -> str:
    options = list(choices)
    if value not in options:
        raise InvalidRequest(param, f"{param} is one of {', '.join(options)}, not {value!r}.")
    return value


def build(
    *,
    model: str,
    prompt: str | None = None,
    inputs: Sequence[tuple[str, str]] = (),
    output: Mapping[str, Any] | None = None,
    settings: Mapping[str, Any] | None = None,
    seed: int | None = None,
    project_id: str | None = None,
    folder_id: str | None = None,
) -> dict[str, Any]:
    """The create body. `output` holds the node's own output widgets, None meaning the model's
    default; `settings` is `parse_settings`'s result. Nothing here sets the cost cap, which only
    the create sends (probe recommendation 8)."""
    checked = check_model_id(model)
    if checked is not True:
        raise InvalidRequest("model_id", checked)
    body: dict[str, Any] = {"model": model.strip()}
    if prompt is not None and prompt.strip():
        body["prompt"] = prompt
    if inputs:
        body["inputs"] = [{"role": role, "assetId": asset_id} for role, asset_id in inputs]
    extra = dict(settings or {})
    merged = dict(extra.pop("output", {}))
    for key, value in (output or {}).items():
        if value is None:
            continue
        if key in merged:
            raise InvalidRequest(
                f"settings.output.{key}",
                f"output.{key} is set both on the node and in settings; keep one.",
            )
        merged[key] = value
    if merged:
        body["output"] = merged
    body.update(extra)
    if seed is not None:
        body["seed"] = seed
    if project_id:
        body["projectId"] = project_id
    if folder_id:
        body["folderId"] = folder_id
    return body


def request_key(body: Mapping[str, Any], variation: int) -> str:
    """The journal's key for a request: the canonical body, without the cap, and the variation.
    Two queues of the same request and variation are the same take."""
    canonical = json.dumps(
        {k: v for k, v in body.items() if k != "maxCostMicroUsd"},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(f"{canonical}\nvariation={variation}".encode()).hexdigest()
