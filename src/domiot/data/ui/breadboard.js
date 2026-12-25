// The breadboard of the plan (ADR 0023). It is only in editor.json: what its holes and its
// jumper wires join becomes the pins of domiot.yaml, as a wire drawn straight to the board
// would. A part is in it when its legs are over holes.
//
// Keys: layout.nodes["bb:1"] its place; a hole, bb:1:c12 (rows a to j, or tp tn bp bn for
// the + and - lines of the top and the bottom); layout.jumpers, pairs of holes and
// connector keys (edit.js).
"use strict";

const TOOLS = { breadboard: { name: "Breadboard", text: T("Plaque d'essai, 400 points"), group: "montage", words: T("plaque essai prototype montage sans soudure trous") } };
const PITCH = 9.6;
const COLUMNS = 30;
const ROWS = { tp: 10, tn: 19.6, a: 38.8, b: 48.4, c: 58, d: 67.6, e: 77.2, f: 106, g: 115.6, h: 125.2, i: 134.8, j: 144.4, bp: 163.6, bn: 173.2 };
const HOLE = /^(bb:\d+):([a-z]+)(\d+)$/;
const isBreadboard = (key) => /^bb:\d+$/.test(key);
const breadboards = () => Object.keys(layout.nodes).filter(isBreadboard);

function holePlace(key) {
  const [, bb, row, n] = HOLE.exec(key) || [];
  const at = layout.nodes[bb];
  return at && ROWS[row] ? { x: at.x + 14.8 + PITCH * (n - 1), y: at.y + ROWS[row] } : null;
}

// The hole nearest to a point, within `far`
function holeAt(p, far = 4.8) {
  let best = null;
  for (const bb of breadboards()) {
    const at = layout.nodes[bb];
    const n = Math.round((p.x - at.x - 14.8) / PITCH) + 1;
    if (n < 1 || n > COLUMNS) continue;
    for (const [row, y] of Object.entries(ROWS)) {
      const d = Math.hypot(at.x + 14.8 + PITCH * (n - 1) - p.x, at.y + y - p.y);
      if (d <= far && (!best || d < best.d)) best = { d, key: `${bb}:${row}${n}` };
    }
  }
  return best && best.key;
}

// What a hole is joined to under the plastic: half a column, or a whole line
function strip(key) {
  const [, bb, row, n] = HOLE.exec(key);
  if (row.length === 2) return `${bb}:${row}`;
  return `${bb}:${row <= "e" ? "T" : "B"}${n}`;
}

function holeConn(key) {
  const [, bb, row] = HOLE.exec(key);
  const at = layout.nodes[bb];
  const place = holePlace(key);
  if (!place) return null;
  return { key, kind: "hole", node: bb, side: ROWS[row] < 92 ? "t" : "b", box: { x: at.x, y: at.y, w: 308, h: 184 }, ...place };
}

// A connector of the plan from its key, also one that is not drawn yet
function connOf(key) {
  if (HOLE.test(key)) return holeConn(key);
  if (key.startsWith("board:")) return { key, kind: "board", pin: key.slice(6) };
  const [, owner, what, name] = key.split(":");
  if (what === "pin") return { key, kind: "gpio", owner };
  return { key, kind: { role: "gpio", bus: "partbus", out: "out", port: "power" }[what], owner, role: name };
}

// The legs of the parts: [{key, x, y, net}], net being the supply that leg needs
function legs() {
  const list = [];
  for (const part of project.parts) {
    const p = layout.nodes[`part:${part.id}`];
    const t = type(part);
    if (!p) continue;
    pinKeys(part).forEach((pin, i) => {
      if (!pin.to || unusedRow(part, pin)) return;
      const supply = SUPPLIES.has(pin.to);
      if (supply && (!t || isPower(t))) return;
      const net = supply ? (pin.to === "rest" ? restOf(part, t) : pin.to) : null;
      list.push({ key: supply ? `part:${part.id}:leg:${i}` : `part:${part.id}:${pin.to}`, x: p.x + pin.x, y: p.y + pin.y, net });
    });
  }
  return list;
}

