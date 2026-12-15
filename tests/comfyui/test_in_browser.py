"""The pack in ComfyUI's own front end, driven by Playwright, on the offline stub.

Runs only with `COMFYUI_DIR` set (see `server.py`) and Playwright's Chromium installed. CI runs it
on the oldest ComfyUI the pack supports, the latest release, the latest release with the newest
front end, and ComfyUI's master branch. The tests share one ComfyUI and one page, and run in
order: each builds on the runs before it. They check widget values and the text the pack shows,
never pixels.

`ZEROGEN_BROWSER_ARTIFACTS` names a folder for a trace and a screenshot when a test fails.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

pytestmark = pytest.mark.browser

if not os.environ.get("COMFYUI_DIR"):
    pytest.skip("set COMFYUI_DIR to run the pack in ComfyUI", allow_module_level=True)

playwright = pytest.importorskip("playwright.sync_api")

from tests.comfyui.server import Comfy, run_comfyui  # noqa: E402
from tests.support import OPENAI_KEY  # noqa: E402

MODEL = "stub/still-1/generate"
RUN_SECONDS = 60
VIEWPORT = {"width": 1600, "height": 1000}

# Settings that keep first-run panels, badges and the Vue node renderer out of the way: the pack
# draws on the classic canvas, and the tests find widgets there.
SETTINGS = {
    "Comfy.TutorialCompleted": True,
    "Comfy.VueNodes.Enabled": False,
    "Comfy.Minimap.Visible": False,
    "Comfy.RightSidePanel.IsOpen": False,
    "Comfy.Notification.ShowVersionUpdates": False,
    "Comfy.Workflow.ShowMissingModelsWarning": False,
    "Comfy.NodeBadge.NodeSourceBadgeMode": "None",
    "Comfy.NodeBadge.NodeIdBadgeMode": "None",
}

HELPERS = (Path(__file__).parent / "page_helpers.js").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def comfy(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Comfy]:
    with run_comfyui(tmp_path_factory.mktemp("comfy"), multi_user=False, probe=True) as comfy:
        with comfy.http() as http:
            for key, value in SETTINGS.items():
                http.post(f"/api/settings/{key}", json=value).raise_for_status()
            _sign_in(http)
        yield comfy


def _sign_in(http: httpx.Client) -> None:
    started = http.post("/zerogen/signin/start", json={"test": True}).json()
    deadline = time.time() + 30
    while time.time() < deadline:
        state = http.get("/zerogen/signin/status", params={"id": started["id"]}).json()
        if state["state"] != "pending":
            break
        time.sleep(0.5)
    assert state["state"] == "signed_in", state


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture(scope="module")
def context(browser: Any) -> Iterator[Any]:
    context = browser.new_context(viewport=VIEWPORT)
    artifacts = os.environ.get("ZEROGEN_BROWSER_ARTIFACTS")
    if artifacts:
        context.tracing.start(screenshots=True, snapshots=True)
    context.zerogen_failed = False
    yield context
    if artifacts and context.zerogen_failed:
        Path(artifacts).mkdir(parents=True, exist_ok=True)
        context.tracing.stop(path=str(Path(artifacts) / "trace.zip"))
    elif artifacts:
        context.tracing.stop()
    context.close()


@pytest.fixture(scope="module")
def page(comfy: Comfy, context: Any) -> Iterator[Any]:
    page = context.new_page()
    errors: list[str] = []
    deprecations: list[dict[str, str]] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.expose_function(
        "zgDeprecated",
        lambda message, stack: deprecations.append({"message": message, "stack": stack}),
    )
    _open(page, comfy)
    page.zerogen_errors = errors
    page.zerogen_deprecations = deprecations
    yield page


@pytest.fixture(autouse=True)
def _keep_evidence(request: pytest.FixtureRequest, context: Any) -> Iterator[None]:
    yield
    report = getattr(request.node, "rep_call", None)
    if report is not None and report.failed:
        context.zerogen_failed = True
        artifacts = os.environ.get("ZEROGEN_BROWSER_ARTIFACTS")
        if artifacts and context.pages:
            Path(artifacts).mkdir(parents=True, exist_ok=True)
            context.pages[0].screenshot(path=str(Path(artifacts) / f"{request.node.name}.png"))


# LiteGraph 1.61 warns once per message about a deprecated read; pass every one to the test,
# with where it came from, so a pack read isn't hidden behind the same read elsewhere.
DEPRECATIONS = """() => {
  if (!Array.isArray(LiteGraph.onDeprecationWarning) || !window.zgDeprecated) return;
  LiteGraph.alwaysRepeatWarnings = true;
  LiteGraph.onDeprecationWarning.push((message) => window.zgDeprecated(message, new Error().stack));
}"""


def _open(page: Any, comfy: Comfy) -> None:
    page.goto(comfy.url, wait_until="domcontentloaded")
    page.wait_for_function("() => window.app?.graph && window.LiteGraph", timeout=120_000)
    page.wait_for_function(
        "() => LiteGraph.registered_node_types?.ZeroGenImage !== undefined", timeout=60_000
    )
    page.add_script_tag(content=HELPERS)
    page.evaluate(DEPRECATIONS)
    _clear(page)


def _clear(page: Any) -> None:
    page.evaluate(
        """() => {
          app.graph.clear();
          app.canvas.ds.offset = [0, 0];
          app.canvas.ds.scale = 1;
          app.graph.setDirtyCanvas(true, true);
        }"""
    )


def _add(page: Any, kind: str, pos: tuple[int, int], **values: Any) -> int:
    return page.evaluate("([t, p, v]) => zg.add(t, p, v)", [kind, list(pos), values])


def _connect(page: Any, source: int, output: str | int, target: int, name: str) -> None:
    page.evaluate("([a, o, b, i]) => zg.connect(a, o, b, i)", [source, output, target, name])


def _set(page: Any, node: int, **values: Any) -> None:
    page.evaluate(
        """([id, values]) => {
          const node = zg.node(id);
          for (const [name, value] of Object.entries(values)) {
            const w = zg.widget(node, name);
            w.value = value;
            w.callback?.(value);
          }
          app.graph.setDirtyCanvas(true, true);
        }""",
        [node, values],
    )


def _value(page: Any, node: int, name: str) -> Any:
    return page.evaluate("([id, n]) => zg.widget(zg.node(id), n).value", [node, name])


def _status(page: Any, node: int) -> str | None:
    return page.evaluate("(id) => zg.node(id).zerogenLine.status", node)


def _size(page: Any, node: int) -> list[float]:
    return page.evaluate("(id) => [...zg.node(id).size]", node)


def _sizes(page: Any, nodes: dict[str, int]) -> dict[str, list[float]]:
    return {key: _size(page, node) for key, node in nodes.items()}


def _width(page: Any, node: int) -> float:
    return page.evaluate("(id) => zg.node(id).size[0]", node)


def _settle(page: Any) -> None:
    """Lets the quote, the button labels and a frame or two catch up."""
    page.wait_for_timeout(2_500)
    page.evaluate("() => app.canvas.draw(true, true)")


def _one_status_line(page: Any, node: int) -> None:
    """The pack's own line, once, and none of the text box ComfyUI's progress text adds."""
    names = page.evaluate("(id) => zg.node(id).widgets.map((w) => w.name)", node)
    assert names.count("zerogen_status") == 1, names
    assert "$$node-text-preview" not in names, names


def _press_button(page: Any, node: int, name: str, opens: Any) -> None:
    """Clicks a button widget where it's drawn on the canvas, as a person would, until `opens`
    shows: the canvas can miss a click while it settles after a change."""
    for _ in range(3):
        page.evaluate("() => app.canvas.draw(true, true)")
        page.wait_for_function(
            "([id, n]) => zg.widget(zg.node(id), n).last_y !== undefined", arg=[node, name]
        )
        x, y = page.evaluate("([id, n]) => zg.point(id, n)", [node, name])
        page.mouse.move(x, y)
        page.mouse.click(x, y, delay=50)
        try:
            opens.wait_for(timeout=3_000)
            return
        except playwright.TimeoutError:
            pass
    opens.wait_for(timeout=1)


PICK_LISTED = "Pick from the model's lists…"


def _menu(page: Any) -> Any:
    """ComfyUI's list menu, which the pack's pickers open (`nativeMenu`)."""
    return page.locator(".litecontextmenu").last


def _entry(page: Any, text: str) -> Any:
    return _menu(page).locator(".litemenu-entry", has_text=re.compile(text))


def _quote(page: Any, node: int, text: str) -> None:
    page.wait_for_function(
        "([id, t]) => zg.node(id).zerogenQuote.text === t", arg=[node, text], timeout=10_000
    )


def _queue(page: Any) -> dict[str, Any]:
    """Presses Run and waits for the prompt to end; returns how it ended."""
    before = page.evaluate("() => zg.ended.length")
    page.get_by_test_id("queue-button").click()
    page.wait_for_function("(n) => zg.ended.length > n", arg=before, timeout=RUN_SECONDS * 1000)
    ended = page.evaluate("() => zg.ended[zg.ended.length - 1]")
    detail = ended["detail"] or {}
    assert ended["type"] == "execution_success", (
        f"{ended['type']} in {detail.get('node_type')}: {detail.get('exception_message')}"
    )
    return ended


def _wait_status(page: Any, node: int, pattern: str) -> str:
    page.wait_for_function(
        "([id, p]) => new RegExp(p).test(zg.node(id).zerogenLine.status ?? '')",
        arg=[node, pattern],
        timeout=10_000,
    )
    return _status(page, node)


RUN_LINE = r"^ZeroGen: (\S+) · succeeded · 1 of 1 outputs · "
LANDED = "; it landed in your test sandbox$"


def test_the_pack_nodes_appear(page: Any) -> None:
    registered = page.evaluate(
        "() => Object.keys(LiteGraph.registered_node_types).filter((t) => t.startsWith('ZeroGen'))"
    )
    assert set(registered) >= {
        "ZeroGenImage",
        "ZeroGenVideo",
        "ZeroGenLoadAsset",
        "ZeroGenFindAssets",
        "ZeroGenSaveToLibrary",
        "ZeroGenOrganize",
    }
    # Node search, as a person adds one.
    canvas = page.locator("canvas#graph-canvas")
    box = canvas.bounding_box()
    at = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    search = page.get_by_placeholder(re.compile("node", re.IGNORECASE)).first
    for _ in range(3):
        # Two clicks a moment apart: the canvas misses some of Playwright's instant dblclick.
        page.mouse.move(*at)
        page.mouse.down()
        page.mouse.up()
        page.wait_for_timeout(80)
        page.mouse.down()
        page.mouse.up()
        try:
            search.wait_for(timeout=3_000)
            break
        except playwright.TimeoutError:
            page.keyboard.press("Escape")
    search.click()
    page.keyboard.type("ZeroGen Image", delay=20)
    page.wait_for_timeout(1_000)
    page.keyboard.press("Enter")
    page.wait_for_function("() => app.graph._nodes.some((n) => n.type === 'ZeroGenImage')")
    search.wait_for(state="hidden")
    _clear(page)


def test_the_model_picker_fills_the_model_id(page: Any) -> None:
    image = _add(page, "ZeroGenImage", (80, 160), prompt="a lighthouse at dusk")
    _press_button(page, image, "Pick model…", _menu(page))
    assert _entry(page, "^Still 1 Edit · edit$").count() == 1
    _entry(page, "^Still 1 · generate$").click()
    assert _value(page, image, "model_id") == MODEL
    _quote(page, image, "Test: no charge")
    _clear(page)


def test_the_labels_picker_checks_names_into_the_labels(page: Any) -> None:
    find = _add(page, "ZeroGenFindAssets", (80, 160), labels="hero")
    _press_button(page, find, "Pick labels…", _menu(page))
    _entry(page, "^☐ approved$").click()  # the menu stays open for the next
    _entry(page, "^☐ needs-review$").click()
    assert _value(page, find, "labels") == "hero, approved, needs-review"
    _entry(page, "^☑ approved$").click()
    assert _value(page, find, "labels") == "hero, needs-review"
    page.evaluate("() => LiteGraph.closeAllContextMenus(window)")
    _clear(page)


def test_a_quote_prices_assets_from_another_pack_node(page: Any) -> None:
    """Library assets need no upload, so a link from another pack node's assets is priced by
    their IDs once known; local media is priced when the node runs."""
    _clear(page)
    image = _add(page, "ZeroGenImage", (80, 160), model_id=MODEL, prompt="a harbour")
    video = _add(
        page,
        "ZeroGenVideo",
        (520, 160),
        model_id="stub/motion-1/image-to-video",
        prompt="waves",
        duration_seconds=1,
    )
    _connect(page, image, "assets", video, "start_frame")
    _quote(page, video, "Priced when run: an input node hasn't run yet")
    # A picked Load Asset names its asset before it runs.
    load = _add(page, "ZeroGenLoadAsset", (80, 640), asset_id="asset_quoted")
    edit = _add(page, "ZeroGenImage", (520, 640), model_id="stub/still-1/edit", prompt="crop")
    _connect(page, load, "asset", edit, "source")
    _quote(page, edit, "Test: no charge")
    # Local media is uploaded only when the node runs.
    empty = _add(page, "EmptyImage", (80, 1000))
    _connect(page, empty, 0, edit, "source")
    _quote(page, edit, "Priced when run: its inputs aren't uploaded yet")
    page.evaluate("(id) => zg.node(id).graph.remove(zg.node(id))", load)
    page.evaluate("(id) => zg.node(id).graph.remove(zg.node(id))", edit)
    page.evaluate("(id) => zg.node(id).graph.remove(zg.node(id))", empty)
    # Once the image has run, the video is priced with its asset as the start frame.
    _queue(page)
    _quote(page, video, "Test: no charge")
    _clear(page)


def test_saved_values_stay_in_place_around_picker_buttons(page: Any, comfy: Comfy) -> None:
    """A picker button between widgets must not shift the values after it, through a save and
    a reload, on every front end (ComfyUI 0.18.1's saved values at widget indexes)."""
    image = _add(page, "ZeroGenImage", (80, 160))
    load = _add(page, "ZeroGenLoadAsset", (520, 160))
    find = _add(page, "ZeroGenFindAssets", (900, 160))
    _set(
        page,
        image,
        model_id="stub/still-1/edit",
        prompt="a lighthouse",
        aspect_ratio="16:9",
        resolution="2K",
        count=2,
        take=7,
        settings='{"parameters": {"steps": 4}}',
        project="proj_saved",
        folder="SH010/stills",
        mode="submit",
    )
    _set(page, load, asset_id="asset_saved")
    _set(
        page,
        find,
        project="proj_find",
        folder="SH010/plates",
        labels="hero",
        favorite="favorites",
        type="image",
        name="plate",
        sort="oldest",
        count=3,
        index=2,
        as_list=True,
    )
    nodes = {"image": image, "load": load, "find": find}
    made = _sizes(page, nodes)
    _settle(page)
    assert _sizes(page, nodes) == made  # each node has room for its line from the start
    before = {key: page.evaluate("(id) => zg.values(id)", node) for key, node in nodes.items()}
    saved = page.evaluate("() => JSON.stringify(app.graph.serialize())")
    prompt = page.evaluate("async () => (await app.graphToPrompt()).output")
    for node in prompt.values():
        assert not any("…" in name for name in node["inputs"]), node  # no button in the prompt
    _clear(page)
    page.reload(wait_until="domcontentloaded")
    _open(page, comfy)
    page.evaluate("(saved) => app.loadGraphData(JSON.parse(saved))", saved)
    after = {key: page.evaluate("(id) => zg.values(id)", node) for key, node in nodes.items()}
    assert after == before
    assert after["image"]["prompt"] == "a lighthouse" and after["image"]["take"] == 7
    _settle(page)
    assert _sizes(page, nodes) == made
    _clear(page)


@pytest.fixture(scope="module")
def run_graph(page: Any) -> dict[str, int]:
    _clear(page)
    image = _add(
        page,
        "ZeroGenImage",
        (80, 160),
        model_id=MODEL,
        prompt="a lighthouse at dusk",
        settings="",
        take=0,
    )
    _set(page, image, control_after_generate="fixed")
    preview = _add(page, "PreviewImage", (560, 160))
    _connect(page, image, "images", preview, "images")
    _settle(page)
    return {"image": image, "preview": preview, "width": _width(page, image)}


def test_an_image_run_finishes_with_its_image_in_preview(
    page: Any, run_graph: dict[str, int]
) -> None:
    image, preview = run_graph["image"], run_graph["preview"]
    _queue(page)
    line = _wait_status(page, image, RUN_LINE + "test: nothing charged" + LANDED)
    run_graph["first_run"] = re.match(RUN_LINE, line).group(1)
    _one_status_line(page, image)
    assert _width(page, image) == run_graph["width"]
    assert page.evaluate("(id) => zg.executed[String(id)]?.images?.length", preview) == 1
    page.wait_for_function("(id) => zg.node(id).imgs?.length === 1", arg=preview)


def test_the_same_take_is_reused(page: Any, run_graph: dict[str, int]) -> None:
    image = run_graph["image"]
    first = run_graph["first_run"]
    _set(page, image, take=1)
    _queue(page)
    line = _wait_status(page, image, RUN_LINE + "test: nothing charged" + LANDED)
    assert re.match(RUN_LINE, line).group(1) != first  # a new take is a new run
    _set(page, image, take=0)
    _queue(page)
    line = _wait_status(page, image, RUN_LINE + "reused an earlier take, no new charge" + LANDED)
    assert re.match(RUN_LINE, line).group(1) == first
    _one_status_line(page, image)
    assert _width(page, image) == run_graph["width"]


def test_submit_mode_says_where_the_run_is(page: Any, run_graph: dict[str, int]) -> None:
    image = run_graph["image"]
    _set(page, image, mode="submit", take=2)
    _queue(page)
    line = _wait_status(page, image, r" · (?:in|lands in) ")
    assert line.startswith("ZeroGen: ") and run_graph["first_run"] not in line
    # The node shows it in short; its tooltip has the whole sentence, as run_info does.
    full = page.evaluate("(id) => zg.node(id).zerogenLine.full", image)
    assert re.search(r"; it(?:'s in| lands in) ", full)
    if " lands in " in line:
        assert full.endswith(", and Cancel leaves it running")
    _one_status_line(page, image)
    assert _width(page, image) == run_graph["width"]


def test_a_model_s_widgets_follow_its_schema(page: Any) -> None:
    """A widget the model doesn't take is disabled, so its value isn't sent."""
    _clear(page)
    image = _add(page, "ZeroGenImage", (80, 160), model_id="stub/still-0/generate")
    disabled = "([id, n]) => zg.widget(zg.node(id), n).disabled === true"
    page.wait_for_function(disabled, arg=[image, "aspect_ratio"])
    assert page.evaluate(disabled, [image, "resolution"])
    assert not page.evaluate(disabled, [image, "count"])
    # Still 0 lists its sizes and counts, which the one button picks from.
    assert not page.evaluate(disabled, [image, "size"])
    assert not page.evaluate(disabled, [image, PICK_LISTED])
    _press_button(page, image, PICK_LISTED, _menu(page))
    assert _entry(page, "^count: 1 ▸$").count() == 1
    _entry(page, "^size: auto ▸$").click()
    _entry(page, "^1424x800$").click()
    assert _value(page, image, "size") == "1424x800"
    # Still 1 lists aspect ratios and resolutions, and takes no size.
    _set(page, image, model_id="stub/still-1/generate")
    page.wait_for_function(f"(a) => !({disabled})(a)", arg=[image, "aspect_ratio"])
    assert page.evaluate(disabled, [image, "size"])
    _press_button(page, image, PICK_LISTED, _menu(page))
    _entry(page, "^aspect_ratio: auto ▸$").click()
    _entry(page, "^16:9$").click()
    assert _value(page, image, "aspect_ratio") == "16:9"
    # A model whose lists aren't known leaves every widget free text.
    _set(page, image, model_id="stub/unknown-1/generate")
    page.wait_for_function(disabled, arg=[image, PICK_LISTED])


def test_load_asset_and_find_assets_return_a_stub_asset(page: Any) -> None:
    _clear(page)
    # The newest image, which the picker below lists first: two Load Assets of one asset, which
    # ComfyUI runs at once.
    find = _add(page, "ZeroGenFindAssets", (80, 160), type="image", count=1)
    load = _add(page, "ZeroGenLoadAsset", (480, 160))
    name = _add(page, "PreviewAny", (880, 160))
    _connect(page, find, "assets", load, "asset")
    _connect(page, load, "name", name, "source")
    # A second Load Asset, filled with the asset picker, feeding a Preview Image.
    picked = _add(page, "ZeroGenLoadAsset", (480, 560))
    preview = _add(page, "PreviewImage", (880, 560))
    _connect(page, picked, "image", preview, "images")
    _press_button(page, picked, "Pick asset…", page.get_by_role("textbox", name="Search assets"))
    page.get_by_role("listbox", name="Assets").get_by_role("option").first.click()
    asset_id = _value(page, picked, "asset_id")
    assert asset_id
    _settle(page)
    find_size = _size(page, find)
    widths = {node: _width(page, node) for node in (load, picked)}
    _queue(page)
    assert _wait_status(page, find, r"^ZeroGen: found 1$")
    assert _wait_status(page, picked, r"^ZeroGen: loaded ") == f"ZeroGen: loaded {asset_id}"
    assert _wait_status(page, load, r"^ZeroGen: loaded ") == f"ZeroGen: loaded {asset_id}"
    for node in (find, load, picked):
        _one_status_line(page, node)
    # Find Assets shows no preview, so it keeps its size; a node with an image preview grows
    # downwards for it, as ComfyUI's own nodes do, but not sideways.
    assert _size(page, find) == find_size
    assert {node: _width(page, node) for node in widths} == widths
    assert page.evaluate("(id) => zg.executed[String(id)]?.text?.[0]", name)
    assert page.evaluate("(id) => zg.executed[String(id)]?.images?.length", load) == 1
    assert page.evaluate("(id) => zg.executed[String(id)]?.images?.length", preview) == 1
    page.wait_for_function("(id) => zg.node(id).imgs?.length === 1", arg=preview)


def test_the_asset_picker_shows_previews_and_picks_with_the_keyboard(page: Any) -> None:
    _clear(page)
    load = _add(page, "ZeroGenLoadAsset", (480, 160))
    search = page.get_by_role("textbox", name="Search assets")
    _press_button(page, load, "Pick asset…", search)
    search.fill("Stub")  # the assets a stub-backed ComfyUI starts with, newest first
    names = "Stub harbour.png|Stub waves.mp4|Stub draft.png|Stub voice.mp3"
    page.wait_for_function(
        "(names) => [...document.querySelectorAll('[role=listbox] [role=option]')]"
        ".map((t) => t.querySelector('.zg-tile-name').textContent).join('|') === names",
        arg=names,
    )
    # The image and the video show their previews; the image without one and the audio don't.
    page.wait_for_function(
        "() => [...document.querySelectorAll('[role=option]')].slice(0, 2)"
        ".every((t) => t.querySelector('img')?.complete && t.querySelector('img').naturalWidth)"
    )
    shown = page.evaluate(
        "() => [...document.querySelectorAll('[role=option]')].map((t) => !!t.querySelector('img'))"
    )
    assert shown == [True, True, False, False]
    # In ComfyUI's own dialog, with each preview read through the pack, never from storage.
    assert page.locator(".zg-body.zg-native.grid").count() == 1
    assert page.locator(".zg-overlay").count() == 0
    read = page.evaluate(
        "() => performance.getEntriesByType('resource').map((e) => e.name)"
        ".filter((n) => n.includes('preview') || n.includes('signature'))"
    )
    assert read and all("/zerogen/preview/" in url and "signature" not in url for url in read)
    assert page.evaluate(
        "() => [...document.querySelectorAll('[role=option] img')].every((i) =>"
        " i.src.startsWith('blob:'))"
    )
    # Into the grid from the search, across it, and Enter picks.
    search.press("ArrowDown")
    page.keyboard.press("End")
    page.keyboard.press("Home")
    page.keyboard.press("ArrowRight")
    focused = page.evaluate(
        "() => [document.activeElement.querySelector('.zg-tile-name')?.textContent,"
        " document.activeElement.title.split(' · ')[0],"
        " document.activeElement.matches(':focus-visible')]"
    )
    assert focused[0] == "Stub waves.mp4" and focused[1].startswith("asset_") and focused[2]
    page.keyboard.press("Enter")
    page.get_by_role("listbox", name="Assets").wait_for(state="detached")
    assert _value(page, load, "asset_id") == focused[1]
    # The previews' paths stay in the dialog, out of the workflow.
    saved = json.dumps(page.evaluate("() => app.graph.serialize()"))
    assert "/zerogen/preview/" not in saved and "blob:" not in saved


def test_the_account_opens_in_comfyui_s_dialog(page: Any) -> None:
    page.evaluate("() => app.extensionManager.command.execute('zerogen.account')")
    body = page.locator(".zg-body.zg-native")
    body.wait_for()
    body.get_by_text("nothing charged", exact=False).first.wait_for()
    assert page.locator(".zg-overlay").count() == 0
    page.keyboard.press("Escape")
    body.wait_for(state="detached")


def test_the_model_menu_and_the_dialog_work_with_vue_nodes(page: Any) -> None:
    """ComfyUI's Vue node renderer draws a button widget as a button of its own."""
    _clear(page)
    page.evaluate("() => app.extensionManager.setting.set('Comfy.VueNodes.Enabled', true)")
    try:
        image = _add(page, "ZeroGenImage", (80, 160), prompt="a lighthouse")
        button = page.get_by_role("button", name="Pick model…")
        button.first.wait_for(timeout=15_000)
        button.first.click()
        _entry(page, "^Still 1 · generate$").click()
        assert _value(page, image, "model_id") == MODEL
        listed = page.get_by_role("button", name=PICK_LISTED)
        page.wait_for_function(
            "(n) => [...document.querySelectorAll('button')].some((b) =>"
            " b.textContent.includes(n) && !b.disabled)",
            arg=PICK_LISTED,
        )
        listed.first.click()
        _entry(page, "^resolution: auto ▸$").click()
        _entry(page, "^2K$").click()
        assert _value(page, image, "resolution") == "2K"
        page.evaluate("() => app.extensionManager.command.execute('zerogen.settings')")
        body = page.locator(".zg-body.zg-native")
        body.wait_for()
        page.keyboard.press("Escape")
        body.wait_for(state="detached")
    finally:
        page.evaluate("() => app.extensionManager.setting.set('Comfy.VueNodes.Enabled', false)")
        _clear(page)


def _declared(comfy: Comfy) -> dict[str, Any]:
    with comfy.http() as http:
        return http.get("/zerogen_probe/declared").raise_for_status().json()


def _frontend(page: Any) -> tuple[int, ...]:
    version = page.evaluate("() => window.__COMFYUI_FRONTEND_VERSION__ ?? '0'")
    return tuple(int(part) for part in re.findall(r"\d+", version)[:3])


def test_save_to_library_keeps_the_workflow_named_from_the_front_end(
    page: Any, comfy: Comfy
) -> None:
    """The workflow ComfyUI's own front end sends, named from the names it saves (front end 1.49
    and later): kept, with a credential-named setting blanked and a key pasted into an ordinary
    one removed. Older front ends save no names, so the record goes without the workflow and the
    node says to update."""
    _clear(page)
    image = _add(page, "EmptyImage", (80, 160), width=64, height=48, batch_size=1, color=255)
    save = _add(page, "ZeroGenSaveToLibrary", (480, 160), filename_prefix="named-workflow")
    _connect(page, image, 0, save, "media")
    prompt = f"fog at dawn, {OPENAI_KEY}"
    _add(page, "ZeroGenTest_Keyed", (80, 560), prompt=prompt, api_key="sk-pasted")
    _settle(page)
    before = set(_declared(comfy))
    _queue(page)
    line = _wait_status(page, save, r"^ZeroGen: saved ")
    (record,) = [value for key, value in _declared(comfy).items() if key not in before]
    if _frontend(page) < (1, 49):
        assert line.endswith(
            "; workflow not saved: update ComfyUI to 0.33.2 or later to save it with the image"
        ), line
        assert record.get("workflow") is None
        return
    assert line.startswith("ZeroGen: saved 1") and "workflow" not in line, line
    # By type: the front end's node IDs needn't survive as the test sees them.
    nodes = {node["type"]: node for node in record["workflow"]["nodes"]}
    empty, keyed = nodes["EmptyImage"], nodes["ZeroGenTest_Keyed"]
    assert empty["widgets_values_named"]["width"] == 64
    assert empty["widgets_values"][:2] == [64, 48]
    removed = "fog at dawn, [removed by ZeroGen]"
    assert keyed["widgets_values_named"] == {"prompt": removed, "api_key": ""}
    assert keyed["widgets_values"] == [removed, ""]
    assert "sk-pasted" not in str(record["workflow"])
    assert OPENAI_KEY not in str(record["workflow"])


PROJECTS = [
    {"id": "proj_default", "name": "Default", "slug": "default", "default": True, "sandbox": False},
    {"id": "proj_other", "name": "Other", "slug": "other", "default": False, "sandbox": False},
    *(
        {"id": f"proj_{n}", "name": n.title(), "slug": n, "default": False, "sandbox": False}
        for n in ("alpha", "beta", "gamma")
    ),
]
FOLDERS = [{"id": "fold_sh", "path": "SH010"}, {"id": "fold_rv", "path": "SH010/review"}]


@pytest.fixture
def library(page: Any) -> Iterator[list[str]]:
    """A live organization's projects and folders, which the test credential's sandbox lacks;
    yields the project each folder list was asked for."""
    asked: list[str] = []

    def folders(route: Any) -> None:
        asked.append(route.request.url.partition("project=")[2])
        body = {"project": PROJECTS[0], "sandbox": False, "folders": FOLDERS, "unnamed": 0}
        route.fulfill(json=body)

    page.route("**/zerogen/projects*", lambda r: r.fulfill(json={"projects": PROJECTS}))
    page.route("**/zerogen/folders*", folders)
    yield asked
    page.unroute("**/zerogen/projects*")
    page.unroute("**/zerogen/folders*")


def _on_top(page: Any, entry: Any) -> bool:
    """Whether a menu entry is what's under the pointer where it's drawn, over any dialog."""
    box = entry.bounding_box()
    return page.evaluate(
        "([x, y]) => !!document.elementFromPoint(x, y)?.closest('.litecontextmenu')",
        [box["x"] + 5, box["y"] + box["height"] / 2],
    )


@pytest.mark.parametrize("host", ["native", "overlay"])
def test_the_settings_pick_the_default_project_and_folders(
    page: Any, comfy: Comfy, library: list[str], host: str
) -> None:
    """The defaults are picked by name from menus over the dialog, and saved by ID."""
    if host == "overlay":
        page.evaluate(
            "() => { const d = app.extensionManager.dialog; window.zgShow = d.showExtensionDialog;"
            " d.showExtensionDialog = () => { throw new Error('off'); }; }"
        )
    try:
        page.evaluate("() => app.extensionManager.command.execute('zerogen.settings')")
        body = page.locator(".zg-body").last
        body.locator(".zg-form").wait_for()
        assert (page.locator(".zg-overlay").count() == 1) == (host == "overlay")
        folder = body.get_by_role("button", name="Unfiled")
        assert folder.is_disabled()
        body.get_by_role("button", name="Organization default").click()
        assert _on_top(page, _entry(page, "^Other$"))
        assert _entry(page, "^Organization default$").count() == 1
        # ComfyUI's filter box, past four rows, takes focus and the typing over the dialog.
        page.wait_for_function(
            "() => document.activeElement?.classList.contains('comfy-context-menu-filter')"
        )
        page.keyboard.type("oth")
        page.wait_for_function(
            "() => [...document.querySelectorAll('.litecontextmenu .litemenu-entry')]"
            ".filter((e) => e.offsetParent).map((e) => e.textContent).join() === 'Other'"
        )
        _entry(page, "^Other$").click()
        body.get_by_role("button", name="Other").wait_for()
        folder.click()
        _entry(page, "^Unfiled$").wait_for()
        _entry(page, "^SH010/review$").click()
        body.get_by_role("button", name="SH010/review").wait_for()
        assert library[-1] == "proj_other"
        body.get_by_role("button", name="Pick…").click()
        _entry(page, "^SH010$").click()
        assert body.locator("input[type=text]").last.input_value() == "SH010"
        body.get_by_role("button", name="Save").click()
        body.get_by_text("Saved.").wait_for()
        with comfy.http() as http:
            saved = http.get("/zerogen/settings").json()["settings"]
        assert (saved["project"], saved["folder"], saved["inputs_folder"]) == (
            "proj_other",
            "fold_rv",
            "SH010",
        )
        # Back to the organization's project: no folder, and the inputs folder lists its folders.
        body.get_by_role("button", name="Other").click()
        _entry(page, "^Organization default$").click()
        body.get_by_role("button", name="Organization default").wait_for()
        assert body.get_by_role("button", name="Unfiled").is_disabled()
        body.get_by_role("button", name="Pick…").click()
        _entry(page, "^SH010$").click()
        assert library[-1] == "proj_default"
        page.keyboard.press("Escape")
        body.wait_for(state="detached")
        assert not page.evaluate("() => app.canvas.read_only")  # no key reached ComfyUI's shortcuts
    finally:
        with comfy.http() as http:
            http.post(
                "/zerogen/settings",
                json={"project": None, "folder": None, "inputs_folder": "ComfyUI inputs"},
            )
        if host == "overlay":
            page.evaluate(
                "() => { app.extensionManager.dialog.showExtensionDialog = window.zgShow;"
                " document.querySelectorAll('.zg-overlay').forEach((o) => o.remove()); }"
            )


def test_organize_picks_a_folder_of_the_default_project(page: Any, library: list[str]) -> None:
    _clear(page)
    organize = _add(page, "ZeroGenOrganize", (80, 160))
    _press_button(page, organize, "Pick folder…", _menu(page))
    _entry(page, "^SH010/review$").click()
    assert _value(page, organize, "folder") == "SH010/review"
    assert library[-1] == ""  # the default project: the settings', else the organization's
    _clear(page)


def test_comfyui_s_settings_have_a_zerogen_section(page: Any, comfy: Comfy) -> None:
    def section() -> Any:
        page.evaluate("() => app.extensionManager.command.execute('Comfy.ShowSettingsDialog')")
        dialog = page.locator("[role=dialog]").filter(has_text="Keybinding")
        dialog.get_by_text("ZeroGen", exact=True).first.click()
        return dialog

    dialog = section()
    dialog.get_by_text("Signed in to Stub Studio (test)").wait_for()
    dialog.get_by_role("button", name="Open…").click()
    page.locator(".zg-form").wait_for()
    assert page.locator("[role=dialog]").filter(has_text="Keybinding").count() == 0
    page.keyboard.press("Escape")
    page.locator(".zg-form").wait_for(state="detached")
    dialog = section()
    dialog.get_by_role("button", name="Manage…").click()
    page.locator(".zg-body").get_by_text("ZeroGen docs").wait_for()
    page.keyboard.press("Escape")
    page.locator(".zg-body").wait_for(state="detached")
    with comfy.http() as http:
        stored = http.get("/api/settings").json()
    assert not [key for key in stored if key.startswith("ZeroGen")]


def test_the_page_threw_nothing(page: Any) -> None:
    errors = [e for e in page.zerogen_errors if "zerogen" in e.lower()]
    assert errors == []
    # No deprecated LiteGraph read (such as input.link) comes from the pack.
    warned = page.zerogen_deprecations
    ours = [w["message"] for w in warned if "zerogen-comfy-nodes" in w["stack"]]
    assert ours == []
