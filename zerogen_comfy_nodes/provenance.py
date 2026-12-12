"""What Save to Library declares about a file: what it was made from and with (design section 4,
"Provenance", and the declaration as shipped in section 7, gap 2).

ZeroGen records a declaration as a no-charge run, without checking it, and shows it with the
asset. The pack builds it from what ComfyUI hands the node:

- **Sources:** the assets wired into Save's `sources`, then each Load Asset upstream of the saved
  media whose asset ID is a value in the prompt. Run nodes' outputs and Find Assets' results are
  known only when the graph runs, so they count only when wired into `sources`: guessing from
  ComfyUI's cache could name the wrong asset, and a wrong lineage is worse than none.
- **Models:** the local model files upstream, such as checkpoints and LoRAs, by file name.
- **Prompt:** the text of the node wired into an upstream sampler's `positive`.
- **Workflow:** the UI workflow, with credentials scrubbed. A node saves its settings by
  position only, so each is named from ComfyUI's definition of the node (`named_workflow`); the
  workflow is left out when any can't be, when it's too large, or when ComfyUI runs with
  `--disable-metadata`.

Everything here is untrusted text from the graph, bounded to the API's limits.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .outputs import AssetRef
from .version import __version__

TOOL = "comfyui"
INTEGRATION = "zerogen-comfy-nodes"
MAX_SOURCES = 32
MAX_MODELS = 32
MAX_MODEL_NAME = 256
MAX_PROMPT = 20_000
MAX_VERSION = 128
MAX_WORKFLOW_BYTES = 256 * 1024
"""The API's limit on a declared workflow's compact JSON."""
MAX_REF = 256

LOAD_ASSET = "ZeroGenLoadAsset"
MODEL_FILE = re.compile(r".+\.(safetensors|sft|ckpt|pt|pth|bin|gguf|onnx)", re.IGNORECASE)

CREDENTIAL_NAME = re.compile(
    r"api[_-]?key|token|secret|password|passwd|credential|(^|[_-])auth([_-]|$)", re.IGNORECASE
)
"""Input and key names whose values the workflow never carries."""
KEY_SHAPED = re.compile(
    r"(zg_(live|test)_|sk-|AIza|r8_|hf_|gh[pousr]_|xox[abpr]-|AKIA)[A-Za-z0-9_\-]{8,}"
)
"""Strings shaped like known keys: ZeroGen's, OpenAI's, Google's, Replicate's, Hugging Face's,
GitHub's, Slack's and AWS's."""
REMOVED = "[removed by ZeroGen]"


@dataclass
class Declaration:
    body: dict[str, Any]
    """The `declaration` for `uploads.upload`."""
    notes: list[str] = field(default_factory=list)
    """What it had to leave out, for the node to say."""


def declaration(
    *,
    graph: Mapping[str, Any] | None,
    node_id: str | None,
    workflow: Any,
    sources: Sequence[AssetRef] | None,
    prompt_id: str | None,
    comfyui_version: str | None,
    keep_workflow: bool,
    definition: Definition,
    now: datetime | None = None,
) -> Declaration:
    """The declaration for media saved by node `node_id` of the API-format prompt `graph`, from
    its `media` input upstream."""
    notes: list[str] = []
    upstream = list(_upstream(graph or {}, node_id)) if node_id is not None else []
    ids = [ref.id for ref in sources or ()] + [
        node["inputs"]["asset_id"].strip()
        for node in upstream
        if node.get("class_type") == LOAD_ASSET and _loads_by_id(node)
    ]
    ids = list(dict.fromkeys(ids))
    if len(ids) > MAX_SOURCES:
        notes.append(f"declared the first {MAX_SOURCES} of {len(ids)} sources")
    tool: dict[str, Any] = {
        "name": TOOL,
        "integration": {"name": INTEGRATION, "version": __version__},
    }
    if comfyui_version:
        tool["version"] = comfyui_version[:MAX_VERSION]
    models = list(dict.fromkeys(_models(upstream)))[:MAX_MODELS]
    if models:
        tool["models"] = models
    body: dict[str, Any] = {"tool": tool}
    if ids:
        body["sources"] = [{"assetId": i, "role": "source"} for i in ids[:MAX_SOURCES]]
    prompt = _prompt(graph or {}, upstream)
    if prompt:
        body["prompt"] = prompt[:MAX_PROMPT]
    if prompt_id:
        body["externalRef"] = {"system": TOOL, "id": prompt_id[:MAX_REF]}
    moment = now or datetime.now(timezone.utc)
    body["occurredAt"] = moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(workflow, dict) and keep_workflow:
        scrubbed, unnamed = named_workflow(workflow, definition)
        size = len(json.dumps(scrubbed, separators=(",", ":")).encode("utf-8"))
        if unnamed is not None:
            notes.append(f"workflow left out: couldn't name the settings of {unnamed[:60]}")
        elif size <= MAX_WORKFLOW_BYTES:
            body["workflow"] = scrubbed
        else:
            notes.append(f"left out the workflow, {size // 1024} KiB, over ZeroGen's 256 KiB")
    return Declaration(body, notes)


