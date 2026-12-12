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
- **Workflow:** the UI workflow, with credentials scrubbed, left out when it's too large or
  ComfyUI runs with `--disable-metadata`.

Everything here is untrusted text from the graph, bounded to the API's limits.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping, Sequence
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
        scrubbed = scrub(workflow)
        size = len(json.dumps(scrubbed, separators=(",", ":")).encode("utf-8"))
        if size <= MAX_WORKFLOW_BYTES:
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
    """`value` with credentials removed: the values of credential-named keys and inputs, and
    strings shaped like keys. A UI workflow node with a credential-named widget loses all of
    its string widget values, since they aren't named."""
    if isinstance(value, str):
        return KEY_SHAPED.sub(REMOVED, value)
    if isinstance(value, list):
        return [scrub(item) for item in value]
    if not isinstance(value, dict):
        return value
    scrubbed = {
        key: "" if CREDENTIAL_NAME.search(str(key)) and isinstance(item, str) else scrub(item)
        for key, item in value.items()
    }
    widgets = scrubbed.get("widgets_values")
    if isinstance(widgets, list) and _has_credential_widget(value):
        scrubbed["widgets_values"] = ["" if isinstance(w, str) else w for w in widgets]
    return scrubbed


def _has_credential_widget(node: Mapping[str, Any]) -> bool:
    for entry in node.get("inputs") or ():
        if not isinstance(entry, Mapping):
            continue
        widget = entry.get("widget")
        names = [entry.get("name"), widget.get("name") if isinstance(widget, Mapping) else None]
        if any(isinstance(n, str) and CREDENTIAL_NAME.search(n) for n in names):
            return True
    return False
