// ZeroGen Nodes: the account and settings dialogs and the pickers. They call only the pack's
// routes, through api.fetchApi, which sends the comfy-user header; no key or token ever reaches
// the browser.
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const h = (tag, attrs = {}, ...kids) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
};

async function call(path, body) {
  const options = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const response = await api.fetchApi(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(new Error(data?.error?.message || response.statusText), { code: data?.error?.code });
  return data;
}

const safeUrl = (url) => (typeof url === "string" && url.startsWith("https://") ? url : null);

const CSS = `
.zg-overlay{position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:10000;display:flex;align-items:center;justify-content:center;font-family:Inter,system-ui,sans-serif}
.zg-dialog{width:520px;max-width:92vw;max-height:86vh;overflow:auto;background:#1f1f22;color:#e6e6e6;border:1px solid #3a3a40;border-radius:12px}
.zg-head{display:flex;align-items:center;gap:10px;padding:16px 20px;border-bottom:1px solid #313137}
.zg-head h2{font-size:16px;margin:0;font-weight:600;flex:1}
.zg-x{background:none;border:0;color:#aaa;font-size:20px;cursor:pointer}
.zg-body{padding:18px 20px;display:flex;flex-direction:column;gap:14px;font-size:13.5px;line-height:1.45}
.zg-body.zg-native{padding:2px 0 4px;width:480px;max-width:calc(100vw - 96px)}
.zg-muted{color:#9a9aa3;font-size:12.5px}
.zg-body a{color:#a996ff}
.zg-error{color:#ffb3b6}
.zg-warn{border-color:#8a6a1c;color:#f3d28a}
.zg-form{display:grid;grid-template-columns:150px 1fr;gap:10px 12px;align-items:start}
.zg-form>label{padding-top:8px}
.zg-btn{background:#2c2c33;border:1px solid #44444c;color:#eee;border-radius:8px;padding:8px 14px;font-size:13.5px;cursor:pointer}
.zg-btn.primary{background:#7c5cff;border-color:#7c5cff;color:#fff;font-weight:600}
.zg-row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.zg-card{background:#26262b;border:1px solid #34343a;border-radius:10px;padding:14px 16px}
.zg-code{font:600 30px/1.2 ui-monospace,Consolas,monospace;letter-spacing:4px;text-align:center;padding:14px;background:#141416;border:1px dashed #4a4a52;border-radius:10px}
.zg-input{background:#141416;border:1px solid #44444c;color:#eee;border-radius:8px;padding:8px 10px;font-size:13.5px;flex:1;min-width:0}
.zg-pill{border-radius:999px;padding:2px 9px;font-size:11.5px;font-weight:700}
.zg-pill.test{background:#e0a526;color:#1b1400}.zg-pill.live{background:#2f9e6f;color:#04150d}
.zg-pick{text-align:left;cursor:pointer;width:100%;flex:none}
.zg-pick:disabled{opacity:.5;cursor:default}
.zg-kv{display:grid;grid-template-columns:110px 1fr;gap:6px 12px;align-items:center}
.zg-kv>span:nth-child(odd){color:#9a9aa3}
.zg-dialog.grid{width:800px}
.zg-body.zg-native.grid{width:780px}
.zg-tag{font-size:11.5px;color:#f3d28a;text-align:right}
.zg-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;max-height:56vh;overflow:auto;padding:3px}
.zg-tile{display:flex;flex-direction:column;gap:5px;min-width:0;text-align:left;background:#26262b;border:1px solid #34343a;border-radius:10px;padding:6px;color:#e6e6e6;cursor:pointer;font:inherit}
.zg-tile:hover{border-color:#7c5cff}
.zg-tile:focus{outline:none}
.zg-tile:focus-visible{outline:2px solid #b7a6ff;outline-offset:2px;border-color:#7c5cff}
.zg-tile.sel{border-color:#7c5cff;background:#2d2840}
.zg-thumb{position:relative;aspect-ratio:1;border-radius:6px;overflow:hidden;background:#141416;display:flex;align-items:center;justify-content:center;color:#9a9aa3;font-size:12px;text-transform:uppercase;letter-spacing:1px}
.zg-thumb img,.zg-thumb video{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.zg-tile-name{font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.zg-tile-meta{display:flex;justify-content:flex-end}
`;

// A dialog in ComfyUI's own (extensionManager.dialog, which ComfyUI doesn't document), else in the
// pack's overlay. `dialog.shown` resolves once the body is on the page; `size` is a class such as
// "grid" for a wider one.
function modal(title, { size = "" } = {}) {
  const body = h("div", { class: `zg-body${size ? ` ${size}` : ""}` });
  let showBody;
  const dialog = { body, onClose: [], closed: false, shown: new Promise((resolve) => { showBody = resolve; }) };
  const ended = () => {
    if (dialog.closed) return;
    dialog.closed = true;
    dialog.onClose.forEach((f) => f());
  };
  const close = nativeDialog(title, body, ended, showBody, size);
  if (close) {
    dialog.close = () => { ended(); close(); };
    return dialog;
  }
  const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); dialog.close(); } };
  const overlay = h("div", { class: "zg-overlay", onmousedown: (e) => e.target === overlay && dialog.close() },
    h("div", { class: `zg-dialog${size ? ` ${size}` : ""}`, role: "dialog", "aria-modal": "true", "aria-label": title },
      h("div", { class: "zg-head" }, h("h2", {}, title), h("button", { class: "zg-x", "aria-label": "Close", onclick: () => dialog.close() }, "×")),
      body));
  dialog.close = () => { ended(); overlay.remove(); document.removeEventListener("keydown", onKey, true); };
  document.addEventListener("keydown", onKey, true);
  document.body.append(overlay);
  showBody();
  return dialog;
}

// Shows `body` in ComfyUI's dialog and returns a function that closes it, or null when there's
// no such dialog. The component renders nothing and puts the body beside itself once mounted. A
// sized dialog fits its body. The key starts with "extension-", which the store would add, since
// the closeDialog it returns looks the dialog up by the key as given.
let dialogs = 0;
function nativeDialog(title, body, ended, showBody, size) {
  const service = app.extensionManager?.dialog;
  if (typeof service?.showExtensionDialog !== "function") return null;
  body.classList.add("zg-native");
  const component = {
    name: "ZeroGenDialog",
    render: () => null,
    mounted() { this.$el?.parentElement?.append(body); showBody(); },
  };
  const key = `extension-zerogen-${++dialogs}`;
  try {
    const props = { onClose: ended, ...(size ? { size: "fit" } : {}) };
    const shown = service.showExtensionDialog({ key, title, component, props: {}, dialogComponentProps: props });
    return () => shown?.closeDialog?.();
  } catch {
    body.classList.remove("zg-native");
    return null;
  }
}

// ComfyUI's own list menu, as a combo widget opens it: LiteGraph's context menu with the "dark"
// class, which ComfyUI gives a filter box once it has more than four rows. `rows` are
// {text, value, disabled} or null for a line; `at` is where it opens, from `menuPoint`. `onPick`
// gets the row; returning true keeps the menu open. Row text is never markup.
function nativeMenu(rows, at, onPick) {
  const items = rows.map((row) => row && { content: String(row.text).replace(/</g, "‹"), disabled: !!row.disabled, row });
  const event = new MouseEvent("click", { clientX: at.x, clientY: at.y });
  // ComfyUI 1.41's filter box reads the active canvas, which is unset until the canvas is first
  // used, so a menu opened from a dialog before then would have a filter that never takes focus.
  const canvasClass = app.canvas?.constructor;
  if (canvasClass && !canvasClass.active_canvas) canvasClass.active_canvas = app.canvas;
  const menu = new LiteGraph.ContextMenu(items, {
    event,
    className: "dark",
    scale: Math.max(1, app.canvas?.ds?.scale ?? 1),
    callback(item) { return item?.row && !item.row.disabled ? onPick(item.row, this) === true : false; },
  });
  if (at.inDialog) liftOverDialog(menu.root);
  return menu;
}

