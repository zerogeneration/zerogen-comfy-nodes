"""The pack inside a real ComfyUI, on the offline stub.

Runs only with `COMFYUI_DIR` naming a ComfyUI checkout whose requirements are installed in this
Python (or in `COMFYUI_PYTHON`). CI runs it on the oldest and the newest ComfyUI the pack supports.
It checks what the unit tests can't: that ComfyUI loads the pack, serves its routes and web
folder, and tells a running prompt which user queued it, in multi-user mode.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.support import TEST_KEY

pytestmark = pytest.mark.comfyui

COMFYUI_DIR = os.environ.get("COMFYUI_DIR")
ROOT = Path(__file__).resolve().parents[2]
PACK_FILES = ("__init__.py", "pyproject.toml", "requirements.txt", "LICENSE")
PACK_DIRS = ("zerogen_comfy_nodes", "web")

if not COMFYUI_DIR:
    pytest.skip("set COMFYUI_DIR to run the pack in ComfyUI", allow_module_level=True)


@dataclass
class Comfy:
    url: str
    log: Path

    def http(self, user: str | None = None) -> httpx.Client:
        headers = {"comfy-user": user} if user else {}
        return httpx.Client(base_url=self.url, headers=headers, timeout=30)

    def log_text(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")

    def journal(self, user: str) -> dict[str, Any]:
        path = self.log.parent / "user/__zerogen" / user / "api.zerogen.invalid_v1/journal.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))["runs"]
        except FileNotFoundError:
            return {}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _install(base: Path) -> None:
    nodes = base / "custom_nodes"
    pack = nodes / "zerogen-comfy-nodes"
    pack.mkdir(parents=True)
    for name in PACK_FILES:
        shutil.copy2(ROOT / name, pack / name)
    for name in PACK_DIRS:
        shutil.copytree(ROOT / name, pack / name, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(Path(__file__).parent / "probe_pack", nodes / "zerogen_probe")


@pytest.fixture(scope="module")
def comfy(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Comfy]:
    base = tmp_path_factory.mktemp("comfy")
    _install(base)
    port = _free_port()
    log = base / "comfyui.log"
    command = [
        os.environ.get("COMFYUI_PYTHON", sys.executable),
        str(Path(COMFYUI_DIR) / "main.py"),
        "--cpu",
        "--listen", "127.0.0.1",
        "--port", str(port),
        "--base-directory", str(base),
        "--database-url", f"sqlite:///{(base / 'comfyui.db').as_posix()}",
        "--disable-auto-launch",
        "--multi-user",
        "--disable-all-custom-nodes",
        "--whitelist-custom-nodes", "zerogen-comfy-nodes", "zerogen_probe",
    ]  # fmt: skip
    env = {k: v for k, v in os.environ.items() if not k.startswith("ZEROGEN_")}
    env["ZEROGEN_COMFY_BACKEND"] = "stub"
    env["PYTHONIOENCODING"] = "utf-8"
    with open(log, "w", encoding="utf-8") as out:
        process = subprocess.Popen(
            command, cwd=COMFYUI_DIR, env=env, stdout=out, stderr=subprocess.STDOUT
        )
    comfy = Comfy(f"http://127.0.0.1:{port}", log)
    try:
        deadline = time.time() + 300
        while True:
            if process.poll() is not None:
                pytest.fail(
                    f"ComfyUI exited with {process.returncode}:\n{comfy.log_text()[-4000:]}"
                )
            try:
                if httpx.get(comfy.url + "/system_stats", timeout=2).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            if time.time() > deadline:
                pytest.fail(f"ComfyUI didn't start:\n{comfy.log_text()[-4000:]}")
            time.sleep(1)
        yield comfy
    finally:
        process.terminate()
        try:
            process.wait(30)
        except subprocess.TimeoutExpired:
            process.kill()
        print(comfy.log_text()[-6000:])  # shown by pytest when a test failed


def _new_user(comfy: Comfy, name: str) -> str:
    with comfy.http() as http:
        response = http.post("/users", json={"username": f"{name}-{uuid.uuid4().hex[:6]}"})
        response.raise_for_status()
        return response.json()


def _sign_in(comfy: Comfy, user: str) -> None:
    with comfy.http(user) as http:
        started = http.post("/zerogen/signin/start", json={"test": True}).json()
        deadline = time.time() + 30
        while time.time() < deadline:
            state = http.get("/zerogen/signin/status", params={"id": started["id"]}).json()
            if state["state"] != "pending":
                break
            time.sleep(0.5)
        assert state["state"] == "signed_in", state


def _run(comfy: Comfy, user: str, prompt: dict[str, Any], **extra: Any) -> dict[str, Any]:
    with comfy.http(user) as http:
        response = http.post("/prompt", json={"prompt": prompt, "extra_data": extra})
        assert response.status_code == 200, response.text
        prompt_id = response.json()["prompt_id"]
        deadline = time.time() + 60
        while time.time() < deadline:
            history = http.get(f"/history/{prompt_id}").json()
            if prompt_id in history and history[prompt_id]["status"].get("completed") is not None:
                return history[prompt_id]
            time.sleep(0.5)
    raise AssertionError("the prompt never finished")


def _probes(*labels: str) -> dict[str, Any]:
    return {
        str(i): {"class_type": "ZeroGenTest_Probe", "inputs": {"label": label}}
        for i, label in enumerate(labels, start=1)
    }


def test_comfyui_loads_the_pack(comfy: Comfy) -> None:
    log = comfy.log_text()
    assert "ZeroGen Nodes: requests go to the offline stub." in log
    assert "IMPORT FAILED" not in log and "Cannot import" not in log
    with comfy.http() as http:
        scripts = http.get("/extensions").json()
        assert any(s.endswith("/zerogen.js") for s in scripts), scripts


def test_routes_answer_per_user(comfy: Comfy) -> None:
    alice = _new_user(comfy, "alice")
    with comfy.http(alice) as http:
        account = http.get("/zerogen/account").json()
        assert account["signed_in"] is False and account["stub"] is True
        assert account["warnings"] == []  # ComfyUI listens on 127.0.0.1 only
        settings = http.post("/zerogen/settings", json={"on_cancel": "finish"}).json()
        assert settings["settings"]["on_cancel"] == "finish"
        stored = http.post("/zerogen/key", json={"api_key": TEST_KEY})
        assert stored.status_code == 200 and TEST_KEY not in stored.text
        assert http.get("/zerogen/account").json()["credential"] == "api_key"
    with comfy.http("nobody-at-all") as http:
        assert http.get("/zerogen/account").status_code == 403


def test_a_prompt_runs_with_the_credential_of_the_user_who_queued_it(comfy: Comfy) -> None:
    alice, bob = _new_user(comfy, "alice"), _new_user(comfy, "bob")
    _sign_in(comfy, alice)
    # The body can't name another user: only the comfy-user header counts.
    entry = _run(comfy, alice, _probes("first", "second"), zerogen_user=bob)
    assert entry["status"]["status_str"] == "success", entry["status"]
    reports = [out["zerogen_probe"][0] for out in entry["outputs"].values()]
    assert {r["user"] for r in reports} == {alice}
    assert {r["organization"] for r in reports} == {"org_stub"}
    # Both nodes shared the prompt's one client.
    assert len({r["client"] for r in reports}) == 1


def test_a_user_without_a_credential_is_told_to_sign_in(comfy: Comfy) -> None:
    carol = _new_user(comfy, "carol")
    entry = _run(comfy, carol, _probes("only"))
    assert entry["status"]["status_str"] == "error"
    assert "Not signed in to ZeroGen" in str(entry["status"]["messages"])


def test_a_model_id_is_a_string_the_picker_fills(comfy: Comfy) -> None:
    dave = _new_user(comfy, "dave")
    with comfy.http(dave) as http:
        info = http.get("/object_info/ZeroGenTest_Model").json()["ZeroGenTest_Model"]
        kind, options = info["input"]["required"]["model_id"]
        assert kind == "STRING" and options["zerogen_model_picker"] == "image"
        assert http.get("/zerogen/models", params={"capability": "image"}).status_code == 401
        http.post("/zerogen/key", json={"api_key": TEST_KEY}).raise_for_status()
        listed = http.get("/zerogen/models", params={"capability": "image"}).json()
        assert "stub/still-1/generate" in [m["id"] for m in listed["models"]]
        # A malformed ID is refused before anything runs...
        refused = http.post(
            "/prompt",
            json={
                "prompt": {
                    "1": {"class_type": "ZeroGenTest_Model", "inputs": {"model_id": "a model"}}
                }
            },
        )
        assert refused.status_code == 400 and "isn't a ZeroGen model ID" in refused.text
    # ...while any well-formed one, even one the catalog doesn't list, is kept and runs.
    unlisted = "someone/unlisted-model/generate"
    entry = _run(
        comfy, dave, {"1": {"class_type": "ZeroGenTest_Model", "inputs": {"model_id": unlisted}}}
    )
    assert entry["status"]["status_str"] == "success", entry["status"]
    assert entry["outputs"]["1"]["zerogen_model"] == [unlisted]


def _run_probe(label: str, take: int = 1, delay: float = 0, nonce: int = 0) -> dict[str, Any]:
    inputs = {"label": label, "take": take, "delay": delay, "nonce": nonce}
    return {"1": {"class_type": "ZeroGenTest_Run", "inputs": inputs}}


def test_a_run_is_journaled_and_the_same_take_reused(comfy: Comfy) -> None:
    erin = _new_user(comfy, "erin")
    with comfy.http(erin) as http:
        http.post("/zerogen/key", json={"api_key": TEST_KEY}).raise_for_status()
    first = _run(comfy, erin, _run_probe("a lighthouse"))
    assert first["status"]["status_str"] == "success", first["status"]
    report = first["outputs"]["1"]["zerogen_run"][0]
    assert report["status"] == "succeeded" and report["reused"] is False
    assert report["user"] == erin
    # A new nonce misses ComfyUI's cache, as an eviction or a restart would: the journal reuses.
    again = _run(comfy, erin, _run_probe("a lighthouse", nonce=1))
    again = again["outputs"]["1"]["zerogen_run"][0]
    assert again["reused"] is True and again["run_id"] == report["run_id"]
    other = _run(comfy, erin, _run_probe("a lighthouse", take=2, nonce=2))
    assert other["outputs"]["1"]["zerogen_run"][0]["run_id"] != report["run_id"]


def test_cancel_cancels_the_run_in_zerogen(comfy: Comfy) -> None:
    gus = _new_user(comfy, "gus")
    with comfy.http(gus) as http:
        http.post("/zerogen/key", json={"api_key": TEST_KEY}).raise_for_status()
        queued = http.post("/prompt", json={"prompt": _run_probe("slow", delay=60)})
        prompt_id = queued.json()["prompt_id"]
        deadline = time.time() + 30
        while not any(e.get("run_id") for e in comfy.journal(gus).values()):
            assert time.time() < deadline, "the run never started"
            time.sleep(0.2)
        pressed = time.time()
        http.post("/interrupt", json={}).raise_for_status()
        while True:
            history = http.get(f"/history/{prompt_id}").json()
            if prompt_id in history:
                break
            assert time.time() - pressed < 10, "Cancel didn't stop the wait"
            time.sleep(0.2)
    assert history[prompt_id]["status"]["status_str"] == "error"
    assert "execution_interrupted" in str(history[prompt_id]["status"]["messages"])
    (entry,) = comfy.journal(gus).values()
    assert entry["status"] == "cancelled"


def test_local_frames_upload_once(comfy: Comfy) -> None:
    hana = _new_user(comfy, "hana")
    with comfy.http(hana) as http:
        http.post("/zerogen/key", json={"api_key": TEST_KEY}).raise_for_status()

    def graph(nonce: int) -> dict[str, Any]:
        size = {"width": 16, "height": 8, "batch_size": 2, "color": 0x336699}
        return {
            "1": {"class_type": "EmptyImage", "inputs": size},
            "2": {
                "class_type": "ZeroGenTest_Upload",
                "inputs": {"images": ["1", 0], "nonce": nonce},
            },
        }

    first = _run(comfy, hana, graph(0))
    assert first["status"]["status_str"] == "success", first["status"]
    assets = first["outputs"]["2"]["zerogen_assets"]
    assert len(assets) == 2 and assets[0] == assets[1]  # two identical frames, one asset
    again = _run(comfy, hana, graph(1))["outputs"]["2"]["zerogen_assets"]
    assert again == assets


def test_the_image_node_is_defined_with_its_sockets(comfy: Comfy) -> None:
    with comfy.http() as http:
        node = http.get("/object_info/ZeroGenImage").json()["ZeroGenImage"]
    assert node["category"] == "ZeroGen" and node["output_node"] is True
    assert node["output"] == ["IMAGE", "ZEROGEN_ASSET", "STRING", "ZEROGEN_RUN"]
    optional = node["input"]["optional"]
    assert optional["source"][0] == "IMAGE,ZEROGEN_ASSET"
    assert optional["mask"][0] == "MASK,ZEROGEN_ASSET"
    required = node["input"]["required"]
    assert required["model_id"][1]["zerogen_model_picker"] == "image"
    assert required["take"][1]["control_after_generate"] == "increment"
    assert "max_cost_usd" not in required  # the cap is the image setting
    mode = required["mode"]
    assert mode[0] == "COMBO" and mode[1]["options"] == ["wait", "submit"]
    assert mode[1]["default"] == "wait"
    assert required["project"][0] == "STRING" and required["project"][1]["zerogen_project_picker"]
    assert required["folder"][1]["zerogen_folder_picker"] == "project"
    assert "auth_token_comfy_org" not in str(node["input"])  # never given Comfy credentials


def _image(model: str, prompt: str, **extra: Any) -> dict[str, Any]:
    inputs = {
        "model_id": model,
        "prompt": prompt,
        "aspect_ratio": "auto",
        "resolution": "auto",
        "count": 1,
        "take": 0,
        "settings": "",
        "project": "",
        "folder": "",
        "mode": "wait",
    }
    return {"class_type": "ZeroGenImage", "inputs": {**inputs, **extra}}


def test_an_image_run_and_an_edit_of_it(comfy: Comfy) -> None:
    iris = _new_user(comfy, "iris")
    with comfy.http(iris) as http:
        http.post("/zerogen/key", json={"api_key": TEST_KEY}).raise_for_status()
    size = {"width": 16, "height": 16, "batch_size": 1, "color": 0x808080}
    graph = {
        "1": _image("stub/still-1/generate", "a lighthouse", aspect_ratio="16:9", count=2),
        "2": {"class_type": "EmptyImage", "inputs": size},
        "3": _image("stub/still-1/edit", "at night", source=["2", 0], reference=["1", 1]),
    }
    done = _run(comfy, iris, graph)
    assert done["status"]["status_str"] == "success", done["status"]
    first, edit = done["outputs"]["1"], done["outputs"]["3"]
    assert len(first["images"]) == 2 and first["images"][0]["type"] == "temp"
    assert len(edit["images"]) == 1
    # The IDs the front end quotes a node they feed with.
    assert len(first["zerogen_assets"]) == 2 and len(edit["zerogen_assets"]) == 1
    refused = _run(comfy, iris, {"1": _image("stub/still-1/edit", "no source")})
    assert refused["status"]["status_str"] == "error"
    assert "stub/still-1/edit needs inputs" in str(refused["status"]["messages"])


def _cached(done: dict[str, Any]) -> list[str]:
    """The nodes ComfyUI took from its cache rather than running."""
    for name, data in done["status"]["messages"]:
        if name == "execution_cached":
            return data["nodes"]
    return []


def test_a_cached_result_never_stands_in_for_another_user_or_credential(comfy: Comfy) -> None:
    jo, kai = _new_user(comfy, "jo"), _new_user(comfy, "kai")
    for user in (jo, kai):
        with comfy.http(user) as http:
            http.post("/zerogen/key", json={"api_key": TEST_KEY}).raise_for_status()
    graph = {"1": _image("stub/still-1/generate", f"a lantern {uuid.uuid4().hex[:6]}")}
    assert "1" not in _cached(_run(comfy, jo, graph))
    assert "1" in _cached(_run(comfy, jo, graph))  # the same user and credential: cached
    assert "1" not in _cached(_run(comfy, kai, graph))  # another user runs as themselves
    with comfy.http(jo) as http:
        http.post("/zerogen/key", json={"api_key": TEST_KEY}).raise_for_status()
    assert "1" not in _cached(_run(comfy, jo, graph))  # a credential saved since


def test_a_malformed_image_request_is_refused_before_queuing(comfy: Comfy) -> None:
    with comfy.http() as http:
        bad = http.post(
            "/prompt", json={"prompt": {"1": _image("stub/still-1/generate", "a", settings="{")}}
        )
    assert bad.status_code == 400 and "settings" in bad.text


def test_the_video_node_is_defined_with_its_sockets(comfy: Comfy) -> None:
    with comfy.http() as http:
        node = http.get("/object_info/ZeroGenVideo").json()["ZeroGenVideo"]
    assert node["category"] == "ZeroGen" and node["output_node"] is True
    assert node["output"] == ["VIDEO", "ZEROGEN_ASSET", "STRING", "ZEROGEN_RUN"]
    assert node["output_is_list"] == [True, False, False, False]
    optional = node["input"]["optional"]
    assert optional["start_frame"][0] == "IMAGE,ZEROGEN_ASSET"
    assert optional["end_frame"][0] == "IMAGE,ZEROGEN_ASSET"
    assert optional["reference"][0] == "IMAGE,VIDEO,AUDIO,ZEROGEN_ASSET"
    required = node["input"]["required"]
    assert required["model_id"][1]["zerogen_model_picker"] == "video"
    assert required["take"][1]["control_after_generate"] == "increment"
    assert "max_cost_usd" not in required  # the cap is the video setting
    assert required["mode"][1]["options"] == ["wait", "submit"]
    assert required["project"][1]["zerogen_project_picker"]
    assert required["folder"][1]["zerogen_folder_picker"] == "project"
    assert "auth_token_comfy_org" not in str(node["input"])


def _defaults(comfy: Comfy, class_type: str, **inputs: Any) -> dict[str, Any]:
    """A node with `inputs`, and every other required input at its default, so a graph works
    on ComfyUI versions whose nodes gained inputs."""
    with comfy.http() as http:
        required = http.get(f"/object_info/{class_type}").json()[class_type]["input"]["required"]
    values = dict(inputs)
    for name, spec in required.items():
        if name not in values:
            options = spec[1] if len(spec) > 1 else {}
            values[name] = options.get("default", spec[0][0] if isinstance(spec[0], list) else None)
    return {"class_type": class_type, "inputs": values}


def _video(model: str, prompt: str, **extra: Any) -> dict[str, Any]:
    inputs = {
        "model_id": model,
        "prompt": prompt,
        "aspect_ratio": "auto",
        "resolution": "auto",
        "duration_seconds": 0.0,
        "take": 0,
        "settings": "",
        "project": "",
        "folder": "",
        "mode": "wait",
    }
    return {"class_type": "ZeroGenVideo", "inputs": {**inputs, **extra}}


def test_a_video_run_decodes_and_a_local_video_feeds_one(comfy: Comfy) -> None:
    jade = _new_user(comfy, "jade")
    with comfy.http(jade) as http:
        http.post("/zerogen/key", json={"api_key": TEST_KEY}).raise_for_status()
    frames = {"width": 16, "height": 16, "batch_size": 4, "color": 0x336699}
    still = {"width": 16, "height": 16, "batch_size": 1, "color": 0x996633}
    graph = {
        "1": {"class_type": "EmptyImage", "inputs": frames},
        "2": _defaults(comfy, "CreateVideo", images=["1", 0], fps=8.0),
        "3": _video("stub/motion-1/text-to-video", "like this", reference=["2", 0]),
        "4": {"class_type": "EmptyImage", "inputs": still},
        "5": _video("stub/motion-1/image-to-video", "it moves", start_frame=["4", 0]),
        "6": {"class_type": "GetVideoComponents", "inputs": {"video": ["3", 0]}},
        "7": {"class_type": "PreviewImage", "inputs": {"images": ["6", 0]}},
    }
    done = _run(comfy, jade, graph)
    assert done["status"]["status_str"] == "success", done["status"]
    for node in ("3", "5"):
        (preview,) = done["outputs"][node]["images"]
        assert preview["type"] == "temp" and preview["subfolder"] == "zerogen"
        assert preview["filename"].endswith(".mp4")
        assert len(done["outputs"][node]["zerogen_assets"]) == 1
    assert len(done["outputs"]["7"]["images"]) == 8  # the stub's one second at 8 frames a second
    refused = _run(comfy, jade, {"1": _video("stub/motion-1/image-to-video", "no frame")})
    assert refused["status"]["status_str"] == "error"
    assert "needs inputs" in str(refused["status"]["messages"])
    # Its cache fingerprint is whom it runs as: another user runs the same graph afresh.
    lee = _new_user(comfy, "lee")
    with comfy.http(lee) as http:
        http.post("/zerogen/key", json={"api_key": TEST_KEY}).raise_for_status()
    text = {"1": _video("stub/motion-1/text-to-video", f"waves {uuid.uuid4().hex[:6]}")}
    assert "1" not in _cached(_run(comfy, jade, text))
    assert "1" in _cached(_run(comfy, jade, text))
    assert "1" not in _cached(_run(comfy, lee, text))


def test_the_library_read_nodes_are_defined(comfy: Comfy) -> None:
    with comfy.http() as http:
        info = http.get("/object_info").json()
    load, find = info["ZeroGenLoadAsset"], info["ZeroGenFindAssets"]
    assert load["output"] == [
        "IMAGE",
        "MASK",
        "VIDEO",
        "AUDIO",
        "ZEROGEN_ASSET",
        "STRING",
        "STRING",
    ]
    assert load["input"]["required"]["asset_id"][1]["zerogen_asset_picker"]
    assert load["input"]["optional"]["asset"][0] == "ZEROGEN_ASSET"
    assert find["output"] == ["ZEROGEN_ASSET"] and find["output_is_list"] == [True]
    folder = find["input"]["required"]["folder"][1]
    assert folder["zerogen_folder_picker"] == "project"
    assert find["input"]["required"]["labels"][1]["zerogen_labels_picker"]
    favorite = find["input"]["required"]["favorite"]
    assert favorite[0] == "COMBO" and favorite[1]["options"] == [
        "any",
        "favorites",
        "not favorites",
    ]


def _find(**inputs: Any) -> dict[str, Any]:
    values = {
        "project": "",
        "folder": "",
        "labels": "",
        "favorite": "any",
        "type": "any",
        "name": "",
        "sort": "newest",
        "count": 1,
        "index": 0,
        "as_list": False,
    }
    return {"class_type": "ZeroGenFindAssets", "inputs": {**values, **inputs}}


def test_found_assets_load_and_stay_cached_for_one_account(comfy: Comfy) -> None:
    kai = _new_user(comfy, "kai")
    with comfy.http(kai) as http:
        http.post("/zerogen/key", json={"api_key": TEST_KEY}).raise_for_status()
    made = {
        "1": _image("stub/still-1/generate", "a harbour", take=1),
        "2": _video("stub/motion-1/text-to-video", "waves", take=1),
    }
    assert _run(comfy, kai, made)["status"]["status_str"] == "success"
    graph = {
        "1": _find(type="image"),
        "2": {"class_type": "ZeroGenLoadAsset", "inputs": {"asset_id": "", "asset": ["1", 0]}},
        "3": {"class_type": "PreviewImage", "inputs": {"images": ["2", 0]}},
        "4": _find(type="video"),
        "5": {"class_type": "ZeroGenLoadAsset", "inputs": {"asset_id": "", "asset": ["4", 0]}},
        "6": {"class_type": "GetVideoComponents", "inputs": {"video": ["5", 2]}},
        "7": {"class_type": "PreviewImage", "inputs": {"images": ["6", 0]}},
    }
    done = _run(comfy, kai, graph)
    assert done["status"]["status_str"] == "success", done["status"]
    assert len(done["outputs"]["3"]["images"]) == 1
    assert len(done["outputs"]["7"]["images"]) == 8  # the stub's one second at 8 frames a second
    # Each names its assets, so a run node they feed can quote them before it runs.
    found = done["outputs"]["1"]["zerogen_assets"]
    assert len(found) == 1 and done["outputs"]["2"]["zerogen_assets"] == found
    again = _run(comfy, kai, graph)
    assert {"1", "2", "3", "4", "5", "6", "7"} <= set(_cached(again))
    # Another user searches and loads afresh, so their access is checked.
    lou = _new_user(comfy, "lou")
    with comfy.http(lou) as http:
        http.post("/zerogen/key", json={"api_key": TEST_KEY}).raise_for_status()
    theirs = _run(comfy, lou, graph)
    assert theirs["status"]["status_str"] == "success", theirs["status"]
    assert {"1", "2", "4", "5"}.isdisjoint(_cached(theirs))
    nothing = _run(comfy, kai, graph | {"1": _find(name="nothing like it")})
    assert nothing["status"]["status_str"] == "error"
    assert "No ZeroGen asset matches" in str(nothing["status"]["messages"])


def test_the_library_write_nodes_are_defined(comfy: Comfy) -> None:
    with comfy.http() as http:
        info = http.get("/object_info").json()
    save, organize = info["ZeroGenSaveToLibrary"], info["ZeroGenOrganize"]
    assert save["output_node"] is True and organize["output_node"] is True
    assert save["input"]["required"]["media"][0] == "IMAGE,VIDEO,AUDIO"
    assert save["input"]["optional"]["sources"][0] == "ZEROGEN_ASSET"
    assert save["input"]["required"]["folder"][1]["zerogen_folder_picker"] == "project"
    assert save["output"] == organize["output"] == ["ZEROGEN_ASSET"]
    assert organize["input"]["required"]["assets"][0] == "ZEROGEN_ASSET"
    assert organize["input"]["required"]["folder"][1]["zerogen_folder_picker"] == ""
    for node in (save, organize):
        assert node["input"]["required"]["labels"][1]["zerogen_labels_picker"]


def _save(media: list[Any], **inputs: Any) -> dict[str, Any]:
    values = {
        "media": media,
        "project": "",
        "folder": "",
        "filename_prefix": "ComfyUI",
        "labels": "",
        "favorite": False,
    }
    return {"class_type": "ZeroGenSaveToLibrary", "inputs": {**values, **inputs}}


def test_saved_media_lands_in_the_library_organized(comfy: Comfy) -> None:
    lena = _new_user(comfy, "lena")
    with comfy.http(lena) as http:
        http.post("/zerogen/key", json={"api_key": TEST_KEY}).raise_for_status()
    blue = {"width": 16, "height": 16, "batch_size": 1, "color": 0x225588}
    red = blue | {"color": 0x882255}
    graph = {
        "6": {"class_type": "EmptyImage", "inputs": blue},
        "7": {"class_type": "EmptyImage", "inputs": red},
        "1": _defaults(comfy, "ImageBatch", image1=["6", 0], image2=["7", 0]),
        "2": _save(["1", 0], filename_prefix="harness-still", labels="approved", favorite=True),
        "3": {
            "class_type": "ZeroGenOrganize",
            "inputs": {
                "assets": ["2", 0],
                "labels": "needs-review",
                "folder": "",
                "favorite": False,
            },
        },
        "4": _defaults(comfy, "CreateVideo", images=["1", 0], fps=8.0),
        "5": _save(["4", 0], filename_prefix="harness-clip"),
    }
    workflow = {"nodes": [{"type": "Note", "widgets_values": ["zg_live_abcdefghijklmnop"]}]}
    done = _run(comfy, lena, graph, extra_pnginfo={"workflow": workflow})
    assert done["status"]["status_str"] == "success", done["status"]
    assert len(done["outputs"]["2"]["images"]) == 2
    saved = done["outputs"]["2"]["zerogen_assets"]
    assert len(saved) == 2 and done["outputs"]["3"]["zerogen_assets"] == saved
    assert len(done["outputs"]["5"]["zerogen_assets"]) == 1
    with comfy.http(lena) as http:
        stills = http.get("/zerogen/assets", params={"q": "harness-still"}).json()["assets"]
        clips = http.get("/zerogen/assets", params={"q": "harness-clip"}).json()["assets"]
    assert len(stills) == 2 and len(clips) == 1 and clips[0]["type"] == "video"
    for still in stills:
        assert still["favorite"] and sorted(still["labels"]) == ["approved", "needs-review"]
    again = _run(comfy, lena, graph | {"2": _save(["1", 0], filename_prefix="harness-still")})
    assert again["status"]["status_str"] == "success", again["status"]
    with comfy.http(lena) as http:
        stills = http.get("/zerogen/assets", params={"q": "harness-still"}).json()["assets"]
    assert len(stills) == 2  # the same frames, reused


def test_a_workflow_is_named_from_this_comfyui_s_definitions(comfy: Comfy) -> None:
    noa = _new_user(comfy, "noa")

    def recorded(*nodes: dict[str, Any]) -> dict[str, Any]:
        workflow = {"nodes": [{"id": i, **node} for i, node in enumerate(nodes, 1)]}
        graph = {"1": {"class_type": "ZeroGenTest_Workflow", "inputs": {"nonce": len(nodes)}}}
        done = _run(comfy, noa, graph, extra_pnginfo={"workflow": workflow})
        assert done["status"]["status_str"] == "success", done["status"]
        (report,) = done["outputs"]["1"]["zerogen_workflow"]
        return report

    sampler = {
        "type": "KSampler",
        "widgets_values": [5, "randomize", 20, 8.0, "euler", "normal", 1.0],
    }
    report = recorded(
        sampler,
        {"type": "EmptyLatentImage", "widgets_values": [512, 512, 1]},
        {"type": "LoadImage", "widgets_values": ["example.png", "image"]},
        {"type": "ZeroGenTest_Keyed", "widgets_values": ["fog, sk-abcdefghijklmn", "secret"]},
        {"type": "Note", "widgets_values": ["call me"]},
    )
    assert report["unnamed"] is None
    values = [node["widgets_values"] for node in report["workflow"]["nodes"]]
    assert values[0] == sampler["widgets_values"] and values[1] == [512, 512, 1]
    assert values[3] == ["fog, [removed by ZeroGen]", ""] and values[4] == [""]
    short = recorded({"type": "KSampler", "widgets_values": [5, "randomize", 20]})
    assert short == {"workflow": None, "unnamed": "KSampler"}


def test_the_collect_node_is_defined(comfy: Comfy) -> None:
    with comfy.http() as http:
        node = http.get("/object_info/ZeroGenCollect").json()["ZeroGenCollect"]
    assert node["category"] == "ZeroGen" and node["output_node"] is True
    assert node["input"]["required"]["run"][0] == "ZEROGEN_RUN"
    assert node["output"] == ["IMAGE", "VIDEO", "ZEROGEN_ASSET", "STRING"]
    assert node["output_is_list"] == [False, True, False, False]


def _collect(run: list[Any]) -> dict[str, Any]:
    return {"class_type": "ZeroGenCollect", "inputs": {"run": run}}


def _preview(images: list[Any]) -> dict[str, Any]:
    return {"class_type": "PreviewImage", "inputs": {"images": images}}


def test_submitted_runs_hold_their_media_back_for_collect(comfy: Comfy) -> None:
    mia = _new_user(comfy, "mia")
    with comfy.http(mia) as http:
        http.post("/zerogen/key", json={"api_key": TEST_KEY}).raise_for_status()
    graph = {
        "1": _image("stub/still-1/generate", "a pier", mode="submit", count=2),
        "2": _preview(["1", 0]),
        "3": _collect(["1", 3]),
        "4": _preview(["3", 0]),
        "5": _video("stub/motion-1/text-to-video", "tides", mode="submit"),
        "6": _collect(["5", 3]),
        "7": {"class_type": "GetVideoComponents", "inputs": {"video": ["6", 1]}},
        "8": _preview(["7", 0]),
        "9": _preview(["6", 0]),
    }
    done = _run(comfy, mia, graph)
    assert done["status"]["status_str"] == "success", done["status"]
    outputs = done["outputs"]
    # Submit mode shows and passes on no media; Collect does, of the kind the run made.
    assert {"1", "2", "5", "9"}.isdisjoint(outputs)
    assert len(outputs["3"]["images"]) == 2 and len(outputs["4"]["images"]) == 2
    (preview,) = outputs["6"]["images"]
    assert preview["filename"].endswith(".mp4") and preview["subfolder"] == "zerogen"
    assert len(outputs["8"]["images"]) == 8  # the stub's one second at 8 frames a second


def test_collect_says_still_running_then_collects_on_the_next_queue(comfy: Comfy) -> None:
    nia = _new_user(comfy, "nia")
    with comfy.http(nia) as http:
        http.post("/zerogen/key", json={"api_key": TEST_KEY}).raise_for_status()
    label = f"a slow tide {uuid.uuid4().hex[:6]}"
    graph = {
        "1": {"class_type": "ZeroGenTest_Submit", "inputs": {"label": label, "delay": 5.0}},
        "2": _collect(["1", 0]),
        "3": _preview(["2", 0]),
    }
    started = time.time()
    early = _run(comfy, nia, graph)
    assert early["status"]["status_str"] == "success", early["status"]
    assert time.time() - started < 5  # the queue wasn't held for the run
    assert {"2", "3"}.isdisjoint(early["outputs"])  # still running: nothing downstream ran
    time.sleep(max(0.0, started + 6 - time.time()))
    done = _run(comfy, nia, graph)
    assert done["status"]["status_str"] == "success", done["status"]
    assert "1" in _cached(done) and "2" not in _cached(done)
    assert len(done["outputs"]["3"]["images"]) == 1
    again = _run(comfy, nia, graph)
    assert {"1", "2", "3"} <= set(_cached(again))


def test_a_collected_result_never_stands_in_for_another_user_or_credential(comfy: Comfy) -> None:
    oli, pia = _new_user(comfy, "oli"), _new_user(comfy, "pia")
    for user in (oli, pia):
        with comfy.http(user) as http:
            http.post("/zerogen/key", json={"api_key": TEST_KEY}).raise_for_status()
    prompt = f"a buoy {uuid.uuid4().hex[:6]}"
    graph = {"1": _image("stub/still-1/generate", prompt, mode="submit"), "2": _collect(["1", 3])}
    first = _run(comfy, oli, graph)
    assert first["status"]["status_str"] == "success", first["status"]
    assert len(first["outputs"]["2"]["images"]) == 1
    assert {"1", "2"} <= set(_cached(_run(comfy, oli, graph)))
    assert {"1", "2"}.isdisjoint(_cached(_run(comfy, pia, graph)))
    with comfy.http(oli) as http:
        http.post("/zerogen/key", json={"api_key": TEST_KEY}).raise_for_status()
    assert {"1", "2"}.isdisjoint(_cached(_run(comfy, oli, graph)))  # a credential saved since
