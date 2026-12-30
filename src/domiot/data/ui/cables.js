// The cables of the plan as the person arranges them: the points they go through and their
// colour. It is only in editor.json: a cable's way changes nothing in domiot.yaml.
//
// layout.wires[key] = {points, from, to, colour, rail}. `points` are the corners between
// the two ends, [x, y] on the plan; without them the cable finds its way alone (routes(),
// edit.js). `from` and `to` are where its ends were: when one moves, the corners next to it
// follow. `rail` is the supply pin that a cable drawn by itself was on. A key is the two
// connectors' keys, "part:led:pin|board:GPIO5".
"use strict";

const CABLE_COLOURS = [["", T("Couleur automatique")], ["#d6281e", T("Rouge")], ["#23262a", T("Noir")], ["#e8890c", T("Orange")], ["#e6c619", T("Jaune")],
  ["#1c9a55", T("Vert")], ["#2f6fdf", T("Bleu")], ["#8a4fd0", T("Violet")], ["#d63a8a", T("Rose")], ["#8b5a33", T("Marron")], ["#8f969d", T("Gris")], ["#ffffff", T("Blanc")]];
const STUB = 9;            // a cable leaves its pin straight, this far
let drawn = new Map();     // key -> {w, from, to, points, curved}: the cables on the plan, filled by drawWires()

const near = (a, b) => Math.abs(a - b) < .01;
const samePoint = (p, q) => near(p[0], q[0]) && near(p[1], q[1]);
const inLine = (p, q, r) => (near(p[0], q[0]) && near(q[0], r[0])) || (near(p[1], q[1]) && near(q[1], r[1]));

// Without the points that turn nowhere
function tidy(all) {
  return all.filter((p, i) => i === 0 || !samePoint(p, all[i - 1]))
    .filter((p, i, l) => i === 0 || i === l.length - 1 || !inLine(l[i - 1], p, l[i + 1]));
}

// --- Its ends move -----------------------------------------------------------------------

// The corner next to an end keeps its line with it
function shiftCorner(p, next, end, dx, dy) {
  if (near(p[1], end[1]) && !(samePoint(p, end) && next && near(next[1], p[1]))) p[1] += dy;
  else if (near(p[0], end[0])) p[0] += dx;
}

function followEnds(look, from, to) {
  if (!look.points) return;
  const [ax, ay, bx, by] = [from.x - look.from[0], from.y - look.from[1], to.x - look.to[0], to.y - look.to[1]];
  const p = look.points;
  if (near(ax, bx) && near(ay, by)) for (const q of p) { q[0] += ax; q[1] += ay; }
  else if (p.length) {
    shiftCorner(p[0], p[1], look.from, ax, ay);
    shiftCorner(p[p.length - 1], p[p.length - 2], look.to, bx, by);
  }
  look.from = [from.x, from.y];
  look.to = [to.x, to.y];
}

// The cables that are gone leave nothing behind
function forgetCables() {
  for (const key of Object.keys(layout.wires)) if (!drawn.has(key)) delete layout.wires[key];
}

function renameCables(old, id) {
  const said = (k) => (k.startsWith(`part:${old}:`) ? `part:${id}:${k.slice(old.length + 6)}` : k);
  layout.wires = Object.fromEntries(Object.entries(layout.wires).map(([k, look]) => [k.split("|").map(said).join("|"), look]));
}

// --- Finding one -------------------------------------------------------------------------

function toSegment(p, a, b) {
  const [dx, dy] = [b[0] - a[0], b[1] - a[1]];
  const t = Math.max(0, Math.min(1, ((p.x - a[0]) * dx + (p.y - a[1]) * dy) / (dx * dx + dy * dy || 1)));
  return Math.hypot(a[0] + t * dx - p.x, a[1] + t * dy - p.y);
}

