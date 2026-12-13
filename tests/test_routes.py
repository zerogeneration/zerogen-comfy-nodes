"""The account routes over HTTP, on a plain aiohttp app standing in for ComfyUI's server."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from tests.support import TEST_KEY
from zerogen_comfy_nodes.account import Account
from zerogen_comfy_nodes.credentials import UnknownUser
from zerogen_comfy_nodes.library import LibraryPickers
from zerogen_comfy_nodes.models import ModelCatalog
from zerogen_comfy_nodes.quotes import QuoteBook
from zerogen_comfy_nodes.routes import RouteContext, add_routes
from zerogen_comfy_nodes.run_node import RunValues
from zerogen_comfy_nodes.settings import SettingsStore
from zerogen_comfy_nodes.stub import StubApi

Scenario = Callable[[TestClient], Awaitable[None]]


def request_user(request: web.Request) -> str:
    user = request.headers.get("comfy-user", "default")
    if user == "nobody":
        raise UnknownUser("ComfyUI doesn't know that user.")
    return user


def serve(account: Account, scenario: Scenario) -> None:
    async def main() -> None:
        routes = web.RouteTableDef()
        models = ModelCatalog(account.factory)
        context = RouteContext(
            account=account,
            settings=SettingsStore(account.credentials),
            models=models,
            quotes=QuoteBook(account.factory, models),
            library=LibraryPickers(account.factory),
            request_user=request_user,
            warnings=lambda request: ["a warning"],
        )
        account.on_change += [context.models.forget, context.quotes.forget, context.library.forget]
        add_routes(routes, context)
        app = web.Application()
        app.add_routes(routes)
        async with TestClient(TestServer(app)) as client:
            await scenario(client)

    asyncio.run(main())


async def body(response: Any) -> dict[str, Any]:
    return json.loads(await response.text())


def test_sign_in_round_trip(account: Account, stub: StubApi) -> None:
    async def scenario(client: TestClient) -> None:
        assert (await body(await client.get("/zerogen/account")))["signed_in"] is False
        started = await body(await client.post("/zerogen/signin/start", json={"test": True}))
        assert started["mode"] == "test"
        deadline = time.time() + 10
        while True:
            status = await body(
                await client.get("/zerogen/signin/status", params={"id": started["id"]})
            )
            if status["state"] != "pending" or time.time() > deadline:
                break
            await asyncio.sleep(0.02)
        assert status["state"] == "signed_in"
        account_ = await body(await client.get("/zerogen/account", params={"fresh": "1"}))
        assert account_["signed_in"] and account_["mode"] == "test"
        signed_out = await body(await client.post("/zerogen/signout", json={}))
        assert signed_out["signed_in"] is False

    serve(account, scenario)


def test_a_key_is_never_sent_back(account: Account) -> None:
    async def scenario(client: TestClient) -> None:
        response = await client.post("/zerogen/key", json={"api_key": TEST_KEY})
        assert response.status == 200
        assert TEST_KEY not in await response.text()
        assert TEST_KEY not in await (await client.get("/zerogen/account")).text()

    serve(account, scenario)


def test_users_are_kept_apart(account: Account) -> None:
    async def scenario(client: TestClient) -> None:
        await client.post(
            "/zerogen/key", json={"api_key": TEST_KEY}, headers={"comfy-user": "alice_1"}
        )
        alice = await body(await client.get("/zerogen/account", headers={"comfy-user": "alice_1"}))
        bob = await body(await client.get("/zerogen/account", headers={"comfy-user": "bob_2"}))
        assert alice["signed_in"] and not bob["signed_in"]

    serve(account, scenario)


def test_refusals_are_json(account: Account) -> None:
    async def scenario(client: TestClient) -> None:
        unknown = await client.get("/zerogen/account", headers={"comfy-user": "nobody"})
        assert unknown.status == 403
        assert (await body(unknown))["error"]["code"] == "unknown_user"
        bad = await client.post("/zerogen/key", json={"api_key": "nope"})
        assert bad.status == 400 and (await body(bad))["error"]["code"] == "invalid_key"
        missing = await client.get("/zerogen/signin/status", params={"id": "nope"})
        assert missing.status == 404
        not_json = await client.post("/zerogen/key", data="{")
        assert not_json.status == 400

    serve(account, scenario)


def test_the_account_carries_the_exposure_warnings(account: Account) -> None:
    async def scenario(client: TestClient) -> None:
        assert (await body(await client.get("/zerogen/account")))["warnings"] == ["a warning"]
        # Every route the dialog redraws from carries them.
        saved = await body(await client.post("/zerogen/key", json={"api_key": TEST_KEY}))
        assert saved["warnings"] == ["a warning"]
        signed_out = await body(await client.post("/zerogen/signout", json={}))
        assert signed_out["warnings"] == ["a warning"]

    serve(account, scenario)


def test_settings_round_trip(account: Account) -> None:
    async def scenario(client: TestClient) -> None:
        first = await body(await client.get("/zerogen/settings"))
        assert first["settings"] == first["defaults"]
        assert "cap_usd" not in first["defaults"]
        changed = await body(await client.post("/zerogen/settings", json={"on_cancel": "finish"}))
        assert changed["settings"]["on_cancel"] == "finish"
        refused = await client.post("/zerogen/settings", json={"on_cancel": "explode"})
        assert refused.status == 400
        assert (await body(refused))["error"]["param"] == "on_cancel"
        other = await body(await client.get("/zerogen/settings", headers={"comfy-user": "bob_2"}))
        assert other["settings"]["on_cancel"] == "cancel"

    serve(account, scenario)


def test_the_model_picker_reads_the_user_s_catalog(account: Account) -> None:
    async def scenario(client: TestClient) -> None:
        refused = await client.get("/zerogen/models?capability=image")
        assert refused.status == 401
        assert (await body(refused))["error"]["code"] == "not_signed_in"
        await client.post("/zerogen/key", json={"api_key": TEST_KEY})
        listed = await body(await client.get("/zerogen/models?capability=video"))
        assert [m["id"] for m in listed["models"]] == [
            "stub/motion-1/text-to-video",
            "stub/motion-1/image-to-video",
        ]
        bad = await client.get("/zerogen/models?capability=music")
        assert bad.status == 400
        assert (await body(bad))["error"]["code"] == "invalid_capability"

    serve(account, scenario)


LIVE_KEY = "zg_live_" + "q" * 24


def test_the_model_route_says_where_each_widget_goes(account: Account) -> None:
    async def scenario(client: TestClient) -> None:
        await client.post("/zerogen/key", json={"api_key": LIVE_KEY})
        still = await body(await client.get("/zerogen/model?id=stub/still-1/generate"))
        assert still["capability"] == "image"
        assert still["fields"]["aspect_ratio"]["path"] == "parameters.aspect_ratio"
        assert still["fields"]["duration_seconds"] is None
        older = await body(await client.get("/zerogen/model?id=stub/still-0/generate"))
        assert older["fields"]["aspect_ratio"] is None and older["fields"]["resolution"] is None
        assert older["fields"]["size"]["options"] == ["auto", "1024x1024", "1424x800", "800x1424"]
        assert still["fields"]["size"] is None
        video = await body(await client.get("/zerogen/model?id=stub/motion-1/text-to-video"))
        assert video["fields"]["duration_seconds"]["path"] == "output.durationSeconds"
        bad = await client.get("/zerogen/model?id=nope")
        assert bad.status == 400 and (await body(bad))["error"]["param"] == "id"
        missing = await client.get("/zerogen/model?id=stub/none-1/generate")
        assert missing.status == 502

    serve(account, scenario)


def test_a_quote_leaves_out_what_the_model_doesn_t_take(account: Account) -> None:
    async def scenario(client: TestClient) -> None:
        await client.post("/zerogen/key", json={"api_key": LIVE_KEY})
        image = {"capability": "image", "model_id": "stub/still-0/generate", "prompt": "a"}
        quoted = await client.post("/zerogen/quote", json={**image, "aspect_ratio": "16:9"})
        assert quoted.status == 200 and (await body(quoted))["text"] == "Quote $0.04"

    serve(account, scenario)


def test_the_quote_line(account: Account, stub: StubApi) -> None:
    async def scenario(client: TestClient) -> None:
        image = {"capability": "image", "model_id": "stub/still-1/generate", "prompt": "a"}
        refused = await client.post("/zerogen/quote", json=image)
        assert (await body(refused))["error"]["code"] == "not_signed_in"
        await client.post("/zerogen/key", json={"api_key": LIVE_KEY})
        quoted = await body(await client.post("/zerogen/quote", json={**image, "count": 2}))
        assert quoted["text"] == "Quote $0.08" and "over_cap" not in quoted  # no pack cap
        again = await body(await client.post("/zerogen/quote", json={**image, "count": 2}))
        assert again == quoted
        assert stub.calls.count(("POST", "/v1/runs/quote")) == 1  # the same request, cached
        local = await body(await client.post("/zerogen/quote", json={**image, "pending": "upload"}))
        assert local["text"] == "From $0.04" and local["partial"] is True
        edit = {**image, "model_id": "stub/still-1/edit", "pending": "upload"}
        assert (await body(await client.post("/zerogen/quote", json=edit)))["text"] == (
            "Priced when run: its inputs aren't uploaded yet"
        )
        # Another node's assets: priced by ID once known, else said to wait for that node.
        waiting = {**edit, "pending": "run"}
        assert (await body(await client.post("/zerogen/quote", json=waiting)))["text"] == (
            "Priced when run: an input node hasn't run yet"
        )
        known = {**edit, "pending": None, "inputs": {"source": ["asset_made"]}}
        priced = await body(await client.post("/zerogen/quote", json=known))
        assert priced["text"] == "Quote $0.04" and priced["partial"] is False  # edit needs one
        for wrong in ({"source": "asset_made"}, {"source": ["no spaces"]}, ["asset_made"]):
            bad = await client.post("/zerogen/quote", json={**edit, "inputs": wrong})
            assert bad.status == 400 and (await body(bad))["error"]["code"] == "invalid_request"
        bad = await client.post("/zerogen/quote", json={**image, "aspect_ratio": "2:1"})
        assert bad.status == 400  # refused by the node, from the model's schema
        assert (await body(bad))["error"]["param"] == "aspect_ratio"
        unknown = {**image, "settings": '{"output": {"format": "tiff"}}'}
        refused = await client.post("/zerogen/quote", json=unknown)
        assert refused.status == 502  # a field the node doesn't own: the API's own refusal
        assert (await body(refused))["error"]["code"] == "validation_failed"
        bad = await client.post("/zerogen/quote", json={**image, "settings": "{"})
        assert bad.status == 400 and (await body(bad))["error"]["code"] == "invalid_request"
        bad = await client.post("/zerogen/quote", json={**image, "capability": "speech"})
        assert (await body(bad))["error"]["code"] == "invalid_capability"

    serve(account, scenario)


def test_a_video_quote_prices_the_duration(account: Account) -> None:
    async def scenario(client: TestClient) -> None:
        await client.post("/zerogen/key", json={"api_key": LIVE_KEY})
        video = {"capability": "video", "model_id": "stub/motion-1/text-to-video", "prompt": "a"}
        quoted = await body(await client.post("/zerogen/quote", json=video))
        assert quoted["text"] == "Quote $0.50"
        longer = await body(
            await client.post("/zerogen/quote", json={**video, "duration_seconds": 8})
        )
        assert longer["text"] == "Quote $0.80"
        bad = await client.post("/zerogen/quote", json={**video, "duration_seconds": 500})
        assert bad.status == 400 and "duration_seconds" in (await body(bad))["error"]["message"]

    serve(account, scenario)


def test_a_video_quote_prices_a_start_frame_by_its_asset(account: Account) -> None:
    async def scenario(client: TestClient) -> None:
        await client.post("/zerogen/key", json={"api_key": LIVE_KEY})
        video = {"capability": "video", "model_id": "stub/motion-1/image-to-video", "prompt": "a"}
        waiting = await client.post("/zerogen/quote", json={**video, "pending": "run"})
        assert (await body(waiting))["text"] == "Priced when run: an input node hasn't run yet"
        known = {**video, "inputs": {"start_frame": ["asset_frame"]}}
        assert (await body(await client.post("/zerogen/quote", json=known)))["text"].startswith(
            "Quote $"
        )
        wrong = {**video, "inputs": {"source": ["asset_frame"]}}
        refused = await client.post("/zerogen/quote", json=wrong)
        assert refused.status == 400 and (await body(refused))["error"]["param"] == "inputs.source"

    serve(account, scenario)


def test_a_test_credential_quotes_nothing_charged(account: Account) -> None:
    async def scenario(client: TestClient) -> None:
        await client.post("/zerogen/key", json={"api_key": TEST_KEY})
        image = {"capability": "image", "model_id": "stub/still-1/generate", "prompt": "a"}
        quoted = await body(await client.post("/zerogen/quote", json=image))
        assert quoted["text"] == "Test: no charge"

    serve(account, scenario)


def test_the_project_and_folder_pickers(account: Account, stub: StubApi) -> None:
    async def scenario(client: TestClient) -> None:
        refused = await client.get("/zerogen/projects")
        assert refused.status == 401 and (await body(refused))["error"]["code"] == "not_signed_in"
        await client.post("/zerogen/key", json={"api_key": LIVE_KEY})
        projects = (await body(await client.get("/zerogen/projects")))["projects"]
        assert [p["id"] for p in projects] == ["proj_default", "proj_other"]
        async with account.factory.session("default") as zerogen:
            await zerogen.folders.ensure_path("proj_other", "SH010/anim")
        blank = await body(await client.get("/zerogen/folders?project="))
        assert blank["project"]["id"] == "proj_default" and blank["folders"] == []
        # A blank project is the settings' default, as on a node.
        await client.post("/zerogen/settings", json={"project": "proj_other"})
        blank = await body(await client.get("/zerogen/folders"))
        assert [f["path"] for f in blank["folders"]] == ["SH010", "SH010/anim"]
        named = await body(await client.get("/zerogen/folders?project=proj_default"))
        assert named["project"]["name"] == "Default"
        missing = await client.get("/zerogen/folders?project=proj_nope")
        assert missing.status == 502 and (await body(missing))["error"]["code"] == "not_found"

    serve(account, scenario)


def test_a_quote_read_with_a_credential_since_replaced_isn_t_kept(
    account: Account, stub: StubApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    quotes = QuoteBook(account.factory, ModelCatalog(account.factory))
    session = account.factory.session
    values = RunValues("stub/still-1/generate", "a lighthouse")

    async def scenario() -> None:
        await account.store_key("default", TEST_KEY)
        gate = asyncio.Event()

        @contextlib.asynccontextmanager
        async def slow(user: str | None, **options: Any) -> AsyncIterator[Any]:
            async with session(user, **options) as client:
                yield client
            await gate.wait()  # the quote was read with the test key; it lands after the switch

        await quotes.models.detail("default", values.model_id)  # read before, as a node does
        monkeypatch.setattr(account.factory, "session", slow)
        old = asyncio.ensure_future(quotes.quote("default", "image", values))
        await asyncio.sleep(0.05)
        monkeypatch.setattr(account.factory, "session", session)
        await account.store_key("default", LIVE_KEY)
        quotes.forget("default")  # as Account.on_change does
        gate.set()
        assert (await old)["text"] == "Test: no charge"
        fresh = await quotes.quote("default", "image", values)
        assert fresh["text"] == "Quote $0.04"

    asyncio.run(scenario())


def test_the_asset_picker(account: Account, stub: StubApi) -> None:
    async def scenario(client: TestClient) -> None:
        await client.post("/zerogen/key", json={"api_key": LIVE_KEY})
        for number in range(60):
            stub.add_asset(f"plate_{number:04d}.png", favorite=number == 7)
        clip = stub.add_asset("hero clip.mp4", "video/mp4", labels=("lab_approved",))
        stub.add_asset("chair.glb", "model/gltf-binary", data=b"glTF")  # not loadable
        first = await body(await client.get("/zerogen/assets"))
        assert len(first["assets"]) == 49 and first["next_cursor"] == "50"
        preview = first["assets"][0].pop("preview")
        assert first["assets"][0] == {
            "id": clip,
            "name": "hero clip.mp4",
            "type": "video",
            "project_id": "proj_default",
            "favorite": False,
            "labels": ["approved"],
            "created_at": "2026-12-01T00:00:00+00:00",
        }
        assert set(preview) == {"image_96_url", "image_512_url", "video_url", "expires_at"}
        assert preview["video_url"] and preview["expires_at"]
        rest = await body(await client.get("/zerogen/assets?cursor=50"))
        assert len(rest["assets"]) == 12 and rest["next_cursor"] is None
        found = await body(await client.get("/zerogen/assets?q=plate%200007&type=image"))
        assert [a["name"] for a in found["assets"]] == ["plate_0007.png"]
        found = await body(await client.get("/zerogen/assets?favorite=1&q=p"))  # q too short
        assert [a["name"] for a in found["assets"]] == ["plate_0007.png"]
        other = await body(await client.get("/zerogen/assets?project=proj_other"))
        assert other == {"assets": [], "next_cursor": None}
        refused = await client.get("/zerogen/assets?type=model3d")
        assert refused.status == 400
        named = await body(await client.get(f"/zerogen/asset?id={clip}"))
        assert named["name"] == "hero clip.mp4"
        assert (await client.get("/zerogen/asset?id=../x")).status == 400
        labels = await body(await client.get("/zerogen/labels"))
        assert labels == {"labels": ["approved", "needs-review"]}  # this organization's

    serve(account, scenario)


def test_the_asset_picker_s_previews_come_through_the_pack(
    account: Account, stub: StubApi, caplog: pytest.LogCaptureFixture
) -> None:
    async def scenario(client: TestClient) -> None:
        await client.post("/zerogen/key", json={"api_key": LIVE_KEY})
        stub.add_asset("voice.mp3", "audio/mpeg", data=b"ID3")
        stub.add_asset("draft.png", previewed=False)
        stub.add_asset("clip.mp4", "video/mp4")
        stub.add_asset("still.png")
        page = await client.get("/zerogen/assets")
        assert "signature" not in await page.text()  # no signed URL reaches the browser
        listed = (await body(page))["assets"]
        by_name = {a["name"]: a["preview"] for a in listed}
        assert by_name["voice.mp3"] is None and by_name["draft.png"] is None
        still, clip = by_name["still.png"], by_name["clip.mp4"]
        assert still["video_url"] is None and clip["video_url"]
        assert still["image_512_url"].startswith("/zerogen/preview/")
        with caplog.at_level(logging.INFO, logger="httpx"):
            image = await client.get(still["image_512_url"])
        assert image.status == 200 and image.content_type == "image/png"
        assert "no-store" in image.headers["Cache-Control"]
        logged = [r.getMessage() for r in caplog.records if r.name == "httpx"]
        assert logged and not any("signature" in line for line in logged)
        assert (await client.get(still["image_96_url"])).status == 200
        video = await client.get(clip["video_url"])
        assert video.status == 200 and video.content_type == "video/mp4"
        # Only the user whose search listed it, and only what was listed.
        bob = {"comfy-user": "bob_2"}
        assert (await client.get(still["image_512_url"], headers=bob)).status == 404
        assert (await client.get("/zerogen/preview/made-up")).status == 404
        # A preview stops loading once it expires; reading the asset again gives a fresh one.
        stub.preview_seconds = -1
        expired = (await body(await client.get("/zerogen/assets?q=still")))["assets"][0]
        assert (await client.get(expired["preview"]["image_512_url"])).status == 404
        stub.preview_seconds = 300
        fresh = (await body(await client.get("/zerogen/assets?q=still")))["assets"][0]
        assert (await client.get(fresh["preview"]["image_512_url"])).status == 200
        named = await body(await client.get("/zerogen/asset?id=" + listed[0]["id"]))
        assert "preview" not in named  # only the picker's grid gets previews
        # Signing out ends them.
        await client.post("/zerogen/signout", json={})
        assert (await client.get(fresh["preview"]["image_512_url"])).status == 404

    serve(account, scenario)
