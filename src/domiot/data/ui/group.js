// Several things of the plan at once: a frame drawn around them, or a click on each with
// Shift or Ctrl; then they move, are duplicated and are deleted together. The button of the
// plan does the same as the key held down, for a finger.
//
// selected = {kind: "group", keys}, the keys of layout.nodes, at least two.
"use strict";

let picking = false;       // the button is on
let framing = false;       // a frame is being drawn

const multi = (e) => !runActive && (picking || e.shiftKey || e.ctrlKey || e.metaKey);
const isPart = (key) => key.startsWith("part:");
const exists = (key) => !!layout.nodes[key] && !!sizeOf(key);

const selectionOf = (key) => (isPart(key) ? { kind: "part", id: key.slice(5) } : key === "board" ? { kind: "board" } : { kind: "breadboard", id: key });

// The keys of what is selected; a cable is none of them
function chosen() {
  if (!selected || selected.kind === "wire") return [];
  if (selected.kind === "group") return selected.keys;
  return [{ board: "board", breadboard: selected.id, part: `part:${selected.id}` }[selected.kind]];
}

const isChosen = (key) => chosen().includes(key);

function choose(keys) {
  selected = keys.length > 1 ? { kind: "group", keys } : keys.length ? selectionOf(keys[0]) : null;
}

const toggled = (key) => (isChosen(key) ? chosen().filter((k) => k !== key) : [...chosen(), key]);

// After the drawing changed by itself (undo, the file): what is gone is not selected any more
function dropMissing() {
  if (selected && selected.kind !== "wire") choose(chosen().filter(exists));
}

function setPicking(on) {
  picking = on;
  $("pick").setAttribute("aria-pressed", String(on));
  $("canvas").classList.toggle("picking", on);
}

// --- Moving together ---------------------------------------------------------------------

// Moves these from where they are now: a function of the distance, false when it changes
// nothing. `lead` goes on the grid or in the holes, the others keep their place around it.
// The parts plugged in a breadboard go with it.
function mover(keys, lead) {
  const inBoard = pluggedIn();
  const carried = [...inBoard.keys()].filter((k) => keys.includes(inBoard.get(k)));
  if (keys.some(isBreadboard)) lead = inBoard.get(lead) && carried.includes(lead) ? inBoard.get(lead) : keys.find(isBreadboard);
  const start = new Map([...new Set([...keys, ...carried])].map((k) => [k, { ...layout.nodes[k] }]));
  const put = (key, [x, y]) => { layout.nodes[key].x = x; layout.nodes[key].y = y; };
  return (dx, dy) => {
    const s = start.get(lead);
    const to = [s.x + dx, s.y + dy];
    const at = isPart(lead) ? plug(partById(lead.slice(5)), ...to) : to.map(snap);
    if (at[0] === layout.nodes[lead].x && at[1] === layout.nodes[lead].y) return false;
    put(lead, at);
    const beside = (k) => [start.get(k).x + at[0] - s.x, start.get(k).y + at[1] - s.y];
    const others = [...start.keys()].filter((k) => k !== lead);
    const loose = others.filter((k) => isPart(k) && !carried.includes(k));
    for (const k of others) if (!loose.includes(k)) put(k, beside(k));
    // Over a breadboard that stays where it is, each one finds its holes
    for (const k of loose) put(k, intoHoles(partById(k.slice(5)), ...beside(k)) || beside(k));
    return true;
  };
}

function placed(keys) {
  if (breadboards().length && keys.some((k) => k !== "board")) { fail(""); syncNets(); changed(); showForm(); return; }
  remember();
  dirty = true;
  showState();
  placeForm();
}

// --- The frame ---------------------------------------------------------------------------

// What a frame takes: the parts it touches; the board and the breadboards, which the parts
// are on, only when it goes round them
function inFrame(x1, y1, x2, y2) {
  return Object.keys(layout.nodes).filter(exists).filter((key) => {
    const n = layout.nodes[key];
    const { w, h } = sizeOf(key);
    return isPart(key) ? n.x < x2 && n.x + w > x1 && n.y < y2 && n.y + h > y1 : n.x >= x1 && n.x + w <= x2 && n.y >= y1 && n.y + h <= y2;
  });
}

// From the background, or from the board or a breadboard (`key`), which a click takes
function startFrame(e, key = null) {
  if (e.button !== 0 || framing) return;
  e.stopPropagation();
  $("canvas").focus({ preventScroll: true });
  closePicker();
  framing = true;
  const before = chosen();
  const from = svgPoint(e);
  let drawing = false;
  follow(e, (ev) => {
    if (ev.pointerId !== e.pointerId) return;
    if (!drawing && Math.hypot(ev.clientX - e.clientX, ev.clientY - e.clientY) < 4) return;
    drawing = true;
    busy(true);
    const to = svgPoint(ev);
    const [x1, y1, x2, y2] = [Math.min(from.x, to.x), Math.min(from.y, to.y), Math.max(from.x, to.x), Math.max(from.y, to.y)];
    $("frame").setAttribute("d", `M${x1} ${y1}H${x2}V${y2}H${x1}Z`);
    const now = [...new Set([...before, ...inFrame(x1, y1, x2, y2)])];
    if (now.join() === chosen().join()) return;
    choose(now);
    draw();
  }, () => {
    framing = false;
    busy(false);
    $("frame").setAttribute("d", "");
    if (!drawing && key) choose(toggled(key));
    else if (!drawing && !(e.shiftKey || e.ctrlKey || e.metaKey)) choose([]);
    draw();
    showForm();
  });
}

function chooseAll() {
  if (!project || runActive) return;
  closePicker();
  choose(Object.keys(layout.nodes).filter(exists));
  draw();
  showForm();
}

// --- What can be done with them ----------------------------------------------------------

function groupForm(form) {
  const names = selected.keys.map((k) => (isPart(k) ? k.slice(5) : k === "board" ? T("la carte") : TOOLS.breadboard.name));
  $("form-title").textContent = T`${names.length} éléments choisis`;
  $("form-kind").textContent = "";
  form.append(make("p", { class: "wide" }, names.join(", ")),
    make("p", { class: "wide muted" }, T("Tire sur l'un d'eux pour les déplacer ensemble. Maj + clic en ajoute ou en retire un.")));
}
