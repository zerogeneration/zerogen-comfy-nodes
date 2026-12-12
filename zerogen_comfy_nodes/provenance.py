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
- **Workflow:** the UI workflow, with credentials scrubbed. Its settings are named from the
  names the frontend saves beside each node's values, checked against ComfyUI's definitions
  (`named_workflow`); the workflow is left out when any can't be (including every workflow
  from a frontend before ComfyUI 0.33.2, which saves no names), when it's too large, or when
  ComfyUI runs with `--disable-metadata`.

Everything here is untrusted text from the graph, bounded to the API's limits.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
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
        scrubbed, left_out = named_workflow(workflow, definition)
        size = len(json.dumps(scrubbed, separators=(",", ":")).encode("utf-8"))
        if left_out is not None:
            notes.append(left_out)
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

OUTDATED = "workflow not saved: update ComfyUI to 0.33.2 or later to save it with the image"
"""When no node carries `widgets_values_named`: frontends before 1.49 (ComfyUI 0.33.2) save
settings by position only, and the pack doesn't guess names from positions."""
NOTES = ("Note", "MarkdownNote")
"""Frontend-only text nodes. Their text is blanked: it has no setting name to judge it by."""
PRIMITIVE = "PrimitiveNode"
"""A frontend-only node whose value is the setting it's wired to."""
REROUTE = "Reroute"
CONTROL_VALUES = ("fixed", "increment", "decrement", "randomize")
SLOTS = re.compile(r"(control_after_generate|control_filter_list)(#\d+)?|upload")
"""Values the frontend saves beside settings: seed control, a primitive's combo filter, and
the upload button."""


def named_workflow(workflow: Mapping[str, Any], definition: Definition) -> tuple[Any, str | None]:
    """The UI workflow with credentials scrubbed, or None and why it's left out.

    Each node's settings are named from the names the frontend saves beside them
    (`widgets_values_named`), each checked against ComfyUI's definitions: a regular node's
    against its type's, a subgraph's through the nodes its inputs feed (`definitions.subgraphs`),
    and a primitive's through the setting it's wired to. A setting named like a credential is
    blanked in both copies, note text is blanked, and the workflow is left out when a node with
    text in its values has no names, or a name ComfyUI doesn't define."""
    copy = json.loads(json.dumps(workflow))
    subgraphs = {
        str(g.get("id")): g
        for g in (copy.get("definitions") or {}).get("subgraphs") or []
        if isinstance(g, dict)
    }
    graphs = [copy, *subgraphs.values()]
    nodes = [(g, n) for g in graphs for n in g.get("nodes") or [] if isinstance(n, dict)]
    named_any = any(isinstance(n.get("widgets_values_named"), dict) for _, n in nodes)
    for graph, node in nodes:
        values, named = node.get("widgets_values"), node.get("widgets_values_named")
        if not values and not named:
            continue
        kind = str(node.get("type"))
        if kind in NOTES:
            node["widgets_values"] = _blank(values)
            node["widgets_values_named"] = _blank(named)
            continue
        if not _has_text(values) and not _has_text(named):
            continue  # nothing to leak, such as a preview's or an empty field's
        if not isinstance(named, dict) and not isinstance(values, dict):
            return None, (OUTDATED if not named_any else _unnamed(kind))
        settings = name_settings(node, graph, subgraphs, definition)
        if settings is None:
            return None, _unnamed(kind)
        for index, (key, names) in enumerate(settings):
            if any(CREDENTIAL_NAME.search(name) for name in (key, *names)):
                for holder in (values, named):  # the positional copy and the named one
                    _blank_at(holder, index if isinstance(holder, list) else key)
    return scrub(copy), None


def name_settings(
    node: Mapping[str, Any],
    graph: Mapping[str, Any],
    subgraphs: Mapping[str, Mapping[str, Any]],
    definition: Definition,
) -> list[tuple[str, list[str]]] | None:
    """Each of a UI node's saved values as the frontend's name for it and the definition settings
    that name stands for, in saved order; None when a name isn't ComfyUI's, or the names don't
    match the positional values one for one."""
    values, named = node.get("widgets_values"), node.get("widgets_values_named")
    if isinstance(values, dict):
        named = values  # an older custom node's own named values
    elif not isinstance(named, dict) or list(named.values()) != (values or []):
        return None
    kind = str(node.get("type"))
    types = definition(kind)
    settings: list[tuple[str, list[str]]] = []
    for key, value in named.items():
        slot = SLOTS.fullmatch(key)
        if slot and slot.group(1) == "control_after_generate":
            names: list[str] | None = [] if value in CONTROL_VALUES else None
        elif slot:
            names = []
        elif kind in subgraphs:
            inner = subgraphs[kind]
            port = next((i for i in inner.get("inputs") or [] if i.get("name") == key), None)
            names = _feeds(inner, (port or {}).get("linkIds"), subgraphs, definition)
        elif kind == PRIMITIVE:
            outputs = node.get("outputs") or [{}]
            names = _feeds(graph, outputs[0].get("links"), subgraphs, definition)
        else:
            names = [key] if types and _spec_at(types, key) is not None else None
        if names is None:
            return None
        settings.append((key, names))
    return settings