// A menu opened from a pack dialog sits above it and takes the pointer, which a modal dialog
// otherwise keeps from everything outside it; ComfyUI 1.41 pins the menu's z-index with
// !important. ComfyUI 1.61's dialog also closes on a press or focus outside it and pulls focus
// back in, so the menu's own presses and focus stop at the menu.
function liftOverDialog(root) {
  root.style.setProperty("z-index", "100000", "important");
  root.style.setProperty("pointer-events", "auto", "important");
  for (const type of ["pointerdown", "focusin"]) root.addEventListener(type, (e) => e.stopPropagation());
  const keepFocus = (e) => { if (root.contains(e.relatedTarget)) e.stopPropagation(); };
  document.addEventListener("focusout", keepFocus, true);
  const closed = new MutationObserver(() => {
    if (root.isConnected) return;
    document.removeEventListener("focusout", keepFocus, true);
    closed.disconnect();
  });
  closed.observe(root.parentNode ?? document.body, { childList: true });
}

// Where a menu opened from a control in a pack dialog goes: under the control.
function pointUnder(control) {
  const rect = control.getBoundingClientRect();
  return { x: rect.left, y: rect.bottom, inDialog: true };
}

// Where a button's menu opens: at the click, which ComfyUI passes to a button's callback, or
// else under the button on the canvas. Read it when the click comes, before any await.
function menuPoint(node, widget, event) {
  const e = event?.clientX !== undefined ? event : globalThis.event;
  if (e?.clientX !== undefined && (e.clientX || e.clientY)) return { x: e.clientX, y: e.clientY };
  const rect = app.canvas.canvas.getBoundingClientRect();
  const ds = app.canvas.ds;
  const y = node.pos[1] + (widget?.last_y ?? widget?.y ?? 0) + (LiteGraph.NODE_WIDGET_HEIGHT ?? 20);
  return { x: (node.pos[0] + 15 + ds.offset[0]) * ds.scale + rect.left, y: (y + ds.offset[1]) * ds.scale + rect.top };
}

let open = null;

// The docs site's home, as the web app's help menu links it. The API address isn't shown: it's a
// setting for staging and tests (ZEROGEN_BASE_URL), not something to pick here.
const DOCS_URL = "https://docs.zerogen.com/";

function docsLink() {
  return h("a", { href: DOCS_URL, target: "_blank", rel: "noopener" }, "ZeroGen docs");
}

async function openAccount() {
  open?.close();
  const dialog = (open = modal("ZeroGen account"));
  let poll = null;
  dialog.onClose.push(() => { clearInterval(poll); open = null; });
  const show = (...nodes) => dialog.body.replaceChildren(...nodes.flat().filter(Boolean));
  const failed = (error, back) => show(h("div", { class: "zg-card zg-error" }, `${error.code ? error.code + ": " : ""}${error.message}`), h("button", { class: "zg-btn", onclick: back }, "Back"));

  show(h("div", {}, "Checking your ZeroGen account…"));
  render(await call("/zerogen/account?fresh=1").catch((e) => ({ signed_in: false, error: { message: e.message } })));

  function render(account) {
    accountChanged(); // the dialog draws after every account action, and on opening
    const warnings = (account.warnings || []).map((w) => h("div", { class: "zg-card zg-warn", role: "alert" }, w));
    if (account.signed_in) signedIn(account); else signedOut(account);
    dialog.body.prepend(...warnings);
  }

  function organizationSelect(organizations, selected) {
    return h("select", { class: "zg-input", "aria-label": "Organization", onchange: async (e) => {
      try { render(await call("/zerogen/organization", { id: e.target.value })); } catch (err) { failed(err, () => openAccount()); }
    } },
    selected ? null : h("option", { value: "", selected: true, disabled: true }, "Pick an organization"),
    organizations.map((o) => h("option", { value: o.id, selected: o.id === selected }, o.name)));
  }

  function signedOut(account) {
    const test = h("input", { type: "checkbox", id: "zg-test", checked: true });
    const key = h("input", { class: "zg-input", type: "password", placeholder: "zg_test_… or zg_live_…", autocomplete: "off", spellcheck: "false" });
    const keyMessage = h("div", { class: "zg-muted" });
    const keyBox = h("div", { class: "zg-card", hidden: true },
      h("div", { class: "zg-row" }, key, h("button", { class: "zg-btn", onclick: async () => {
        keyMessage.textContent = "Checking the key with ZeroGen…";
        try { const a = await call("/zerogen/key", { api_key: key.value }); key.value = ""; render(a); }
        catch (e) { key.value = ""; keyMessage.textContent = e.message; }
      } }, "Save key")),
      keyMessage,
      h("div", { class: "zg-muted" }, "Kept on this ComfyUI server in user/__zerogen, which ComfyUI never serves, and never shown again or saved in workflows or images."));
    show(
      h("div", {}, "Sign in to run ZeroGen models from your graphs. Runs are billed to your ZeroGen organization."),
      account.error ? h("div", { class: "zg-card zg-error" }, account.error.message) : null,
      account.warning ? h("div", { class: "zg-card zg-error" }, account.warning.message) : null,
      account.organizations?.length ? h("div", { class: "zg-card zg-row" }, "Act in", organizationSelect(account.organizations, null)) : null,
      h("div", { class: "zg-row" },
        account.sign_in_available ? h("button", { class: "zg-btn primary", onclick: () => signIn(test.checked) }, "Sign in with ZeroGen") : null,
        h("button", { class: "zg-btn", onclick: () => { keyBox.hidden = !keyBox.hidden; key.focus(); } }, "Use an API key instead")),
      account.sign_in_available && account.test_sign_in_available
        ? h("label", { class: "zg-row zg-muted", for: "zg-test" }, test, "Test mode: placeholder media, nothing charged") : null,
      keyBox,
      h("div", { class: "zg-muted" }, docsLink()));
  }

  async function signIn(test) {
    show(h("div", {}, "Starting Sign in with ZeroGen…"));
    let started;
    try { started = await call("/zerogen/signin/start", { test }); }
    catch (e) { return failed(e, () => openAccount()); }
    if (open !== dialog) {
      // Closed while starting: nobody saw the code, so end the sign-in.
      return call("/zerogen/signin/cancel", { id: started.id }).catch(() => {});
    }
    const link = safeUrl(started.verification_uri);
    const complete = safeUrl(started.verification_uri_complete) || link;
    show(
      h("div", {}, "On any device, open ", link ? h("a", { href: link, target: "_blank", rel: "noopener" }, link) : "the sign-in page", " and confirm this code:"),
      h("div", { class: "zg-code" }, started.user_code),
      h("div", { class: "zg-row" },
        complete ? h("button", { class: "zg-btn primary", onclick: () => window.open(complete, "_blank", "noopener") }, "Open the sign-in page") : null,
        h("span", { class: "zg-muted" }, "Waiting for you to confirm…")),
      h("div", {}, h("button", { class: "zg-btn", onclick: async () => {
        clearInterval(poll);
        await call("/zerogen/signin/cancel", { id: started.id }).catch(() => {});
        openAccount();
      } }, "Cancel")));
    poll = setInterval(async () => {
      let status;
      try { status = await call(`/zerogen/signin/status?id=${encodeURIComponent(started.id)}`); } catch { return; }
      if (status.state === "signed_in") { clearInterval(poll); render(await call("/zerogen/account?fresh=1")); }
      else if (status.state === "error") { clearInterval(poll); failed(status.error, () => openAccount()); }
      else if (status.state === "cancelled") { clearInterval(poll); failed({ message: "This sign-in was cancelled." }, () => openAccount()); }
    }, 1000);
  }

  function signedIn(account) {
    const test = account.mode === "test";
    const how = account.credential === "signin" ? `Signed in with ZeroGen${account.app ? ` (${account.app.name})` : ""}`
      : account.credential === "env" ? "API key from ZEROGEN_API_KEY"
      : `API key${account.key_name ? ` “${account.key_name}”` : ""}, kept on this server`;
    const organization = account.credential === "signin" && account.organizations.length > 1
      ? organizationSelect(account.organizations, account.organization.id)
      : h("b", {}, account.organization.name);
    show(
      h("div", { class: "zg-card zg-kv" },
        h("span", {}, "Organization"), organization,
        h("span", {}, "Mode"), h("span", {}, h("span", { class: `zg-pill ${test ? "test" : "live"}` }, test ? "TEST" : "LIVE"), " ",
          h("span", { class: "zg-muted" }, test ? "Placeholder media, nothing charged, your API sandbox only" : "Runs are charged to this organization")),
        h("span", {}, "Credential"), h("span", {}, how),
        h("span", {}, "Docs"), docsLink()),
      account.warning ? h("div", { class: "zg-card zg-error" }, account.warning.message) : null,
      h("div", { class: "zg-row" },
        h("button", { class: "zg-btn", onclick: () => dialog.close() }, "Done"),
        h("button", { class: "zg-btn", onclick: () => openSettings() }, "Settings…"),
        account.credential === "env" ? h("span", { class: "zg-muted" }, "Unset ZEROGEN_API_KEY to use another credential.")
          : h("button", { class: "zg-btn", onclick: async () => {
            try { render(await call("/zerogen/signout", {})); } catch (e) { failed(e, () => openAccount()); }
          } }, account.credential === "signin" ? "Sign out" : "Forget key")));
  }
}