// Everything the breadboards join: {of: key -> its net}, a net being
// {pins, gpios, rails, outs, needs: the supplies its legs need, holes}
function nets() {
  const parent = new Map();
  const find = (k) => { while (parent.has(k) && parent.get(k) !== k) k = parent.get(k); return k; };
  const add = (k) => { if (!parent.has(k)) parent.set(k, k); return k; };
  const join = (a, b) => parent.set(find(add(a)), find(add(b)));
  const node = (k) => (HOLE.test(k) ? strip(k) : k.replace(/#\d+$/, ""));  // rail:gnd#2 is rail:gnd
  const needs = new Map();
  const plugged = new Map();
  if (breadboards().length) {
    for (const leg of legs()) {
      const hole = holeAt(leg, 2);
      if (!hole) continue;
      plugged.set(leg.key, hole);
      join(leg.key, strip(hole));
      if (leg.net) needs.set(leg.key, leg.net);
    }
  }
  for (const [a, b] of layout.jumpers) join(node(a), node(b));
  const all = new Map();
  for (const k of parent.keys()) {
    const root = find(k);
    if (!all.has(root)) all.set(root, { pins: [], gpios: [], rails: [], outs: [], needs: [], strips: [] });
    const net = all.get(root);
    if (needs.has(k)) net.needs.push(needs.get(k));
    else if (k.startsWith("board:")) net.gpios.push(k);
    else if (k.startsWith("rail:")) net.rails.push(k.slice(5));
    else if (/^part:\w+:out:/.test(k)) net.outs.push(k);
    else if (k.startsWith("part:")) net.pins.push(k);
    else net.strips.push(k);
  }
  return { of: (k) => (parent.has(node(k)) ? all.get(find(node(k))) : null), all: [...all.values()], plugged };
}

// The wires these nets make: a part's pin -> the GPIO or the relay's output it reaches
function netWires(found = nets()) {
  const out = new Map();
  for (const net of found.all) {
    const from = net.gpios.length === 1 ? net.gpios[0] : !net.gpios.length && net.outs.length === 1 ? net.outs[0] : null;
    for (const pin of from ? net.pins : []) if (!from.startsWith("part:") || feedable(connOf(pin))) out.set(pin, from);
  }
  return out;
}

let throughBoard = new Map();  // netWires() as domiot.yaml has it

// After a part, a breadboard or a jumper wire moved: domiot.yaml follows
function syncNets() {
  const found = nets();
  const now = netWires(found);
  const kept = selected;
  for (const [pin, from] of throughBoard) {
    if (now.get(pin) === from) continue;
    const w = wires().find((x) => x.a === pin && x.b === from);
    if (w) unwire(w);
  }
  for (const [pin, from] of now) {
    if (throughBoard.get(pin) !== from && !wires().some((x) => x.a === pin && x.b === from)) wireUp(connOf(pin), connOf(from));
  }
  selected = kept;
  throughBoard = now;
  const short = found.all.map(shortCircuit).find(Boolean);
  if (short) fail(short);
}

// What must not be joined, said to the person, or null
function shortCircuit(net) {
  const rails = [...new Set([...net.rails, ...net.needs])];
  const names = [...rails.map((r) => r.toUpperCase()), ...net.gpios.map((g) => g.slice(6))];
  const wrong = rails.length > 1 || net.gpios.length > 1 || (rails.length && (net.gpios.length || net.pins.length));
  if (!wrong) return null;
  const what = names.length > 1 ? names.join(T(" et ")) : T`${names[0]} et une broche de signal`;
  return T`Attention, ${what} se touchent sur la breadboard${placeOf(net)}.`;
}

function placeOf(net) {
  const column = net.strips.map((s) => /:[TB](\d+)$/.exec(s)).find(Boolean);
  return column ? T`, colonne ${column[1]}` : "";
}

function addBreadboard(at = null) {
  if (locked()) return;
  fail("");
  let n = 1;
  while (layout.nodes[`bb:${n}`]) n++;
  const key = `bb:${n}`;
  const b = shape(project.board, 0);
  const bp = layout.nodes.board;
  if (!at) {
    // Below the board and what is there already
    const low = Object.entries(layout.nodes).map(([k, o]) => o.y + (sizeOf(k) || { h: 0 }).h);
    at = { x: bp.x + b.w / 2, y: Math.max(...low) + 64 + 92 };
  }
  layout.nodes[key] = { x: snap(at.x - 154), y: snap(at.y - 92) };
  // Its + and - lines get the board's supply, as one always starts
  layout.jumpers.push(["rail:3v3", `${key}:tp1`], ["rail:gnd", `${key}:tn2`], [`${key}:tp30`, `${key}:bp30`], [`${key}:tn29`, `${key}:bn29`]);
  selected = { kind: "breadboard", id: key };
  closePicker();
  syncNets();
  changed();
  showForm();
  reveal(key);
}

function removeBreadboard(key) {
  delete layout.nodes[key];
  layout.jumpers = layout.jumpers.filter((j) => !j.some((k) => k.startsWith(`${key}:`)));
  syncNets();
}

function addJumper(a, b) {
  if (a.key === b.key) return false;
  if (a.kind === "power" || b.kind === "power") { fail(T("Une batterie ou un chargeur se relie directement, pas par la breadboard.")); return false; }
  layout.jumpers.push([a.key, b.key]);
  syncNets();
  return true;
}

// A part dropped over a breadboard: its first leg there goes in the nearest hole
function plug(part, x, y) {
  for (const pin of pinKeys(part)) {
    const hole = holeAt({ x: x + pin.x, y: y + pin.y }, 7);
    if (!hole) continue;
    const p = holePlace(hole);
    return [p.x - pin.x, p.y - pin.y];
  }
  return [snap(x), snap(y)];
}

// The parts whose legs are in it move with it
function pluggedIn(key) {
  const ids = new Set();
  for (const [leg, hole] of nets().plugged) if (hole.startsWith(`${key}:`)) ids.add(leg.split(":")[1]);
  return [...ids].map((id) => layout.nodes[`part:${id}`]);
}

function drawBreadboard(layers, key) {
  const p = layout.nodes[key];
  const on = selected && selected.kind === "breadboard" && selected.id === key;
  const g = el("g", { class: `node breadboard${on ? " selected" : ""}`, transform: `translate(${p.x},${p.y})` }, layers.nodes);
  g.dataset.node = key;
  g.append(picture(key, "/art/breadboard.svg", 308, 184));
  el("rect", { class: "frame", x: -4, y: -4, width: 316, height: 192, rx: 5 }, g);
  const r = el("rect", { class: "grab", width: 308, height: 184, fill: "transparent" }, g);
  r.addEventListener("pointerdown", (e) => {
    const hole = runActive ? null : holeAt(svgPoint(e), 3.4);
    if (hole) startWire(e, holeConn(hole)); else startMove(e, key, { kind: "breadboard", id: key });
  });
}

// A jumper wire between two holes: it hangs a little. The points of its curve
function hanging(a, b) {
  const sag = Math.min(26, 6 + Math.hypot(a.x - b.x, a.y - b.y) / 7);
  const flat = Math.abs(a.y - b.y) < Math.abs(a.x - b.x);
  const [mx, my] = [(a.x + b.x) / 2 + (flat ? 0 : sag), (a.y + b.y) / 2 + (flat ? sag : 0)];
  return [0, 1, 2, 3, 4, 5, 6, 7, 8].map((i) => i / 8).map((t) => [a.x, a.y].map((v, k) => (1 - t) ** 2 * v + 2 * t * (1 - t) * [mx, my][k] + t * t * [b.x, b.y][k]));
}

// The hole of a + or - line that has this supply, near a leg
function supplyHole(leg, net, found, taken) {
  for (const row of leg.y < layout.nodes[leg.bb].y + 92 ? ["tp", "tn", "bp", "bn"] : ["bp", "bn", "tp", "tn"]) {
    const line = found.of(`${leg.bb}:${row}1`);
    if (!line || !line.rails.includes(net)) continue;
    const n0 = +HOLE.exec(leg.hole)[3];
    for (let far = 0; far < COLUMNS; far++) {
      for (const n of [n0 + far, n0 - far]) {
        const key = `${leg.bb}:${row}${n}`;
        if (n < 1 || n > COLUMNS || taken.has(key)) continue;
        taken.add(key);
        return holeConn(key);
      }
    }
  }
  return null;
}
