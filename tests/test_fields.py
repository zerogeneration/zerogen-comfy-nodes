"""Each common widget goes where the model's own request schema has it. The schemas are three
real models' from `/v1` model detail, captured on 2026-12-13, each with a different layout."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from zerogen_comfy_nodes.body import build
from zerogen_comfy_nodes.fields import describe, place, places
from zerogen_comfy_nodes.run_node import RunValues, chosen

SCHEMAS = json.loads(
    (Path(__file__).parent / "fixtures" / "model_schemas.json").read_text(encoding="utf-8")
)
NANO_BANANA = "google/nano-banana-3/generate"
"""Aspect ratio and resolution as `parameters`, the count as `output`."""
KLING = "kling/v4/text-to-video"
"""Everything as `output`, with the duration required."""
FLUX = "black-forest-labs/flux-2-pro/generate"
"""Only `output.size` and a count of 1: no aspect ratio, resolution or duration."""


def schema(model: str) -> dict[str, Any]:
    return SCHEMAS[model]["requestSchema"]


def where(model: str) -> dict[str, str | None]:
    return {widget: p.path if p else None for widget, p in places(schema(model)).items()}


def test_each_widget_is_found_where_the_model_has_it() -> None:
    assert where(NANO_BANANA) == {
        "aspect_ratio": "parameters.aspect_ratio",
        "resolution": "parameters.resolution",
        "count": "output.count",
        "duration_seconds": None,
    }
    assert where(KLING) == {
        "aspect_ratio": "output.aspectRatio",
        "resolution": "output.resolution",
        "count": "output.count",
        "duration_seconds": "output.durationSeconds",
    }
    assert where(FLUX) == {
        "aspect_ratio": None,
        "resolution": None,
        "count": "output.count",
        "duration_seconds": None,
    }


@pytest.mark.parametrize(
    ("model", "values", "expected"),
    [
        (
            NANO_BANANA,
            RunValues(NANO_BANANA, aspect_ratio="16:9", resolution="2K", count=2),
            {"parameters": {"aspect_ratio": "16:9", "resolution": "2K"}, "output": {"count": 2}},
        ),
        (
            KLING,
            RunValues(KLING, aspect_ratio="16:9", resolution="1080p", duration_seconds=6.0),
            {"output": {"aspectRatio": "16:9", "resolution": "1080p", "durationSeconds": 6}},
        ),
        # FLUX.2 Pro takes none of these: nothing is sent, and its widgets are disabled.
        (FLUX, RunValues(FLUX, aspect_ratio="16:9", resolution="2K"), {}),
    ],
)
def test_the_request_puts_each_value_where_the_schema_takes_it(
    model: str, values: RunValues, expected: dict[str, Any]
) -> None:
    placed = place(schema(model), chosen(values))
    assert placed == expected
    body = build(model=model, prompt="a pier at dusk", fields=placed)
    properties = schema(model)["properties"]
    for group in ("output", "parameters"):
        for name, value in body.get(group, {}).items():
            field = properties[group]["properties"][name]  # the field the API checks
            assert value in field.get("enum", [value])


def test_the_front_end_learns_what_each_model_takes() -> None:
    described = describe(schema(NANO_BANANA))
    assert described["aspect_ratio"]["path"] == "parameters.aspect_ratio"
    assert "21:9" in described["aspect_ratio"]["options"]
    assert described["duration_seconds"] is None
    assert describe(schema(KLING))["count"] == {
        "path": "output.count",
        "options": None,
        "minimum": 1,
        "maximum": 4,
    }
    assert describe(schema(FLUX))["aspect_ratio"] is None
