"""Save to Library and Organize against the stub without ComfyUI, and what Save declares."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypeVar

import numpy as np
import pytest

from tests.support import LIVE_KEY, TEST_KEY
from zerogen_comfy_nodes.clients import ClientFactory
from zerogen_comfy_nodes.credentials import CredentialStore
from zerogen_comfy_nodes.engine import NodeSession, Progress, Watcher
from zerogen_comfy_nodes.journal import Journal
from zerogen_comfy_nodes.library_node import (
    Saved,
    SaveValues,
    label_ids,
    label_names,
    organize,
    save_to_library,
)
from zerogen_comfy_nodes.outputs import AssetRef
from zerogen_comfy_nodes.provenance import (
    OUTDATED,
    REMOVED,
    Declaration,
    declaration,
    scrub,
)
from zerogen_comfy_nodes.settings import DEFAULTS, Settings
from zerogen_comfy_nodes.stub import VIDEO, StubApi
from zerogen_comfy_nodes.uploads import saved_media
from zerogen_comfy_nodes.version import __version__

T = TypeVar("T")
NOW = datetime(2026, 12, 11, 9, 30, tzinfo=timezone.utc)


def run(
    factory: ClientFactory,
    tmp_path: Path,
    work: Callable[[NodeSession], Awaitable[T]],
    settings: Settings = DEFAULTS,
) -> T:
    async def main() -> T:
        async with factory.session("default") as client:
            session = NodeSession(
                user="default",
                client=client,
                settings=settings,
                journal=Journal(tmp_path / "journal.json"),
                watch=Watcher(lambda: False, lambda: None, (), check_seconds=0.01),
                progress=Progress(lambda line: None),
            )
            return await work(session)

    return asyncio.run(main())


def save(
    factory: ClientFactory,
    tmp_path: Path,
    media: Any,
    declared: Declaration | None = None,
    settings: Settings = DEFAULTS,
    **values: Any,
) -> Saved:
    declared = declared or Declaration({"tool": {"name": "comfyui"}})
    return run(
        factory,
        tmp_path,
        lambda s: save_to_library(s, SaveValues(**values), media, declared),
        settings,
    )


def frames(*colors: float) -> Any:
    """An `IMAGE` batch, one solid frame per color."""
    return np.stack([np.full((4, 6, 3), color, dtype=np.float32) for color in colors])


@pytest.fixture
def live(credentials: CredentialStore) -> None:
    credentials.store_api_key("default", LIVE_KEY)


# ---------------------------------------------------------------------- what's saved
def test_each_frame_and_clip_is_a_file_named_by_prefix_and_hash() -> None:
    first, second = saved_media(frames(0.2, 0.8), "shot")
    assert first.mime_type == "image/png" and first.filename == f"shot_{first.sha256[:12]}.png"
    assert first.sha256 != second.sha256
    audio = {"waveform": np.zeros((2, 1, 50), dtype=np.float32), "sample_rate": 8000}
    clips = saved_media(audio, " take/2: final ")
    assert [c.filename[:13] for c in clips] == ["take_2_ final"] * 2
    assert all(c.filename.endswith(".wav") for c in clips)
    assert saved_media(audio, "  ")[0].filename.startswith("ComfyUI_")


class FakeVideo:
    """A ComfyUI `VideoInput`, from a file or not, trimmed or not."""

    def __init__(self, source: str | None, trim: tuple[float, float] = (0.0, 0.0)) -> None:
        self.source = source
        self.trim = trim

    def get_stream_source(self) -> str | None:
        return self.source

    def get_active_trim_window(self) -> tuple[float, float]:
        return self.trim

    def get_components(self) -> None:
        raise AssertionError("not decoded")

    def save_to(self, out: Any, format: str) -> None:
        out.write(b"encoded by ComfyUI")


def test_a_video_file_goes_up_as_it_is(tmp_path: Path) -> None:
    path = tmp_path / "plate.mov"
    path.write_bytes(VIDEO)
    (original,) = saved_media(FakeVideo(str(path)), "plate")
    assert original.data == VIDEO and original.mime_type == "video/quicktime"
    assert original.filename.endswith(".mov")
    (trimmed,) = saved_media(FakeVideo(str(path), (1.0, 2.0)), "plate")
    assert trimmed.data == b"encoded by ComfyUI" and trimmed.mime_type == "video/mp4"
    (made,) = saved_media(FakeVideo(None), "plate")
    assert made.data == b"encoded by ComfyUI"


# ---------------------------------------------------------------------- declaration
GRAPH: dict[str, Any] = {
    "1": {
        "class_type": "CheckpointLoaderSimple",
        "inputs": {"ckpt_name": "sdxl\\base.safetensors"},
    },
    "2": {
        "class_type": "LoraLoader",
        "inputs": {"lora_name": "grain.safetensors", "model": ["1", 0]},
    },
    "3": {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": "a harbour, sk-abcdefghijkl", "clip": ["1", 1]},
    },
    "4": {"class_type": "ZeroGenLoadAsset", "inputs": {"asset_id": " asset_plate "}},
    "5": {"class_type": "VAEEncode", "inputs": {"pixels": ["4", 0], "vae": ["1", 2]}},
    "6": {
        "class_type": "KSampler",
        "inputs": {"model": ["2", 0], "positive": ["3", 0], "latent_image": ["5", 0], "seed": 4},
    },
    "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
    "8": {
        "class_type": "ZeroGenSaveToLibrary",
        "inputs": {"media": ["7", 0], "sources": ["10", 0]},
    },
    "9": {"class_type": "ZeroGenLoadAsset", "inputs": {"asset_id": "asset_unused"}},  # not upstream
    "10": {"class_type": "ZeroGenLoadAsset", "inputs": {"asset_id": "asset_x", "asset": ["11", 0]}},
}


def declare(**overrides: Any) -> Declaration:
    values: dict[str, Any] = {
        "graph": GRAPH,
        "node_id": "8",
        "workflow": None,
        "sources": (AssetRef("asset_wired", "image/png"),),
        "prompt_id": "prompt-1",
        "comfyui_version": "0.47.3",
        "keep_workflow": True,
        "definition": lambda kind: None,
        "now": NOW,
    }
    return declaration(**(values | overrides))


def test_the_declaration_walks_the_graph_from_the_media() -> None:
    body = declare().body
    assert body["tool"] == {
        "name": "comfyui",
        "version": "0.47.3",
        "integration": {"name": "zerogen-comfy-nodes", "version": __version__},
        "models": ["sdxl/base.safetensors", "grain.safetensors"],
    }
    assert body["sources"] == [
        {"assetId": "asset_wired", "role": "source"},
        {"assetId": "asset_plate", "role": "source"},
    ]
    assert body["prompt"] == f"a harbour, {REMOVED}"
    assert body["externalRef"] == {"system": "comfyui", "id": "prompt-1"}
    assert body["occurredAt"] == "2026-12-11T09:30:00Z"
    bare = declare(graph=None, sources=None, prompt_id=None, comfyui_version=None).body
    assert set(bare) == {"tool", "occurredAt"} and "version" not in bare["tool"]


def test_sources_stop_at_the_api_s_limit() -> None:
    many = tuple(AssetRef(f"asset_{n}", "image/png") for n in range(40))
    declared = declare(sources=many + many[:3])
    assert len(declared.body["sources"]) == 32
    assert declared.notes == ["declared the first 32 of 41 sources"]


# ComfyUI's definitions, as INPUT_TYPES() gives them, for the workflows below.
DEFINITIONS: dict[str, Any] = {
    "KSampler": {
        "required": {
            "model": ("MODEL",),
            "seed": ("INT", {"control_after_generate": True}),
            "steps": ("INT", {}),
            "sampler_name": (["euler", "dpmpp_2m"],),
        },
        "optional": {"denoise": ("FLOAT", {})},
    },
    "LoadImage": {"required": {"image": (["plate.png"], {"image_upload": True})}},
    "PreviewAny": {"required": {"source": ("*", {})}},
    "LLMNode": {"required": {"prompt": ("STRING", {"multiline": True}), "api_key": ("STRING",)}},
    "SaveVideo": {
        "required": {
            "video": ("VIDEO",),
            "filename_prefix": ("STRING", {}),
            "format": (
                "COMFY_DYNAMICCOMBO_V3",
                {
                    "options": [
                        {"key": "auto", "inputs": {"required": {}}},
                        {"key": "mp4", "inputs": {"required": {"crf": ("INT", {})}}},
                    ]
                },
            ),
        }
    },
}
NAMED = DEFINITIONS.get


def node(id: int, kind: str, links: dict[str, Any] | None = None, **named: Any) -> dict[str, Any]:
    """A UI node as a current frontend saves it: values by position, and by name beside them."""
    return {
        "id": id,
        "type": kind,
        "widgets_values": list(named.values()),
        "widgets_values_named": named,
    } | (links or {})


def workflow(*nodes: dict[str, Any], links: list[Any] = (), **extra: Any) -> dict[str, Any]:
    return {"nodes": list(nodes), "links": list(links), "version": 0.4} | extra


def test_each_setting_is_named_from_the_frontend_s_names() -> None:
    saved = workflow(
        node(
            1,
            "KSampler",
            seed=42,
            control_after_generate="randomize",
            steps=20,
            sampler_name="euler",
            denoise=1.0,
        ),
        node(2, "LoadImage", image="plate.png", upload="image"),
        node(3, "LLMNode", prompt="a harbour, sk-abcdefghijkl", api_key="my-secret"),
        node(4, "SaveVideo", filename_prefix="video/out", format="mp4", **{"format.crf": 18}),
        node(5, "Note", text="call me on 555 0100"),
        {"id": 6, "type": "PreviewAny", "widgets_values": [None, None, False]},  # no text to name
    )
    declared = declare(workflow=saved, definition=NAMED).body["workflow"]
    nodes = declared["nodes"]
    assert nodes[0]["widgets_values"] == [42, "randomize", 20, "euler", 1.0]
    assert nodes[1]["widgets_values_named"] == {"image": "plate.png", "upload": "image"}
    assert nodes[2]["widgets_values"] == [f"a harbour, {REMOVED}", ""]  # both copies blanked
    assert nodes[2]["widgets_values_named"] == {"prompt": f"a harbour, {REMOVED}", "api_key": ""}
    assert nodes[3]["widgets_values"] == ["video/out", "mp4", 18]
    assert nodes[4]["widgets_values"] == [""] and nodes[4]["widgets_values_named"] == {"text": ""}
    assert saved["nodes"][2]["widgets_values"][1] == "my-secret"  # the input isn't changed


def test_a_workflow_from_an_older_frontend_is_left_out_with_how_to_keep_it() -> None:
    saved = {"nodes": [{"id": 1, "type": "LLMNode", "widgets_values": ["fog", "my-secret"]}]}
    left_out = declare(workflow=saved, definition=NAMED)
    assert "workflow" not in left_out.body
    assert left_out.notes == [OUTDATED]
    assert "0.33.2" in OUTDATED
    assert left_out.body == declare(definition=NAMED).body  # the rest of the record is the same


def test_a_subgraph_s_values_are_named_by_the_settings_inside_it() -> None:
    inner = {
        "id": "sg-1",
        "inputs": [{"name": "text", "linkIds": [1, 4]}, {"name": "key", "linkIds": [2]}],
        "nodes": [
            node(
                10,
                "LLMNode",
                {
                    "inputs": [
                        {"name": "prompt", "widget": {"name": "prompt"}},
                        {"name": "api_key", "widget": {"name": "api_key"}},
                    ]
                },
                prompt="fog",
                api_key="",
            ),
            {
                "id": 11,
                "type": "Reroute",
                "inputs": [{"name": "", "link": 2}],
                "outputs": [{"links": [3]}],
            },
            {"id": 12, "type": "PreviewAny", "inputs": [{"name": "source", "link": 4}]},
        ],
        "links": [
            {"id": 1, "origin_id": -10, "target_id": 10, "target_slot": 0},
            {"id": 2, "origin_id": -10, "target_id": 11, "target_slot": 0},
            {"id": 3, "origin_id": 11, "target_id": 10, "target_slot": 1},
            {"id": 4, "origin_id": -10, "target_id": 12, "target_slot": 0},  # shown, too
        ],
    }
    saved = workflow(
        node(1, "sg-1", text="a harbour", key="my-secret"), definitions={"subgraphs": [inner]}
    )
    declared = declare(workflow=saved, definition=NAMED).body["workflow"]
    instance = declared["nodes"][0]
    # "key" isn't a credential's name, but the setting it feeds inside is.
    assert instance["widgets_values"] == ["a harbour", ""]
    assert instance["widgets_values_named"] == {"text": "a harbour", "key": ""}


def test_a_primitive_is_named_by_the_setting_it_feeds() -> None:
    llm = {
        "inputs": [
            {"name": "prompt", "widget": {"name": "prompt"}},
            {"name": "api_key", "widget": {"name": "api_key"}},
        ]
    }
    primitive = {"outputs": [{"widget": {"name": "value"}, "links": [7]}]}
    saved = workflow(
        node(1, "PrimitiveNode", primitive, value="my-secret", control_after_generate="fixed"),
        {
            "id": 2,
            "type": "Reroute",
            "inputs": [{"name": "", "link": 7}],
            "outputs": [{"links": [8]}],
        },
        node(3, "LLMNode", llm, prompt="fog", api_key="my-secret"),
        links=[[7, 1, 0, 2, 0, "STRING"], [8, 2, 0, 3, 1, "STRING"]],
    )
    nodes = declare(workflow=saved, definition=NAMED).body["workflow"]["nodes"]
    assert nodes[0]["widgets_values"] == ["", "fixed"]
    assert nodes[0]["widgets_values_named"] == {"value": "", "control_after_generate": "fixed"}
    assert nodes[2]["widgets_values"] == ["fog", ""]


@pytest.mark.parametrize(
    ("bad", "kind"),
    [
        (node(1, "KSampler", seed=1, steps=20, scheduler="normal"), "KSampler"),  # not its setting
        (node(1, "KSampler", seed=1, control_after_generate="sk-live"), "KSampler"),
        (node(1, "SaveVideo", filename_prefix="v", format="mp4", **{"format.gif": 1}), "SaveVideo"),
        (node(1, "SomePackNode", style="moody"), "SomePackNode"),  # no definition
        (node(1, "PrimitiveNode", value="fog"), "PrimitiveNode"),  # wired to nothing
        (node(1, "sg-9", text="fog"), "sg-9"),  # a subgraph it doesn't define
        (node(1, "LLMNode", prompt="fog") | {"widgets_values": ["other"]}, "LLMNode"),
    ],
)
def test_a_name_comfyui_doesn_t_define_leaves_the_workflow_out(
    bad: dict[str, Any], kind: str
) -> None:
    left_out = declare(workflow=workflow(bad, node(2, "Note", text="hi")), definition=NAMED)
    assert "workflow" not in left_out.body
    assert left_out.notes == [f"workflow left out: couldn't name the settings of {kind}"]


def test_one_unnamed_node_among_named_ones_is_a_mismatch_not_an_old_frontend() -> None:
    saved = workflow(
        node(1, "LLMNode", prompt="fog", api_key=""),
        {"id": 2, "type": "SomePackNode", "mode": 4, "widgets_values": ["moody"]},  # not installed
    )
    left_out = declare(workflow=saved, definition=NAMED)
    assert left_out.notes == ["workflow left out: couldn't name the settings of SomePackNode"]


def test_the_workflow_goes_only_when_small_and_allowed() -> None:
    saved = workflow({"type": "Note", "widgets_values": ["hi"]})
    assert "workflow" not in declare(workflow=saved, keep_workflow=False).body
    big = declare(workflow=saved | {"extra": {"notes": "x" * 300_000}})
    assert "workflow" not in big.body and "over ZeroGen's 256 KiB" in big.notes[0]


def test_scrub_leaves_ordinary_values() -> None:
    value = {"seed": 4, "ckpt_name": "base.safetensors", "text": ["sky", None, 1.5]}
    assert scrub(value) == value
    assert json.dumps(scrub({"password": "hunter2", "nested": {"AUTH": "x"}})) == (
        '{"password": "", "nested": {"AUTH": ""}}'
    )


# ---------------------------------------------------------------------- Save to Library
@pytest.mark.usefixtures("live")
def test_a_save_uploads_declared_into_the_folder_labelled_and_favorite(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    batch = frames(0.1, 0.9)
    files = saved_media(batch, "shot")
    plate = stub.add_asset("plate.png")
    graph = GRAPH | {"4": {"class_type": "ZeroGenLoadAsset", "inputs": {"asset_id": plate}}}
    saved = save(
        factory,
        tmp_path,
        batch,
        declare(graph=graph, sources=None),
        filename_prefix="shot",
        folder="SH010/comps",
        labels="Approved, needs-review",
        favorite=True,
    )
    assert saved.existing == 0 and saved.summary() == "ZeroGen: saved 2"
    for ref, media in zip(saved.assets, files, strict=True):
        asset = stub.assets[ref.id]
        assert asset.filename == media.filename and asset.data == media.data
        assert ref.project_id == "proj_default" and ref.run_id is not None
        assert asset.declaration is not None and asset.declaration["prompt"].startswith("a harbour")
        assert [s["assetId"] for s in asset.declaration["sources"]] == [plate]
        assert asset.labels == {"lab_approved", "lab_review"} and asset.favorite
        (folder,) = asset.folders
        assert stub.folders[folder]["name"] == "comps"


@pytest.mark.usefixtures("live")
def test_saving_again_reuses_the_file_and_keeps_its_record(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    first = save(factory, tmp_path, frames(0.5))
    again = save(factory, tmp_path, frames(0.5), filename_prefix="renamed")
    assert again.assets[0].id == first.assets[0].id and again.assets[0].run_id is None
    assert again.summary() == (
        "ZeroGen: saved 1, 1 already in the Library; kept the record ZeroGen already had for 1"
    )
    assert len(stub.assets) == 1


@pytest.mark.usefixtures("live")
def test_a_file_uploaded_without_a_record_is_declared_when_saved(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    (file,) = saved_media(frames(0.3), "ComfyUI")
    plain = stub.add_asset("input.png", data=file.data)
    saved = save(factory, tmp_path, frames(0.3), declare(graph=None, sources=None))
    assert saved.assets[0].id == plain and saved.summary() == (
        "ZeroGen: saved 1, 1 already in the Library"
    )
    assert stub.assets[plain].declaration["externalRef"]["id"] == "prompt-1"


@pytest.mark.usefixtures("live")
def test_an_unknown_label_stops_the_save_before_any_upload(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    with pytest.raises(LookupError, match="no label named final"):
        save(factory, tmp_path, frames(0.4), labels="approved, final")
    assert ("POST", "/v1/uploads") not in stub.calls


@pytest.mark.usefixtures("live")
def test_a_blank_destination_is_the_settings_default(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    folder = run(factory, tmp_path, lambda s: s.destinations.folder("proj_other", "Saves"))
    settings = Settings(project="proj_other", folder=folder)
    saved = save(factory, tmp_path, frames(0.6), settings=settings)
    assert saved.assets[0].project_id == "proj_other"
    assert stub.assets[saved.assets[0].id].folders == {folder}


def test_a_test_credential_saves_to_its_sandbox_unfiled(
    factory: ClientFactory, credentials: CredentialStore, tmp_path: Path, stub: StubApi
) -> None:
    credentials.store_api_key("default", TEST_KEY)
    saved = save(factory, tmp_path, frames(0.7), folder="SH010/comps")
    asset = stub.assets[saved.assets[0].id]
    assert asset.project_id == "proj_sandbox" and not asset.folders


# ---------------------------------------------------------------------- Organize
def tidy(
    factory: ClientFactory, tmp_path: Path, refs: list[AssetRef], labels: str = "", **values: Any
) -> None:
    async def work(session: NodeSession) -> None:
        ids = await label_ids(session, label_names(labels))
        await organize(session, refs, ids, values.get("folder", ""), values.get("favorite", False))

    run(factory, tmp_path, work)


@pytest.mark.usefixtures("live")
def test_organize_files_each_asset_in_its_own_project(
    factory: ClientFactory, tmp_path: Path, stub: StubApi
) -> None:
    here = [stub.add_asset(f"a{n}.png") for n in range(101)]
    there = stub.add_asset("b.png", project_id="proj_other")
    refs = [AssetRef(i, "image/png", project_id="proj_default") for i in here]
    refs.append(AssetRef(there, "image/png"))  # no project: Organize reads it
    tidy(factory, tmp_path, refs + refs[:1], "approved", folder="SH010/review", favorite=True)
    assert stub.calls.count(("POST", "/v1/labels/lab_approved/assets")) == 2  # 102 in batches
    assert ("GET", f"/v1/assets/{there}") in stub.calls
    folders = {stub.folders[f]["projectId"]: f for a in stub.assets.values() for f in a.folders}
    assert set(folders) == {"proj_default", "proj_other"}
    for asset in stub.assets.values():
        assert asset.labels == {"lab_approved"} and asset.favorite
        assert asset.folders == {folders[asset.project_id]}


@pytest.mark.usefixtures("live")
def test_organize_only_adds(factory: ClientFactory, tmp_path: Path, stub: StubApi) -> None:
    kept = stub.add_asset("a.png", labels=("lab_review",), favorite=True)
    tidy(factory, tmp_path, [AssetRef(kept, "image/png", project_id="proj_default")], "approved")
    assert stub.assets[kept].labels == {"lab_review", "lab_approved"}
    assert stub.assets[kept].favorite
    assert not any(method == "PATCH" for method, _ in stub.calls)


def test_organize_can_t_file_in_a_sandbox(
    factory: ClientFactory, credentials: CredentialStore, tmp_path: Path, stub: StubApi
) -> None:
    credentials.store_api_key("default", TEST_KEY)
    asset = stub.add_asset("a.png", project_id="proj_sandbox")
    with pytest.raises(ValueError, match="sandbox has no folders"):
        tidy(factory, tmp_path, [AssetRef(asset, "image/png")], folder="SH010")
    tidy(factory, tmp_path, [AssetRef(asset, "image/png")], "approved")
    assert stub.assets[asset].labels == {"lab_approved"}
