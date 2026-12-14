# ZeroGen Nodes

ComfyUI custom nodes for [ZeroGen](https://zerogen.com): run ZeroGen models
from a ComfyUI graph, load assets from your organization's shared Library, and
save results back to it. Built on the [`zerogen`](https://pypi.org/project/zerogen/)
Python SDK.

**Status:** in development; nothing is released yet. The design and its open
decisions are in [docs/design.md](docs/design.md); read its 2026-12-01
revision first.

## Signing in

Open **ZeroGen: Account** from ComfyUI's command palette, the Extensions menu
or the ZeroGen button. Sign in with ZeroGen through a browser on any device,
or paste an API key. Test mode runs on placeholder media and charges nothing.

Credentials stay on the ComfyUI server, in `user/__zerogen/<comfy user>/`,
which ComfyUI never serves over HTTP. They're never in a widget, a workflow or
an image. `ZEROGEN_API_KEY` in ComfyUI's environment comes first, for every
user; use it for headless and scripted setups.

On a shared or headless ComfyUI, an API key in `ZEROGEN_API_KEY` may suit
better than a sign-in. Anyone who can reach that ComfyUI acts as its
signed-in person, in every organization the sign-in picked, while a key
reaches one organization. Keys belong to a person today, since ZeroGen has no
service accounts yet.

In `--multi-user` mode each ComfyUI user has their own credential. ComfyUI's
`comfy-user` header isn't authentication, so that attributes work among
trusted artists; it doesn't keep them apart. Scripts that queue prompts send
`comfy-user` with `POST /prompt`.

`ZEROGEN_BASE_URL` chooses the API address; production is the default.

## Development

```sh
python -m pip install -r requirements.txt pytest ruff aiohttp
python -m pytest
ruff check . && ruff format --check .
```

Tests make no network calls: they use the stub in
`zerogen_comfy_nodes/stub.py`, an offline stand-in for `/v1` and its sign-in
server that the real SDK talks to. Start ComfyUI with
`ZEROGEN_COMFY_BACKEND=stub` to try the pack on it.

`tests/comfyui` runs the pack inside a real ComfyUI. Set `COMFYUI_DIR` to a
ComfyUI checkout whose requirements are installed in the same Python. CI runs
it on the oldest ComfyUI the pack supports (`requires-comfyui` in
`pyproject.toml`) and on the latest release.
