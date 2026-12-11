from __future__ import annotations

from zerogen_comfy_nodes import apps


def test_each_address_has_a_live_and_a_test_app() -> None:
    assert apps.client_id(apps.PRODUCTION, "live") == "client_01M9HXZHXMGB1KCXS63AJNM48N"
    assert apps.client_id(apps.PRODUCTION, "test") == "client_01M9HXZJ32C2X0ACKMTCDRX2XZ"
    assert apps.client_id(apps.STAGING, "live") == "client_01M9H2R9E1VSVGSDGTRBBBWPHW"
    assert apps.client_id(apps.STAGING, "test") == "client_01M9H2R9HZ60V78HNRXRCVZJVW"


def test_a_trailing_slash_names_the_same_address() -> None:
    assert apps.client_id(apps.STAGING + "/", "test") == apps.client_id(apps.STAGING, "test")


def test_other_addresses_have_no_app() -> None:
    assert apps.client_id("http://localhost:3000/v1", "live") is None


def test_scopes_are_nothing_destructive() -> None:
    assert not [s for s in apps.SCOPES if "delete" in s]
