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

ComfyUI has no sign-in of its own, so anyone who can reach it can run models on
your account. The account dialog warns when ComfyUI listens beyond this
machine, allows cross-site requests, or is reached over the network.

## Picking a model

Run nodes take a model ID, such as `openai/gpt-image-2/generate`. **Pick
model…** on the node searches the models your organization can run; you can
also type or wire an ID. A workflow keeps its model ID even where the
organization can't run that model; the node then fails when it runs and says
so. The list is cached for ten minutes; **Refresh** in the picker reads it
again.

## ZeroGen Image

Runs a ZeroGen image model and returns its images. The outputs also land in
your ZeroGen Library, in the node's project and folder (blank uses your
settings).

- **Inputs by role.** `source`, `reference` and `mask` each take local media,
  which the node uploads into the run's project (filed under your inputs
  folder), or ZeroGen assets from another ZeroGen node. Each frame of an
  `IMAGE` batch is one input.
- **Common settings.** `aspect_ratio`, `resolution` and `count` can be typed
  or wired; `auto` leaves a setting to the model. `settings` takes any other
  request field as JSON, such as `{"parameters": {"steps": 4}}`.
- **Re-rolls.** `variation` counts up after each queue, so each queue makes a
  new take. The same variation reuses the take it made, even after a restart.
  For models that take a seed, `variation` is the seed.
- **Cost and progress.** The line at the bottom of the node shows the quote;
  during and after a run, what the run is doing and what it cost. `max_cost_usd`
  refuses a run quoted over it; 0 uses your setting. Test credentials show
  "Test: no charge".
- **Outputs.** `images`, the ZeroGen `assets`, and `run_info`: the run, how it
  ended, what it cost, and any failed output's error.

## Settings

Open **ZeroGen: Settings**, or **Settings…** in the account dialog. Each
ComfyUI user has their own settings for each API address:

| Setting | Default |
| --- | --- |
| Cost cap per image run | USD 2 |
| Cost cap per video run | USD 10 |
| ComfyUI's Cancel | cancels the ZeroGen run; or let it finish in ZeroGen |
| Default project and folder | the organization's default project (a test credential's sandbox), Unfiled |
| Inputs folder | `ComfyUI inputs`, in the run's project, for local media a run node uploads; blank for Unfiled |

A node's own cap overrides the setting. The defaults are in
`zerogen_comfy_nodes/settings.py`.

## Development

```sh
python -m pip install -r requirements.txt pytest ruff aiohttp numpy pillow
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