// The cable nearest to a point, in a bundle too: {key, item, segment}
function cableAt(p) {
  let best = null;
  for (const [key, item] of drawn) {
    for (let i = 0; i < item.points.length - 1; i++) {
      const d = toSegment(p, item.points[i], item.points[i + 1]) - (isSelected(key) ? 1 : 0);
      if (!best || d <= best.d) best = { d, key, item, segment: item.curved ? 0 : i };
    }
  }
  return best;
}

const isSelected = (key) => !!selected && selected.kind === "wire" && selected.wire.key === key;

// The part under a supply cable: it is taken first, the cable only drew itself over it
function partUnder(e, found) {
  if (found.item.w.kind !== "supply" || isSelected(found.key)) return null;
  const grab = document.elementsFromPoint(e.clientX, e.clientY).find((x) => x.matches(".grab"));
  const node = grab && grab.closest("[data-node^='part:']");
  return node ? node.dataset.node : null;
}

// Its end near a point, "from" or "to": the pin there can be changed. The supply cables that
// draw themselves only change of pin on the board
const END = 12;
const canPull = (item, end) => item.w.kind !== "supply" || (end === "to" && item.to.kind === "rail");

function endAt(item, p) {
  const far = (end) => Math.hypot(item[end].x - p.x, item[end].y - p.y);
  const end = far("from") < far("to") ? "from" : "to";
  // The middle of a short stretch still bends it
  const [a, b] = end === "from" ? item.points : item.points.slice(-2);
  const reach = item.curved ? END : Math.min(END, .45 * Math.hypot(a[0] - b[0], a[1] - b[1]));
  return far(end) <= reach && canPull(item, end) ? end : null;
}

let hovered = "";

function hoverCable(e) {
  const at = e && svgPoint(e);
  let found = e ? cableAt(at) : null;
  if (found && partUnder(e, found)) { e.target.style.cursor = "move"; found = null; }
  if (found) {
    const [a, b] = [found.item.points[found.segment], found.item.points[found.segment + 1]];
    e.target.style.cursor = endAt(found.item, at) ? "crosshair" : found.item.curved ? "move" : near(a[0], b[0]) ? "ew-resize" : near(a[1], b[1]) ? "ns-resize" : "move";
  }
  const key = found ? found.key : "";
  if (key === hovered) return;
  hovered = key;
  for (const path of $("wires").querySelectorAll(".wire[data-key]")) path.classList.toggle("hover", path.dataset.key === key);
}

// --- Moving it ---------------------------------------------------------------------------

// Its corners become the person's: from now on they stay where they are put
function ownPoints(key) {
  const item = drawn.get(key);
  const look = (layout.wires[key] = layout.wires[key] || {});
  if (!look.points) {
    look.points = item.curved ? [] : item.points.slice(1, -1).map((p) => [...p]);
    look.from = [item.from.x, item.from.y];
    look.to = [item.to.x, item.to.y];
    if (item.to.kind === "rail") look.rail = item.to.key;
  }
  return look;
}

// On a line with one of the cable's other points, else on a fine grid
function magnet(v, others) {
  const best = others.reduce((s, o) => (Math.abs(o - v) < Math.abs(s - v) ? o : s), Infinity);
  return Math.abs(best - v) <= 5 ? best : Math.round(v / 4) * 4;
}

function cableChanged() {
  remember();
  dirty = true;
  showState();
  draw();
  showForm();
}

