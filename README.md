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
- **Re-rolls.** `take` counts up after each queue, so each queue makes a
  new take. The same take reuses its result, even after a restart.
  For models that take a seed, `take` is the seed.
- **Cost and progress.** The line at the bottom of the node shows the quote;
  during and after a run, what the run is doing and what it cost. `max_cost_usd`
  refuses a run quoted over it; 0 uses your setting. Test credentials show
  "Test: no charge".
- **Outputs.** `images`, the ZeroGen `assets`, `run_info`: the run, how it
  ended, what it cost, and any failed output's error, and `run`, for ZeroGen
  Collect.
- **Submit and continue.** With `mode` on `submit`, the node starts the run
  and goes on without waiting for it, so ComfyUI's queue moves on to other
  work. Its `images` and `assets` are held back, and the nodes that take them
  don't run; ZeroGen Collect fetches them. ZeroGen Video has the same mode.

## ZeroGen Collect

Fetches the results of a run that a ZeroGen Image or Video node submitted:
images or videos, the ZeroGen `assets` and `run_info`, as the run node returns
them in `wait` mode. It reads the run once. While the run is still going, the
node says so, holds back what's downstream, and doesn't wait; queue again with
the same take to collect it. The same take picks up its run without starting
another. `take` counts up after each queue, so set its control to `fixed`
before you submit a run you mean to collect. A failed or cancelled run with
no outputs stops the node with its error, and so does a run your account
can't read, such as another organization's.

## ZeroGen Load Asset

Loads an asset from your organization's Library. **Pick asset…** searches the
Library by name, type, project and favorites; or wire one asset from another
ZeroGen node into `asset`.

- **Outputs.** An image comes out as `image` and `mask` (one minus its
  alpha), a video as `video`, audio as `audio`; the outputs for other types
  are empty. `asset` passes the asset on by ID, and `name` and `prompt` are
  its name and the prompt that made it, as untrusted text.
- **Access.** Each time it runs, the node asks ZeroGen whether you can still
  read the asset, so a deleted asset or a revoked key stops loading. The file
  downloads once per ComfyUI session, since an asset's bytes never change.

## ZeroGen Find Assets

Finds assets with the Library's filters: project, folder path, labels (any of
them), favorites, type, words in the name, and newest or oldest first.
`count` sets how many; `index` picks one of them, such as 2 for the second.
With `as_list` on, the next node runs once per asset; off, it gets them all
at once, as a run node's references.

Find Assets searches on every queue. What's downstream runs again only when
the assets found change; with a wired filter, it runs every queue. A folder
or label that isn't there is an error: Find Assets never makes one.

## ZeroGen Save to Library

Saves images, a video or audio from your graph to the Library, in the
project and folder you give it (blank uses your settings' default). Each
frame of an image batch, and each audio clip, is its own asset, named
`filename_prefix` and the file's hash. A video loaded from a file goes up as
that file; anything else is encoded as an MP4. Uploads are free, and a file
the project already has is reused rather than sent again.

- **Labels and favorite.** Label names must exist (owners and admins make
  them); a name that doesn't stops the save before anything is uploaded.
- **How it was made.** Each save records, for ZeroGen to show: ComfyUI and
  the pack, the local model files upstream (such as checkpoints and LoRAs),
  the prompt, the workflow, and the Library assets it came from. Load Asset
  nodes upstream count on their own; wire a run node's or Find Assets'
  assets into `sources`. A workflow saves each node's settings by position,
  so the pack names them from ComfyUI's own node definitions, blanks any
  named like a key or password, and removes text shaped like a known key.
  Note text is blanked. When a node's settings can't all be named, as for a
  node saved by another version, the workflow is left out and the node says
  so; the rest of the record still goes. `--disable-metadata` leaves it out
  too.

## ZeroGen Organize

Adds labels, a folder (made if needed in each asset's project) and the
favorite to the assets it's handed, then passes them on. It never removes a
label, a folder or a favorite, and never makes a label.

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