def _feeds(
    graph: Mapping[str, Any],
    link_ids: Any,
    subgraphs: Mapping[str, Mapping[str, Any]],
    definition: Definition,
    depth: int = 0,
) -> list[str] | None:
    """The definition inputs that links in `graph` end at, through Reroutes and subgraphs; None
    if any ends at an input ComfyUI doesn't define."""
    if not link_ids or depth > 16:
        return None
    links = _links(graph)
    nodes = {n.get("id"): n for n in graph.get("nodes") or [] if isinstance(n, dict)}
    found: list[str] = []
    for link_id in link_ids:
        target, slot = links.get(link_id, (None, None))
        node = nodes.get(target)
        inputs = (node or {}).get("inputs") or []
        if node is None or not isinstance(slot, int) or not 0 <= slot < len(inputs):
            return None
        kind = str(node.get("type"))
        if kind == REROUTE:
            outputs = node.get("outputs") or [{}]
            names = _feeds(graph, outputs[0].get("links"), subgraphs, definition, depth + 1)
        elif kind in subgraphs:
            inner = subgraphs[kind]
            name = inputs[slot].get("name")
            port = next((i for i in inner.get("inputs") or [] if i.get("name") == name), None)
            port_links = (port or {}).get("linkIds")
            names = _feeds(inner, port_links, subgraphs, definition, depth + 1)
        else:
            # A setting, or an input socket, such as a preview's, that the value also goes to.
            setting = (inputs[slot].get("widget") or {}).get("name") or inputs[slot].get("name")
            types = definition(kind)
            found_spec = types and setting and _spec_at(types, setting) is not None
            names = [setting] if found_spec else None
        if names is None:
            return None
        found += names
    return found


def _links(graph: Mapping[str, Any]) -> dict[Any, tuple[Any, Any]]:
    """Each link's target node and input slot; the top level saves links as lists, subgraphs as
    objects."""
    links: dict[Any, tuple[Any, Any]] = {}
    for link in graph.get("links") or []:
        if isinstance(link, dict):
            links[link.get("id")] = (link.get("target_id"), link.get("target_slot"))
        elif isinstance(link, list) and len(link) >= 5:
            links[link[0]] = (link[3], link[4])
    return links


def _spec_at(types: Mapping[str, Any], path: str) -> Any:
    """The definition of a setting, where a dotted name is one of a dynamic combo's options'
    settings (`model.seed`); None when ComfyUI doesn't define it."""
    head, _, rest = path.partition(".")
    for group in ("required", "optional"):
        spec = (types.get(group) or {}).get(head)
        if spec is None:
            continue
        if not rest:
            return spec
        options = spec[1].get("options") if len(spec) > 1 and isinstance(spec[1], Mapping) else []
        for option in options if isinstance(options, list) else []:
            if isinstance(option, Mapping):
                found = _spec_at(option.get("inputs") or {}, rest)
                if found is not None:
                    return found
    return None


def _unnamed(kind: str) -> str:
    return f"workflow left out: couldn't name the settings of {kind[:60]}"


def _has_text(value: Any) -> bool:
    if isinstance(value, dict):
        value = list(value.values())
    return isinstance(value, list) and any(isinstance(v, str) and v for v in value)


def _blank_at(holder: Any, at: Any) -> None:
    if isinstance(holder, list) and isinstance(at, int) and 0 <= at < len(holder):
        holder[at] = "" if isinstance(holder[at], str) else holder[at]
    elif isinstance(holder, dict) and isinstance(holder.get(at), str):
        holder[at] = ""


def _blank(value: Any) -> Any:
    if isinstance(value, list):
        return ["" if isinstance(v, str) else v for v in value]
    if isinstance(value, dict):
        return {k: "" if isinstance(v, str) else v for k, v in value.items()}
    return value
