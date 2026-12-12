"""The redactor: provider keys in each family's real format, generated here and never real, go;
ordinary prompts, paths, hashes and IDs stay."""

from __future__ import annotations

import json
import string
import sys
import time
from pathlib import Path

import pytest

from tests.support import ALNUM, OPENAI_KEY, fake_key
from zerogen_comfy_nodes import credential_rules
from zerogen_comfy_nodes.engine import Progress
from zerogen_comfy_nodes.provenance import named_workflow
from zerogen_comfy_nodes.redaction import (
    REMOVED,
    is_secret_field_name,
    redact_text,
    redact_value,
    scanner,
)

HEX = "0123456789abcdef"
UPPER32 = string.ascii_uppercase + "234567"
URLSAFE = ALNUM + "_-"

KEYS = {
    "OpenAI project": fake_key("sk-proj-", 74, URLSAFE, "T3BlbkFJ" + fake_key("", 74, URLSAFE)),
    "OpenAI": OPENAI_KEY,
    "Anthropic": fake_key("sk-ant-api03-", 93, URLSAFE, "AA"),
    "fal": "-".join(fake_key("", n, HEX) for n in (8, 4, 4, 4, 12)) + ":" + fake_key("", 32, HEX),
    "Replicate": fake_key("r8_", 37),
    "Google": fake_key("AIza", 35, URLSAFE),
    "Hugging Face": fake_key("hf_", 34, string.ascii_letters),
    "AWS": fake_key("AKIA", 16, UPPER32),
    "GitHub": fake_key("ghp_", 36),
    "GitHub fine-grained": fake_key("github_pat_", 82, ALNUM + "_"),
    "Slack": f"xoxb-{fake_key('', 12, string.digits)}-{fake_key('', 13, string.digits)}-"
    + fake_key("", 24),
    "Stripe": fake_key("sk_live_", 24),
    "ZeroGen": fake_key("zg_live_", 40),
    "ZeroGen test": fake_key("zg_test_", 40),
    "JWT": "eyJhbGciOiJIUzI1NiJ9." + fake_key("eyJ", 40) + "." + fake_key("", 43, URLSAFE),
}

ORDINARY = [
    # Prompts from ComfyUI's own templates.
    "A wizard in a red robe, seen from behind holding two flames in his raised hands, turns "
    "around as the camera circles to a side profile, revealing he is an old man with a grey "
    "beard. As he turns, he brings his hands together, merging the two flames into one large "
    "ball of fire.",
    "A stylish vintage Porsche driving through a rainy neon city street at night, reflections "
    'shimmering across wet pavement, wide horizontal neon sign displaying "ComfyUI", glowing '
    'horizontal shop sign reading "Lens", cinematic atmosphere, moody retro lighting, analog '
    "film grain, 1980s movie still aesthetic",
    "Two rovers race past, leaving clear tracks. Base tower antenna flashes rapidly, modules "
    "flicker with light. Ship speeds toward giant planet, engine lights brilliant.",
    "[Verse 1]\nStatic in the air, I feel it in my bones\nEvery step I take\n\n[Chorus]\nShout",
    "masterpiece, best quality, (sky:1.2), sk-etch style, token of affection, secret garden",
    "a skeleton key on a desk, the password scrawled on a sticky note, cinematic, 35mm",
    "x" * 5000 + " fog " * 2000,
    # Paths, model files, hashes, IDs and settings.
    r"C:\ComfyUI\models\checkpoints\sdxl\juggernautXL_v9Rdphoto2Lightning.safetensors",
    "/home/user/ComfyUI/output/ComfyUI_00042_.png",
    "loras/flux/akiane-style_v2.safetensors",
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "d41d8cd98f00b204e9800998ecf8427e",
    "9fceb02d0ae598e95dc970b74767f19372d61af8",
    "59dddde1-2d83-4b6e-9c71-1e5cb2d823d6",
    "asset_01JE3Z7Q2K8M4N6P9R1T3V5X7Z",
    "https://example.com/models/flux.safetensors?download=true",
    "randomize",
    "dpmpp_2m_sde_gpu",
    "720x1280",
]


@pytest.mark.parametrize("family", KEYS)
def test_each_provider_family_s_key_is_removed_from_any_text(family: str) -> None:
    key = KEYS[family]
    assert redact_text(f"fog at dawn, {key} and more") == f"fog at dawn, {REMOVED} and more"
    assert redact_text(key) == REMOVED


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_values_stay(text: str) -> None:
    assert redact_text(text) == text


def test_shapes_around_a_secret_keep_the_text_around_it() -> None:
    url = "https://user:pw@files.example.com/a.png?token=abc123&size=2&X-Amz-Signature=f00d"
    assert redact_text(f"from {url}.") == "from https://files.example.com/a.png?size=2."
    assert redact_text("Authorization: Bearer abc.def") == REMOVED
    assert redact_text("call with Bearer abcdefghijklmnop") == f"call with Bearer {REMOVED}"
    assert redact_text("db postgres://me:pw@host/db") == f"db {REMOVED}"
    pem = "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBg\n-----END PRIVATE KEY-----"
    assert redact_text(f"key {pem} end") == f"key {REMOVED} end"
    assert redact_text('{"api_key": "abc"}') == '{"' + REMOVED + "}"