async function openSettings() {
  open?.close();
  const dialog = (open = modal("ZeroGen settings"));
  dialog.onClose.push(() => { open = null; });
  let loaded;
  try { loaded = await call("/zerogen/settings"); }
  catch (e) { dialog.body.replaceChildren(h("div", { class: "zg-card zg-error" }, e.message)); return; }
  const { settings, defaults } = loaded;
  const text = (value, placeholder) => h("input", { class: "zg-input", type: "text", value: value ?? "", placeholder, spellcheck: "false" });
  const fields = {
    on_cancel: h("select", { class: "zg-input" },
      h("option", { value: "cancel", selected: settings.on_cancel === "cancel" }, "Cancel the ZeroGen run"),
      h("option", { value: "finish", selected: settings.on_cancel === "finish" }, "Let it finish in ZeroGen")),
    project: h("button", { class: "zg-input zg-pick", type: "button" }),
    folder: h("button", { class: "zg-input zg-pick", type: "button" }),
    inputs_folder: text(settings.inputs_folder, "Blank: Unfiled"),
  };
  // The default project and folder are picked by name and saved by ID.
  const chosen = { project: settings.project ?? "", folder: settings.folder ?? "" };
  const names = new Map();
  const shown = () => {
    fields.project.textContent = chosen.project ? names.get(chosen.project) ?? chosen.project : ORGANIZATION_DEFAULT;
    fields.folder.textContent = chosen.folder ? names.get(chosen.folder) ?? chosen.folder : "Unfiled";
    fields.folder.disabled = !chosen.project;
  };
  // The folders listed for the inputs folder: the chosen project's, else the organization's
  // default project's.
  const listedProject = async () => chosen.project || (await loadProjects()).find((p) => p.default)?.id || "";
  fields.project.onclick = (e) => openProjectPicker(pointUnder(e.currentTarget), (row) => {
    if (row.value !== chosen.project) chosen.folder = "";
    chosen.project = row.value;
    if (row.value) names.set(row.value, row.name);
    shown();
  }, ORGANIZATION_DEFAULT);
  fields.folder.onclick = (e) => openFolderPicker(chosen.project, pointUnder(e.currentTarget), (row) => {
    chosen.folder = row.id;
    if (row.id) names.set(row.id, row.value);
    shown();
  }, "Unfiled");
  const inputsPicker = h("button", { class: "zg-btn", type: "button", onclick: async (e) => {
    const at = pointUnder(e.currentTarget);
    let project = "";
    try { project = await listedProject(); } catch { /* the menu says why */ }
    openFolderPicker(project, at, (row) => { fields.inputs_folder.value = row.value; }, "Unfiled");
  } }, "Pick…");
  shown();
  if (chosen.project) {
    loadProjects().then((projects) => {
      const found = projects.find((p) => p.id === chosen.project);
      if (found) { names.set(found.id, found.name); shown(); }
    }).catch(() => {});
  }
  if (chosen.folder) {
    call(`/zerogen/folders?project=${encodeURIComponent(chosen.project)}`).then((answer) => {
      const found = answer.folders?.find((f) => f.id === chosen.folder);
      if (found) { names.set(found.id, found.path); shown(); }
    }).catch(() => {});
  }
  const message = h("div", { class: "zg-muted" });
  const row = (label, name, hint, control = fields[name]) => [h("label", {}, label), h("div", {}, control, hint ? h("div", { class: "zg-muted" }, hint) : null)];
  const save = async () => {
    const value = (name) => fields[name].value.trim();
    try {
      await call("/zerogen/settings", {
        on_cancel: value("on_cancel"),
        project: chosen.project || null,
        folder: chosen.folder || null,
        inputs_folder: value("inputs_folder") || null,
      });
      accountChanged();
      message.className = "zg-muted";
      message.textContent = "Saved.";
    } catch (e) {
      message.className = "zg-error";
      message.textContent = e.message;
    }
  };
  dialog.body.replaceChildren(
    h("div", { class: "zg-form" },
      ...row("ComfyUI's Cancel", "on_cancel", "Outputs a provider already finished are kept and charged either way."),
      ...row("Default project", "project", "Where results go when a node names none, such as from scripts."),
      ...row("Default folder", "folder", "In the default project."),
      ...row("Inputs folder", "inputs_folder", `Local media a run node uploads is filed here, in the run's project. Default "${defaults.inputs_folder}". The test sandbox has no folders.`, h("div", { class: "zg-row" }, fields.inputs_folder, inputsPicker))),
    message,
    h("div", { class: "zg-row" },
      h("button", { class: "zg-btn primary", onclick: save }, "Save"),
      h("button", { class: "zg-btn", onclick: () => openAccount() }, "Account…"),
      h("button", { class: "zg-btn", onclick: () => dialog.close() }, "Close")),
    h("div", { class: "zg-muted" }, "These settings are local to this ComfyUI server."));
}

// A ZeroGen section in ComfyUI's Settings dialog. ComfyUI draws a row by calling its `type`;
// these rows store nothing, so they never call the setter it passes. A button closes Settings
// (which has no public close; Escape does it) and then opens the pack's own dialog.
function settingsButton(label, command) {
  return h("button", { class: "zg-btn", type: "button", onclick: () => {
    (document.activeElement || document.body).dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", bubbles: true }));
    setTimeout(() => app.extensionManager.command.execute(command), 250);
  } }, label);
}

