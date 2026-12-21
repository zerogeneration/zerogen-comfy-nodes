# ZeroGen Nodes

https://github.com/user-attachments/assets/49db0780-e1e1-4fe2-98e1-2b7d44e1a83f

ComfyUI custom nodes for [ZeroGen](https://zerogen.com): run ZeroGen models
from a ComfyUI graph, load assets from your organization's shared Library, and
save results back to it. Built on the [`zerogen`](https://pypi.org/project/zerogen/)
Python SDK.

## Installing

Install from ComfyUI-Manager, or with
[comfy-cli](https://github.com/Comfy-Org/comfy-cli):

```sh
comfy node install zerogen-comfy-nodes
```

If that fails with `Node 'zerogen-comfy-nodes@unknown' not found`, the Comfy
registry hasn't approved the latest version yet. Install from GitHub instead:

```sh
comfy node install zerogen-comfy-nodes --mode remote
```

## Signing in

Open **ZeroGen: Account** from ComfyUI's command palette, the Extensions menu
or the ZeroGen button. Sign in with ZeroGen through a browser on any device,
or paste an API key.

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

<img src="https://github.com/user-attachments/assets/d2c25350-a89e-4421-9173-a0f5215c0807" alt="ZeroGen Image node running Seedream 5.5 with a prompt and size 1424x800; its line reads succeeded, charged $0.04, landed in SH010/gen, above the generated image" width="400">

- **Inputs by role.** `source`, `reference` and `mask` each take local media,
  which the node uploads into the run's project (filed under your inputs
  folder), or ZeroGen assets from another ZeroGen node. Each frame of an
  `IMAGE` batch is one input.
- **Common settings.** `aspect_ratio`, `resolution`, `count` and `size` can be
  typed or wired; `auto` leaves a setting to the model. Each goes where the
  model takes it, and a setting the model doesn't take is disabled and not
  sent. `size` is a width and height such as `1024x1024`. For a model that
  lists the values it takes, **Pick from the model's lists…** picks the
  aspect ratio, resolution, duration, count or size from them. `settings`
  takes any other request field as JSON, such as
  `{"parameters": {"steps": 4}}`.
- **Re-rolls.** `take` counts up after each queue, so each queue makes a
  new take. The same take reuses its result, even after a restart.
  For models that take a seed, `take` is the seed.
- **Cost and progress.** The line at the bottom of the node shows the quote;
  during and after a run, what the run is doing and what it cost. The pack
  sets no cost cap of its own:
  your organization's approval policy and its project and organization spend
  limits bound what a key spends.
- **Outputs.** `images`, the ZeroGen `assets`, and `run_info`: the run, how it
  ended, what it cost, any failed output's error, and where the results landed.
- **Submit mode.** With `mode` on `submit`, the node starts the run and lets
  ComfyUI's queue go on without it; `run_info` says where the results will
  land, and the nodes that take its `images` and `assets` don't run. Pick the
  results up from the Library later with ZeroGen Load Asset or Find Assets;
  ZeroGen Video has the same mode.

## ZeroGen Video

Runs a ZeroGen video model and returns its videos, which also land in your
Library; otherwise it works like ZeroGen Image. `start_frame` and `end_frame`
take the first and last frame, for models that start or end on an image, and
`reference` takes images, a video, audio or Library assets.

<img src="https://github.com/user-attachments/assets/ff3b7dc6-304b-4862-8778-8ecda075c6c8" alt="ZeroGen Video node running Happy Wan image-to-video at 16:9, 720p and 5 seconds from a wired start frame; its line reads succeeded, charged $0.50, above the video" width="400">

## ZeroGen Load Asset

Loads an asset from your organization's Library. **Pick asset…** searches the
Library by name, type, project and favorites; or wire one asset from another
ZeroGen node into `asset`.

<img src="https://github.com/user-attachments/assets/a050ad6e-60df-4db9-a41a-398e1624f5f7" alt="ZeroGen Load Asset node with a Library asset picked by ID, showing the loaded image" width="428">

<img src="https://github.com/user-attachments/assets/2bfdf2cb-777b-4d8e-9477-96bee3953454" alt="Pick a ZeroGen asset dialog: a grid of Library thumbnails searched for diner and filtered to images in the Default project, with the current asset selected and a favorite marked by a star" width="640">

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

<img src="https://github.com/user-attachments/assets/c5c5150c-54ca-42d1-809d-5c7e6fdf2bda" alt="ZeroGen Find Assets node filtered to the SH010/review folder, the approved label and images, newest first; it found 1 and feeds ZeroGen Load Asset, which shows the image" width="760">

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

<img src="https://github.com/user-attachments/assets/0b6dc97a-6ecc-4ca1-856a-5afda8d4d11d" alt="ZeroGen Save to Library node saving an image to SH010/comps with the filename prefix lighthouse and the needs-review label; its line reads saved 1" width="428">

- **Labels and favorite.** Label names must exist (owners and admins make
  them); a name that doesn't stops the save before anything is uploaded.
- **How it was made.** Each save records, for ZeroGen to show: ComfyUI and
  the pack, the local model files upstream (such as checkpoints and LoRAs),
  the prompt, the workflow, and the Library assets it came from. Load Asset
  nodes upstream count on their own; wire a run node's or Find Assets'
  assets into `sources`. The workflow's settings are named by the names
  ComfyUI's frontend saves beside them, including those of widgets a node
  adds in the frontend; any named like a key or password is blanked, keys and
  tokens in any text are removed (ZeroGen's own rules plus 393 provider rules
  from Betterleaks), and note text is blanked. When a node's values have no
  names, the workflow is left out and the node says so; the rest of the
  record still goes. `--disable-metadata` leaves it out too.
- **Workflows need ComfyUI 0.33.2 or later.** Older frontends save settings
  without names, so on them the image is saved without its workflow and the
  node says to update ComfyUI. Everything else works from 0.18.1.

## ZeroGen Organize

Adds labels, a folder (made if needed in each asset's project) and the
favorite to the assets it's handed, then passes them on. It never removes a
label, a folder or a favorite, and never makes a label.

<img src="https://github.com/user-attachments/assets/78969e0e-805a-4cc7-871c-34d3a0be9d04" alt="ZeroGen Organize node adding the approved label, the SH010/review folder and the favorite; its line reads organized 1" width="408">

## Settings

Open **ZeroGen: Settings**, or **Settings…** in the account dialog. Each
ComfyUI user has their own settings for each API address:

| Setting | Default |
| --- | --- |
| ComfyUI's Cancel | cancels the ZeroGen run; or let it finish in ZeroGen |
| Default project and folder | the organization's default project, Unfiled |
| Inputs folder | `ComfyUI inputs`, in the run's project, for local media a run node uploads; blank for Unfiled |

The defaults are in `zerogen_comfy_nodes/settings.py`.

## Development and testing

Test credentials, and the account panel's test sign-in, run on placeholder
media and charge nothing; the node's line shows "Test: no charge". A test
credential's default project is its sandbox.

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
it on Linux with the oldest ComfyUI the pack supports (`requires-comfyui` in
`pyproject.toml`) and the oldest SDK, on 0.48.2, and on the latest release, and
on Windows and macOS with the latest release.

`python -m pytest tests/comfyui -m browser` drives ComfyUI's own front end
with Playwright on the same stub: install `playwright` and run
`python -m playwright install chromium` first. `COMFYUI_PYTHON` names
ComfyUI's Python when it isn't this one, and `ZEROGEN_BROWSER_ARTIFACTS` a
folder for a trace and screenshots when a test fails. CI runs it on the oldest
ComfyUI, the latest release, the latest release with the newest front end on
PyPI, and ComfyUI's master branch, where a failure doesn't fail the build.