def test_a_value_s_name_gives_context_to_rules_that_need_it() -> None:
    secret = "-".join(fake_key("", n, HEX) for n in (8, 4, 4, 4, 12))
    assert redact_text(secret) == secret  # alone, it could be any UUID
    assert redact_text(secret, "heroku") == REMOVED
    assert redact_text(f"HEROKU_API_KEY={secret}") == f"HEROKU_API_KEY={REMOVED}"


@pytest.mark.parametrize(
    ("name", "secret"),
    [
        ("api_key", True),
        ("apiKey", True),
        ("X-API-Key", True),
        ("x_auth_token", True),
        ("session_cookie", True),
        ("OPENAI_API_KEY", True),
        ("password_hash", True),
        ("text", False),
        ("prompt", False),
        ("max_tokens", False),
        ("cookie_count", False),
        ("secret_name", False),
        ("key", False),
        ("seed", False),
    ],
)
def test_credential_names(name: str, secret: bool) -> None:
    assert is_secret_field_name(name) is secret


def test_a_key_under_an_innocent_name_goes_from_both_copies() -> None:
    key = KEYS["Anthropic"]
    saved = {
        "nodes": [
            {
                "id": 1,
                "type": "CLIPTextEncode",
                "widgets_values": [f"fog, {key}"],
                "widgets_values_named": {"text": f"fog, {key}"},
            }
        ]
    }
    scrubbed, left_out = named_workflow(saved)
    assert left_out is None
    (node,) = scrubbed["nodes"]
    assert node["widgets_values"] == [f"fog, {REMOVED}"]
    assert node["widgets_values_named"] == {"text": f"fog, {REMOVED}"}
    assert redact_value({"anything": {"deep": [key]}}) == {"anything": {"deep": [REMOVED]}}


def test_the_status_line_never_shows_a_key() -> None:
    said: list[str] = []
    Progress(said.append).end(f"ZeroGen: refused: {OPENAI_KEY} isn't valid")
    assert said == [f"ZeroGen: refused: {REMOVED} isn't valid"]


def test_a_big_workflow_is_checked_quickly() -> None:
    prompt = ORDINARY[0] + " " + ORDINARY[1]
    nodes = [
        {
            "id": i,
            "type": "CLIPTextEncode",
            "widgets_values": [prompt if i % 50 else f"{prompt} {OPENAI_KEY}"],
            "widgets_values_named": {"text": prompt if i % 50 else f"{prompt} {OPENAI_KEY}"},
            "title": f"Prompt {i}",
        }
        for i in range(1, 400)
    ]
    saved = {"nodes": nodes, "extra": {"ds": {"scale": 1, "offset": [0, 0]}}}
    assert len(json.dumps(saved)) > 250_000
    named_workflow(saved)  # compiles the rules once
    started = time.perf_counter()
    scrubbed, _ = named_workflow(saved)
    elapsed = time.perf_counter() - started
    assert OPENAI_KEY not in json.dumps(scrubbed)
    assert elapsed < 5, elapsed


def test_no_rule_backtracks_badly_on_its_worst_input() -> None:
    """Each rule's worst match attempt, from the generator's search, repeated to 4,000
    characters: a pattern that backtracks without bound would take minutes."""
    worst = json.loads(Path(__file__).with_name("credential_worst_cases.json").read_text())
    rules = scanner().rules
    assert {rule.id for rule in rules} == set(worst)
    started = time.perf_counter()
    for rule in rules:
        witness = worst[rule.id][1] or "a"
        rule.regex.search(witness * (4000 // len(witness) + 1))
    assert time.perf_counter() - started < 10


def test_the_generated_rules_keep_betterleaks_licence_and_compile() -> None:
    source = Path(credential_rules.__file__).read_text(encoding="utf-8")
    assert "Copyright (c) 2026 Zachary Rice" in source
    assert credential_rules.BETTERLEAKS_RELEASE["tag"] == "v1.9.0"
    assert len(scanner().rules) == len(credential_rules.RULES) == 393


@pytest.mark.skipif(sys.version_info < (3, 11), reason="the generator runs on Python 3.11+")
def test_the_generator_converts_re2_to_python() -> None:
    from scripts import generate_credential_rules as generator

    assert generator.rewrite(r"a(?i)b|c") == ("a(?i:b)|(?i:c)", "")
    assert generator.rewrite(r"(?i)x\z") == (r"x\Z", "i")
    assert generator.rewrite("[[:alpha:]_]") == ("[A-Za-z_]", "")
    converted = generator.convert(r"(?i)key=([a-z0-9]+)", caps=True)
    assert converted.source == "key=([a-z0-9]{1,1024})" and converted.flags == "i"
    assert generator.work_bound(converted.node)[0] < generator.MAX_ATTEMPT_WORK
    nested = generator.convert(r"(?:a|a){0,40}b", caps=True)
    assert generator.work_bound(nested.node)[0] > generator.MAX_ATTEMPT_WORK
