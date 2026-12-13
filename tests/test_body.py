from __future__ import annotations

import pytest

from zerogen_comfy_nodes.body import (
    InvalidRequest,
    build,
    check_choice,
    check_number,
    parse_settings,
    request_key,
)


def test_a_body_from_widgets_and_settings() -> None:
    settings = parse_settings('{"parameters": {"guidance": 4}, "output": {"quality": "high"}}')
    body = build(
        model=" stub/still-1/edit ",
        prompt="a lighthouse at dusk",
        inputs=[("source", "asset_1"), ("reference", "asset_2")],
        fields={"output": {"aspectRatio": "16:9"}, "parameters": {"resolution": "2K"}},
        settings=settings,
        seed=7,
        project_id="proj_1",
    )
    assert body == {
        "model": "stub/still-1/edit",
        "prompt": "a lighthouse at dusk",
        "inputs": [
            {"role": "source", "assetId": "asset_1"},
            {"role": "reference", "assetId": "asset_2"},
        ],
        "output": {"quality": "high", "aspectRatio": "16:9"},
        "parameters": {"guidance": 4, "resolution": "2K"},
        "seed": 7,
        "projectId": "proj_1",
    }
    assert "maxCostMicroUsd" not in body  # the pack sets no cost cap


def test_a_setting_in_two_places_is_refused() -> None:
    with pytest.raises(InvalidRequest) as refused:
        build(
            model="stub/still-1/generate",
            fields={"output": {"aspectRatio": "1:1"}},
            settings=parse_settings('{"output": {"aspectRatio": "16:9"}}'),
        )
    assert refused.value.param == "settings.output.aspectRatio"
    with pytest.raises(InvalidRequest) as refused:
        build(
            model="stub/still-1/generate",
            fields={"parameters": {"aspect_ratio": "1:1"}},
            settings=parse_settings('{"parameters": {"aspect_ratio": "16:9"}}'),
        )
    assert refused.value.param == "settings.parameters.aspect_ratio"


@pytest.mark.parametrize(
    ("text", "param"),
    [
        ("{", "settings"),
        ("[1, 2]", "settings"),
        ('{"model": "x/y/z"}', "settings.model"),
        ('{"maxCostMicroUsd": 1}', "settings.maxCostMicroUsd"),
        ('{"test": {}}', "settings.test"),
        ('{"parameters": 3}', "settings.parameters"),
    ],
)
def test_bad_settings_are_refused(text: str, param: str) -> None:
    with pytest.raises(InvalidRequest) as refused:
        parse_settings(text)
    assert refused.value.param == param


def test_empty_settings_are_nothing() -> None:
    assert parse_settings("") == {} and parse_settings("  ") == {} and parse_settings(None) == {}


def test_a_bad_model_id_is_refused() -> None:
    with pytest.raises(InvalidRequest) as refused:
        build(model="not a model")
    assert refused.value.param == "model_id"


def test_wired_values_are_checked() -> None:
    assert check_number("duration", 5, minimum=1, maximum=20, integer=True) == 5
    for value in (99, 0, 2.5, True, "5", float("nan")):
        with pytest.raises(InvalidRequest):
            check_number("duration", value, minimum=1, maximum=20, integer=True)
    assert check_choice("resolution", "720p", ["480p", "720p"]) == "720p"
    with pytest.raises(InvalidRequest):
        check_choice("resolution", "4k", ["480p", "720p"])


def test_the_key_ignores_order_but_not_the_take() -> None:
    body = {"model": "stub/still-1/generate", "prompt": "a", "output": {"count": 1}}
    same = {"output": {"count": 1}, "prompt": "a", "model": "stub/still-1/generate"}
    assert request_key(body, 1) == request_key(same, 1)
    assert request_key(body, 1) != request_key(body, 2)
    assert request_key(body, 1) != request_key({**body, "prompt": "b"}, 1)