function accountSetting() {
  const status = h("span", {}, "Checking…");
  call("/zerogen/account").then((account) => {
    status.textContent = account.signed_in
      ? `Signed in to ${account.organization?.name ?? "ZeroGen"}${account.mode === "test" ? " (test)" : ""}`
      : "Signed out";
  }, () => { status.textContent = "Signed out"; });
  return h("div", { class: "zg-row" }, status, settingsButton("Manage…", "zerogen.account"));
}

// The model picker fills a STRING model-ID widget. A remote combo would drop a saved ID the list
// doesn't contain when a workflow loads; a string keeps it, and the node checks it when run.
const PICKER = "zerogen_model_picker"; // models.PICKER: the input option naming the capability

// Rows "Name · operation", in the catalog's order, from the pack's catalog cache.
async function openModelPicker(node, widget, capability, at) {
  const rows = await menuRows(async () => (await call(`/zerogen/models?capability=${encodeURIComponent(capability)}`)).models
    .map((m) => ({ text: `${m.name} · ${m.operation}${m.status === "deprecated" ? " (deprecated)" : ""}`, value: m.id })));
  nativeMenu(rows, at, (row) => {
    if (row.account) return openAccount();
    widget.value = row.value;
    widget.callback?.(row.value);
    node.setDirtyCanvas?.(true, true);
  });
}

// A menu's rows from `load`, or its refusal as one row, with the account for a sign-in.
async function menuRows(load) {
  try {
    const rows = await load();
    return rows.length ? rows : [{ text: "Nothing to pick", disabled: true }];
  } catch (e) {
    const rows = [{ text: e.message, disabled: true }];
    if (e.code === "not_signed_in") rows.push({ text: "Open the ZeroGen account…", account: true });
    return rows;
  }
}

function addModelPickers(nodeType, nodeData) {
  const inputs = { ...nodeData.input?.required, ...nodeData.input?.optional };
  const pickers = Object.entries(inputs).filter(([, spec]) => spec?.[1]?.[PICKER]).map(([name, spec]) => [name, spec[1][PICKER]]);
  if (!pickers.length) return;
  const created = nodeType.prototype.onNodeCreated;
  nodeType.prototype.onNodeCreated = function () {
    const result = created?.apply(this, arguments);
    for (const [name, capability] of pickers) {
      const widget = this.widgets?.find((w) => w.name === name);
      if (!widget) continue;
      const button = addButtonAfter(this, widget, "Pick model…", (value, canvas, node, pos, event) => openModelPicker(this, widget, capability, menuPoint(this, button, event)));
    }
    return result;
  };
}

// A picker's button, under the widget it fills. It's in neither the workflow (serialize) nor the
// API prompt (options.serialize).
function addButtonAfter(node, widget, label, onClick) {
  const button = node.addWidget("button", label, null, onClick, { serialize: false });
  button.serialize = false;
  node.widgets.splice(node.widgets.indexOf(button), 1);
  node.widgets.splice(node.widgets.indexOf(widget) + 1, 0, button);
  return button;
}

// ComfyUI 0.18.1's front end (1.41) saves each widget's value at the widget's index, leaving a
// hole for each button, but loads the values in order over the widgets it saves, so every value
// after a button would land one widget early. The pack's nodes save their values in order, as
// newer front ends do, and drop the holes from a workflow saved with them.
function keepWidgetValuesInOrder(nodeType) {
  const serialize = nodeType.prototype.onSerialize;
  const configure = nodeType.prototype.configure;
  nodeType.prototype.onSerialize = function (data) {
    serialize?.apply(this, arguments);
    data.widgets_values = valuesInOrder(this, data.widgets_values);
  };
  nodeType.prototype.configure = function (data, ...rest) {
    const values = valuesInOrder(this, data?.widgets_values);
    return configure.call(this, values === data?.widgets_values ? data : { ...data, widgets_values: values }, ...rest);
  };
}

function valuesInOrder(node, values) {
  const widgets = node.widgets ?? [];
  if (!Array.isArray(values) || values.length <= widgets.filter((w) => w.serialize !== false).length) return values;
  return values.filter((_, i) => widgets[i]?.serialize !== false);
}

// The project and folder pickers fill STRING widgets too (library.py): project holds a project ID,
// shown by name on the button beside it, and folder holds a path, made when the node runs.
const PROJECT_PICKER = "zerogen_project_picker"; // library.PROJECT_PICKER
const FOLDER_PICKER = "zerogen_folder_picker"; // library.FOLDER_PICKER: names the node's project input
const PROJECTS_MS = 60000; // how long the names on nodes go before asking again (the server caches)

// What the front end keeps from the account: quotes by node values, project names. An account,
// organization or settings change can change both, so it asks again.
let quoteEpoch = 0;
function accountChanged() {
  quoteEpoch += 1;
  projectList = null;
}

let projectList = null;
let projectsAt = 0;
function loadProjects(fresh = false) {
  if (fresh || !projectList || Date.now() - projectsAt > PROJECTS_MS) {
    projectsAt = Date.now();
    projectList = call(`/zerogen/projects${fresh ? "?fresh=1" : ""}`).then((r) => r.projects);
    projectList.catch(() => {});
  }
  return projectList;
}

function setValue(node, widget, value) {
  widget.value = value;
  widget.callback?.(value);
  node.setDirtyCanvas?.(true, true);
  refreshLabels();
}

// The settings' blank project: the organization's default project (a test credential's sandbox).
const ORGANIZATION_DEFAULT = "Organization default";

// `none` (blank: the default) first, then the projects by name, the sandbox tagged. `pick` gets
// the row: `value` is the project's ID, `name` its name.
async function openProjectPicker(at, pick, none = "Default project") {
  const rows = await menuRows(async () => [
    { text: none, value: "" },
    ...(await loadProjects(true)).map((p) => ({ text: `${p.name}${p.sandbox ? " (test sandbox)" : ""}`, value: p.id, name: p.name })),
  ]);
  nativeMenu(rows, at, (row) => (row.account ? openAccount() : pick(row)));
}

// The folders of `project` by path; blank lists the default project's (the settings', else the
// organization's). `none` is the first row. `pick` gets the row: `value` is the path, `id` the
// folder's ID. A new path is typed instead; whoever files into it makes it.
async function openFolderPicker(project, at, pick, none = "No folder") {
  const rows = await menuRows(async () => {
    const answer = await call(`/zerogen/folders?project=${encodeURIComponent(project)}`);
    if (answer.sandbox) return [{ text: "Your test sandbox has no folders", disabled: true }];
    return [
      { text: none, value: "", id: "" },
      ...answer.folders.map((f) => ({ text: f.path, value: f.path, id: f.id })),
      answer.folders.length ? null : { text: "No folders yet: type a path", disabled: true },
    ].filter((row) => row !== null);
  });
  nativeMenu(rows, at, (row) => (row.account ? openAccount() : pick(row)));
}

// The project a node's folder picker lists: its project widget's, or blank (the default) when
// that's wired or the node has none.
function nodeProject(node, projectName) {
  if (!projectName || isWired(node, projectName)) return "";
  return String(node.widgets?.find((w) => w.name === projectName)?.value ?? "").trim();
}

function pickerFailed(list, e) {
  list.replaceChildren(h("div", { class: "zg-card zg-error" }, e.message));
  if (e.code === "not_signed_in") list.append(h("div", {}, h("button", { class: "zg-btn", onclick: () => openAccount() }, "Open the ZeroGen account")));
}

