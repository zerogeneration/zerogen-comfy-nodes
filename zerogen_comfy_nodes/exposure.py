"""Whether people other than this machine's user can reach ComfyUI, and so the pack.

ComfyUI's server has no authentication: anyone who reaches it can queue prompts that spend
through a signed-in user's credential, and call the pack's routes. ComfyUI refuses cross-site
requests only while it's reached on a loopback address. The pack can't close that exposure, so it
warns in the account dialog (design section 6; probe check 11).
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit


def is_loopback(host: str | None) -> bool:
    if not host:
        return False
    host = host.strip().strip("[]")
    if host.lower() == "localhost" or host.lower().endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def server_warnings(listen: str | None, cors_origin: str | None) -> list[str]:
    """Warnings from how ComfyUI was started: `--listen` and `--enable-cors-header`."""
    warnings = []
    addresses = [a for a in (listen or "127.0.0.1").split(",") if a.strip()]
    exposed = [a.strip() for a in addresses if not is_loopback(a)]
    if exposed:
        warnings.append(
            f"ComfyUI listens on {', '.join(exposed)}, beyond this machine. Anyone who can reach "
            "it can run ZeroGen models on your account."
        )
    if cors_origin:
        warnings.append(
            f"ComfyUI allows cross-site requests from {cors_origin}, so web pages can call it, "
            "and run ZeroGen models on your account."
        )
    return warnings


def request_warnings(host: str | None, remote: str | None) -> list[str]:
    """A warning when this request came from, or was addressed to, beyond this machine. `host`
    is the request's Host header, `remote` the peer's address."""
    try:
        name = urlsplit(f"//{host}").hostname if host else None
    except ValueError:
        name = None
    if is_loopback(remote) and is_loopback(name):
        return []
    return [
        "You're reaching ComfyUI over the network. ComfyUI has no sign-in of its own, so anyone "
        "who can reach it can run ZeroGen models on your account."
    ]
