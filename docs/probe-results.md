# Probe results: the design against a real ComfyUI

- **Date:** 2026-12-05
- **Design under test:** [design.md](design.md), its 2026-12-01 revision and
  sections 3, 5 and 6.
- **Round 1:** ComfyUI 0.18.1 (2026-04-01), frontend 1.42.8, Python 3.12.8 from
  the Windows portable build. No SDK and no network: an in-process stub stood
  in for ZeroGen.
- **Round 2:** the same install updated to ComfyUI 0.47.3 (2026-12-05) and
  frontend 1.59.15. Round 1 was rerun, and `zerogen` 0.5.0 ran inside ComfyUI
  against staging with a test key. Test keys run on placeholder media, charge
  nothing, and reach only the API sandbox.

A throwaway probe pack and its scripts did the testing. They're not in this
repository. ComfyUI ran from a scratch base directory, on its own port and
database, so the install's own nodes, models and settings were never touched.

## What changes the design

1. **A remote combo doesn't keep every saved model.** Frontend 1.42.8 replaced
   any saved value with the route's first option when a workflow loaded.
   1.59.15 keeps a value the route lists, but still replaces one it doesn't
   list, such as a retired model. Opening an old workflow can silently switch
   its model and price.
2. **A Collect wired to Submit can't collect.** With `variation` on increment,
   every queue of a graph holding Submit → Collect starts a new run, and the
   earlier run is orphaned. "Queue selected output nodes" on Collect alone did
   the same.
3. **`comfy-user` is not authentication.** Anyone who can reach the server can
   send another user's ID, and `GET /users` lists every ID. Per-user keys give
   attribution among trusted artists, not isolation.
4. **Interrupt needs a watcher around every SDK call, not only the wait.** A
   create that meets a `429` sleeps `Retry-After` (60 seconds for the run cap)
   inside the SDK, where an interrupt can't reach it unless the call is
   watched.
5. **Hidden `unique_id` doesn't give a node its own cache entry** on either
   version. `not_idempotent=True` does.
6. **The cost cap refuses at the quote too.** A quote sent with
   `maxCostMicroUsd` below the price fails with `402 cost_limit_exceeded`, so
   the quote line has to quote without the cap.

## ComfyUI checks, 0.18.1 and 0.47.3

"Same" means the probe returned the same result on both versions.