def _upstream(graph: Mapping[str, Any], node_id: str) -> Iterator[Mapping[str, Any]]:
    """Each node the saved media came through, nearest first: those linked into `media`, then
    theirs."""
    start = graph.get(node_id, {}).get("inputs", {}).get("media")
    queue = [start[0]] if _is_link(start) else []
    seen: set[str] = set()
    while queue:
        current = str(queue.pop(0))
        node = graph.get(current)
        if current in seen or not isinstance(node, Mapping):
            continue
        seen.add(current)
        yield node
        queue += [value[0] for value in node.get("inputs", {}).values() if _is_link(value)]


def _is_link(value: Any) -> bool:
    """Whether an API-format input is a link, `[node_id, output_index]`."""
    return isinstance(value, list) and len(value) == 2 and isinstance(value[1], int)


def _loads_by_id(node: Mapping[str, Any]) -> bool:
    inputs = node.get("inputs", {})
    asset_id = inputs.get("asset_id")
    return isinstance(asset_id, str) and bool(asset_id.strip()) and inputs.get("asset") is None


def _models(upstream: list[Mapping[str, Any]]) -> Iterator[str]:
    for node in upstream:
        for name, value in node.get("inputs", {}).items():
            if (
                name.endswith("_name")
                and isinstance(value, str)
                and len(value) <= MAX_MODEL_NAME
                and MODEL_FILE.fullmatch(value)
            ):
                yield value.replace("\\", "/")


def _prompt(graph: Mapping[str, Any], upstream: list[Mapping[str, Any]]) -> str | None:
    """The text wired into the nearest sampler's `positive`, when it's a value in the prompt."""
    for node in upstream:
        positive = node.get("inputs", {}).get("positive")
        if _is_link(positive):
            text = graph.get(str(positive[0]), {}).get("inputs", {}).get("text")
            if isinstance(text, str) and text.strip():
                return scrub(text)
    return None


def scrub(value: Any) -> Any:
    """`value` with credentials removed: the string values of credential-named keys, and strings
    shaped like keys."""
    if isinstance(value, str):
        return KEY_SHAPED.sub(REMOVED, value)
    if isinstance(value, list):
        return [scrub(item) for item in value]
    if not isinstance(value, dict):
        return value
    return {
        key: "" if CREDENTIAL_NAME.search(str(key)) and isinstance(item, str) else scrub(item)
        for key, item in value.items()
    }


Definition = Callable[[str], "Mapping[str, Any] | None"]
"""A node type's `INPUT_TYPES()`, or None for a type ComfyUI doesn't define."""

WIDGETS = ("INT", "FLOAT", "STRING", "BOOLEAN", "COMBO")
DYNAMIC_COMBO = "COMFY_DYNAMICCOMBO_V3"
MATCH_TYPE = "COMFY_MATCHTYPE_V3"
"""A socket whose type follows another's; not a widget."""
AUTOGROW = "COMFY_AUTOGROW_V3"
"""Sockets added as they're wired, from a template; a widget only if the template has one."""
CONTROL_VALUES = ("fixed", "increment", "decrement", "randomize")
"""The seed-control value the frontend saves after a `control_after_generate` setting."""
UPLOADS = ("image_upload", "video_upload", "audio_upload", "animated_image_upload")
UPLOAD_VALUES = ("image", "video", "audio", "", None)
"""What the upload button and media player save after a setting with an upload option."""
NOTES = ("Note", "MarkdownNote")
"""Frontend-only text nodes. Their text is blanked: it has no setting name to judge it by."""


