// ZeroGen Nodes: the account and settings dialogs and the model picker. They call only the pack's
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
.zg-kv{display:grid;grid-template-columns:110px 1fr;gap:6px 12px;align-items:center}
.zg-kv>span:nth-child(odd){color:#9a9aa3}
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
  return new LiteGraph.ContextMenu(items, {
    event,
    className: "dark",
    scale: Math.max(1, app.canvas?.ds?.scale ?? 1),
    callback(item) { return item?.row && !item.row.disabled ? onPick(item.row, this) === true : false; },
  });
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
  const money = (value) => h("input", { class: "zg-input", type: "number", min: "0.01", step: "0.01", value: String(value) });
  const text = (value, placeholder) => h("input", { class: "zg-input", type: "text", value: value ?? "", placeholder, spellcheck: "false" });
  const fields = {
    "cap_usd.image": money(settings.cap_usd.image),
    "cap_usd.video": money(settings.cap_usd.video),
    on_cancel: h("select", { class: "zg-input" },
      h("option", { value: "cancel", selected: settings.on_cancel === "cancel" }, "Cancel the ZeroGen run"),
      h("option", { value: "finish", selected: settings.on_cancel === "finish" }, "Let it finish in ZeroGen")),
    project: text(settings.project, "Default: the organization's (or the sandbox)"),
    folder: text(settings.folder, "Default: Unfiled"),
    inputs_folder: text(settings.inputs_folder, "Blank: Unfiled"),
  };
  const message = h("div", { class: "zg-muted" });
  const row = (label, name, hint) => [h("label", {}, label), h("div", {}, fields[name], hint ? h("div", { class: "zg-muted" }, hint) : null)];
  const save = async () => {
    const value = (name) => fields[name].value.trim();
    try {
      await call("/zerogen/settings", {
        cap_usd: { image: Number(value("cap_usd.image")), video: Number(value("cap_usd.video")) },
        on_cancel: value("on_cancel"),
        project: value("project") || null,
        folder: value("folder") || null,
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
      ...row("Image cap, USD", "cap_usd.image", `Default $${defaults.cap_usd.image.toFixed(2)} per run. Every ZeroGen Image run is capped by this.`),
      ...row("Video cap, USD", "cap_usd.video", `Default $${defaults.cap_usd.video.toFixed(2)} per run. Every ZeroGen Video run is capped by this.`),
      ...row("ComfyUI's Cancel", "on_cancel", "Outputs a provider already finished are kept and charged either way."),
      ...row("Default project ID", "project", "Where results go when a node names none, such as from scripts."),
      ...row("Default folder ID", "folder", null),
      ...row("Inputs folder", "inputs_folder", `Local media a run node uploads is filed here, in the run's project. Default "${defaults.inputs_folder}". The test sandbox has no folders.`)),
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
const MAX_ROWS = 200; // rows drawn at once; searching narrows a long list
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

function pickerList(label) {
  return h("div", { class: "zg-list", role: "listbox", "aria-label": label }, h("div", { class: "zg-muted" }, "Reading your Library…"));
}

function pickerFailed(list, e) {
  list.replaceChildren(h("div", { class: "zg-card zg-error" }, e.message));
  if (e.code === "not_signed_in") list.append(h("div", {}, h("button", { class: "zg-btn", onclick: () => openAccount() }, "Open the ZeroGen account")));
}

function setValue(node, widget, value) {
  widget.value = value;
  widget.callback?.(value);
  node.setDirtyCanvas?.(true, true);
  refreshLabels();
}

async function openProjectPicker(node, widget, fresh = false) {
  open?.close();
  const dialog = (open = modal("Pick a ZeroGen project", { wide: true }));
  dialog.onClose.push(() => { open = null; });
  const search = h("input", { class: "zg-input", placeholder: "Search by name or ID", "aria-label": "Search projects", spellcheck: "false" });
  const list = pickerList("Projects");
  const note = h("div", { class: "zg-muted" });
  const refresh = h("button", { class: "zg-btn", onclick: () => openProjectPicker(node, widget, true) }, "Refresh");
  dialog.body.replaceChildren(h("div", { class: "zg-row" }, search), list, h("div", { class: "zg-row" }, note, refresh));
  search.focus();
  let projects;
  try { projects = await loadProjects(fresh); } catch (e) { return pickerFailed(list, e); }
  const choose = (id) => { setValue(node, widget, id); dialog.close(); };
  const current = String(widget.value ?? "").trim();
  const item = (selected, onclick, ...kids) => h("button", { class: `zg-item${selected ? " sel" : ""}`, role: "option", "aria-selected": selected ? "true" : "false", onclick }, ...kids);
  let rows = [];
  const draw = () => {
    const q = search.value.trim().toLowerCase();
    rows = projects.filter((p) => !q || `${p.name} ${p.slug} ${p.id}`.toLowerCase().includes(q));
    const shown = rows.slice(0, MAX_ROWS);
    list.replaceChildren(
      q ? null : item(!current, () => choose(""), h("b", {}, "Default project"), h("span", {}), h("span", { class: "zg-muted" }, "Your ZeroGen setting's project, else the organization's default"), h("span", {})),
      ...shown.map((p) => item(p.id === current, () => choose(p.id),
        h("b", {}, p.name),
        h("span", { class: "zg-tag" }, p.sandbox ? "Test sandbox" : p.default ? "Organization default" : ""),
        h("code", {}, p.id),
        h("span", {}))));
    if (q && !rows.length) list.replaceChildren(h("div", { class: "zg-muted" }, "No project matches."));
    const more = rows.length > shown.length ? ` Showing ${shown.length}; search to narrow.` : "";
    const saved = current && !projects.some((p) => p.id === current) ? ` This node's ${current} isn't in your list; it runs only if you can use it.` : "";
    note.textContent = `${rows.length} of ${projects.length} projects.${more}${saved}`;
  };
  search.addEventListener("input", draw);
  search.addEventListener("keydown", (e) => { if (e.key === "Enter" && rows.length) choose(rows[0].id); });
  draw();
}

function cleanPath(text) {
  const names = text.split("/").map((n) => n.trim());
  return names.every(Boolean) ? names.join("/") : null;
}

async function openFolderPicker(node, widget, projectName) {
  open?.close();
  const dialog = (open = modal("Pick a folder", { wide: true }));
  dialog.onClose.push(() => { open = null; });
  const projectWidget = node.widgets?.find((w) => w.name === projectName);
  const wired = node.inputs?.some((input) => input.name === projectName && input.link != null);
  const project = wired ? "" : String(projectWidget?.value ?? "").trim();
  const path = h("input", { class: "zg-input", placeholder: "Type a path such as SH010/stills, or pick a folder", "aria-label": "Folder path", spellcheck: "false", value: String(widget.value ?? "") });
  const use = h("button", { class: "zg-btn primary" }, "Use this path");
  const none = h("button", { class: "zg-btn", onclick: () => { setValue(node, widget, ""); dialog.close(); } }, "No folder");
  const where = h("div", { class: "zg-muted" });
  const list = pickerList("Folders");
  const note = h("div", { class: "zg-muted" });
  dialog.body.replaceChildren(where, h("div", { class: "zg-row" }, path, use), list, h("div", { class: "zg-row" }, note, none));
  path.focus();
  let answer;
  try { answer = await call(`/zerogen/folders?project=${encodeURIComponent(project)}`); } catch (e) { return pickerFailed(list, e); }
  if (answer.sandbox) {
    where.textContent = "Your test sandbox has no folders, so test runs land in it unfiled.";
    list.replaceChildren();
    use.disabled = true;
    return;
  }
  const folders = answer.folders;
  where.textContent = `In ${answer.project.name}${wired ? " (the project input is wired, so this is the project a blank one would use)" : project ? "" : " (the node's project is blank)"}`;
  const choose = (value) => {
    const clean = cleanPath(value);
    if (clean === null) { note.className = "zg-error"; note.textContent = "A path is folder names joined by /, with none blank."; return; }
    setValue(node, widget, clean);
    dialog.close();
  };
  use.onclick = () => choose(path.value);
  const draw = () => {
    const typed = path.value.trim();
    const q = typed.toLowerCase();
    const rows = folders.filter((f) => !q || f.path.toLowerCase().includes(q));
    const shown = rows.slice(0, MAX_ROWS);
    list.replaceChildren(...shown.map((f) => h("button", { class: `zg-item${f.path === widget.value ? " sel" : ""}`, role: "option", "aria-selected": f.path === widget.value ? "true" : "false", onclick: () => choose(f.path) },
      h("b", {}, f.path), h("span", {}))));
    if (!rows.length) list.replaceChildren(h("div", { class: "zg-muted" }, folders.length ? "No folder matches." : "This project has no folders yet."));
    const exists = folders.some((f) => f.path === cleanPath(typed));
    use.textContent = !typed ? "Use this path" : exists ? "Use this folder" : "Use this path (made when the node runs)";
    use.disabled = !typed;
    const more = rows.length > shown.length ? ` Showing ${shown.length}; type to narrow.` : "";
    const unnamed = answer.unnamed ? ` ${answer.unnamed} with / in a name can't be picked by path.` : "";
    note.className = "zg-muted";
    note.textContent = `${rows.length} of ${folders.length} folders.${more}${unnamed}`;
  };
  path.addEventListener("input", draw);
  path.addEventListener("keydown", (e) => { if (e.key === "Enter" && path.value.trim()) choose(path.value); });
  draw();
}

const labelled = new Set();

function addLibraryPickers(nodeType, nodeData) {
  const inputs = { ...nodeData.input?.required, ...nodeData.input?.optional };
  const projects = Object.entries(inputs).filter(([, spec]) => spec?.[1]?.[PROJECT_PICKER]).map(([name]) => name);
  const folders = Object.entries(inputs).filter(([, spec]) => spec?.[1]?.[FOLDER_PICKER]).map(([name, spec]) => [name, spec[1][FOLDER_PICKER]]);
  if (!projects.length && !folders.length) return;
  const created = nodeType.prototype.onNodeCreated;
  const removed = nodeType.prototype.onRemoved;
  nodeType.prototype.onNodeCreated = function () {
    const result = created?.apply(this, arguments);
    this.zerogenProjects = [];
    for (const name of projects) {
      const widget = this.widgets?.find((w) => w.name === name);
      if (!widget) continue;
      const button = addButtonAfter(this, widget, "Pick project…", () => openProjectPicker(this, widget));
      this.zerogenProjects.push({ widget, button });
    }
    for (const [name, projectName] of folders) {
      const widget = this.widgets?.find((w) => w.name === name);
      if (widget) addButtonAfter(this, widget, "Pick folder…", () => openFolderPicker(this, widget, projectName));
    }
    labelled.add(this);
    return result;
  };
  nodeType.prototype.onRemoved = function () {
    labelled.delete(this);
    return removed?.apply(this, arguments);
  };
}

// The project button names the node's project, so nobody reads IDs.
async function refreshLabels() {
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

// The quote line on run nodes (design section 6): what the node's values would cost, asked
// 1.5 s after the last change. While and after a run it says what the run is doing instead (the
// node's progress text, which the classic canvas doesn't draw), until a value changes. The server caches quotes by the request's hash, and turns
// the line red over the user's cap for the node's capability. A run node is one with a model picker and a settings value; a value it doesn't have
// is left out.
const QUOTE_VALUES = ["model_id", "prompt", "aspect_ratio", "resolution", "count", "settings"];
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
    const state = { capability, text: "Quote: pick a model", over: false, status: null, key: null, timer: null, asked: 0 };
    this.zerogenQuote = state;
    const line = this.addCustomWidget({
      name: "zerogen_quote",
      type: "zerogen_quote",
      value: "",
      options: { serialize: false },
      serialize: false,
      computeSize: (width) => [width, 22],
      draw(ctx, node, width, y) {
        ctx.save();
        ctx.font = "12px Inter, system-ui, sans-serif";
        const status = state.status !== null;
        ctx.fillStyle = state.over && !status ? "#ff7b72" : status ? (globalThis.LiteGraph?.WIDGET_TEXT_COLOR ?? "#dddde2")
          : (globalThis.LiteGraph?.WIDGET_SECONDARY_TEXT_COLOR ?? "#9a9aa2");
        ctx.fillText(status ? state.status : state.text, 15, y + 15, width - 30);
        ctx.restore();
      },
    });
    line.serialize = false;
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
    const wired = node.inputs?.some((input) => input.name === name && input.link != null);
    if (wired) return null; // a wired value is known only when the node runs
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
    const slot = node.inputs?.find((input) => input.name === role);
    if (slot?.link == null) continue;
    const link = sourceLink(node.graph ?? app.graph, slot.link);
    if (link?.type !== ASSET_TYPE) { pending = "upload"; continue; }
    const ids = lastAssets.get(String(link.origin_id));
    if (ids?.length) inputs[role] = ids;
    else pending ??= "run";
  }
  return { inputs, pending };
}

// The link into a socket, followed back through any Reroute nodes to the node it comes from.
function sourceLink(graph, id) {
  let link = graph?.getLink?.(id) ?? graph?.links?.get?.(id) ?? graph?.links?.[id];
  for (let hops = 0; link && hops < 16; hops += 1) {
    const origin = graph.getNodeById(link.origin_id);
    const next = origin?.type === "Reroute" ? origin.inputs?.[0]?.link : null;
    if (next == null) return link;
    link = graph.getLink?.(next) ?? graph.links?.get?.(next) ?? graph.links?.[next];
  }
  return link;
}

function keepAssets({ detail }) {
  const ids = detail?.output?.zerogen_assets;
  if (Array.isArray(ids)) lastAssets.set(String(detail.display_node ?? detail.node), ids.filter((id) => typeof id === "string"));
}

function refreshQuotes() {
  for (const node of quoted) {
    const state = node.zerogenQuote;
    const values = quoteValues(node);
    const key = JSON.stringify([quoteEpoch, values]);
    if (key === state.key) continue;
    if (state.key !== null) state.status = null;
    state.key = key;
    clearTimeout(state.timer);
    if (values === null) { show(node, "Quote: priced when run, as a value is wired", false); continue; }
    if (!String(values.model_id).trim()) { show(node, "Quote: pick a model", false); continue; }
    state.timer = setTimeout(() => askQuote(node, values, key), QUOTE_DELAY_MS);
  }
}

async function askQuote(node, values, key) {
  const state = node.zerogenQuote;
  try {
    const answer = await call("/zerogen/quote", { capability: state.capability, ...values });
    if (state.key === key) show(node, answer.text, answer.over_cap);
  } catch (e) {
    if (state.key !== key) return;
    show(node, e.code === "not_signed_in" ? "Quote: sign in to ZeroGen" : `Quote: ${e.message}`, false);
  }
}

function show(node, text, over) {
  Object.assign(node.zerogenQuote, { text, over });
  node.setDirtyCanvas?.(true, true);
}

setInterval(refreshQuotes, 500);

function showStatus({ detail }) {
  const node = app.graph?.getNodeById?.(detail?.nodeId);
  if (!node?.zerogenQuote) return;
  node.zerogenQuote.status = detail.text;
  node.setDirtyCanvas?.(true, true);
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
    api.addEventListener("progress_text", showStatus);
  },
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.category?.startsWith("ZeroGen")) keepWidgetValuesInOrder(nodeType);
    addModelPickers(nodeType, nodeData);
    addLibraryPickers(nodeType, nodeData);
    addQuoteLine(nodeType, nodeData);
  },
});