| Check | 0.18.1 | 0.47.3 | Evidence | What it means for the design |
| --- | --- | --- | --- | --- |
| 1. V3 registration | Verified | Same | `comfy_entrypoint()` returning a `ComfyExtension` loads. ComfyUI adds no prefix; the pack chose its node IDs. `/object_info` shows `python_module`, the category, `output_node` and `control_after_generate: "increment"`. Output nodes get hidden `prompt` and `extra_pnginfo` automatically. | As designed. Prefix node IDs in the pack. |
| 2. Re-rolls | Partly | Same | Front end: the control defaults to increment, and batch count 4 ran `variation` 0 to 3 with no cache hits. Fixed and re-queued: 1 execution, then a cache hit. API: the server never applies the control. The cache keeps one result per node: fixed takes A, B, A ran A twice, and one unrelated graph queued in between also forced a re-run. Hidden `unique_id`: a second node with the same inputs reused the first's result. `not_idempotent=True` gave each node its own entry. 0.47.3's default cache is now RAM pressure, not classic, and none of these results changed. | Increment works. "Fixed reuses the result" holds only for an immediate re-queue, so the journal is the real guard against paying twice. Headless callers must change `variation` themselves. Use `not_idempotent=True` on run nodes. |
| 3. Wiring settings | Partly | Same | INT, STRING and a JSON string wire from primitive nodes. STRING into COMBO is refused by the API (`return_type_mismatch`) and by the front end. The front end's legacy Primitive node can feed a combo and sweep it. `MultiType(Combo, String)` accepts wired strings but skips the options check, even for constants. **Wired values skip min, max and list checks:** a `duration` with max 20 received 99, and `PrimitiveInt`'s default randomize sent 7.2e14. DynamicCombo works in both frontends: widgets swap per option and the prompt carries `model.<field>` keys. The server checks nested values but **not the key**: an unknown key passes validation and fails at execution with `TypeError`, on 0.47.3 too. | Validate every wired value in `execute` before spending. Check the DynamicCombo key in `validate_inputs`. The design's note that DynamicCombo validation arrived in v0.40.0 doesn't cover the key. |
| 4. Async and interrupt | Partly | **Changed** | Two 4-second branches overlap (4.4 s in total). With a watcher, the interrupt is seen within 0.25 s, and history records it 0.4 to 1.3 s later, including a 0.3-second async cleanup in `finally`. Without a watcher, the interrupt is ignored: the 60-second wait ran to the end and the prompt succeeded. **`InterruptProcessingException` derives from `Exception` on 0.18.1 and from `BaseException` on 0.47.3.** A sibling branch gets `CancelledError` when the prompt tears down, and its `finally`, including awaits, still runs. | The watcher is required. Clean up in `finally` or under `except BaseException`, and never let `except Exception` swallow an interrupt on old versions. |
| 5. Submit and continue | Partly | Same | Submit returns in 0.02 s, and the next prompt starts at once. A Collect with a constant handle re-runs while its fingerprint is NaN and is cached once it's done. A blocking wait holds the queue (the next prompt waited about 7 s). **`fingerprint_inputs` receives wired inputs as `None`.** Re-queuing Submit → Collect with increment starts a new run, over the API and in the front end. **`NodeOutput(block_execution=…)` with no positional output is broken:** downstream got `None` on 0.18.1, and it raises `IndexError` on 0.47.3. With a placeholder, `NodeOutput(None, block_execution=…)`, it works on both. The front end shows a block as an "ExecutionBlocked" error. | Collect must not hang off a wire from Submit. Find runs through the journal, keyed by workflow and node. Show "still running" without an error. |
| 6. Per-user keys | Partly | Same | ComfyUI never gives node code the user: `/prompt` drops headers, and neither `extra_data` nor the hidden inputs carry it. 0.47.3's front end adds `comfy_usage_source` and `workflow_metadata.workflow_id` to `extra_data`, still with no user. A pack hook works on both versions: an aiohttp middleware appended at import time, plus an `on_prompt` handler, copies `comfy-user` into `extra_data`. Pack routes see the user through `api.fetchApi`; plain `fetch` and remote-combo requests don't. `user/__zerogen` exists, but the pack must create it. `/userdata` refused every probe: 404 for the user's own path, 403 for `../`, `..\` and `%2E%2E`, 400 for the v2 path, and 500 for `comfy-user: __zerogen`. Creating a `__zerogen` user returns 400. **But bob, sending alice's ID, read her settings.** | Per-user keys depend on an unofficial hook, which needs a test on each version. On a shared ComfyUI they give attribution, not protection. |
| 7. Headless | Verified | Same | A prompt with no `client_id` and no workflow fell back to the default destination in `user/__zerogen`. A `client_id` with no registered panel also fell back, a registered panel gave its folder, and an explicit destination won. | Detect the panel through a pack registry. A `client_id` alone is no signal, since scripts send one. |
| 8. Lists | Verified | Same | A list of 3 runs a node 3 times, concurrently when it's async. Lists of 3 and 2 give 3 calls, the shorter list repeating its last item. Picking #2 gives one call. An empty list crashes the downstream node with `TypeError`. | A list into a run node starts N runs at once. Find must block cleanly when it finds nothing. |
| 9. Lazy video | Verified | **Changed** | A pass-through node never downloads. Save Video calls `get_dimensions`, then `save_to`, for one download, and Get Video Components calls `get_components`, for one. Both nodes on the same video share one download. **0.47.3's Save Video passes `bit_depth`, `crf` and `color_space` to `save_to`.** A subclass with 0.18.1's signature fails with `TypeError`; forwarding `*args, **kwargs` works on both. | The `VideoInput` subclass must forward whatever arguments it's given. |
| 10. Remote combo | Partly; one claim refuted | **Changed** | The front end fills the combo from the pack route and adds an auto-refresh toggle and a refresh button. The button also adds a stray `"refresh": "refresh"` input to the API prompt. The server rejects remote IDs unless `validate_inputs` declares `model`, and then accepts any ID, a retired one included. **On load, 1.42.8 replaced every saved value with the first option; 1.59.15 keeps a listed value but replaces an unlisted one.** The route's request carries no `Comfy-User`. | Don't rely on `remote` to keep the saved model. Use a STRING model ID with the pack's search picker, or pack JavaScript that restores the saved value. |
| 11. Exposure | Verified, with a gap | Same | A cross-site `Origin` gets 403 on pack routes and `/prompt` (GET, POST, OPTIONS) while the Host is loopback. A non-loopback Host, as when ComfyUI is reached by LAN IP under `--listen`, skips the check: 200. With `--enable-cors-header`, it's 200. 0.47.3 adds `--offline`; `--disable-api-nodes` is now a deprecated alias. | Warn when `args.listen` has a non-loopback address, when `args.enable_cors_header` is set, or when a request's host or remote address isn't loopback. |
| 12. Floor | Partly | n/a | The design's floor is `>=0.14.0`. All the V3 pieces the design needs exist on 0.18.1. Differences from the design's 0.43.0 facts: the interrupt exception's base class, classic default cache, no `--offline`, and `--base-directory` not moving the database. That last one is fixed in 0.47.3. | Set the floor to the oldest version CI runs; 0.18.1 works with the workarounds above. |