// The asset picker fills Load Asset's STRING asset_id (library.py), searching the Library a page at a
// time, as a grid of previews. Names and labels are untrusted, so they're only ever text. Previews
// come through the pack (previews.py) by a path that expires; no signed URL reaches the page.
const ASSET_PICKER = "zerogen_asset_picker"; // library.ASSET_PICKER
const PREVIEW_ROUTE = "/zerogen/preview/"; // previews.ROUTE
const SEARCH_DELAY_MS = 300;
const PREVIEW_EARLY_MS = 15000; // re-read a page this long before its previews expire

// Reads each preview once, with the ComfyUI user's header, which the pack checks, and shows it from
// a blob URL that's revoked when the dialog closes.
function previewLoader(dialog) {
  const loaded = new Map();
  dialog.onClose.push(() => { for (const url of loaded.values()) url.then((u) => u && URL.revokeObjectURL(u)); });
  return (path) => {
    if (typeof path !== "string" || !path.startsWith(PREVIEW_ROUTE)) return Promise.resolve(null);
    if (!loaded.has(path)) {
      loaded.set(path, api.fetchApi(path).then(async (response) => {
        if (!response.ok) throw new Error(`The preview answered ${response.status}.`);
        return URL.createObjectURL(await response.blob());
      }));
    }
    return loaded.get(path);
  };
}

function assetThumb(a, load, onFail) {
  const thumb = h("div", { class: "zg-thumb" }, h("span", {}, a.type));
  load(a.preview?.image_512_url).then((url) => {
    if (!url) return;
    const img = h("img", { alt: "", decoding: "async", draggable: "false" });
    img.addEventListener("error", () => img.remove(), { once: true });
    img.src = url;
    thumb.append(img);
  }, onFail);
  const video = a.type === "video" ? a.preview?.video_url : null;
  if (video) {
    thumb.zerogenPlay = (on) => {
      thumb.querySelector("video")?.remove();
      if (!on) return;
      const player = h("video", { loop: true, playsinline: true, preload: "auto", "aria-hidden": "true" });
      player.muted = true;
      thumb.append(player);
      load(video).then((url) => {
        if (!url || !player.isConnected) return;
        player.addEventListener("error", () => player.remove(), { once: true });
        player.src = url;
        player.play().catch(() => {});
      }, () => player.remove());
    };
  }
  return thumb;
}

async function openAssetPicker(node, widget) {
  open?.close();
  const dialog = (open = modal("Pick a ZeroGen asset", { size: "grid" }));
  const preview = previewLoader(dialog);
  const search = h("input", { class: "zg-input", placeholder: "Search names", "aria-label": "Search assets", spellcheck: "false" });
  const type = h("select", { class: "zg-input", style: "flex:none;width:110px", "aria-label": "Type" },
    h("option", { value: "" }, "Any type"), h("option", { value: "image" }, "Images"), h("option", { value: "video" }, "Videos"), h("option", { value: "audio" }, "Audio"));
  const project = h("select", { class: "zg-input", style: "flex:none;width:180px", "aria-label": "Project" }, h("option", { value: "" }, "All projects"));
  const favorite = h("input", { type: "checkbox" });
  const grid = h("div", { class: "zg-grid", role: "listbox", "aria-label": "Assets" }, h("div", { class: "zg-muted" }, "Reading your Library…"));
  const note = h("div", { class: "zg-muted" });
  const more = h("button", { class: "zg-btn", hidden: true }, "More");
  dialog.body.replaceChildren(h("div", { class: "zg-row" }, search, type, project, h("label", { class: "zg-row", style: "gap:6px" }, favorite, "Favorites")), grid, h("div", { class: "zg-row" }, note, more));
  dialog.shown.then(() => search.focus());
  const names = {};
  loadProjects().then((projects) => {
    for (const p of projects) { names[p.id] = p.name; project.append(h("option", { value: p.id }, p.name)); }
  }, () => {});
  const current = String(widget.value ?? "").trim();
  const choose = (a) => { assetNames.set(a.id, a.name); setValue(node, widget, a.id); dialog.close(); };

  // Each page read keeps its query and cursor, so it can be read again for fresh preview URLs.
  let pages = [], cursor = null, asked = 0, timer = null, closed = false;
  const rows = () => pages.flatMap((p) => p.rows);
  const stopPages = () => { for (const p of pages) clearTimeout(p.expiry); };
  dialog.onClose.push(() => { open = null; closed = true; clearTimeout(timer); stopPages(); asked += 1; });

  const tiles = () => [...grid.querySelectorAll('[role="option"]')];
  const focusTile = (tile) => {
    for (const t of tiles()) t.tabIndex = t === tile ? 0 : -1;
    tile.focus();
    tile.scrollIntoView({ block: "nearest" });
  };
  const columns = () => {
    const all = tiles();
    const top = all[0]?.offsetTop;
    const n = all.findIndex((t) => t.offsetTop !== top);
    return n > 0 ? n : Math.max(all.length, 1);
  };
  const tile = (a, page) => {
    const thumb = assetThumb(a, preview, () => reread(page));
    const detail = [a.id, names[a.project_id], ...a.labels].filter(Boolean).join(" · ");
    const el = h("button", { class: `zg-tile${a.id === current ? " sel" : ""}`, role: "option", "aria-selected": a.id === current ? "true" : "false", title: detail, tabindex: "-1", onclick: () => choose(a) },
      thumb,
      h("span", { class: "zg-tile-name" }, a.name),
      h("span", { class: "zg-tile-meta" }, h("span", { class: "zg-tag" }, `${a.favorite ? "★ " : ""}${a.type}`)));
    el.zerogenAsset = a;
    if (thumb.zerogenPlay) {
      for (const on of ["mouseenter", "focus"]) el.addEventListener(on, () => thumb.zerogenPlay(true));
      for (const off of ["mouseleave", "blur"]) el.addEventListener(off, () => thumb.zerogenPlay(false));
    }
    return el;
  };
  const draw = () => {
    const focused = document.activeElement?.zerogenAsset?.id;
    const shown = pages.flatMap((p) => p.rows.map((a) => tile(a, p)));
    grid.replaceChildren(...shown);
    if (!shown.length) grid.replaceChildren(h("div", { class: "zg-muted" }, search.value.trim().length === 1 ? "Type two letters or more." : "No asset matches."));
    const all = tiles();
    const home = all.find((t) => t.zerogenAsset.id === focused) || all.find((t) => t.classList.contains("sel")) || all[0];
    if (home) home.tabIndex = 0;
    if (focused && home?.zerogenAsset.id === focused) home.focus();
    more.hidden = !cursor;
    note.textContent = `${rows().length}${cursor ? "+" : ""} assets, newest first.`;
  };
  // Previews expire about five minutes after a read: read the page again shortly before.
  const watchExpiry = (page) => {
    clearTimeout(page.expiry);
    const ends = page.rows.map((a) => Date.parse(a.preview?.expires_at ?? "")).filter((t) => !Number.isNaN(t));
    if (!ends.length) return;
    page.expiry = setTimeout(() => reread(page), Math.max(Math.min(...ends) - Date.now() - PREVIEW_EARLY_MS, 1000));
  };
  const reread = async (page) => {
    if (closed || page.rereading || page.reread >= 2) return; // a preview that fails twice stays a plain tile
    page.rereading = true;
    page.reread = (page.reread ?? 0) + 1;
    try {
      const fresh = await call(`/zerogen/assets?${page.params}`);
      if (closed || !pages.includes(page)) return;
      page.rows = fresh.assets;
      watchExpiry(page);
      draw();
    } catch { /* keep the tiles as they are */ } finally { page.rereading = false; }
  };
  const load = async (after) => {
    const ask = ++asked;
    const q = search.value.trim();
    const params = new URLSearchParams({ project: project.value, type: type.value });
    if (q.length >= 2) params.set("q", q);
    if (favorite.checked) params.set("favorite", "1");
    if (after) params.set("cursor", after);
    if (!after) grid.replaceChildren(h("div", { class: "zg-muted" }, "Searching your Library…"));
    let page;
    try { page = await call(`/zerogen/assets?${params}`); } catch (e) { if (ask === asked) pickerFailed(grid, e); return; }
    if (ask !== asked) return;
    if (!after) { stopPages(); pages = []; }
    const read = { params: params.toString(), rows: page.assets, expiry: null, reread: 0, rereading: false };
    pages.push(read);
    cursor = page.next_cursor;
    watchExpiry(read);
    draw();
  };
  grid.addEventListener("keydown", (e) => {
    const all = tiles();
    const at = all.indexOf(document.activeElement);
    if (at < 0) return;
    const step = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: columns(), ArrowUp: -columns(), Home: -at, End: all.length - 1 - at }[e.key];
    if (step !== undefined) {
      e.preventDefault();
      focusTile(all[Math.min(Math.max(at + step, 0), all.length - 1)]);
    } else if (e.key === "Enter") {
      e.preventDefault();
      choose(all[at].zerogenAsset);
    }
  });
  search.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => load(null), SEARCH_DELAY_MS); });
  search.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && rows().length) choose(rows()[0]);
    else if (e.key === "ArrowDown" && tiles().length) { e.preventDefault(); focusTile(tiles().find((t) => t.tabIndex === 0) || tiles()[0]); }
  });
  for (const control of [type, project, favorite]) control.addEventListener("change", () => load(null));
  more.onclick = () => load(cursor);
  load(null);
}

