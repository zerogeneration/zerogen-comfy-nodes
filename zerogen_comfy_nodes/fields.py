"""Where a run node's common widgets go in a model's request.

Models put the same setting in different places. Nano Banana 3 takes `parameters.aspect_ratio`, a
Kling video takes `output.aspectRatio`, and FLUX.2 Pro takes neither (it sizes by `output.size`).
The node reads the model's request schema and sends each widget's value where the schema has it.
A setting the schema doesn't have isn't sent, and the front end disables its widget.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

WIDGETS = {
    "aspect_ratio": "aspectratio",
    "resolution": "resolution",
    "count": "count",
    "duration_seconds": "durationseconds",
}
"""Each common widget, and the field name it matches in any case or spelling, such as
`aspectRatio` or `aspect_ratio`."""
GROUPS = ("output", "parameters")
"""The request objects a widget's field can be in, in the order they're searched."""


@dataclass(frozen=True)
class Place:
    group: str
    name: str
    spec: Mapping[str, Any]

    @property
    def path(self) -> str:
        return f"{self.group}.{self.name}"


def places(schema: Mapping[str, Any]) -> dict[str, Place | None]:
    """Each widget's field in `schema`, or None for a model without one."""
    properties = schema.get("properties") or {}
    found: dict[str, Place | None] = dict.fromkeys(WIDGETS)
    for widget, plain in WIDGETS.items():
        for group in GROUPS:
            fields = (properties.get(group) or {}).get("properties") or {}
            name = next((name for name in fields if _plain(name) == plain), None)
            if name is not None:
                found[widget] = Place(group, name, fields[name])
                break
    return found


def place(schema: Mapping[str, Any], chosen: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The request's `output` and `parameters` for the widget values in `chosen`, each where the
    schema has it. A value the model has no field for is left out."""
    found = places(schema)
    request: dict[str, dict[str, Any]] = {}
    for widget, value in chosen.items():
        where = found.get(widget)
        if where is not None:
            request.setdefault(where.group, {})[where.name] = value
    return request


def describe(schema: Mapping[str, Any]) -> dict[str, dict[str, Any] | None]:
    """For the front end: each widget's field and the values it takes, or None."""
    described: dict[str, dict[str, Any] | None] = {}
    for widget, where in places(schema).items():
        if where is None:
            described[widget] = None
            continue
        spec = where.spec
        described[widget] = {
            "path": where.path,
            "options": list(spec["enum"]) if isinstance(spec.get("enum"), list) else None,
            "minimum": spec.get("minimum"),
            "maximum": spec.get("maximum"),
        }
    return described


def _plain(name: str) -> str:
    return name.replace("_", "").replace("-", "").lower()