def named_workflow(workflow: Mapping[str, Any], definition: Definition) -> tuple[Any, str | None]:
    """The UI workflow with credentials scrubbed, or None and the node type whose saved values
    can't all be named. Each node's `widgets_values` are only positional, so they're named from
    ComfyUI's own definition of the node: a credential-named setting is blanked, and the
    workflow is left out when any node's values don't line up with its definition exactly. A
    node whose values hold no text needs no names."""
    copy = json.loads(json.dumps(workflow))
    subgraphs = (copy.get("definitions") or {}).get("subgraphs") or []
    for node in [*(copy.get("nodes") or []), *(n for g in subgraphs for n in g.get("nodes") or [])]:
        values = node.get("widgets_values") if isinstance(node, dict) else None
        if isinstance(values, dict) or not values:
            continue  # named by its keys, or nothing to name
        kind = str(node.get("type"))
        if kind in NOTES:
            node["widgets_values"] = ["" if isinstance(v, str) else v for v in values]
            continue
        if not isinstance(values, list):
            return None, kind
        if not any(_text(value) for value in values):
            continue  # no text to leak, such as a subgraph's or a preview's empty fields
        types = definition(kind)
        named = name_settings(values, types) if types else None
        if named is None:
            return None, kind
        node["widgets_values"] = [
            "" if isinstance(value, str) and name and CREDENTIAL_NAME.search(name) else value
            for name, value in named
        ]
    return scrub(copy), None


def name_settings(values: list[Any], types: Mapping[str, Any]) -> list[tuple[str, Any]] | None:
    """Each of a UI node's saved widget values with its setting's name (None for a seed-control
    or upload value, or a display widget's), in the order the frontend saves them; None unless
    they line up exactly. Only values with no text may follow the definition's settings."""
    named: list[tuple[str, Any]] = []

    def take(name: str | None) -> bool:
        if len(named) >= len(values):
            return False
        named.append((name, values[len(named)]))  # type: ignore[arg-type]
        return True

    def follows(options: Mapping[str, Any], keys: Iterable[str], allowed: tuple[str, ...]) -> None:
        wanted = any(options.get(k) for k in keys)
        if wanted and len(named) < len(values) and values[len(named)] in allowed:
            take(None)

    def walk(groups: Mapping[str, Any]) -> bool:
        for group in ("required", "optional"):
            for name, spec in (groups.get(group) or {}).items():
                kind, options = _spec(spec)
                if options.get("forceInput"):
                    continue
                if kind == DYNAMIC_COMBO:
                    if not take(name):
                        return False
                    chosen = next(
                        (o for o in options.get("options") or [] if o.get("key") == named[-1][1]),
                        None,
                    )
                    if chosen is None or not walk(chosen.get("inputs") or {}):
                        return False
                elif kind in WIDGETS:
                    if not take(name):
                        return False
                    follows(options, ("control_after_generate",), CONTROL_VALUES)
                    follows(options, UPLOADS, UPLOAD_VALUES)
                    follows(options, UPLOADS, UPLOAD_VALUES)
                elif kind == AUTOGROW:
                    if _has_widgets((options.get("template") or {}).get("input") or {}):
                        return False  # grown widgets the pack can't count
                elif kind != MATCH_TYPE and kind.startswith("COMFY_") and kind.endswith("_V3"):
                    return False  # a V3 widget the pack can't lay out
        return True

    if not walk(types):
        return None
    extra = values[len(named) :]
    if any(_text(value) for value in extra):
        return None
    # What follows holds no text: display widgets the frontend adds, such as a preview's.
    return named + [(None, value) for value in extra]


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value)


def _has_widgets(groups: Mapping[str, Any]) -> bool:
    return any(
        _spec(spec)[0] not in ("", MATCH_TYPE)
        and (_spec(spec)[0] in WIDGETS or "_V3" in _spec(spec)[0])
        for group in ("required", "optional")
        for spec in (groups.get(group) or {}).values()
    )


def _spec(spec: Any) -> tuple[str, Mapping[str, Any]]:
    """An input's type, "COMBO" for a list of choices, and its options."""
    if not isinstance(spec, (list, tuple)) or not spec:
        return "", {}
    kind = "COMBO" if isinstance(spec[0], (list, tuple)) else str(spec[0])
    options = spec[1] if len(spec) > 1 and isinstance(spec[1], Mapping) else {}
    return kind, options