const assetNames = new Map(); // asset ID: its name, or a promise of it (null when it can't be read)
function assetName(id) {
  if (!assetNames.has(id)) assetNames.set(id, call(`/zerogen/asset?id=${encodeURIComponent(id)}`).then((a) => a.name, () => null));
  return assetNames.get(id);
}

// The labels picker checks the organization's labels by name into a STRING of names separated by
// commas, matched ignoring case, as the node matches them. A pick keeps the menu open for the next.
// A typed name the organization doesn't have stays, and the node says so when it runs.
const LABELS_PICKER = "zerogen_labels_picker"; // library.LABELS_PICKER

async function openLabelsPicker(node, widget, at) {
  const names = () => String(widget.value ?? "").split(",").map((n) => n.trim()).filter(Boolean);
  const has = (name) => names().some((n) => n.toLowerCase() === name.toLowerCase());
  const text = (name) => `${has(name) ? "☑" : "☐"} ${name}`;
  const rows = await menuRows(async () => (await call("/zerogen/labels")).labels.map((name) => ({ text: text(name), name })));
  nativeMenu(rows, at, (row, entry) => {
    if (row.account) return openAccount();
    const kept = names().filter((n) => n.toLowerCase() !== row.name.toLowerCase());
    setValue(node, widget, (has(row.name) ? kept : [...kept, row.name]).join(", "));
    entry.textContent = text(row.name);
    return true;
  });
}

// What a pack node outputs, as far as the front end knows, for the quote: Load Asset's picked ID,
// unless its asset socket is wired, else the IDs from the node's last executed message.
function knownAssets(graph, id) {
  const node = graph?.getNodeById(id);
  const wired = isWired(node, "asset");
  const picked = wired ? "" : String(node?.zerogenAssets?.[0]?.widget.value ?? "").trim();
  return picked ? [picked] : lastAssets.get(String(id));
}

const labelled = new Set();

function addLibraryPickers(nodeType, nodeData) {
  const inputs = { ...nodeData.input?.required, ...nodeData.input?.optional };
  const projects = Object.entries(inputs).filter(([, spec]) => spec?.[1]?.[PROJECT_PICKER]).map(([name]) => name);
  const folders = Object.entries(inputs).filter(([, spec]) => spec?.[1]?.[FOLDER_PICKER] != null).map(([name, spec]) => [name, spec[1][FOLDER_PICKER]]);
  const assets = Object.entries(inputs).filter(([, spec]) => spec?.[1]?.[ASSET_PICKER]).map(([name]) => name);
  const labels = Object.entries(inputs).filter(([, spec]) => spec?.[1]?.[LABELS_PICKER]).map(([name]) => name);
  if (!projects.length && !folders.length && !assets.length && !labels.length) return;
  const created = nodeType.prototype.onNodeCreated;
  const removed = nodeType.prototype.onRemoved;
  nodeType.prototype.onNodeCreated = function () {
    const result = created?.apply(this, arguments);
    this.zerogenProjects = [];
    for (const name of projects) {
      const widget = this.widgets?.find((w) => w.name === name);
      if (!widget) continue;
      const button = addButtonAfter(this, widget, "Pick project…", (v, c, n, p, event) => openProjectPicker(menuPoint(this, button, event), (row) => setValue(this, widget, row.value)));
      this.zerogenProjects.push({ widget, button });
    }
    for (const [name, projectName] of folders) {
      const widget = this.widgets?.find((w) => w.name === name);
      if (!widget) continue;
      const button = addButtonAfter(this, widget, "Pick folder…", (v, c, n, p, event) => openFolderPicker(nodeProject(this, projectName), menuPoint(this, button, event), (row) => setValue(this, widget, row.value)));
    }
    this.zerogenAssets = [];
    for (const name of assets) {
      const widget = this.widgets?.find((w) => w.name === name);
      if (widget) this.zerogenAssets.push({ widget, button: addButtonAfter(this, widget, "Pick asset…", () => openAssetPicker(this, widget)) });
    }
    for (const name of labels) {
      const widget = this.widgets?.find((w) => w.name === name);
      if (!widget) continue;
      const button = addButtonAfter(this, widget, "Pick labels…", (v, c, n, p, event) => openLabelsPicker(this, widget, menuPoint(this, button, event)));
    }
    labelled.add(this);
    return result;
  };
  nodeType.prototype.onRemoved = function () {
    labelled.delete(this);
    return removed?.apply(this, arguments);
  };
}

// The project and asset buttons name the node's project and asset, so nobody reads IDs.
function refreshLabels() {
  refreshProjectLabels();
  refreshAssetLabels();
}

async function refreshAssetLabels() {
  for (const node of labelled) {
    for (const { widget, button } of node.zerogenAssets ?? []) {
      const id = String(widget.value ?? "").trim();
      const name = id ? await assetName(id) : null;
      const label = name ? `Asset: ${name} (pick…)` : "Pick asset…";
      if (button.label !== label) { button.label = label; node.setDirtyCanvas?.(true, true); }
    }
  }
}

async function refreshProjectLabels() {
  const pairs = [...labelled].flatMap((node) => (node.zerogenProjects ?? []).map((pair) => [node, pair]));
  if (!pairs.length) return;
  let projects = null;
  if (pairs.some(([, { widget }]) => String(widget.value ?? "").trim())) {
    try { projects = await loadProjects(); } catch { projects = null; }
  }
  for (const [node, { widget, button }] of pairs) {
    const id = String(widget.value ?? "").trim();
    const found = projects?.find((p) => p.id === id);
    const label = !id ? "Project: default (pick…)" : found ? `Project: ${found.name} (pick…)` : "Pick project…";
    if (button.label !== label) { button.label = label; node.setDirtyCanvas?.(true, true); }
  }
}