## The SDK inside ComfyUI, 0.47.3 against staging

The probe used `bytedance/seedream-5-flash/generate`, the cheapest image model
quoted (USD 0.0234; nothing charged in test mode). It made 18 test runs
and 3 uploads in all.

| Check | Result | Evidence | What it means for the design |
| --- | --- | --- | --- |
| Install | Verified | `pip install --no-deps --target` put `zerogen` 0.5.0 (65 kB) into a scratch folder. It needs `anyio>=4.5`, `httpx>=0.27,<1`, `pydantic>=2.11,<3` and `typing-extensions>=4.12`. ComfyUI's Python already has anyio 4.9.0, httpx 0.28.1, pydantic 2.12.5 and typing_extensions 4.15.0, so nothing more was installed and nothing clashed. **The portable Python ignores `PYTHONPATH`**: its `._pth` file runs it isolated, so `PYTHONDONTWRITEBYTECODE` is ignored too. The probe appended the folder to `sys.path` and launched with `-B`. | A real install puts `zerogen` into ComfyUI's Python. ComfyUI pins `pydantic~=2.0`, and `zerogen` needs at least 2.11, so an older install would get pydantic upgraded under its other nodes. |
| One client per prompt | Verified | Two run nodes in one prompt shared one `AsyncZeroGen`, closed once when the last node finished. The next prompt got a new client on a new event loop. **A client kept across prompts failed with `RuntimeError: Event loop is closed`.** Creating a client blocks the loop for about 0.4 s, loading the TLS context. | Keep a reference-counted client per prompt, closed in `finally`. Never keep one at module level. Routes need their own client on the server's loop. |
| Interrupt and cancel | Verified | Two runs with a 40-second delay, one prompt, one interrupt. The watched run saw the interrupt at 0 s and `runs.cancel` returned `cancelled` at 1.1 s. The sibling got `CancelledError` at teardown, cancelled its run at 2.0 s, and released the client, which closed. History recorded the interrupt at 2.6 s, and the server reported both runs `cancelled`. | `wait_for(on_update=…)`, a watcher and `runs.cancel` in the error path work as designed. |
| Quote and cap | Verified, with a twist | The quote was 23,400 µUSD, with `billing.mode` `test`. With `maxCostMicroUsd: 1000`, **both the quote and the create** were refused: `402 cost_limit_exceeded`, with `details: {quotedMicroUsd: 23400, maxCostMicroUsd: 1000}`. Nothing started. | The live quote line must quote without the cap and compare, or read the price from the error's `details`. |
| Journal and idempotency | Verified | A run was created, ComfyUI was killed mid-run and restarted, and the same prompt was queued again. The journal resumed the same run, with no quote and no create. After a second restart, the journal reused the finished run. A lost create response was simulated: the run was created, but the node failed before storing its ID. The retry, with the stored `Idempotency-Key`, got the same run back. | The journal design holds. |
| List fan-out and 429 | Verified; gap found | A list of 5 into a run node ran 5 concurrent calls on one client. 4 creates were accepted within 6.4 s, since test keys allow 4 runs at once per organization. **The 5th got a `429`, and the SDK slept 60 s inside `create` before a retry succeeded** at 63.5 s; the whole prompt took 92 s. The node couldn't show "waiting for a run slot", and the create wasn't under the watcher. A rehearsed `test.reject: rate_limited` with no retries gives a `ZeroGenError`: 429, `rate_limited`, reason `request_limit`, `Retry-After: 36`, retryable. | Call create with `max_retries=0` and retry in the pack's own cancellable loop, reporting a 429 as "waiting for a run slot". Cap the fan-out, or multiply the quote by it. |
| `models.list` against the 4096 ms combo timeout | Partly | With the default page size, all 48 image models take 3 pages: 2.0 to 3.6 s server-side, and 2,990 ms seen by the browser. `limit=50` returns them in one page in 0.55 s. `limit=100` is refused (`400`, max 50). A cached route answers in 4 ms. Before the data arrives, the widget offers the default value's characters as options. | Fetch with `limit=50` and cache the result. Default paging leaves about 1 s of margin. |
| Upload and dedupe | Verified | A 64×64 PNG took `POST /uploads`, a storage `PUT`, then `complete` (1.4 s). The same bytes again took `POST /uploads` only and returned the same asset ID (0.5 s). | Dedupe works without client-side caching. |
| Lazy video | Verified | An uploaded MP4 was loaded; in one prompt it passed through without a download. In the next prompt, Save Video on the cached lazy object downloaded it once (15 kB, 0.9 s) through the sync `ZeroGen` client on the event-loop thread, and wrote an H.264 file. | Lazy downloads need the sync client or a worker thread: the object outlives its prompt's event loop. A large file blocks the loop; prefer a thread. |
| Collect against real runs | Verified | A running run: Collect blocks downstream and re-runs on every queue. Succeeded: the result, then one more execution as the fingerprint flips from NaN to stable, then cached. A rehearsed `provider_error`: Collect raises with the code. Cancelled: Collect raises. | As designed, with a pending message that isn't shown as an error. |
| Run from a list | Verified | Covered by the fan-out row: one run per list item, all at once, one client. | See fan-out. |