// Follows the mouse once it has really moved; `begin` gives {look, move: [indexes in points], x, y}
function dragCable(e, begin, click = () => {}) {
  let drag = null;
  follow(e, (ev) => {
    if (!drag && Math.hypot(ev.clientX - e.clientX, ev.clientY - e.clientY) < 4) return;
    drag = drag || begin();
    busy(true);
    lastClick.key = "";  // a click, a drag, a click: not a double click
    const at = svgPoint(ev);
    const rest = [drag.look.from, drag.look.to, ...drag.look.points.filter((_, i) => !drag.move.includes(i))];
    const x = magnet(at.x, rest.map((p) => p[0])), y = magnet(at.y, rest.map((p) => p[1]));
    for (const i of drag.move) {
      if (drag.x) drag.look.points[i][0] = x;
      if (drag.y) drag.look.points[i][1] = y;
    }
    draw();
  }, () => {
    busy(false);
    if (!drag) { click(); return; }
    // A moved corner that turns nowhere any more goes away; the others stay
    const all = [drag.look.from, ...drag.look.points, drag.look.to];
    const touched = new Set(drag.move.flatMap((i) => [i, i + 1, i + 2]));
    for (let i = all.length - 2; i > 0; i--) {
      if (touched.has(i) && (samePoint(all[i], all[i - 1]) || samePoint(all[i], all[i + 1]) || inLine(all[i - 1], all[i], all[i + 1]))) all.splice(i, 1);
    }
    drag.look.points = all.slice(1, -1);
    delete selected.point;
    cableChanged();
  });
}

// The points where a segment is taken: a straight one moves sideways as a whole, a slanting
// one bends where it is held
function takeSegment(key, segment, at) {
  const look = ownPoints(key);
  const points = look.points;
  let i = Math.min(segment, points.length);      // from all[i] to all[i + 1], all[0] being the first end
  const all = [look.from, ...points, look.to];
  const [a, b] = [all[i], all[i + 1]];
  const upright = near(a[0], b[0]);
  if (!upright && !near(a[1], b[1])) {
    points.splice(i, 0, [at.x, at.y]);
    return { look, move: [i], x: true, y: true };
  }
  const long = Math.hypot(b[0] - a[0], b[1] - a[1]);
  const step = Math.min(STUB, long / 3) / (long || 1);
  const along = (p, q) => [p[0] + (q[0] - p[0]) * step, p[1] + (q[1] - p[1]) * step];
  // At a pin, it first goes straight out, then turns
  if (i === points.length) points.push(along(b, a), along(b, a));
  if (i === 0) { points.unshift(along(a, b), along(a, b)); i = 2; }
  return { look, move: [i - 1, i], x: upright, y: !upright };
}

let lastClick = { key: "", time: 0 };

function twice(key) {
  const now = performance.now();
  const again = lastClick.key === key && now - lastClick.time < 400;
  lastClick = { key: again ? "" : key, time: now };
  return again;
}

function selectCable(key, point) {
  selected = { kind: "wire", wire: drawn.get(key).w };
  if (point !== undefined) selected.point = point;
  showForm();
  draw();
}

function cableDown(e) {
  if (e.button !== 0) return;
  const at = svgPoint(e);
  const found = cableAt(at);
  const { key, segment } = found;
  if (multi(e)) {
    const grab = document.elementsFromPoint(e.clientX, e.clientY).find((x) => x.matches(".grab"));
    if (grab) startMove(e, grab.closest("[data-node]").dataset.node);
    return;  // else the plan draws a frame
  }
  const node = partUnder(e, found);
  const select = () => {
    e.stopPropagation();
    $("canvas").focus();
    closePicker();
    selectCable(key);
  };
  const under = holeAt(at, 2.5);  // a cable passes over the holes of its column
  if (under && !isSelected(key)) { startWire(e, holeConn(under), select); return; }
  if (node) { startMove(e, node); return; }
  const end = endAt(found.item, at);
  select();
  if (end) { pullEnd(e, key, end, () => { if (twice(key)) addPoint(key, segment, at); }); return; }
  dragCable(e, () => takeSegment(key, segment, at), () => { if (twice(key)) addPoint(key, segment, at); });
}

function addPoint(key, segment, at) {
  const { points } = ownPoints(key);
  const i = Math.min(segment, points.length);
  const { from, to } = layout.wires[key];
  const [a, b] = [from, ...points, to].slice(i, i + 2);
  points.splice(i, 0, near(a[0], b[0]) ? [a[0], at.y] : near(a[1], b[1]) ? [at.x, a[1]] : [at.x, at.y]);
  selected.point = i;
  cableChanged();
}