setInterval(refreshLabels, 1000);

// The line under each pack node (zerogen_status): what the node last did, from the pack's own
// status event (host.STATUS_EVENT). On a run node it shows the quote (design section 6) until a
// run says what it's doing, and again once a value changes. ComfyUI's own progress text isn't
// used: it adds a text box that grows the node over its neighbours and repeats the line. The line
// keeps one height, wrapping to two rows and cutting the rest with an ellipsis; its value and
// tooltip hold the whole text.
const STATUS_EVENT = "zerogen.status"; // host.STATUS_EVENT
const LINE_ROWS = 2;
const LINE_ROW_PX = 16;

function addStatusLine(nodeType, nodeData) {
  if (!nodeData.category?.startsWith("ZeroGen")) return;
  const created = nodeType.prototype.onNodeCreated;
  nodeType.prototype.onNodeCreated = function () {
    const result = created?.apply(this, arguments);
    const state = (this.zerogenLine = this.zerogenQuote ?? { text: "", status: null });
    const line = this.addCustomWidget({
      name: "zerogen_status",
      type: "zerogen_status",
      value: "",
      options: { serialize: false },
      serialize: false,
      computeSize: (width) => [width, LINE_ROWS * LINE_ROW_PX + 6],
      draw(ctx, node, width, y) {
        const status = state.status !== null;
        const text = lineText(state);
        line.value = text;
        ctx.save();
        ctx.font = "12px Inter, system-ui, sans-serif";
        ctx.fillStyle = status ? (globalThis.LiteGraph?.WIDGET_TEXT_COLOR ?? "#dddde2")
          : (globalThis.LiteGraph?.WIDGET_SECONDARY_TEXT_COLOR ?? "#9a9aa2");
        const { rows, cut } = fitRows(ctx, text.replace(/^ZeroGen: /, ""), width - 30, LINE_ROWS);
        rows.forEach((row, i) => ctx.fillText(row, 15, y + 15 + i * LINE_ROW_PX));
        line.tooltip = (status && state.full) || (cut ? text : undefined);
        ctx.restore();
      },
    });
    line.serialize = false;
    // Room for the line now, so the node doesn't grow later, on its own or when a workflow loads.
    const [width, height] = this.computeSize();
    this.setSize([Math.max(this.size[0], width), Math.max(this.size[1], height)]);
    return result;
  };
}

function lineText(state) {
  return state.status ?? state.text;
}

// The line's value is its whole text, kept current without a draw, for tests and scripts.
function lineChanged(node) {
  const line = node.widgets?.find((w) => w.name === "zerogen_status");
  if (line && node.zerogenLine) line.value = lineText(node.zerogenLine);
  node.setDirtyCanvas?.(true, true);
}

// `text` in at most `rows` rows of `width`, broken between words where it can be; when it doesn't
// fit, the last row ends in an ellipsis. Never squeezed: fillText gets no maxWidth.
function fitRows(ctx, text, width, rows) {
  const fits = (t) => ctx.measureText(t).width <= width;
  const out = [];
  let rest = text.trim();
  while (rest && out.length < rows) {
    let end = rest.length;
    if (!fits(rest)) {
      let lo = 1;
      let hi = rest.length;
      while (lo < hi) {
        const mid = (lo + hi + 1) >> 1;
        if (fits(rest.slice(0, mid))) lo = mid; else hi = mid - 1;
      }
      const space = rest.lastIndexOf(" ", lo);
      end = space > 0 ? space : lo;
    }
    out.push(rest.slice(0, end).trimEnd());
    rest = rest.slice(end).trimStart();
  }
  if (rest && out.length) {
    let last = out[out.length - 1];
    while (last && !fits(`${last}…`)) last = last.slice(0, -1);
    out[out.length - 1] = `${last.trimEnd()}…`;
  }
  return { rows: out, cut: Boolean(rest) };
}

// The quote: what a run node's values would cost, asked 1.5 s after the last change. The server
// caches quotes by the request's hash. A run node is one with a model picker and a settings value;
// a value it doesn't have is left out.
const QUOTE_VALUES = ["model_id", "prompt", "aspect_ratio", "resolution", "count", "duration_seconds", "size", "settings"];
const QUOTE_ROLES = ["source", "reference", "mask", "start_frame", "end_frame"];
const QUOTE_DELAY_MS = 1500;
const quoted = new Set();

function addQuoteLine(nodeType, nodeData) {
  const inputs = { ...nodeData.input?.required, ...nodeData.input?.optional };
  const capability = inputs.model_id?.[1]?.[PICKER];
  if (!capability || !inputs.settings) return;
  const created = nodeType.prototype.onNodeCreated;
  const removed = nodeType.prototype.onRemoved;
  nodeType.prototype.onNodeCreated = function () {
    const result = created?.apply(this, arguments);
    this.zerogenQuote = { capability, text: "Quote: pick a model", status: null, full: null, key: null, fieldsKey: null, timer: null, asked: 0 };
    quoted.add(this);
    return result;
  };
  nodeType.prototype.onRemoved = function () {
    quoted.delete(this);
    clearTimeout(this.zerogenQuote?.timer);
    return removed?.apply(this, arguments);
  };
}

function quoteValues(node) {
  const values = {};
  for (const name of QUOTE_VALUES) {
    const widget = node.widgets?.find((w) => w.name === name);
    if (isWired(node, name)) return null; // a wired value is known only when the node runs
    if (widget) values[name] = widget.value;
  }
  Object.assign(values, quoteInputs(node));
  return values;
}

// The linked inputs a quote can price: Library assets from another pack node, by the IDs it last
// output. Local media (IMAGE, VIDEO, AUDIO, MASK) is uploaded only when the node runs, and a node
// that hasn't run has no IDs yet; `pending` says which, local media first.
const ASSET_TYPE = "ZEROGEN_ASSET";
const lastAssets = new Map(); // node ID: the asset IDs from its last executed message (nodes.ASSETS_UI)

function quoteInputs(node) {
  const inputs = {};
  let pending = null;
  for (const role of QUOTE_ROLES) {
    const into = inputLink(node, inputSlot(node, role));
    if (!into) continue;
    const link = sourceLink(node.graph ?? app.graph, into);
    if (link?.type !== ASSET_TYPE) { pending = "upload"; continue; }
    const ids = knownAssets(node.graph ?? app.graph, link.origin_id);
    if (ids?.length) inputs[role] = ids;
    else pending ??= "run";
  }
  return { inputs, pending };
}

// A link into a socket, followed back through any Reroute nodes to the node it comes from.
function sourceLink(graph, link) {
  for (let hops = 0; link && hops < 16; hops += 1) {
    const origin = graph?.getNodeById(link.origin_id);
    if (origin?.type !== "Reroute") return link;
    link = inputLink(origin, 0);
  }
  return link;
}

// A node's inputs by name. ComfyUI 1.61 warns on reading `input.link`; isInputConnected and
// getInputLink answer on 1.41 too.
function inputSlot(node, name) {
  return node?.inputs?.findIndex((input) => input.name === name) ?? -1;
}

function isWired(node, name) {
  const slot = inputSlot(node, name);
  return slot >= 0 && !!node.isInputConnected?.(slot);
}

function inputLink(node, slot) {
  return slot >= 0 && node.isInputConnected?.(slot) ? node.getInputLink?.(slot) ?? null : null;
}

function keepAssets({ detail }) {
  const ids = detail?.output?.zerogen_assets;
  if (Array.isArray(ids)) lastAssets.set(String(detail.display_node ?? detail.node), ids.filter((id) => typeof id === "string"));
}

