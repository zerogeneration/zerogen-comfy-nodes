"""Each common widget goes where the model's own request schema has it. The schemas are four
real models' from `/v1` model detail, captured on 2026-12-13, each with a different layout."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from zerogen_comfy_nodes.body import InvalidRequest, build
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
"""Only a free-form `output.size` (auto or WxH) and a count of 1."""
SEEDREAM = "bytedance/seedream-5.5/generate"
"""Only `output.size` from a list, and a count."""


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
        "size": None,
    }
    assert where(KLING) == {
        "aspect_ratio": "output.aspectRatio",
        "resolution": "output.resolution",
        "count": "output.count",
        "duration_seconds": "output.durationSeconds",
        "size": None,
    }
    size_only = {
        "aspect_ratio": None,
        "resolution": None,
        "count": "output.count",
        "duration_seconds": None,
        "size": "output.size",
    }
    assert where(FLUX) == size_only
    assert where(SEEDREAM) == size_only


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
        # FLUX.2 Pro takes neither: they aren't sent, and their widgets are disabled.
        (FLUX, RunValues(FLUX, aspect_ratio="16:9", resolution="2K"), {}),
        (FLUX, RunValues(FLUX, size="1536x1024"), {"output": {"size": "1536x1024"}}),
        (SEEDREAM, RunValues(SEEDREAM, size=" 1424x800 "), {"output": {"size": "1424x800"}}),
        # A model without a size leaves it out; auto is the model's default, never sent.
        (NANO_BANANA, RunValues(NANO_BANANA, size="1024x1024"), {}),
        (SEEDREAM, RunValues(SEEDREAM, size="auto"), {}),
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


@pytest.mark.parametrize(
    ("model", "size", "says"),
    [
        (FLUX, "1024 x 1024", "a width and height in pixels, such as 1024x1024"),
        (FLUX, "0x512", "a width and height in pixels"),
        (SEEDREAM, "1000x1000", "size is one of auto, 1024x1024,"),
    ],
)
def test_a_size_the_schema_refuses_is_refused_before_it_is_sent(
    model: str, size: str, says: str
) -> None:
    with pytest.raises(InvalidRequest) as refused:
        place(schema(model), chosen(RunValues(model, size=size)))
    assert refused.value.param == "size" and says in refused.value.message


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
        "pattern": None,
    }
    assert describe(schema(FLUX))["aspect_ratio"] is None
    # A free-form size has no list to pick from, only its pattern; a listed one has its list.
    assert describe(schema(FLUX))["size"]["options"] is None
    assert describe(schema(FLUX))["size"]["pattern"] == "^(auto|[1-9][0-9]*x[1-9][0-9]*)$"
    assert describe(schema(SEEDREAM))["size"]["options"][:2] == ["auto", "1024x1024"]