function removePoint(key, i) {
  ownPoints(key).points.splice(i, 1);
  delete selected.point;
  cableChanged();
}

// The dots of the selected cable, above everything
function drawPoints(layer) {
  if (runActive || !selected || selected.kind !== "wire") return;
  const key = selected.wire.key;
  const item = drawn.get(key);
  if (!item || item.curved) return;
  item.points.slice(1, -1).forEach(([x, y], i) => {
    const g = el("g", { class: `cable-point${selected.point === i ? " on" : ""}` }, layer);
    el("circle", { cx: x, cy: y, r: 3.4 }, g);
    el("circle", { cx: x, cy: y, r: 7, class: "hit" }, g);
    g.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      e.stopPropagation();
      $("canvas").focus();
      selectCable(key, i);
      dragCable(e, () => ({ look: ownPoints(key), move: [i], x: true, y: true }), () => { if (twice(`${key} ${i}`)) removePoint(key, i); });
    });
  });
}

// Its two ends, to pull them to another pin
function drawEnds(layer) {
  if (runActive || !selected || selected.kind !== "wire") return;
  const key = selected.wire.key;
  const item = drawn.get(key);
  for (const end of ["from", "to"]) {
    if (!item || !canPull(item, end)) continue;
    const { x, y } = item[end];
    const g = el("g", { class: "cable-end" }, layer);
    g.dataset.end = end;
    el("circle", { cx: x, cy: y, r: 4.6 }, g);
    el("circle", { cx: x, cy: y, r: 7, class: "hit" }, g);
    el("title", {}, g).textContent = T("Tire ce bout jusqu'à une autre broche");
    g.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      e.stopPropagation();
      $("canvas").focus();
      pullEnd(e, key, end);
    });
  }
}

// --- Its settings ------------------------------------------------------------------------

function cableForm(form) {
  const w = selected.wire;
  const item = drawn.get(w.key);
  const look = layout.wires[w.key] || {};
  $("form-title").textContent = T("Câble");
  $("form-kind").textContent = "";
  if (!item) return;
  form.append(make("p", { class: "wide" }, `${nameOf(item.from)} → ${nameOf(item.to)}`));
  if (runActive) return;
  const row = make("div", { class: "wide swatches", role: "group" });
  row.setAttribute("aria-label", T("Couleur du câble"));
  for (const [colour, name] of CABLE_COLOURS) {
    const b = make("button", { type: "button", class: colour ? "" : "auto", title: name });
    b.setAttribute("aria-label", name);
    b.setAttribute("aria-pressed", String((look.colour || "") === colour));
    if (colour) b.style.background = colour;
    b.addEventListener("click", () => {
      const mine = (layout.wires[w.key] = layout.wires[w.key] || {});
      if (colour) mine.colour = colour; else delete mine.colour;
      cableChanged();
    });
    row.append(b);
  }
  form.append(row, make("p", { class: "wide muted" }, w.kind === "supply"
    ? T("Ce câble d'alimentation se pose tout seul. Tire dessus ou sur ses points pour le ranger, ou sur son bout pour choisir une autre broche de la carte ; un double-clic ajoute ou retire un point.")
    : T("Tire sur le câble ou sur ses points pour le ranger, ou sur un de ses bouts pour changer de broche ; un double-clic ajoute ou retire un point.")));
  const buttons = make("div", { class: "wide bar" });
  if (selected.point !== undefined) {
    const b = make("button", { type: "button", id: "point-remove" }, T("Retirer ce point"));
    b.addEventListener("click", () => removePoint(w.key, selected.point));
    buttons.append(b);
  }
  if (look.points) {
    const b = make("button", { type: "button", id: "cable-auto" }, T("Remettre le chemin automatique"));
    b.addEventListener("click", () => {
      for (const k of ["points", "from", "to", "rail"]) delete look[k];
      delete selected.point;
      cableChanged();
    });
    buttons.append(b);
  }
  if (buttons.children.length) form.append(buttons);
}