// The common widgets a model may or may not take, as `fields.py` names them.
const FIELD_WIDGETS = ["aspect_ratio", "resolution", "count", "duration_seconds", "size"];

// Disables each common widget the node's model doesn't take, so its value isn't sent, and lists
// the values the model takes in the others' tooltips. Unknown (no model yet, a wired model, not
// signed in): every widget stays as it is.
function refreshFields(node) {
  const state = node.zerogenQuote;
  const wired = node.inputs?.some((input) => input.name === "model_id" && input.link != null);
  const id = wired ? "" : String(node.widgets?.find((w) => w.name === "model_id")?.value ?? "").trim();
  const key = JSON.stringify([quoteEpoch, id]);
  if (key === state.fieldsKey) return;
  state.fieldsKey = key;
  if (!id) { applyFields(node, null); return; }
  call(`/zerogen/model?id=${encodeURIComponent(id)}`)
    .then((model) => { if (state.fieldsKey === key) applyFields(node, model); })
    .catch(() => { if (state.fieldsKey === key) applyFields(node, null); });
}

function specTooltip(node, name) {
  const input = node.constructor?.nodeData?.input;
  return (input?.required?.[name] ?? input?.optional?.[name])?.[1]?.tooltip;
}

function applyFields(node, model) {
  node.zerogenModel = model;
  if (node.zerogenFieldButton) node.zerogenFieldButton.disabled = listedFields(node).length === 0;
  for (const name of FIELD_WIDGETS) {
    const widget = node.widgets?.find((w) => w.name === name);
    if (!widget) continue;
    if (!("zerogenTooltip" in widget)) widget.zerogenTooltip = widget.tooltip ?? specTooltip(node, name);
    const field = model?.fields?.[name];
    widget.disabled = model != null && !field;
    widget.tooltip = !model ? widget.zerogenTooltip
      : !field ? `${model.id} doesn't take this, so it isn't sent.`
      : field.options ? `${widget.zerogenTooltip ?? ""} ${model.id} takes ${field.options.join(", ")}.`.trim()
      : widget.zerogenTooltip;
  }
  node.setDirtyCanvas?.(true, true);
}

// The common widgets stay free text (or numbers), so a saved value loads and a wired one works.
// For a model that lists a widget's values, one button beside them picks from those lists: a
// menu of the widgets that have one, then that widget's values (straight to the values when only
// one widget has a list).
function addFieldPicker(nodeType, nodeData) {
  const inputs = { ...nodeData.input?.required, ...nodeData.input?.optional };
  if (!FIELD_WIDGETS.some((name) => inputs[name]) || !inputs.model_id?.[1]?.[PICKER]) return;
  const created = nodeType.prototype.onNodeCreated;
  nodeType.prototype.onNodeCreated = function () {
    const result = created?.apply(this, arguments);
    const fields = FIELD_WIDGETS.map((name) => this.widgets?.find((w) => w.name === name)).filter(Boolean);
    const after = fields.find((w) => w.name === "resolution") ?? fields.at(-1);
    if (after) {
      const button = addButtonAfter(this, after, "Pick from the model's lists…", (v, c, n, p, event) => openFieldPicker(this, menuPoint(this, button, event)));
      button.disabled = true;
      this.zerogenFieldButton = button;
    }
    return result;
  };
}

function listedFields(node) {
  return FIELD_WIDGETS.map((name) => [name, node.zerogenModel?.fields?.[name]?.options, node.widgets?.find((w) => w.name === name)])
    .filter(([, options, widget]) => options?.length && widget);
}

function openFieldPicker(node, at) {
  const listed = listedFields(node);
  if (listed.length === 1) return openFieldValues(node, ...listed[0], at);
  const rows = listed.map(([name, options, widget]) => ({ text: `${name}: ${widget.value} ▸`, field: [name, options, widget] }));
  nativeMenu(rows, at, (row) => { setTimeout(() => openFieldValues(node, ...row.field, at)); });
}

function openFieldValues(node, name, options, widget, at) {
  const numeric = typeof widget.value === "number";
  const rows = options.map((value) => ({
    text: `${value === "auto" ? "auto (the model's default)" : value}${String(value) === String(widget.value) ? " ✓" : ""}`,
    value: numeric ? Number(value) : String(value),
  }));
  nativeMenu(rows, at, (row) => setValue(node, widget, row.value));
}

function refreshQuotes() {
  for (const node of quoted) {
    refreshFields(node);
    const state = node.zerogenQuote;
    const values = quoteValues(node);
    const key = JSON.stringify([quoteEpoch, values]);
    if (key === state.key) continue;
    if (state.key !== null && state.status !== null) { state.status = null; state.full = null; lineChanged(node); }
    state.key = key;
    clearTimeout(state.timer);
    if (values === null) { show(node, "Quote: priced when run, as a value is wired"); continue; }
    if (!String(values.model_id).trim()) { show(node, "Quote: pick a model"); continue; }
    state.timer = setTimeout(() => askQuote(node, values, key), QUOTE_DELAY_MS);
  }
}

async function askQuote(node, values, key) {
  const state = node.zerogenQuote;
  try {
    const answer = await call("/zerogen/quote", { capability: state.capability, ...values });
    if (state.key === key) show(node, answer.text);
  } catch (e) {
    if (state.key !== key) return;
    show(node, e.code === "not_signed_in" ? "Quote: sign in to ZeroGen" : `Quote: ${e.message}`);
  }
}

function show(node, text) {
  node.zerogenQuote.text = text;
  lineChanged(node);
}

setInterval(refreshQuotes, 500);

function showStatus({ detail }) {
  const node = app.graph?.getNodeById?.(detail?.node);
  if (!node?.zerogenLine || typeof detail.text !== "string") return;
  node.zerogenLine.status = detail.text;
  node.zerogenLine.full = typeof detail.full === "string" ? detail.full : null;
  lineChanged(node);
}

app.registerExtension({
  name: "zerogen.comfy-nodes",
  settings: [
    { id: "ZeroGen.Account", category: ["ZeroGen", "ZeroGen", "Account"], name: "Account", type: () => accountSetting(), defaultValue: "", sortOrder: 2 },
    { id: "ZeroGen.Settings", category: ["ZeroGen", "ZeroGen", "Settings"], name: "Settings", type: () => settingsButton("Open…", "zerogen.settings"), defaultValue: "", sortOrder: 1 },
  ],
  commands: [
    { id: "zerogen.account", label: "ZeroGen: Account", icon: "pi pi-user", function: () => openAccount() },
    { id: "zerogen.settings", label: "ZeroGen: Settings", icon: "pi pi-cog", function: () => openSettings() },
  ],
  menuCommands: [{ path: ["Extensions", "ZeroGen"], commands: ["zerogen.account", "zerogen.settings"] }],
  actionBarButtons: [{ icon: "pi pi-user", label: "ZeroGen", tooltip: "ZeroGen account", onClick: () => openAccount() }],
  setup() {
    document.head.append(h("style", { id: "zerogen-css" }, CSS));
    api.addEventListener("executed", keepAssets);
    api.addEventListener(STATUS_EVENT, showStatus);
  },
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.category?.startsWith("ZeroGen")) keepWidgetValuesInOrder(nodeType);
    addModelPickers(nodeType, nodeData);
    addLibraryPickers(nodeType, nodeData);
    addFieldPicker(nodeType, nodeData);
    addQuoteLine(nodeType, nodeData);
    addStatusLine(nodeType, nodeData); // after the quote, whose state it shows
  },
});
