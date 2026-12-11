from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from zerogen_comfy_nodes.credentials import CredentialStore
from zerogen_comfy_nodes.settings import DEFAULTS, InvalidSettings, SettingsStore, apply


def test_the_defaults_are_the_design_s_recommendations() -> None:
    assert DEFAULTS.cap_usd == {"image": 2.0, "video": 10.0}
    assert DEFAULTS.cap_micro_usd("image") == 2_000_000
    assert DEFAULTS.cap_micro_usd("video") == 10_000_000
    assert DEFAULTS.on_cancel == "cancel"
    assert DEFAULTS.project is None and DEFAULTS.folder is None


def test_changes_are_checked() -> None:
    changed = apply(DEFAULTS, {"cap_usd": {"image": 0.5}, "on_cancel": "finish"})
    assert changed.cap_usd == {"image": 0.5, "video": 10.0}
    assert changed.on_cancel == "finish"
    assert DEFAULTS.cap_usd["image"] == 2.0  # the defaults never change


@pytest.mark.parametrize(
    ("changes", "param"),
    [
        ({"cap_usd": {"image": 0}}, "cap_usd.image"),
        ({"cap_usd": {"image": -1}}, "cap_usd.image"),
        ({"cap_usd": {"image": 0.0000001}}, "cap_usd.image"),  # $0 to the micro-dollar
        ({"cap_usd": {"image": float("nan")}}, "cap_usd.image"),
        ({"cap_usd": {"image": True}}, "cap_usd.image"),
        ({"cap_usd": {"image": "2"}}, "cap_usd.image"),
        ({"cap_usd": {"image": 5000}}, "cap_usd.image"),
        ({"cap_usd": {"speech": 1}}, "cap_usd.speech"),
        ({"cap_usd": 3}, "cap_usd"),
        ({"on_cancel": "ignore"}, "on_cancel"),
        ({"project": ""}, "project"),
        ({"folder": "fold_1"}, "folder"),
        ({"colour": "blue"}, "colour"),
    ],
)
def test_bad_changes_are_refused(changes: dict, param: str) -> None:
    with pytest.raises(InvalidSettings) as refused:
        apply(DEFAULTS, changes)
    assert refused.value.param == param


def test_a_destination_for_headless_use() -> None:
    changed = apply(DEFAULTS, {"project": " proj_1 ", "folder": "fold_1"})
    assert (changed.project, changed.folder) == ("proj_1", "fold_1")
    with pytest.raises(InvalidSettings):
        apply(changed, {"project": None})
    cleared = apply(changed, {"project": None, "folder": None})
    assert (cleared.project, cleared.folder) == (None, None)


def test_settings_are_kept_per_user(credentials: CredentialStore) -> None:
    store = SettingsStore(credentials)
    store.update("alice_1", {"cap_usd": {"video": 3}})
    assert store.load("alice_1").cap_usd["video"] == 3
    assert store.load("bob_2") == DEFAULTS


def test_a_bad_stored_value_falls_back_to_its_default(credentials: CredentialStore) -> None:
    path = credentials.folder("default") / "settings.json"
    path.write_text(json.dumps({"cap_usd": {"image": -5}, "on_cancel": "finish"}), "utf-8")
    loaded = SettingsStore(credentials).load("default")
    assert loaded.cap_usd == DEFAULTS.cap_usd
    assert loaded.on_cancel == "finish"
    path.write_text("not json", "utf-8")
    assert SettingsStore(credentials).load("default") == DEFAULTS


def test_a_destination_loads_whatever_order_the_file_holds(credentials: CredentialStore) -> None:
    path = credentials.folder("default") / "settings.json"
    path.write_text(json.dumps({"folder": "fold_1", "project": "proj_1"}), "utf-8")
    loaded = SettingsStore(credentials).load("default")
    assert (loaded.project, loaded.folder) == ("proj_1", "fold_1")


def test_saves_at_once_each_keep_their_change(credentials: CredentialStore) -> None:
    store = SettingsStore(credentials)
    changes = [{"cap_usd": {"image": i}} if i % 2 else {"on_cancel": "finish"} for i in range(9)]
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda change: store.update("default", change), changes))
    loaded = store.load("default")
    assert loaded.on_cancel == "finish" and loaded.cap_usd["image"] != DEFAULTS.cap_usd["image"]


def test_inputs_are_filed_into_a_folder_path_or_nowhere() -> None:
    assert DEFAULTS.inputs_folder == "ComfyUI inputs"
    assert apply(DEFAULTS, {"inputs_folder": " SH010 / inputs "}).inputs_folder == "SH010/inputs"
    assert apply(DEFAULTS, {"inputs_folder": None}).inputs_folder is None
    assert apply(DEFAULTS, {"inputs_folder": "  "}).inputs_folder is None
    for bad in ("a//b", "/a", 3, "x" * 201):
        with pytest.raises(InvalidSettings) as refused:
            apply(DEFAULTS, {"inputs_folder": bad})
        assert refused.value.param == "inputs_folder"


def test_a_stored_choice_of_no_inputs_folder_is_kept(credentials: CredentialStore) -> None:
    store = SettingsStore(credentials)
    store.update("default", {"inputs_folder": None})
    assert store.load("default").inputs_folder is None