// --- Pulling a new one -------------------------------------------------------------------

// From a pin, either the button stays down until the other pin, or a click takes the cable,
// each click on the plan puts a point and a click on the other pin ends it.
// An end of a cable that is there already is pulled the same way: `end` says which (pullEnd).
let pulling = null;  // {conn, points, target, hole, waiting, end}

function aim(e) {
  const { conn } = pulling;
  const at = svgPoint(e);
  const under = document.elementFromPoint(e.clientX, e.clientY);
  const g = under && under.closest("[data-conn]");
  if (pulling.target) pulling.target.classList.remove("target");
  pulling.target = g && g.dataset.conn !== conn.key ? g : null;
  if (pulling.target) pulling.target.classList.add("target");
  // Under a part too, when it is exactly there
  pulling.hole = !g && under && conn.kind !== "power" && !(pulling.end && ["power", "supply"].includes(pulling.end.w.kind)) ? holeAt(at, under.closest(".breadboard, .wire-hit, .supply-hit") ? 7 : 3) : null;
  if (pulling.hole === conn.key) pulling.hole = null;
  const other = pulledTo();
  const last = pulling.points[pulling.points.length - 1] || [conn.x, conn.y];
  const end = other ? [other.x, other.y] : pulling.waiting ? [magnet(at.x, [last[0]]), magnet(at.y, [last[1]])] : [at.x, at.y];
  $("drag-wire").setAttribute("d", `M${[[conn.x, conn.y], ...pulling.points, ...(other ? elbow(pulling.points, other) : []), end].map((p) => p.join(" ")).join("L")}`);
  pulling.said = other ? `${nameOf(conn)} → ${nameOf(other)}${pulling.end ? pulling.end.note(other) : ""}`
    : pulling.waiting ? T`${label(conn)} : clique sur la broche d'arrivée. Un clic à côté pose un point, Échap annule.` : "";
  showHint();
  return end;
}

const nameOf = (c) => (c.net ? `${c.node.slice(5)} (${c.net.toUpperCase()})` : label(c));
const pulledTo = () => (pulling.hole ? holeConn(pulling.hole) : pulling.target ? conns.get(pulling.target.dataset.conn) : null);

// The last corner before the pin: the cable arrives straight
function elbow(points, to) {
  const last = points[points.length - 1];
  if (!last || near(last[0], to.x) || near(last[1], to.y)) return [];
  return [to.side === "t" || to.side === "b" || to.edge ? [to.x, last[1]] : [last[0], to.y]];
}

function letGo() {
  if (!pulling) return;
  if (pulling.target) pulling.target.classList.remove("target");
  for (const path of $("wires").querySelectorAll(".pulled")) path.classList.remove("pulled");
  pulling = null;
  $("drag-wire").setAttribute("d", "");
  $("canvas").classList.remove("wiring");
  busy(false);
  showHint();
}

