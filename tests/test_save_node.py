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
    REMOVED,
    Declaration,
    declaration,
    name_settings,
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
            "positive": ("CONDITIONING",),
        },
        "optional": {"denoise": ("FLOAT", {})},
    },
    "LoadImage": {"required": {"image": (["plate.png"], {"image_upload": True})}},
    "LLMNode": {
        "required": {
            "prompt": ("STRING", {"multiline": True}),
            "api_key": ("STRING", {}),
            "image": ("IMAGE", {"forceInput": True}),
        }
    },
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
    "Batch": {
        "required": {
            "images": (
                "COMFY_AUTOGROW_V3",
                {"template": {"input": {"required": {"image": ("IMAGE", {})}}}},
            )
        }
    },
}


def workflow(*nodes: dict[str, Any]) -> dict[str, Any]:
    return {"nodes": [{"id": i, **node} for i, node in enumerate(nodes, 1)], "version": 0.4}


def test_each_saved_value_is_named_from_comfyui_s_definition() -> None:
    saved = workflow(
        {"type": "KSampler", "widgets_values": [42, "randomize", 20, "euler", 1.0]},
        {"type": "LoadImage", "widgets_values": ["plate.png", "image"]},
        {"type": "LLMNode", "widgets_values": ["a harbour, sk-abcdefghijkl", "my-secret"]},
        {"type": "SaveVideo", "widgets_values": ["video/out", "mp4", 18]},
        {"type": "Batch", "widgets_values": []},
        {"type": "Note", "widgets_values": ["call me on 555 0100"]},
        {"type": "PreviewAny", "widgets_values": [None, None, False]},  # no text to name
    )
    declared = declare(workflow=saved, definition=DEFINITIONS.get).body["workflow"]
    values = [node["widgets_values"] for node in declared["nodes"]]
    assert values[0] == [42, "randomize", 20, "euler", 1.0]
    assert values[1] == ["plate.png", "image"]
    assert values[2] == [f"a harbour, {REMOVED}", ""]  # api_key blanked, the key-shaped text too
    assert values[3] == ["video/out", "mp4", 18]
    assert values[5] == [""]  # a note's text is blanked
    assert values[6] == [None, None, False]
    assert saved["nodes"][2]["widgets_values"][1] == "my-secret"  # the input isn't changed
    assert name_settings([7, 20, "euler", 1.0], DEFINITIONS["KSampler"]) == [
        ("seed", 7),
        ("steps", 20),
        ("sampler_name", "euler"),
        ("denoise", 1.0),
    ]  # the seed-control value is optional


@pytest.mark.parametrize(
    "node",
    [
        {"type": "KSampler", "widgets_values": [42, "randomize", 20]},  # too few
        {"type": "KSampler", "widgets_values": [42, 20, "euler", 1.0, "extra"]},  # too many
        {"type": "SaveVideo", "widgets_values": ["video/out", "gif"]},  # an option it lacks
        {"type": "PrimitiveNode", "widgets_values": ["sk-live", "fixed"]},  # no definition
        {"type": "LLMNode", "widgets_values": "a prompt"},
    ],
)
def test_a_node_that_can_t_be_named_leaves_the_workflow_out(node: dict[str, Any]) -> None:
    named = declare(workflow=workflow(node), definition=DEFINITIONS.get)
    kept = declare(definition=DEFINITIONS.get)
    assert "workflow" not in named.body
    assert named.notes == [f"workflow left out: couldn't name the settings of {node['type']}"]
    assert named.body == kept.body  # the rest of the record is the same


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