## Recommended design changes

These refine the 2026-12-01 revision; section numbers are design.md's.

1. **Model picker (section 3).** Use a STRING model-ID widget with the pack's
   search picker, not a `remote` combo, or restore an unlisted saved value
   from pack JavaScript. Keep `validate_inputs` on the model. The route
   fetches with `limit=50` and caches. It can't see the ComfyUI user, so it
   can't use a per-user key.
2. **Submit and continue (revision item 3).** Key submitted runs in the
   journal by workflow and node. 0.47.3's front end sends
   `extra_data.workflow_metadata.workflow_id`. Collect reads the journal
   instead of a wire. Use `NodeOutput(None, block_execution=…)` and a pending
   message that isn't shown as an error.
3. **Cache identity (section 5).** Mark run nodes `not_idempotent=True`;
   hidden `unique_id` doesn't separate them.
4. **Interrupts (section 5).** Watch every awaited SDK call: quote, create,
   waits and downloads. Create with `max_retries=0` and handle `429` in the
   pack, cancellably, as "waiting for a run slot". Clean up in `finally`.
   Catch `BaseException` for cleanup, because the interrupt's base class
   differs by version.
5. **Client lifetime (section 5).** One reference-counted `AsyncZeroGen` per
   prompt, closed when the last node releases it. A separate client for
   routes on the server loop, and the sync client or a thread for lazy
   downloads.
6. **Settings (revision item 2).** Validate wired values in `execute`.
   Validate the DynamicCombo key yourself. Use `MultiType(Combo, String)`
   where a wired string must reach a combo setting.
7. **Lists (revision item 9).** A run node fed a list starts every run at
   once, up to the organization's cap of 10 live or 4 test runs. Show the
   multiplied quote, cap the fan-out, and block cleanly on an empty list.
8. **Cost cap (section 6).** Quote without `maxCostMicroUsd`. Send it only
   with the create, and read `details.quotedMicroUsd` from a refusal.
9. **Per-user keys (revision item 5).** Document the hook it relies on, and
   that `--multi-user` gives attribution, not isolation. For real protection,
   consider a per-user token that pack JavaScript adds to `extra_data`, or
   organization keys on shared boxes.
10. **Video (section 3).** The `VideoInput` subclass forwards `*args,
    **kwargs`, because `save_to` gained parameters in 0.47.
11. **Headless (revision item 7).** Detect a panel through a pack registry
    with a heartbeat. Document that API callers vary `variation` themselves,
    and send `comfy-user` in multi-user mode.
12. **Exposure (section 6).** Warn on a non-loopback `--listen`, on
    `--enable-cors-header`, and on any request whose host or remote address
    isn't loopback.
13. **Floor (revision item 11).** Raise `requires-comfyui` to the oldest
    version CI tests. 0.18.1 and 0.47.3 both work with the changes above;
    0.14 to 0.17 are untested.

## Not tested

- ComfyUI 0.14 to 0.17, ComfyUI Desktop, Linux and macOS, and installing
  through ComfyUI-Manager or the registry.
- Live keys: real holds and charges, outputs charged after a cancel, the live
  cap of 10, and providers that can't stop an output they've started.
- Real video outputs (test runs return placeholders), large files, resumable
  downloads, previews and the change feed.
- Declared provenance on uploads, and naming presets.
- The request limit (60 per minute per key) under a panel's polling, and DNS
  rebinding against the origin check.