const plain = (k) => k.replace(/#\d+$/, "");

// The key of the last cable drawn between two connectors
function cableBetween(one, other) {
  return [...drawn.keys()].reverse().find((k) => {
    const { w } = drawn.get(k);
    return [[w.a, w.b], [w.b, w.a]].some(([a, b]) => a && plain(a) === plain(one.key) && plain(b) === plain(other.key));
  });
}

function join(conn, other, points) {
  if (!wireUp(conn, other)) return;
  draw();
  const key = cableBetween(conn, other);
  if (key && points.length) {
    const { from } = drawn.get(key);
    const look = ownPoints(key);
    look.points = plain(from.key) === plain(conn.key) ? points : points.reverse();
  }
  changed();
  showForm();
}

// `still` is what a click without moving does, instead of taking the cable
function startWire(e, conn, still = null) {
  if (e.button !== 0) return;
  e.stopPropagation();
  if (locked()) return;
  $("canvas").focus();
  closePicker();
  fail("");
  letGo();
  pulling = { conn, points: [], target: null, hole: null, waiting: false };
  $("canvas").classList.add("wiring");
  busy(true);
  for (const c of conns.values()) c.g.classList.toggle("can", fits(conn, c));
  let moved = false;
  follow(e, (ev) => {
    if (!pulling) return;
    moved = moved || Math.hypot(ev.clientX - e.clientX, ev.clientY - e.clientY) >= 4;
    if (moved) aim(ev);
  }, (ev) => {
    if (!pulling) return;
    if (!moved && ev.type === "pointerup") {
      if (still) { letGo(); still(); return; }
      pulling.waiting = true;
      aim(ev);
      return;
    }
    const other = pulledTo();
    letGo();
    if (other) join(conn, other, []);
  });
}

// While a cable is taken: a click on a pin ends it, another one puts a point; the plan can
// still be moved and zoomed
function pullDown(e) {
  if (!pulling || !pulling.waiting) return;
  e.stopPropagation();
  if (e.button !== 0) { letGo(); return; }
  aim(e);
  const { conn } = pulling;
  const g = e.target.closest("[data-conn]");
  if (g && g.dataset.conn === conn.key) { e.preventDefault(); letGo(); return; }
  const other = pulledTo();
  if (other) {
    e.preventDefault();
    const points = [...pulling.points, ...elbow(pulling.points, other)];
    letGo();
    join(conn, other, points);
    return;
  }
  startPan(e);
  const up = (ev) => {
    if (!pulling || !pulling.waiting || ev.type !== "pointerup") return;
    const moved = Math.hypot(ev.clientX - e.clientX, ev.clientY - e.clientY) >= 4;
    if (!moved) pulling.points.push(aim(ev));
  };
  window.addEventListener("pointerup", up, { once: true });
}

// --- Pulling one of its ends to another pin ----------------------------------------------

// Whether a pin can take this end, the other one staying on `fixed`
function takes(w, fixed, c) {
  if (w.kind === "supply") return c.kind === "rail" && c.rail === fixed.net;
  return fits(fixed, c);
}

function pullEnd(e, key, end, click = () => {}) {
  const item = drawn.get(key);
  const [fixed, old] = end === "to" ? [item.from, item.to] : [item.to, item.from];
  let begun = false;
  follow(e, (ev) => {
    if (!begun) {
      if (Math.hypot(ev.clientX - e.clientX, ev.clientY - e.clientY) < 4) return;
      begun = true;
      lastClick.key = "";
      fail("");
      if (locked()) return;
      const corners = item.curved ? [] : item.points.slice(1, -1);
      if (end === "from") corners.reverse();
      // The bus is one line: its other parts go to the new pin too
      const shared = item.w.kind === "bus" && end === "to" && project.parts.filter((p) => p.bus === partById(item.w.part).bus).length > 1;
      const note = (c) => (shared && c.kind === "board" && c.key !== old.key ? T(", avec les autres composants du bus") : "");
      pulling = { conn: fixed, points: corners, target: null, hole: null, waiting: false, end: { w: item.w, note } };
      $("canvas").classList.add("wiring");
      busy(true);
      for (const c of conns.values()) c.g.classList.toggle("can", takes(item.w, fixed, c));
      for (const hit of $("wires").querySelectorAll(".wire")) if (hit.dataset.key === key || hit.matches(".glow")) hit.classList.add("pulled");
    }
    if (pulling) aim(ev);
  }, (ev) => {
    if (!begun) { click(); return; }
    if (!pulling) return;
    const other = pulledTo();
    letGo();
    if (other && ev.type === "pointerup") moveEnd(key, end, other);
  });
}

function moveEnd(key, end, other) {
  const { w, from, to } = drawn.get(key);
  const [fixed, old] = end === "to" ? [from, to] : [to, from];
  if (other.key === old.key) return;
  if (w.kind === "supply" && !takes(w, fixed, other)) {
    fail(T`Ce câble d'alimentation va sur une broche ${fixed.net.toUpperCase()} de la carte.`);
    return;
  }
  // Another pin of the same supply: only the drawing changes
  if (w.kind !== "jumper" && old.kind === "rail" && other.kind === "rail" && old.rail === other.rail) {
    keepLook(key, key, old, other);
    (layout.wires[key] = layout.wires[key] || {}).rail = other.key;
    cableChanged();
    return;
  }
  const before = snapshot();
  const partners = w.kind === "bus" ? project.parts.filter((p) => p.bus === partById(w.part).bus).map((p) => p.id) : [];
  if (!rewire(w, fixed, other)) { putBack(before); draw(); showForm(); return; }
  draw();
  // The other cables of a bus that changed of pin
  for (const id of end === "to" && other.kind === "board" ? partners : []) {
    const pin = `part:${id}:bus:${w.role}`;
    if (id !== w.part) keepLook(`${pin}|${old.key}`, `${pin}|${other.key}`, old, other);
  }
  const now = cableBetween(fixed, other);
  if (now) {
    keepLook(key, now, old, other, plain(drawn.get(now)[end].key) !== plain(other.key));
    selected = { kind: "wire", wire: drawn.get(now).w };
  } else selected = null;  // in the holes of a breadboard: no cable to draw
  changed();
  showForm();
}

// A cable whose end went from `old` to `other` keeps its colour, and its way when it reaches
// the new pin from the same side; `turned`: it is now drawn from its other end
function keepLook(key, now, old, other, turned = false) {
  const look = layout.wires[key];
  if (!look) return;
  delete layout.wires[key];
  if (old.side !== other.side || (old.edge || "") !== (other.edge || "")) for (const k of ["points", "from", "to"]) delete look[k];
  if (look.points && turned) {
    look.points.reverse();
    [look.from, look.to] = [look.to, look.from];
  }
  delete look.rail;
  if (other.kind === "rail") look.rail = other.key;
  layout.wires[now] = look;
}

// What the project says of a cable, with one end on another pin
function rewire(w, fixed, other) {
  if (w.kind === "jumper" && (fixed.kind === "hole" || other.kind === "hole")) {
    if (other.kind === "power") return wireUp(fixed, other);  // says why not
    layout.jumpers[w.jumper] = [fixed.key, other.key];
    syncNets();
    return true;
  }
  // From the part's pin, a new wire takes the old one's place
  if (w.part && fixed.owner === w.part && other.kind !== "hole") return wireUp(fixed, other);
  const bus = w.kind === "bus" ? partById(w.part).bus : null;
  const link = w.power !== undefined ? project.power[w.power] : null;
  if (bus) leaveLine(w, other.kind === "partbus" && other.owner !== w.part); else unwire(w);
  if (!wireUp(fixed, other)) return false;
  if (link) project.power.splice(w.power, 0, { ...link, ...project.power.pop() });
  if (bus) dropEmptyBus(bus);
  return true;
}

// One line of the bus leaves the part, its others stay where they are. When the bus goes on
// without it, the part has its own with what is left
function leaveLine(w, goesOn) {
  const part = partById(w.part);
  const bus = part.bus;
  const alone = project.parts.filter((p) => p.bus === bus).length === 1;
  const left = { ...project.buses[bus] };
  delete left[w.role];
  const any = busRoles(left.type).some((r) => left[r]);
  if (alone && !goesOn) {
    project.buses[bus] = left;
    if (any) return;
  }
  delete part.bus;
  if (any) { part.bus = freshId(bus); project.buses[part.bus] = left; } else if (!goesOn) dropEmptyBus(bus);
}
