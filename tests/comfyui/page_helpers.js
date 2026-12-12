// What test_in_browser.py puts in the page as `zg`: find widgets by name (a control widget is
// named by its label on some front ends), put nodes on the canvas, find a widget's point on
// screen, and keep each prompt's outcome and each node's executed output.
(() => {
  const zg = (window.zg = { ended: [], executed: {} });
  // Node IDs are never reused, even after the graph is cleared or the page reloads: front ends
  // keep a removed node's previews and multiline text by its ID and give them to the next node
  // with that ID.
  let lastId = Date.now() % 1e9;
  zg.widget = (node, name) =>
    node.widgets.find((w) => w.name === name || (w.label ?? "").replace(/ /g, "_") === name);
  zg.node = (id) => app.graph.getNodeById(id);
  zg.add = (type, pos, values = {}) => {
    const node = LiteGraph.createNode(type);
    node.id = ++lastId;
    app.graph.add(node);
    node.pos = pos;
    for (const [name, value] of Object.entries(values)) zg.widget(node, name).value = value;
    app.graph.setDirtyCanvas(true, true);
    return node.id;
  };
  zg.connect = (from, output, to, input) => {
    const a = zg.node(from), b = zg.node(to);
    const o = typeof output === "number" ? output : a.outputs.findIndex((s) => s.name === output);
    a.connect(o, b, b.inputs.findIndex((s) => s.name === input));
  };
  zg.point = (id, name) => {
    const node = zg.node(id), w = zg.widget(node, name);
    const r = app.canvas.canvas.getBoundingClientRect(), ds = app.canvas.ds;
    const x = node.pos[0] + node.size[0] / 2;
    const y = node.pos[1] + (w.last_y ?? w.y) + (LiteGraph.NODE_WIDGET_HEIGHT ?? 20) / 2;
    return [(x + ds.offset[0]) * ds.scale + r.left, (y + ds.offset[1]) * ds.scale + r.top];
  };
  const saved = (w) => w.serialize !== false && w.options?.serialize !== false;
  zg.values = (id) =>
    Object.fromEntries(zg.node(id).widgets.filter(saved).map((w) => [w.name, w.value]));
  for (const type of ["execution_success", "execution_error", "execution_interrupted"]) {
    app.api.addEventListener(type, ({ detail }) => zg.ended.push({ type, detail }));
  }
  app.api.addEventListener("executed", ({ detail }) => {
    zg.executed[String(detail.node ?? detail.display_node)] = detail.output;
  });
})();
