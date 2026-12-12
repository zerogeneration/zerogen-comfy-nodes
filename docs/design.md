# ComfyUI nodes on the ZeroGen Python SDK: design proposal

- **Status:** Proposal, revised 2026-12-01 after review. Research only: no
  code, PRs or Linear issues. Read [the 2026-12-01
  revision](#revision-2026-12-01-changes-agreed-after-review) first; where it
  and the body disagree, the revision wins.
- **Date:** 2026-10-27, revised 2026-12-01
- **Builds on:** `zerogen` 0.2.0 (zerogeneration/zerogen-python#2, unpublished;
  its `openapi.json` is platform `main` at cb38f250c), ADR-0020, ADR-0022,
  ADR-0026, ADR-0027 and ADR-0029, the generation and Agent system guides, and
  the shared tool catalog (`apps/web/src/lib/product-operations/tool-catalog.ts`).
- **ComfyUI facts** come from a research pass over docs.comfy.org and the
  ComfyUI (v0.43.0, 2026-10-27) and ComfyUI_frontend sources. Those research
  notes, with their URLs and file names, were lost with the original file;
  this copy was rebuilt on 2026-11-30 from the design session's transcript.
  Anything that pass could not confirm from a primary source is marked
  *unverified*.
- **Probes.** Nothing ran against `/v1`: everything about it comes from the
  contract and the platform code, and no staging key was made. The ComfyUI
  behavior marked *verified* was checked on 2026-10-27 with a throwaway probe
  pack on ComfyUI 0.43.0 (frontend 1.57.4, Python 3.13) from Xuelong's
  portable install, run from a scratch base directory so the install stayed
  untouched.
- **Update, 2026-11-01.** Gap 1 (previews) shipped: zerogeneration/platform#1269,
  #1280 and #1301, and both SDKs at 0.2.1. Gap 2's ADR-0029 amendment merged as
  #1264, and zerogeneration/platform#1329 (draft, PRO-2109 to PRO-2111)
  implements it. Section 7's [declared provenance as
  accepted](#declared-provenance-as-accepted-and-built) records the contract
  the pack builds on. The change feed and webhooks (gap 3, ADR-0031 in #1265)
  are in progress. Gaps 5, 7, 8, 9 and 10 and SDK 0.3.0 started in their own
  sessions on 2026-11-01; section 7 has the status table. The save node is now
  **ZeroGen Upload to Library**, and Load Asset absorbs the old "Asset to
  Media" node.

## Revision, 2026-12-01: changes agreed after review

On 2026-12-01 Xuelong agreed with a review of this proposal. The review
checked it against `/v1` as of SDK 0.5.0 and against how studios use ComfyUI.
These changes replace the body where they differ.

### Changes to the design

1. **Re-rolls make new takes.** `take` uses ComfyUI's "control after
   generate", set to **increment** by default.
   - Queue and batch count then make new takes, each priced by the quote line
     and bounded by policy and the project's and organization's limits.
   - Where a model takes a seed (gap 13, shipped), `take` sets `seed`
     at the top level of the run request.
   - The journal still reuses a result after a crash or restart for the same
     take, and the node says when it reused one.
   - This replaces decision 5's "fixed".
2. **Common settings are real inputs.** Prompt, negative prompt, duration,
   aspect ratio, resolution and seed become inputs that can be wired and swept.
   The JSON settings value carries the rest. Re-evaluate ComfyUI's
   `DynamicCombo` before building the custom widget. This revises decision 1a.
3. **Submit and continue.** Each run node gains a mode that returns a run
   handle at once without waiting. A **ZeroGen Collect** node, and later the
   panel, fetch the results on a later queue, so cloud runs don't hold
   ComfyUI's queue. Blocking stays available. The journal makes collecting
   cheap.
   - 2026-12-11: Collect was dropped from the first release. Submit-mode
     results are picked up from the Library with Load Asset or Find Assets,
     and the Library panel later adds "done, drag it in".
4. **Run inputs stay out of the shared Library.** Local media uploaded only to
   feed a run is intermediate and hidden from the Library. This is a release
   requirement, not a follow-up. It needs an API change: gap 2's
   `intermediate`, or run-scoped inputs.
5. **Per-artist keys on a shared ComfyUI.** In `--multi-user` mode, each
   ComfyUI user's key is stored separately (`user/__zerogen/<user>`, chosen
   by the `comfy-user` header). A shared GPU box then attributes work to each
   artist. Organization keys stay the answer for unattended render boxes.
6. **Onboarding.** A "ComfyUI" key preset with the right scopes in the web
   app's key form now. Later, a device-code "Sign in with ZeroGen", under
   PRO-1985's delegated access.
7. **Headless use.** A default project and folder in the pack's settings,
   used whenever no panel is open. Documented use from ComfyUI's HTTP API
   with `ZEROGEN_API_KEY`.
8. **Destinations by path.** Destinations and Find Assets accept folder paths
   with wired parts, such as `{shot}/anim`, resolved with `ensure_path`, so
   one template works across shots.
9. **Lists.** Find Assets gets an index ("pick #N") and a list-or-batch
   switch.
10. **An API version policy before release.** A written policy for how long a
    `/v1` contract keeps working after a breaking change, and a version check
    when the pack starts. The pack pins `zerogen>=0.5,<0.6` until #1581
    (multipart and async upload completion) ships with a matching SDK; #1581
    breaks uploads from SDK 0.4 and 0.5 when it deploys.
11. **A smaller front end first.** The first release uses ComfyUI's built-in
    widgets and a search picker. The sidebar panel, drag to canvas and the
    schema-driven widget come later. CI runs against the oldest supported and
    the latest ComfyUI from the start.
12. **Fix gaps in the SDK, not the pack.** Use `wait_for(on_update=…)` (S4,
    shipped). Add an event-loop-safe async client and resumable downloads
    (S2) to the SDK.

### Facts superseded since 2026-11-03

- Every member reads the organization's runs (PRO-2285), so the activity
  list can show the team's runs, not only the artist's.
- Lineage is `assets.sources` and `assets.uses`. Library writes take the
  resource ID alone, and every list pages with a cursor (SDK 0.4.0).
- Declared provenance shipped (#1329, SDK 0.3.0). Save can use naming presets
  and store the scrubbed workflow on the server, so files don't embed it by
  default (decision 8's revision).
- Seeds exist where the model takes one (gap 13).
- Labels and favorite on upload create (gap 5's upload half) still don't
  exist, so Save labels with follow-up calls.
- The pack doesn't use webhooks (decided 2026-11-30). The panel polls until
  the change feed (#1523, #1587) ships.
- Both SDKs are at 0.5.0.

### Revised first release

- **Image and Video run nodes:**
  - wired common settings;
  - `take` or seed on increment;
  - blocking and submit-and-continue modes;
  - a Collect node.
- **Library nodes:**
  - Load Asset with a search picker;
  - Save to Library with path destinations;
  - Find Assets with an index;
  - Organize.
- **Keys and destinations:**
  - the key from `ZEROGEN_API_KEY` or `user/__zerogen`, per ComfyUI user in
    multi-user mode;
  - a default destination for headless use.
- **Platform prerequisites:** intermediate run inputs, and the `/v1` version
  policy.

Later: the Speech node, the panel and drag to canvas, the schema-driven
widget, the change feed, run progress and organization keys.

### Decisions this settles

| # | Decision | Settled as |
| --- | --- | --- |
| 1a | Model settings | Wired common inputs plus JSON for the rest |
| 2, 3 | Upload provenance and origin | As built: a one-step run, `upload` origin with declared edges (#1264, #1329) |
| 4 | Live updates | Change feed later. Webhooks aren't used |
| 5 | Re-queuing an identical request | New take by default (increment). The journal reuses only for the same take |
| 7 | Run-only inputs | Intermediate, hidden from the Library. The `ComfyUI inputs` folder applies only until then |
| 8 | Embedding workflows | Don't embed by default. The server keeps the scrubbed workflow |
| 9 | Default cost caps | *Reversed 2026-12-12:* no pack cap. An API key's spend is approved by policy (ADR-0026), and the project's and organization's limits bound it; ADR-0027 rejects per-key spend limits, so a client-side cap only confused people and blocked legitimate runs. |
| 13 | The pack's name | `zerogen-comfy-nodes` everywhere: the repository `zerogeneration/zerogen-comfy-nodes`, the registry ID and the install folder. Display name "ZeroGen Nodes"; node category "ZeroGen"; publisher `zerogen`. Decided 2026-12-05 to avoid ambiguity with other kinds of "nodes", knowing the registry discourages naming the platform. This replaces `zerogen-nodes` throughout the body |

Still open, with the body's recommendations: 1 (capability nodes),
6 (cancel by default), 10 (the API run cap), 11 (owner; the repository is
settled by 13) and 12 (no partner node). Decision 9 was settled on
2026-12-12, by reversing it: the pack sets no cost cap.

## Summary

ComfyUI becomes a fifth client of one Library, next to the web app, MCP
clients, the Agent and custom frontends on `/v1`. It is a client of the public
API, not a revival of the retired Comfy execution stack (ADR-0001's 2026-10-09
amendment) and not a Comfy partner node billed in Comfy credits.

Top recommendations:

1. **Nine V3 nodes and one sidebar panel, not a node per model.** Three run
   nodes by capability (Image, Video, Speech) with a model picker read from the
   live catalog, and model-specific settings drawn from the model's
   `requestSchema` into one serialized settings value. Library nodes: Load
   Asset, Find Assets, Save to Library, and Organize. A Library panel browses,
   previews and drags assets onto the canvas. Workflows then survive catalog
   changes, and new models appear without a new release of the pack. Built on
   ComfyUI's V3 node schema, which is where Comfy adds new node features,
   with `requires-comfyui >= 0.14.0`.
2. **One key per artist, kept out of the workflow.** A user-owned API key
   attributes every run and upload to the artist who made it (ADR-0026 §4). The
   key lives in an environment variable or in ComfyUI's system user directory
   (`user/__zerogen`, which ComfyUI never serves over HTTP), written by a
   settings dialog that never reads it back. It is never a widget, because
   ComfyUI saves widget values into workflow JSON and into every PNG and video
   it writes. In 2026, researchers found 681 live API keys in shared ComfyUI
   images. Not in ComfyUI's settings either: `GET /settings` returns them to
   anyone who can reach the server.
3. **Every paid node shows a quote.** The node shows a live, debounced
   quote. API keys are approved by policy (ADR-0026 §1), so the wallet, the
   organization's limits and project budgets are the only brakes; there is no
   human approval step to fall back on. The pack sets no cost cap of its own
   (decision 9, reversed 2026-12-12). The pack draws its own quote line, because
   ComfyUI's built-in price badge renders only on its partner nodes and shows
   dollars as Comfy credits. Opting into it also hands the node the artist's
   Comfy account token.
4. **A local journal, not Comfy's cache, decides when money is spent again.**
   Comfy's default cache evicts results under memory pressure and empties on
   restart, and then an identical re-queue runs and charges again. Comfy's own
   partner nodes accept that. The pack keeps a small journal keyed by the
   request's hash: it resumes a run still in flight after a restart, reuses one
   that succeeded, and never replays one that failed. The `Idempotency-Key`
   covers only lost responses.
5. **Assets pass between ZeroGen nodes by reference, never by re-encoding.** A
   `ZEROGEN_ASSET` socket carries the asset ID, so a Library video feeds a
   ZeroGen video model without a decode, re-encode and re-upload.
6. **Provenance in three layers.** Today: the workflow embedded in saved files,
   the way ComfyUI's own Save nodes do it. Next: declared lineage on uploads,
   recorded as a one-step, no-charge run under ADR-0029, which also gives
   uploads naming presets and run history. Later: the workflow stored with
   that record so the web app can hand it back.
7. **The API gaps that unlock the most, in order:** preview URLs on asset
   reads; declared provenance and naming presets on uploads; a pull-based
   change feed; organization-owned keys; labels and favorite on create; run
   progress. The SDK needs download metadata, resumable downloads and access
   to response headers.

Decisions for Xuelong are in [section 10](#10-open-decisions-for-xuelong).

## 1. Scope and stance

**What it is.** A ComfyUI custom node pack, `zerogen-nodes`, that depends on
the `zerogen` package from PyPI and calls `/v1` with the artist's API key. It
runs ZeroGen models from a Comfy graph, loads Library assets into the graph,
saves Comfy results into the Library, and browses the Library in a sidebar.

**What it isn't.**

- **Not a hosted Comfy.** ZeroGen retired its Comfy GPU service, workflow
  authoring and `comfy` provider on 2026-10-09 (ADR-0001 amendment, PLAT-114).
  Nothing here brings any of that back. Comfy runs on the artist's machine or
  their studio's; ZeroGen sees it as one more API client.
- **Not a Comfy partner node.** ComfyUI's own API nodes bill through a Comfy
  account and Comfy credits. Going that way would bypass the organization's
  wallet, project budgets, BYOK and per-person attribution, which are the
  point of running through ZeroGen. Keep ZeroGen keys and ZeroGen billing.
- **Not a Library admin tool.** No deletes, no label or preset definitions, no
  key management. Those stay in the web app, as they do for MCP (ADR-0022's
  2026-09-17 amendment).

## 2. Collaboration model across the five surfaces

### Shared nouns

Every surface reads and changes the same records. Nothing in this design adds
a Comfy-only place for assets.

| Noun | Scope | Who sees it | Notes for Comfy |
| --- | --- | --- | --- |
| Project | Organization | Every member | Not an access boundary (ADR-0020). Comfy lists and picks any project. |
| Folder | Project | Every member | A tree of links: an asset can be in several folders. "Unfiled" is a real place. |
| Asset | Project | Every member | Immutable bytes; name, folders, labels and favorite change. Comfy caches bytes by asset ID. |
| Label | Organization | Every member | Owners and admins create and edit them; anyone assigns them. |
| Favorite | Organization | Every member | Shared, not personal. |
| Naming preset | Project | Every member | Resolved by the server at run admission, under a folder lock. |
| Lineage | Asset | Every member | Drawn from the producing step's input refs (ADR-0029 §4). Uploads have none today. |
| Run | Project | Its creator (`GET /runs` lists only your own) | Its outputs are assets everyone sees. |

### Who acts, and how they are approved

| Surface | Actor | Grant (ADR-0026) | Spend approval | Default destination |
| --- | --- | --- | --- | --- |
| Web app | The person | None | The person submits | The open project and folder |
| Agent | The person, through the Agent | `agent`, `approval: human` | Card, or the conversation's approval mode | The Generate working folder (PRO-1420) |
| MCP client | The person, through the client | `mcp`, `approval: human` | Panel or form, or the grant's mode | Explicit, else Unfiled |
| Custom frontend | The key's owner | `api_key`, `approval: policy` | Policy: wallet, limits, `maxCostMicroUsd` | Explicit, else the default project, Unfiled |
| **ComfyUI** | **The key's owner** | **`api_key`, `approval: policy`** | **Policy: wallet, limits** | **The panel's working folder, or the node's own** |

Two things follow for Comfy:

- **Attribution is per person.** Every run records `user_id` and `grant_id`
  (ADR-0026 §4). With one key per artist, the team can tell who made what. A
  shared studio render box running one person's key attributes everything to
  that person; organization-owned keys, a GA gate in ADR-0027 §8, fix that.
- **Nothing asks a human.** An API key's spend is approved by policy. The
  organization's monthly limit and the project's monthly budget are the guard
  rails, so the pack must make the quote and the charge visible (section 6).

### How hand-offs work

The surfaces already share enough to collaborate without new concepts. The
pack should make these patterns one step each:

- **Pick up someone else's output.** A web user or the Agent favorites or
  labels a frame ("approved"), or files it in `SH010/plates`. The Comfy artist
  drags it from the panel, or a Find Assets node loads "newest favorite in
  `SH010/plates`". The Load node also outputs the prompt that made it, so the
  artist can reuse it.
- **Hand results back.** Run nodes and Save to Library put results in the
  working folder, name them with the project's naming preset, and label them
  ("needs-review"). The web Library shows them in the same place, with the
  same names, beside the web and Agent outputs.
- **Read where something came from.** The panel shows an asset's lineage
  (`assets.lineage`): the plate it started from, the run that animated it,
  and, once declared provenance exists, the Comfy step in between.
- **Use labels as workflow states.** Labels are organization-wide and every
  surface reads them, so a studio can run "needs-comp → in-comp → approved"
  across the Agent, the web app and Comfy with no new feature.

### Live updates

The API has no events and no webhooks today. Webhooks are a GA gate (ADR-0027
§8), but a webhook needs a public HTTPS endpoint, which an artist's ComfyUI
doesn't have. A desktop client needs to **pull** changes.

- **Now:** the panel re-reads its current view when it opens, when the artist
  refreshes, when a ZeroGen node finishes, and on a slow timer (every 30
  seconds while visible), within the rate limits in section 5.
- **Proposed:** a change feed, `GET /v1/events?cursor=…` with `Prefer: wait=N`,
  returning `asset.created`, `asset.updated` (name, labels, favorite, folders)
  and `run.ended` for the organization, filterable by project. Webhooks can
  later deliver the same events, so the server builds one event log with two
  deliveries. Section 7 ranks it third.

## 3. Recommended node set and UX

### The nodes

Names are as they appear in ComfyUI's node library, under a **ZeroGen**
category.

| Node | Inputs | Outputs | Spends? |
| --- | --- | --- | --- |
| **ZeroGen Image** | Model, prompt, settings, `source`/`reference`/`mask` inputs, destination | `IMAGE` batch, `ZEROGEN_ASSET` list, run info | Yes |
| **ZeroGen Video** | Model, prompt, settings, `start_frame`, `end_frame`, `reference` (image, video, audio), destination | `VIDEO` per output, `ZEROGEN_ASSET` list, run info | Yes |
| **ZeroGen Speech** | Model, script, voice, settings, destination | `AUDIO`, `ZEROGEN_ASSET`, run info | Yes |
| **ZeroGen Run (JSON)** | A full `/v1/runs` body, inputs by role | `ZEROGEN_ASSET` list, run info | Yes |
| **ZeroGen Load Asset** | Asset ID (set by the panel or a picker) | `IMAGE`+`MASK`, or `VIDEO`, or `AUDIO`; `ZEROGEN_ASSET`; name; prompt | No |
| **ZeroGen Find Assets** | Project, folder, labels, favorite, type, name search, sort, count | `ZEROGEN_ASSET` list | No |
| **ZeroGen Save to Library** | `IMAGE`, `VIDEO` or `AUDIO`; destination; name or naming preset; labels; favorite; sources | `ZEROGEN_ASSET` list | No (uploads are free) |
| **ZeroGen Organize** | `ZEROGEN_ASSET` list; add labels, folder, favorite | `ZEROGEN_ASSET` list | No |
| **ZeroGen Asset to Media** | `ZEROGEN_ASSET` | `IMAGE`/`VIDEO`/`AUDIO` | No |

Why this granularity:

- **By capability, not by model.** A node class per model would have to be
  generated from the catalog at import time, which needs the network and a
  key before ComfyUI has started. It would differ by organization (the schema
  "reflects your organization", per the models page), and a retired model's
  node type would vanish, breaking every saved workflow that used it with
  "missing node type". Three capability nodes have stable sockets, and the
  model is a value.
- **Not one node for everything.** Image, video and speech have different
  inputs and different output types. One node would need every socket and
  every output type at once, which is hard to read and to wire.
- **A JSON escape hatch.** New operations and fields reach `/v1` additively.
  The JSON node takes any body the API accepts, so nothing waits for the pack.
- **Library nodes are thin.** Each wraps one or two SDK calls, so they agree
  with the MCP tools: Find Assets is `browse_assets` `search`, Save is
  `upload_file` plus `update_asset`, Organize is `update_asset` and
  `update_library` `file_assets`.

### Run nodes in detail

- **Model picker.** A combo with remote options
  (`io.Combo.Input(…, remote=io.RemoteOptions(route="/zerogen/models", refresh_button=True))`):
  the browser reads the list from a route the pack adds to ComfyUI's server,
  which calls `models.list(capability=…)` and caches it for 10 minutes. Nothing
  touches the network at import. Remote combos take plain strings only
  (*verified*: given `{value, label}` objects, the frontend stores the whole
  object as the value, so the widget shows `{}` and the workflow saves the
  object). Options are therefore model IDs (`kling/o3-pro/image-to-video`),
  which read well enough. The pack's frontend shows the model's name and, for a
  `deprecated` model, its sunset date on the node beside the combo. A remote
  combo also adds an "Auto-refresh after generation" toggle and a refresh
  button, both saved with the workflow (*verified*). ComfyUI's server still
  checks a combo's value against the static option list and would reject an ID
  it didn't list at startup, so the node's `validate_inputs` takes over the
  `model` input and checks only the ID's shape (*verified*: a declared input
  skips the list check; an undeclared combo still fails with
  `value_not_in_list`). A workflow therefore keeps any model ID, including one this
  organization's catalog doesn't list, and fails only when run, with
  `model_unavailable` and a hint to pick a replacement with the same operation.
- **Settings from the schema.** When the model changes, the frontend reads the
  model's `requestSchema` and draws widgets for `output.*` and `parameters.*`:
  an `enum` becomes a combo, a bounded number a number widget, a boolean a
  toggle, `voice`'s `oneOf` a combo with titles. All of them serialize into one
  `settings` value (JSON), so saved workflows don't depend on widget order and
  survive schema changes. The server still validates the whole body;
  conditions such as "a mask limits the reference count" stay server-side, and
  a `validation_failed` error's `param` highlights the widget at fault.
  ComfyUI's own mechanism for per-option widgets, `DynamicCombo`, needs every
  model's widgets in the node definition. It was made public in v0.8.0 and got
  server-side validation only in v0.40.0 (2026-10-13). Section 10 weighs it.
- **Inputs by role.** Each role from `x-roles` is a socket. A socket takes
  either local media (`IMAGE`, `VIDEO`, `AUDIO`), which the node uploads, or a
  `ZEROGEN_ASSET`, which it passes by ID; V3's `MultiType` input allows both
  on one socket. Repeating roles such as `reference` use V3's `Autogrow`
  slots. Sockets the chosen model doesn't take
  are greyed out with the model's limits in a tooltip. `face-reference` appears
  only where the model lists it, labeled "Shows a real person".
- **Prompt references.** Where the schema has `x-prompt-references`, the
  prompt widget shows which socket is `@image1`, `@video1` and so on.
- **Destination.** Project, folder and naming preset, defaulting to the
  panel's working folder ("Use panel folder"). An explicit choice is saved in
  the workflow; the default is not, so a shared workflow files into the
  working folder of whoever runs it. Naming preset fields render from the
  preset's definition.
- **Quote.** A quote line on the node, drawn by the pack's frontend, shows
  the quote for the current request (section 6). The pack sends no
  `maxCostMicroUsd` (decision 9, reversed 2026-12-12). Not ComfyUI's
  `price_badge`: the frontend draws it only
  for nodes marked `is_api_node`, shows dollars as Comfy credits, and
  `is_api_node` adds the artist's Comfy account token and key to the node's
  inputs. The pack's nodes never declare `is_api_node` or the
  `auth_token_comfy_org` and `api_key_comfy_org` inputs, so they never receive
  Comfy credentials.
- **Re-rolls.** ZeroGen's API has no seed: no model's `requestSchema` lists
  one, and seeds exist only inside the platform (a Seedance Draft's final
  reuses its draft's seed). So every run node has a `take` number that is
  never sent to ZeroGen. It only changes the request hash in the journal and
  ComfyUI's cache key. It uses ComfyUI's "control after generate" widget,
  defaulting to **fixed**. Re-queuing the same graph then reuses the earlier
  result instead of paying again, and bumping `take` (by hand, or by
  switching the widget to increment or randomize) pays for a new one. ComfyUI's
  own partner nodes default their seed widget to randomize, which reruns and
  recharges on every queue. Section 10 asks Xuelong to confirm.
- **Runs without a Save.** Run nodes are output nodes (`is_output_node`), so a
  Run node runs even with nothing wired to it: its outputs land in the Library
  either way. That also gives it ComfyUI's hidden `prompt` and
  `extra_pnginfo` inputs for provenance.
- **Outputs.** Images arrive as one `IMAGE` batch (`[B,H,W,3]`, float 0 to 1).
  Videos arrive as `VIDEO` objects over the cached file
  (`InputImpl.VideoFromFile(path)`), downloaded on first use, so a video
  passed straight into another ZeroGen node is never downloaded. The pack's
  `VideoInput` subclass holds the asset ID and fetches the file the first time
  any method is called. *Verified:* a node that only passed the video along
  never triggered the download; ComfyUI's Save Video and Get Video Components
  accepted the subclass, the first call (`get_dimensions`) downloaded the file
  once, and Save Video wrote a playable MP4. Speech arrives as `AUDIO`
  (`{waveform: [B,C,T], sample_rate}`). Every node also outputs the
  `ZEROGEN_ASSET` list and a run info string (run ID, status, cost).
- **After the run.** The node shows a preview, the charged or held amount,
  and "Open in ZeroGen". Partial runs return the outputs that succeeded and
  show each failed output's error code; a fully failed run raises with the
  API's error code and message.

### Library nodes in detail

- **Load Asset** takes an asset ID, which the panel or a search picker fills,
  or a `ZEROGEN_ASSET` input, which overrides the ID. That input decodes what
  Find Assets or a run node returns; fed a list, the node runs once per asset,
  as ComfyUI does for list outputs. (An earlier draft had a separate "Asset to
  Media" node for this.) It decodes by the asset's media type the way ComfyUI's own loaders do: images
  to `IMAGE` with EXIF orientation applied, and `MASK` as one minus alpha, as
  Load Image builds it; videos to `VIDEO`; audio to `AUDIO` through PyAV. It
  also outputs the asset's name and prompt, both untrusted text, as the API
  says.
- **Find Assets** runs `assets.search` with the API's filters and returns up
  to N `ZEROGEN_ASSET` handles: "the newest four favorites in `SH010/plates`".
  Its fingerprint (`fingerprint_inputs`) is the resolved asset IDs, so
  downstream work re-runs only when the result changes (section 5).
- **Save to Library** encodes its input (PNG by default, with the workflow
  embedded as ComfyUI's Save Image does; MP4 for video; FLAC for audio),
  uploads it with SHA-256 dedupe into the destination, then names, labels and
  favorites it. A video that is still the file it was loaded from goes up as
  its original bytes (`get_stream_source()`), not re-encoded. With no API change,
  naming presets can't apply to uploads (they resolve only at run admission),
  so until then Save uses a filename template with ComfyUI's
  `filename_prefix` convention. Sources are discovered as section 4 describes.
- **Organize** applies labels, a folder or the favorite to assets it is
  handed. It never creates a label: label creation is owner/admin only and
  test keys can't do it, so a missing label name fails with a clear message.

### The Library panel

A sidebar tab, the main way artists meet the shared Library. It is the pack's
own tab (`app.extensionManager.registerSidebarTab`), not part of ComfyUI's
built-in Media Assets panel, which packs can't add sources to. It calls only
the pack's routes on ComfyUI's server (`api.fetchApi('/zerogen/…')`): the API
refuses browsers, and the key stays on the server.

- **Browse:** project and folder tree (with the artist's pinned folders),
  labels, favorites, type, and name search, newest first. Each tile shows a
  preview, name, labels, the favorite star and, for videos, duration.
- **Working folder:** the folder open in the panel is the default destination
  for every ZeroGen node in the graph, the way the Generate working folder is
  the Agent's default (PRO-1420).
- **Drag to canvas:** dropping a tile creates a Load Asset node with that ID.
  The tile sets a custom drag type, and the pack listens for drops on the
  canvas before ComfyUI's own handler, converts the point with
  `app.clientPosToCanvasPos`, creates the node with `LiteGraph.createNode`
  and sets its `asset_id`. *Verified* on frontend 1.57.4: `window.LiteGraph`
  and `app.clientPosToCanvasPos` are available to extensions, the probe's
  sidebar tab registered, and a drop event carrying the custom type created
  exactly one node with its asset ID set, while ComfyUI's own drop handler
  left it alone. The test dispatched synthetic drag events rather than a real
  mouse drag, which goes through the same events. Not the plain-URL
  drop ComfyUI already supports: that makes a Load Image node with an uploaded
  copy, and the copy loses the asset's identity and lineage.
- **Details:** an asset's prompt, lineage (sources and uses), folders, and
  "Open in ZeroGen".
- **Light organizing:** favorite, add or remove a label, add to a folder,
  create a folder. No deletes.
- **Activity:** the artist's recent runs from this ComfyUI with status, held
  and charged amounts, and the organization's available balance when the key
  has `account:read`.

**Previews block a good panel.** `GET /v1/assets` returns no preview or
thumbnail. Showing a grid would mean downloading every original, which is
unacceptable for video and spends the rate limit on images. The platform
already keeps 96 px and 512 px WebP variants and mints 60-second private URLs
for them (generation guide, "Preview artifact lifecycle"), so exposing them is
cheap. Until then, the panel can be a list with names and metadata, and show
image previews for originals under a small size. Either way, tiles load
previews through a pack route that redirects to the signed URL, or streams the
bytes when ComfyUI runs with `--offline`, whose content security policy keeps
the browser off external hosts.

### Settings

A ZeroGen section in ComfyUI's settings, and a first-run dialog:

- **API key:** paste once; the pack checks it with `GET /v1/me`, shows the
  key's name, mode (live or test), organization, scopes and expiry, and stores
  it server-side (section 6). The dialog never shows the key again.
- **Other settings** live in ComfyUI's settings store, which is fine for
  anything that isn't secret. Python can't read that store without a request,
  so the frontend posts changes to a pack route.
- **Defaults:** project, cache size, whether to embed
  workflows in saved files, what an interrupt does (section 5).
- **Test mode banner:** with a test key, every ZeroGen node shows **TEST**,
  the panel shows only the API sandbox, and folder creation is hidden, because
  test keys can't create folders or labels.

### Example workflow

"Animate an approved plate with a local depth pass, then send it back for
review":

```text
[ZeroGen Find Assets]  project: Spot A · folder: SH010/plates · label: approved · newest 1
        │ ZEROGEN_ASSET
        ▼
[ZeroGen Asset to Media] ── IMAGE ──► [Depth Anything (local)] ──► [ControlNet + SDXL (local)]
                                                                          │ IMAGE
                                                                          ▼
                                   [ZeroGen Video]  model: kling/o3-pro/image-to-video
                                                    start_frame ◄── IMAGE (uploaded, dedupe)
                                                    duration 5 s · max cost USD 3.00
                                                    destination: panel folder SH010/anim
                                                    naming: "Shot" preset, take = auto
                                                    │ VIDEO            │ ZEROGEN_ASSET
                                                    ▼                  ▼
                              [Upscale video (local)]           [ZeroGen Organize]
                                         │ VIDEO                 label: needs-review
                                         ▼
                              [ZeroGen Save to Library]  folder SH010/anim · label: needs-review
```

What the team sees in the web Library: in `Spot A / SH010 / anim`, a clip
named by the Shot preset (`SH010_anim_v003.mp4`), made by Kling from a frame
uploaded from ComfyUI; and an upscaled copy labeled "needs-review". Today the
upscaled copy has no lineage; with declared provenance (section 7, gap 2) it
shows "made in ComfyUI from SH010_anim_v003.mp4", and the uploaded frame shows
"made in ComfyUI from plate_0042.png".

## 4. Data flow: assets in and out

```mermaid
flowchart LR
  subgraph ZG["ZeroGen (/v1)"]
    L[(Library assets)]
    R[Runs]
  end
  subgraph C["ComfyUI (artist's machine)"]
    P[Library panel]
    LD[Load Asset / Find Assets]
    CA[(Asset cache by ID)]
    LOC[Local nodes]
    RUN[ZeroGen run nodes]
    SV[Save to Library]
    J[(Run journal)]
  end
  L -- "search, preview" --> P
  P -- "drag" --> LD
  L -- "get + signed download" --> CA --> LD --> LOC
  LD -- "ZEROGEN_ASSET by ID" --> RUN
  LOC -- "IMAGE/VIDEO/AUDIO, uploaded with SHA-256" --> RUN
  RUN -- "create, quote, wait" --> R --> L
  RUN <--> J
  R -- "outputs: lazy download" --> LOC
  LOC --> SV -- "upload + organize (+ sources)" --> L
```

### In: Library to Comfy

1. **Find or pick.** The panel and Find Assets call `assets.search`. Load
   Asset gets one ID.
2. **Check access every time.** On every execution, Load Asset calls
   `assets.get` (one request) even when the bytes are cached. That keeps
   ZeroGen's authorization live: a revoked key, a member who left, or a
   trashed asset stops loading. The cache saves bytes, not permission.
3. **Fetch once.** On a cache miss, `assets.download(id, path)` streams to a
   temporary file, then moves it into the cache. Each call reads a fresh
   signed link, which only has to *start* the download within 5 minutes, so
   multi-gigabyte videos work. The SDK retries once on an expired link.
4. **Cache by asset ID.** An asset's bytes never change (a Draft's final is a
   new asset), so the cache needs no invalidation, only eviction: an LRU in
   `user/__zerogen/cache`, default 20 GB, set in settings. Not ComfyUI's input
   folder, which would clutter the artist's own inputs and is served over
   HTTP.
5. **Decode lazily.** Images decode to tensors when the node runs. Videos
   become a `VIDEO` object over the cached file, decoded only by nodes that
   read frames.

### Out: Comfy to Library

There are three ways a Comfy result reaches the Library:

| Path | What happens | Lineage today |
| --- | --- | --- |
| Run node output | ZeroGen made it; it's already in the Library, in the run's project, folder and name | Yes, from the run's input refs |
| Run node input from local media | The node uploads the tensor or file with SHA-256 dedupe so the run can use it | The run's output links to it; the upload itself has none |
| Save to Library | The node encodes and uploads a local result | None |

**Inputs uploaded only to feed a run clutter the shared Library.** A depth
pass or a frame fed into a video model becomes a permanent Library asset that
every member sees in Unfiled. Two mitigations:

- **Now:** file them into a per-project folder, `ComfyUI inputs`, by default
  (configurable). A filed asset isn't in Unfiled, so it's out of the way but
  still findable and still in the lineage.
- **Proposed:** an `intermediate` flag on uploads, matching ADR-0029 §5's
  intermediate outputs, which Library hides by default. Section 7, gap 2.

### Provenance

Only runs record lineage today. An upload can't say what it was made from,
and Comfy users run local models too. Three layers, cheapest first:

1. **The workflow travels in the file (no API change).** Save to Library
   embeds the ComfyUI workflow in the PNG's `workflow` and `prompt` text
   chunks, the way ComfyUI's own Save Image does, and in the container
   metadata for video and audio. It follows ComfyUI's `--disable-metadata`
   switch. Uploads keep exact bytes, so a teammate who downloads the original
   can drag it back into ComfyUI and get the graph. The Library UI can't show
   it yet.

   **The shared Library makes this riskier than a local save.** Every member
   can download the file, and a workflow can hold another pack's API key in a
   widget (the Truffle Security finding), plus prompts and local file paths.
   Before embedding, the pack scrubs widget values whose input name looks like
   a credential (`api_key`, `token`, `secret`, `password`) and strings shaped
   like known keys (`zg_`, `sk-`, `AIza`, `r8_` and so on). A heuristic can
   miss one, so embedding is a setting, and section 10 asks whether it should
   default on.

   Once gap 2 ships, the server keeps the workflow (layer 3), so embedding
   should default off (decision 8). Files leave ZeroGen in client deliveries
   and LucidLink exports, and an embedded workflow takes the studio's recipe
   with them. The server's copy stays readable only by those who can read the
   asset.
2. **Declared lineage (API change, gap 2).** The upload names its sources:
   Library assets that the result was made from. The pack finds them by
   walking the executed graph upstream from the Save node, using ComfyUI's
   hidden `prompt` input (the API-format graph):
   - Load Asset and Find Assets nodes upstream contribute their asset IDs,
     which are static values in the prompt, so this is exact.
   - Run nodes upstream contribute their output asset IDs. Their outputs are
     runtime values, so the pack needs the `ZEROGEN_ASSET` socket: the artist
     wires a Run node's assets into Save's `sources`. An automatic registry of
     "last outputs per node" would be wrong under Comfy's cache: with two
     cached variants of one node, the registry holds whichever ran last, not
     the one the graph used. A wrong lineage is worse than a missing one.
   - The same walk runs for local media that a run node uploads as an input,
     so a frame made locally from a Library plate links back to the plate.
3. **The ComfyUI record (API change, gap 2 continued).** The tool
   (`comfyui`, its version and the pack's), the local model names from the
   graph (checkpoints, LoRAs), and the scrubbed workflow, stored with the
   record so the web app can show "Made in ComfyUI" and offer the workflow
   for download.

Declared provenance is a claim the client makes, not something ZeroGen
observed, like a declared `face-reference` (ADR-0027, 2026-10-16 amendment).
The lineage view should show it as declared.

**Update, 2026-12-12: workflows are named from the frontend's names only.**
A UI workflow stores each node's settings by position, and the pack names
them before scrubbing. It uses only the names the frontend saves beside the
values (`widgets_values_named`, written since frontend 1.49, first pinned by
ComfyUI 0.33.2), each checked against the server's node definitions:
subgraph values through the nodes inside `definitions.subgraphs`, a
primitive's value through the setting it's wired to, following Reroutes. A
name ComfyUI doesn't define leaves the workflow out. Matching values to
definitions by position was dropped. The pack's minimum stays ComfyUI
0.18.1: on an older frontend the file is saved and declared without its
workflow, and the node says to update ComfyUI.

**Update, 2026-12-12: keys are found by the platform's redactor.** The
pattern list above (`zg_`, `sk-`, `AIza` and so on) is replaced by a port of
the platform's redactor (`redaction.py`): its hand-written rules for
ZeroGen's keys, PEM blocks, JWTs, Bearer tokens and credentials in URLs and
assignments, and 393 provider rules generated from Betterleaks v1.9.0 (MIT)
by `scripts/generate_credential_rules.py`, each screened for backtracking.
It runs on every string in the workflow, both copies of each setting under
the setting's names, and on the node's status line and logged errors.
Credential-named settings are judged by the platform's field-name rule.

**Update, 2026-12-13: the frontend's names are trusted.** Checking names
against the definitions left out workflows whose nodes add widgets in the
frontend, such as CustomCombo's `option1` and custom packs' frontend-only
widgets. The pack now keeps the frontend's names as they are and no longer
reads ComfyUI's definitions. The protection is the scrubber (#18): it removes
keys from every string whatever the setting's name, and a credential-named
setting, or one feeding a credential-named input through a subgraph, a
primitive or Reroutes, is still blanked. A node whose values have no names,
or names that don't match its values, still leaves the workflow out.

## 5. Execution model

### Blocking, async and the queue

ComfyUI executes one prompt at a time, on one worker thread. A video run can
take minutes; blocking the queue that long is normal, and ComfyUI's partner
nodes wait up to an hour. The run nodes should be **async** (`async def
execute`, since v0.3.45). When an async node awaits, ComfyUI keeps executing
other ready nodes, so independent ZeroGen branches in one graph wait together
instead of one after another, and a wait can be cancelled at once.

**One client per prompt.** ComfyUI runs each prompt in a fresh event loop
(`asyncio.run` in the worker thread), apart from the HTTP server's loop. An
`httpx.AsyncClient`, and so an `AsyncZeroGen`, belongs to one loop. The nodes
therefore open an `AsyncZeroGen` per prompt and close it when the prompt ends,
and the pack's routes use their own client on the server's loop. Sharing one
client across them fails in ways that are hard to debug.

The node doesn't call `create_and_wait`. The sync version can't notice an
interrupt during a 60-second hold, and neither version checks the journal or
reports progress. Until SDK change S4 gives `wait_for` an update callback, the
node runs its own loop:

1. Upload local inputs (dedupe makes repeats cheap), then build the body.
2. Check the journal (below). Resume a matching run in flight, or reuse a
   matching run that succeeded.
3. Otherwise write a journal entry with a fresh idempotency key, then
   `runs.create(body, wait=60, idempotency_key=…)`.
4. Until the run ends: `runs.get(id, wait=60)` in a task, while a watcher
   checks `comfy.model_management.processing_interrupted()` every half second
   and reports progress.
5. On the end, fetch the outputs (images now, videos lazily) and update the
   journal.

### Interrupt and cancel

When the artist presses Cancel in ComfyUI, the watcher cancels the wait task
at once and, by default, calls `runs.cancel(id)` (needs `runs:cancel`).
Unfinished outputs stop; outputs a provider already finished are kept and
charged, and land in the Library as usual. A setting offers "Let it finish in
ZeroGen" instead, for artists who want the result even though they stopped
waiting. Without the async watcher, a 60-second long poll would make Cancel
take up to a minute. This is how ComfyUI's partner nodes behave too: check at
least once a second, cancel at the provider, raise.

One trap: ComfyUI's `InterruptProcessingException` derives from
`BaseException`, as does `asyncio.CancelledError`. Cleanup that cancels the
run and updates the journal must run in `finally` or catch `BaseException`;
an `except Exception` misses both.

### Progress

A run reports only `queued` and `running`, plus each output's status. The node
shows status, elapsed time, outputs finished of total and the quote, once a
second, through `PromptServer.instance.send_progress_text(text, node_id)` and
a progress bar, as the partner nodes do. That's why run nodes declare the
hidden `unique_id`. A side effect: a node that declares it gets its own cache
entry, so two identical ZeroGen nodes on one canvas each run and each charge.
Real progress (a percent, a provider stage, a queue position) is a small API
addition (gap 6).

### Caching, idempotency and the journal

ComfyUI's cache can't be the guard against paying twice. Its default mode,
`--cache-ram`, evicts results under memory pressure, which is common with
video models loaded. A restart, `/free` or `--cache-none` empties it. After
that, an identical re-queue executes the node again, and ComfyUI's own partner
nodes charge again. A fingerprint of NaN would force that every time, so the
run nodes never return one.

Three mechanisms, each for its own failure:

| Mechanism | Covers | Key |
| --- | --- | --- |
| ComfyUI's cache | Re-queuing the same graph while the result is still cached | ComfyUI's input signature |
| Run journal (a file in `user/__zerogen`) | Eviction, restart or crash; a run in flight; re-running an identical request later | SHA-256 of the canonical request body plus the take |
| `Idempotency-Key` | A lost response to a create | A UUID written to the journal before the request |

Rules:

- **Never derive the idempotency key from the request.** The API replays a
  key's original outcome for 24 hours, so a key derived from the request would
  return the same failed run every time the artist retried after a provider
  error. The journal holds a fresh key per attempt.
- **Failures aren't reused.** ComfyUI doesn't cache a node that raised, and
  the journal skips runs that ended `failed` or `cancelled`. A `partial` run
  returns what succeeded and is reused like a success; the artist re-rolls to
  try again.
- **Reads re-run when the Library changes.** Find Assets reports its resolved
  asset IDs as its fingerprint, so ComfyUI re-runs downstream nodes only when
  the result set changes. That costs one search per queue.
- **Load Asset is stable.** An asset ID never changes bytes, so it's cached on
  the ID; the access check happens when it does execute.

### Rate limits and caps

Each key gets 60 requests a minute, each user 120 across keys, and an
organization's live keys share 10 runs in progress (rate-limits page). A rough
budget per operation:

| Operation | Requests |
| --- | --- |
| Image run, done within a minute | 2 to 3 (create with wait, a download link per output) |
| Video run, 3 minutes | about 5 (create, 3 waits, a download link) |
| Save to Library | 2 to 4 (create, complete, then labels or rename) |
| Load Asset | 1, or 2 on a cache miss |
| Panel page | 1 per page; previews free once they come inline |
| Live quote | 1 per settled change, debounced and cached by request hash |

One artist fits comfortably. The run cap doesn't: eight artists with two
parallel branches each fill the organization's 10 slots. The node treats
`429` with `Retry-After` as "waiting for a run slot", keeps waiting (the SDK
gives up after two retries) and stays cancellable. Whether 10 is right for
studios that live in ComfyUI is a platform question for Xuelong (section 10).

### Large downloads

`assets.download(id, path)` streams to disk, removes a partial file on
failure, and refreshes an expired link once. Two gaps for big videos: a
dropped connection restarts from zero, because the SDK doesn't resume with
`Range`; and when `download` returns bytes it returns no filename or media
type, so the node needs a second request for them. Both are SDK changes
(section 7).

## 6. Auth, keys, scopes and billing

### Keys

- **One user-owned key per artist.** Keys belong to a member and act as them
  (ADR-0027 §6), so attribution and `GET /runs` ("your runs") come out right.
- **Shared render boxes wait for organization keys.** A studio's shared
  ComfyUI server would otherwise run everyone's work as one person. ADR-0027
  already makes organization-owned keys a GA gate.
- **Live and test.** A test key is the right first step: real quotes and
  validation, placeholder media, nothing charged, confined to the API sandbox
  project. The pack reads `GET /v1/me` and adapts: TEST badges, sandbox-only
  browsing, no folder or label creation.

### Where the key lives

Never in a widget. ComfyUI has no secret input type: it saves widget values
into the workflow JSON and into every image and video it writes, even for a
bypassed node, and artists share those files. Truffle Security found 681
images with live API keys in ComfyUI metadata on Discord servers in 2026,
mostly from packs that take a key in a widget. None of ComfyUI's own nodes
leak credentials; the pack shouldn't either.

In order of precedence:

1. `ZEROGEN_API_KEY` in ComfyUI's environment (the SDK's default), for
   scripted and headless setups. Replicate's pack works this way.
2. A credentials file in ComfyUI's **system user directory**,
   `folder_paths.get_system_user_directory("zerogen")`, which resolves to
   `user/__zerogen`. ComfyUI never serves a `__` user directory over HTTP
   (v0.3.76 and later); ComfyUI-Manager keeps its own data there for the same
   reason. *Verified:* reads of a file there through `/api/userdata`, under
   either user name, returned 404, and a path-traversal attempt returned 403,
   while `GET /api/settings` answered 200. The settings dialog writes the key through a pack route that accepts
   a key and never returns one; the panel shows only what `/me` says about it.

Not ComfyUI's settings store: `comfy.settings.json` is plain text, and
`GET /settings` returns it to anyone who can reach ComfyUI's server. Not the
pack's own folder either, as some packs do with a `config.ini`: a reinstall or
a shared `custom_nodes` folder takes the key with it.

**ComfyUI's server has no authentication.** Anyone who can reach a ComfyUI
started with `--listen` can queue workflows, and so can spend through the
artist's key, and browse the Library through the pack's routes. That's
ComfyUI's existing exposure, not one the pack creates. ComfyUI does refuse
cross-site requests to its routes (unless started with
`--enable-cors-header`), so a web page the artist visits can't call them.
The pack should warn in the panel when ComfyUI listens beyond localhost, keep
its routes to reads and organizing, and never echo the key.

### Scopes

The settings dialog recommends this set, and the pack degrades by what
`/me` reports:

| Scope | Used by | Without it |
| --- | --- | --- |
| `models:read` | Model pickers | Run nodes take a typed model ID |
| `runs:create` | Run nodes, quotes | Run nodes are disabled |
| `runs:read` | Waiting, the activity list | Run nodes can't wait (required with `runs:create`) |
| `runs:cancel` | Interrupt | Interrupt only stops waiting |
| `uploads:create` | Save, local inputs, URL inputs | Save and local inputs disabled |
| `library:read` | Panel, Load, Find, naming presets | Library features disabled |
| `library:organize` | Labels, favorite, folders, rename | Save files only by folder ID at upload |
| `account:read` | Balance in the panel | Balance hidden |

No destructive scope exists or is needed.

### Quotes and spend in the UI

- **Before queuing:** the node's quote line shows the quote in dollars, from
  `runs.quote`, debounced (about 1.5 seconds after the last change) and cached
  by the request hash. A quote can't price local inputs that aren't uploaded
  yet, and video prices depend on input duration, so the line says "from"
  when an input is local and unpriced. `billing.mode` `byok` shows "Your
  provider key"; `test` shows "Test: no charge".
- **At queue time:** the pack sends no `maxCostMicroUsd` (decision 9,
  reversed 2026-12-12). Policy and the project's and organization's limits
  bound spend; a run they refuse fails with one of the errors below and
  spends nothing.
- **After the run:** the node shows `held` and then `charged` amounts as the
  API reports them, with the billing page's wording ("A hold is not a charge").
  The panel's activity list keeps updating held runs until they're charged or
  released.
- **Across a session:** the panel totals this ComfyUI's charges since start,
  and offers a soft session budget that pauses the queue when reached. It's a
  convenience, not a control; the real bounds are the wallet, the
  organization's monthly limit and the project's monthly budget. ADR-0027
  rejected per-key spend limits, so the pack shouldn't ask for one. Studios
  that want a hard bound for Comfy spend should put Comfy work in a project
  with a monthly budget.
- **Errors worth their own message:** `insufficient_balance`,
  `spend_limit_reached` (name the limit), `invalid_state` for a BYOK model with
  no list price ("only a person can start this, in ZeroGen"), and
  `model_unavailable`.

## 7. Gaps, with proposed API and SDK changes

Ranked by how much each unlocks for ComfyUI and, in brackets, for the other
surfaces. All API changes are additive under ADR-0027 §4.

### API

**Status on 2026-11-03:**

| # | Gap | Status |
| --- | --- | --- |
| 1 | Previews | Merged: zerogeneration/platform#1269, #1280 and #1301; both SDKs at 0.2.1 |
| 2 | Declared provenance | ADR-0029 amendment merged (#1264); implementation in #1329, open and in conflict with `main` |
| 3 | Change feed and webhooks | In progress: ADR-0031 merged (#1265) and the change log merged (#1358); the other implementation issues are under PRO-1602. The ADR rejects `updatedAfter` as an interim step |
| 5 | `labelIds` on create | Merged for runs (#1339). `favorite` was dropped from that PR. The upload half waits for #1329 |
| 7 | `createdBy` and surface | Merged: #1340, as `createdBy` and `createdVia`. Its local `/v1` check hadn't run at its last report |
| 8 | `webUrl` | Merged: #1337. A run's link is null until an output is ready and can change until the run ends (PRO-2138) |
| 9 | Draft finals over `/v1` | Merged: #1332, as `upscaleDraft` on run requests |
| 10 | Folder by path | Replaced by `reuseExisting`, one level per request (#1347), plus `ensure_path` in both SDKs |
| 13 | Seed | Merged: #1328 |
| 4, 6, 11, 12 | Organization keys, run progress, run caps, deletes | Not started by this work. `/v1` now has folder delete and restore, and both 0.3.0 SDK PRs include them |

SDK 0.3.0 PRs are zerogeneration/zerogen-python#6 and zerogeneration/zerogen-typescript#9. Declarations aren't in them: zerogen-python#7 and zerogen-typescript#7 wait for #1329.

| # | Change | Unlocks | Notes |
| --- | --- | --- | --- |
| 1 | **Previews on asset reads.** `preview: { url96, url512, expiresAt }` (signed, short-lived) on `GET /assets` and `GET /assets/{id}`, and on run outputs; video adds the motion preview. | The panel's grid; Load node previews; no originals downloaded to browse. [Custom frontends need the same.] | The 96 and 512 px WebPs and a 60-second URL minter already exist. Short TTLs need a refresh path: re-reading the page is enough. |
| 2 | **Declared provenance on uploads.** *Accepted (#1264) and in progress (#1329); the built contract differs in places, see [declared provenance as accepted](#declared-provenance-as-accepted-and-built).* `POST /uploads` gains `sources: [{ asset, role }]`, `tool: { name, version }`, an optional `workflow` (bounded JSON), `naming` (preset and values) and `intermediate`. With any of these, completing the upload records a **one-step, no-charge run** whose step's input refs are the sources and whose output is the uploaded asset. | Lineage for everything Comfy saves; naming presets on saves (they resolve at run admission, under the folder lock); run history ("Made in ComfyUI"); hidden intermediate inputs. [Any API client that edits media elsewhere.] | Reuses ADR-0029 rather than adding a lineage table: lineage is already "the producing step's input refs". Needs an ADR-0029 amendment for a step whose executor is the caller (no compute, no billing) and for how its output's origin reads (see decision 3). Dedupe edge: when the bytes already exist in the project, the existing asset keeps its lineage and the response says `reused`. |
| 3 | **A change feed.** `GET /v1/events?cursor=…&projectId=…` with `Prefer: wait=N`: `asset.created`, `asset.updated`, `run.ended`. Interim: `updatedAfter` and `sort=updated` on `GET /assets`. | A live panel; "watch a folder" nodes that start work when a teammate drops a plate. [Webhooks, a GA gate, can deliver the same log.] | Pull suits desktop clients with no public endpoint. One event log, two deliveries. |
| 4 | **Organization-owned keys.** | Shared render boxes and farms with honest attribution ("render-node-3 for Spot A"). | Already a GA gate (ADR-0027 §8) and ADR-0026's `kind: service` users. |
| 5 | **`labelIds` and `favorite` on create** (runs and uploads). | Tagging in the same request: fewer requests, no half-tagged results after a crash. [Agent and MCP proposals too.] | Labels apply when outputs materialize. |
| 6 | **Run progress.** Per output: `progress` (0 to 1, when the provider reports it), `stage`, and `queuePosition` while queued. | Real progress bars instead of elapsed time. [Web and Agent already show progress.] | The generation system owns progress internally; this exposes it. |
| 7 | **Who made it.** `createdBy` (user ID and display name) and the creating surface (`web`, `agent`, `mcp`, `api`) on assets and runs, and a `createdBy` filter on `GET /assets`. | "Show me what Ana made today" in the panel. [The web Library already has a creator filter.] | The grant kind is already recorded (ADR-0026 §4). |
| 8 | **`webUrl`** on assets and runs. | "Open in ZeroGen" without the pack knowing tenant hosts. | |
| 9 | **Draft finals over `/v1`.** Upscale a Draft output (MCP's `upscaleDraft`). | Cheap 480p drafts in Comfy, then a final of the one the artist picks. | `/v1` reports `draft.upscalable` but can't act on it. |
| 10 | **Folder by path.** `POST /folders` with `path: "SH010/anim"`, creating missing parents, returning existing folders. | Save nodes with a path widget, without list-then-create races. | Creation isn't retry-safe today (tool catalog). |
| 11 | **Higher or per-plan API run caps.** | Studios with many Comfy artists. | A knob, not a contract change. |
| 12 | **Deletes** under `library:delete`. | Nothing Comfy needs. | Leave out: destructive, and the web app covers it. Listed because the brief asked. |
| 13 | **A seed, where the provider takes one.** An optional `parameters.seed` in the models that accept it, and the seed used reported on each output. | Reproducible re-runs and true "same seed, new prompt" variations. | Low. fal reports a seed and Seedance accepts one, but coverage differs by provider, so it can only be per model. The pack's `take` works without it. |

### Declared provenance as accepted and built

The ADR-0029 amendment (#1264, decisions 1 to 14 of its "Declared uploads"
section) and its implementation, zerogeneration/platform#1329 (draft on
2026-11-01), settle gap 2. What the pack builds on:

- **Create:** `POST /v1/uploads` takes `sources: [{ asset, role? }]` (at most
  32; roles `source`, `initial-frame`, `end-frame`, `keyframe`, `reference`,
  `face-reference`, `identity`, `driver`, `mask`; default `source`),
  `tool: { name, version?, integration?: { name, version? }, models? }`,
  `prompt` (20,000 characters), `workflow` (a JSON object, at most 256 KiB
  serialized), `externalRef: { system, id }`, `occurredAt` and `naming`. Any
  of these requires `tool`. The request body may be 512 KiB.
- **Sources** are any asset the key can read, in any project; for a test key,
  only sandbox assets. They're checked at create and again at completion.
  Declaring them needs `library:read` besides `uploads:create`; no
  `runs:create` and no spend.
- **Identical bytes record nothing.** `exists` at create or `reused` at
  completion returns the existing asset with `runId: null`. If the caller
  uploaded that asset and it has no declaration, it can declare it once with
  `POST /v1/assets/{assetId}/declaration` (same fields, minus `naming`). This
  revised the create-only rule of 2026-10-27, so importers can backfill files
  they already uploaded.
- **Reads:** `declared: { tool, externalRef, occurredAt }` on list items and
  asset details; the prompt in the usual `prompt` field; lineage edges carry
  `declared: true`; the workflow only with `GET /v1/assets/{id}?includeWorkflow=true`.
  Upload responses gain `runId`.
- **Deferred in #1329:** `intermediate`. The pack keeps the `ComfyUI inputs`
  folder (decision 7) until it lands.
- **Compatible with SDK 0.2.1:** the Python models allow extra fields and the
  TypeScript types are structural, so the new response fields break neither.

Differences from the proposal below: edges aren't marked `kind: declared` (the
external step marks them); a later, once-only declaration by the uploader is
allowed; and `tool.integration` and `models` are structured as above.

What the pack's Save to Library does with it:

1. Hash the file and create the upload with `sha256` and the declaration:
   `tool: { name: "comfyui", version, integration: { name: "zerogen-nodes",
   version } }`, the upstream sources (section 4), the local model names, the
   positive prompt when the graph has one, `externalRef: { system: "comfyui",
   id: prompt_id }`, `occurredAt`, and the scrubbed UI workflow.
2. Leave the workflow out when its compact JSON exceeds 256 KiB, and say so on
   the node, rather than fail the save. That's rare: of the 644
   workflow-shaped files in ComfyUI's template packages
   (`comfyui_workflow_templates` 0.11.97), the median is 12 KB, the 95th
   percentile 111 KB, and 2 exceed 256 KiB.
3. On `exists` or `reused` with `runId: null`: if the asset has no `declared`
   and this user uploaded it, declare it; otherwise keep the existing asset
   and its lineage, and say so on the node. SDK S5 should do this step, so
   every client gets it right.
4. Show "Made in ComfyUI" in the panel from `declared.tool.name` on list items,
   and offer **Open workflow**, which reads `includeWorkflow=true` and loads
   the graph onto the canvas. That's the hand-off back from the Library into
   Comfy, for files with no embedded workflow too.

### How declared provenance would work (gap 2, as proposed on 2026-10-27)

**Today, lineage has one source of truth: the step that produced an asset.**
A generated or derived asset carries `run_id` and `step_id`. That step's
`input_refs` (`{uri: "asset://…", role, kind}`) are the asset's sources. The
graph reader walks them upward and finds uses by searching other steps' input
refs (ADR-0029 decision 4). An upload has no producing step, so the reader
treats it as a leaf (`asset-ancestry.ts`: "Uploads, missing rows, and assets
without an in-tenant run are leaves"). That's why nothing a client saves can
have lineage today.

**The proposal gives a declared upload a producing step**, instead of adding
a second place where lineage lives:

```mermaid
flowchart LR
  subgraph today["Today"]
    P1["plate.png<br/>upload"]
    F1["frame.png<br/>upload from ComfyUI<br/>no producing step, so no sources"]
  end
  subgraph proposed["With declared provenance"]
    P2["plate.png<br/>upload"] -->|"input ref<br/>role source, kind declared"| S["step: executor external<br/>tool comfyui 0.43, pack 0.2<br/>no compute, no charge"]
    S -->|"output, origin upload"| F2["frame.png"]
  end
```

1. The client creates the upload with `sources`, `tool`, and optionally
   `naming`, `intermediate` and a bounded `workflow`, sends the bytes, and
   completes it, exactly as today.
2. Completing it creates a one-step run (ADR-0029 decision 7): a
   `workflow_run` owned by the key's user and grant, in the upload's project
   and folder, with one `step_run` whose executor is a new **external** class.
   The step's `input_refs` are the declared sources, marked `kind: declared`;
   its input records the tool, versions, local model names and a reference to
   the stored workflow; it is born succeeded. The uploaded asset gets that
   `run_id` and `step_id`.
3. With `naming`, the run passes through the same admission naming
   transaction as a generation (folder lock, counter inferred from the
   folder), so the asset gets the preset's name and the shared counter.
4. Everything that reads lineage already reads steps: `/v1` lineage, MCP's
   `get_asset_graph`, the Agent, Library's References view and run ancestry.
   None of them change, except to show `declared` edges differently.

What the ADR-0029 amendment has to settle:

- **A third executor class.** Decision 1 has generative providers (billed)
  and platform executors (our compute). An external step is neither: the work
  happened elsewhere, ZeroGen only records it, it is never billed or retried,
  and it is complete when created. Classification still comes from code (the
  upload path), never from request data, as decision 1 requires.
- **The output's origin.** Decision 5 derives the kind from the executor
  class. An external step's output stays `upload`: ZeroGen didn't make it and
  can't vouch for how it was made.
- **Declared edges.** Marked `kind: declared` so every view can show a claim
  as a claim, like a declared `face-reference`.
- **Scope and trust.** Each source must be an asset the caller can read in the
  same tenant; input refs already can't cross a tenant (ADR-0029's
  invariants). Sources may sit in other projects, as upstream lineage already
  allows.
- **Dedupe.** An asset has one producing step. When the bytes already exist in
  the project, the call returns that asset as reused and records nothing new.
- **Where the run shows.** Like transform runs, which Generate's history hides
  behind "Show derived assets", external runs stay out of the Generate feed by
  default but appear in run history and the asset's details.

Why not a table of "made from" edges: every lineage reader would union two
sources with two indexes; ADR-0029 decision 2 already rejected a separate table
that records the same fact twice; and edges alone bring no naming presets,
folder filing or run history. The step costs one more row per declared upload
and, most likely, a new executor value rather than a new table; the
schema-change checklist applies either way.

### SDK

| # | Change | Why |
| --- | --- | --- |
| S1 | `download()` returns the file's metadata (`filename`, `mime_type`, `size_bytes`) with the bytes, or after writing to a path; and `download_to(dir)` names the file itself. | The node needs the media type to decode, and today a second request gets it. |
| S2 | Resumable downloads: on a dropped connection, read a fresh link and continue with `Range`. | Multi-gigabyte videos over studio Wi-Fi. |
| S3 | Response headers: `Deprecation`, `Sunset` and `RateLimit-*` on results, or an `on_response` hook. | Deprecation badges on nodes; pacing the panel by the window, as the rate-limits page asks. |
| S4 | `wait_for(…, poll=…, on_update=…)`, and a sync variant that takes a cancel event. | Progress and responsive interrupts without each client writing the loop. |
| S5 | `uploads.upload(…, declaration=…, naming=…)` with #1329's fields, which declares a reused undeclared asset the caller uploaded and reports whether the declaration was recorded; `assets.declare(asset_id, …)`; `assets.get(…, include_workflow=True)`. Add `intermediate` when it lands. Both SDKs, for parity. | One call per save, and the dedupe case handled once for every client. |
| S6 | A way to add to the `User-Agent`, such as `zerogen-nodes/0.1 zerogen-python/0.2`. | Support and usage analysis by surface, with no API change. |
| S7 | Keep the pydantic floor as low as the SDK's typing allows, and test against the pydantic ComfyUI ships. | ComfyUI pins `pydantic~=2.0`; a high floor upgrades a shared dependency in every artist's ComfyUI. |

## 8. Distribution

- **Name: `zerogen-nodes`.** The Comfy Registry's guidance is "Don't include
  'ComfyUI' in the name", so not `comfyui-zerogen`. Not plain `zerogen`
  either, though the registry would accept it: ComfyUI-Manager names the
  install folder after it (`custom_nodes/zerogen`), next to the SDK's
  `zerogen` package. ComfyUI loads a pack under its full path, so the two
  don't collide in `sys.modules`. But any launcher or pack that puts
  `custom_nodes` on `sys.path` would make `import zerogen` find the pack
  instead of the SDK, and tracebacks and support would be ambiguous. The
  publisher is `zerogen`, the display name "ZeroGen", and the repository
  `zerogeneration/zerogen-nodes`, MIT like the SDK. It's not a `packages/*`
  entry in the platform monorepo: it ships to a different registry on its
  own cadence and has no second consumer there.
- **Dependencies:** `zerogen>=0.2,<0.3` in `requirements.txt`, which
  ComfyUI-Manager installs. That brings `httpx`, which ComfyUI doesn't ship,
  plus `pydantic>=2.11` and `anyio`. ComfyUI pins `pydantic~=2.0`, so the
  SDK's floor fits but may upgrade pydantic in an older install. The registry
  forbids `eval`/`exec`, installing packages at runtime and obfuscated code,
  and ComfyUI's enterprise governance builds refuse packs that contain
  compiled bytecode. Ship plain source.
- **Entry point:** V3 only: `comfy_entrypoint()` returns a `ComfyExtension`
  whose `get_node_list()` returns the node classes. ComfyUI never calls it if
  `__init__.py` also defines `NODE_CLASS_MAPPINGS`, so the pack must not mix
  the two styles. Node IDs carry a prefix (`ZeroGen_RunVideo`), since they're
  global.
- **Layout:**

  ```text
  zerogen-nodes/
    pyproject.toml          # [project] metadata and [tool.comfy] registry fields
    requirements.txt        # zerogen>=0.2,<0.3
    __init__.py             # comfy_entrypoint(), WEB_DIRECTORY, route registration
    zerogen_nodes/
      run_nodes.py          # Image, Video, Speech, JSON
      library_nodes.py      # Load Asset, Find Assets, Save, Organize, Asset to Media
      client.py             # key resolution; per-prompt async client; route client
      journal.py            # runs by request hash, in user/__zerogen
      cache.py              # assets by ID, LRU
      media.py              # tensors and files: encode, decode, embed and scrub workflows
      provenance.py         # upstream walk over the prompt graph
      routes.py             # /zerogen/* routes for the frontend
    web/                    # built frontend (in [tool.comfy] includes): panel, settings,
                            # schema-driven settings widget, quote line, drag and drop
    tests/
  ```

  The frontend can start from Comfy's React extension template
  (`Comfy-Org/ComfyUI-React-Extension-Template`), with types from
  `@comfyorg/comfyui-frontend-types`.

- **Python:** 3.10 or later, the SDK's and ComfyUI's floor. ComfyUI's
  portable build ships Python 3.13, and its README calls 3.13 very well
  supported, so test on 3.12 and 3.13, with a smoke test on 3.14.
- **ComfyUI:** `requires-comfyui = ">=0.14.0"`. That covers async nodes
  (v0.3.45), the V3 schema (v0.3.48), protected system user directories
  (v0.3.76), the dynamic V3 types (v0.8.0) and the Node Replacement API
  (v0.14.0), which lets the pack rename or retire a node class later without
  breaking saved workflows. ComfyUI releases about weekly, and
  `comfy_api.latest` changes without notice: the versioned
  `comfy_api.v0_0_2` just re-exports it. So test each release against the
  floor and the latest ComfyUI.
- **Keeping up with the catalog:** nothing to regenerate. Node classes are
  fixed; models, schemas, presets and labels are read at runtime through the
  pack's routes and cached for 10 minutes. A pack release is needed only for a
  new capability (such as 3D) or a new `/v1` feature. That's the opposite of
  the fal pack, which generates about 1,400 node classes from a committed
  registry file, needs a restart to pick up new models, and keeps removed ones
  under a "Compatibility" category so old workflows still load.
- **Release:** a version tag publishes to the Comfy Registry with
  `comfy node publish` or Comfy's publish action, using a registry token, not
  a ZeroGen key. ComfyUI-Manager and Comfy Desktop install from the registry.
  Published versions are immutable; a bad one is deprecated on the registry
  site.

## 9. Phased plan

### How to sequence the development

Three tracks in three repositories, decoupled by the `/v1` contract, so none
waits on another:

| Track | Repository | Starts | Depends on |
| --- | --- | --- | --- |
| API gaps | `zerogen-platform` | Previews shipped; provenance (#1329) and the change feed (ADR-0031) in progress; gaps 5, 7, 8, 9 and 10 in their own sessions since 2026-11-01 | Nothing outside the platform |
| SDK | `zerogen-python` | 0.3.0 in progress since 2026-11-01: S1, S4, S6 and S7 now, S5 once #1329 deploys; TypeScript gets S5 parity | Each API addition, for its own minor release |
| Pack | `zerogen-nodes` (new) | After the section 10 decisions | SDK 0.2.0 for phase 1 |

The pack never waits on the platform: it checks for each new response field
and falls back when it's absent (no `preview`: list view; no provenance on
uploads: embedded workflow only; no change feed: polling). Each API addition
is one PR, additive under ADR-0027 §4. Each also follows the parity rule in
`apps/web/AGENTS.md`: a user-facing operation gets its tool-catalog entry,
so MCP and the Agent gain it too.

The three API gaps, smallest and safest first:

1. **Previews on asset reads.** No ADR: an additive field reusing the stored
   96 and 512 px variants and the existing 60-second URL minter. One PR, and
   MCP, the Agent and custom frontends get previews from the same projection.
   *Shipped (#1269, #1280, #1301).*
2. **Declared provenance on uploads.** The ADR-0029 amendment comes first
   (above), because it adds an executor class and settles how claims show.
   Then the API and schema change, then the web Library's display of declared
   edges and "Made in ComfyUI". Under the parity rule, MCP's `upload_file`
   should take `sources` too: assistants that edit files locally can declare
   them as well. *ADR merged (#1264); implementation in draft #1329.*
3. **The change feed.** The biggest piece, and it should be designed once with
   webhooks, a GA gate (ADR-0027 §8), as one event log with two deliveries.
   The design has to settle which events exist, ordering and cursor
   semantics, retention, project scoping, and payloads that carry only IDs, so
   every read re-checks authorization. It also has to decide whether events
   come from the existing `events` audit table or a separate outbox, since the
   feed must expose only what the Library already shows. *In progress:
   ADR-0031 is accepted in #1265 and its implementation issues are filed. It
   rejects an interim `updatedAfter` filter, so the pack polls until the feed
   ships.*

Tracking: one Linear parent issue for the ComfyUI integration under the public
API project, with a child per PR above, created once Xuelong agrees to the
plan.

**Phase 0: prerequisites.** Publish `zerogen` 0.2.0 (zerogen-python#2).
Decide section 10. Create the repository and register the `zerogen`
publisher on the Comfy Registry. The three ComfyUI points that were
*unverified* (a lazily downloading `VIDEO`, drag to canvas, labels in remote
combos) were checked on ComfyUI 0.43.0 on 2026-10-27; see section 3.

**Phase 1: run and save, no API changes.** The SDK changes S1 (download
metadata), S4 (wait with updates) and S7 (pydantic floor) land first, since
the nodes lean on them. Then: the run nodes with the model picker,
schema-driven settings, the quote line, async waits, interrupt and the
journal; Load Asset, Find Assets, Save to Library (folder at upload; labels and
favorite as follow-up calls; scrubbed workflow embedded) and Organize; key
storage in `user/__zerogen`; the asset cache. A search picker on Load Asset
stands in for the panel. Dogfood with test keys on staging, then live keys
inside ZeroGen, then a private release from Git to a few studios.

**Phase 2: the shared Library, with API gaps 1 to 3.** Previews, then the
panel with drag to canvas and the working folder. Declared provenance and
naming presets on uploads, with the intermediate flag, after the ADR-0029
amendment. The change feed for live updates. Publish to the Comfy Registry.

**Phase 3: studios.** Organization-owned keys for render boxes, run progress,
`createdBy`, `webUrl`, Draft finals, and a review of the API run cap with real
usage.

## 10. Open decisions for Xuelong

| # | Decision | Recommendation |
| --- | --- | --- |
| 1 | Node granularity: capability nodes with a runtime catalog, or a node per model? | Capability nodes. Per-model nodes need the network at import, differ by organization, and break saved workflows when models retire. |
| 1a | Model settings: one settings value drawn by the pack's frontend from `requestSchema`, or ComfyUI's `DynamicCombo` built from a cached per-organization catalog? | The pack's own widget for now. `DynamicCombo` is the built-in way and would need less frontend code, but it puts every model's schema in ComfyUI's node definitions, needs a refresh to see new models, and only got server-side validation two weeks ago (v0.40.0). Revisit once it settles. |
| 2 | How to record provenance for uploads: a one-step no-charge run (ADR-0029), or a new lineage table? | The one-step run. It brings naming presets, folder filing and run history with it. Needs an ADR-0029 amendment. |
| 3 | What origin a Comfy result shows: `upload` with declared lineage, or a new `external` origin? | Keep `upload`, mark its lineage edges as declared, and show "Made in ComfyUI" from the record. ZeroGen can't vouch for how the bytes were made. |
| 4 | Live updates: a pull change feed first, webhooks first, or polling only? | The change feed, with webhooks later on the same event log. |
| 5 | Re-queuing an identical request: reuse the earlier result (a client-side `take` number, fixed by default, plus the journal across restarts), or always pay for a new run? | Reuse. It goes further than ComfyUI's partner nodes, which default to a random seed and recharge after cache eviction, but it's what the cache promises, and it keeps duplicates out of the shared Library. Re-roll by changing `take`; ZeroGen itself has no seed. |
| 6 | What ComfyUI's Cancel does: cancel the ZeroGen run, or let it finish? | Cancel by default, with a setting to let it finish. |
| 7 | Where inputs uploaded only to feed a run go: a `ComfyUI inputs` folder now, then the `intermediate` flag? | Yes to both. |
| 8 | Whether files saved to the shared Library embed the workflow by default. | *Revised 2026-11-01:* store the scrubbed workflow server-side through the declaration (#1329), and don't embed it in files by default; a setting turns embedding on, honoring `--disable-metadata`. Files leave ZeroGen in deliveries and exports, and the server's copy doesn't. Until #1329 deploys, embed by default, as first proposed. |
| 9 | Default cost caps. | USD 2.00 per image run and USD 10.00 per video run, editable per node and in settings. *Reversed 2026-12-12:* no pack cap. An API key's spend is approved by policy (ADR-0026), and the project's and organization's limits bound it; ADR-0027 rejects per-key spend limits, so a client-side cap only confused people and blocked legitimate runs. |
| 10 | Whether the API run cap (10 per organization) should rise for Comfy-heavy studios. | Revisit with phase 1 usage before GA; consider caps per plan. |
| 11 | Who owns the pack, and whether it lives in its own repository. | Its own repository, `zerogeneration/zerogen-nodes`, released like the SDK; whoever owns the SDK owns the pack. |
| 12 | Whether to also offer the pack as a ComfyUI partner node. | No: Comfy-credit billing bypasses the organization's wallet, budgets and attribution. |
| 13 | The pack's name. | `zerogen-nodes`: the registry advises against "ComfyUI" in names, and plain `zerogen` would share a folder name with the SDK package. |
