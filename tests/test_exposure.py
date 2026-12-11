from __future__ import annotations

import pytest

from zerogen_comfy_nodes.exposure import is_loopback, request_warnings, server_warnings


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.2", "::1", "[::1]", "localhost"])
def test_loopback(host: str) -> None:
    assert is_loopback(host)


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.20", "comfy.studio.lan", "", None])
def test_not_loopback(host: str | None) -> None:
    assert not is_loopback(host)


def test_the_default_listen_address_is_quiet() -> None:
    assert server_warnings("127.0.0.1", None) == []
    assert server_warnings(None, None) == []


def test_listening_beyond_this_machine_warns() -> None:
    # `--listen` with no address means every interface.
    (warning,) = server_warnings("0.0.0.0,::", None)
    assert "0.0.0.0, ::" in warning
    (warning,) = server_warnings("127.0.0.1,10.0.0.5", None)
    assert "10.0.0.5" in warning and "127.0.0.1" not in warning


def test_cross_site_requests_warn() -> None:
    (warning,) = server_warnings("127.0.0.1", "*")
    assert "cross-site" in warning


@pytest.mark.parametrize(
    ("host", "remote", "warns"),
    [
        ("127.0.0.1:8188", "127.0.0.1", False),
        ("localhost:8188", "::1", False),
        ("[::1]:8188", "::1", False),
        ("192.168.1.20:8188", "192.168.1.31", True),
        ("192.168.1.20:8188", "127.0.0.1", True),  # a proxy on this machine
        ("127.0.0.1:8188", "10.0.0.7", True),
        (None, None, True),
    ],
)
def test_a_request_from_the_network_warns(
    host: str | None, remote: str | None, warns: bool
) -> None:
    assert bool(request_warnings(host, remote)) is warns
