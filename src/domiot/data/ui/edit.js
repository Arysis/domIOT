// domIOT's editor (M14): draw a project with the mouse, it writes domiot.yaml.
// The page holds the project as the YAML's data; the sheet is redrawn from it after
// every change, so what is drawn is always what will be saved. Positions go in
// editor.json, next to domiot.yaml.
"use strict";

const $ = (id) => document.getElementById(id);
const SVG = "http://www.w3.org/2000/svg";
const ROW = 18;
const HEAD = 38;
const ID_RE = /^[a-z][a-z0-9_]*$/;

let socket = null;
let ids = 0;
const waiting = new Map();

let cat = null;            // {parts, boards}
let project = null;        // the YAML's data
let header = "";           // comment lines at the top of domiot.yaml, kept as they are
let layout = { nodes: {}, view: { x: 0, y: 0, zoom: 1 } };
let issues = [];
let dirty = false;
let selected = null;       // {kind: "part", id} | {kind: "bus", id} | {kind: "wire", wire}
let checking = null;       // debounce timer
let checkSeq = 0;
let conns = new Map();     // connector key -> connector, filled by draw()
let runActive = false;     // a run started from here is going: the drawing is read-only
let live = null;           // the run's last state
let runIds = 0;
const runWaiting = new Map();
let stateTimer = null;

// --- Connection ------------------------------------------------------------------------

function connect() {
  const token = new URLSearchParams(location.hash.slice(1)).get("token")
    || sessionStorage.getItem("domiot-editor-token");
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  if (!token) {
    // The studio on a server: a password, then the session the page keeps
    socket = new WebSocket(`${scheme}://${location.host}/editor`);
    socket.onopen = () => {
      const session = localStorage.getItem("domiot-studio-session");
      if (session) call("session", { session }).then(loggedIn, () => askLogin());
      else askLogin();
    };
    socket.onerror = () => fail("This page needs the editor's link with its token: domiot edit prints it.");
    wire();
    return;
  }
  sessionStorage.setItem("domiot-editor-token", token);
  history.replaceState(null, "", location.pathname);
  socket = new WebSocket(`${scheme}://${location.host}/editor?token=${encodeURIComponent(token)}`);
  socket.onopen = () => hello().then(start, (e) => fail(e.message));
  wire();
}

// The project this page showed before it was reloaded opens again (and its run, if any)
function hello() { return call("hello", { open: sessionStorage.getItem("domiot-studio-open") || "" }); }

function askLogin() {
  for (const id of ["home", "system", "code", "wiring"]) $(id).hidden = true;
  document.querySelector(".runbar").hidden = true;
  for (const id of ["tabs", "name", "board", "state", "import", "add-i2c", "add-spi", "save"]) $(id).hidden = true;
  $("login").hidden = false;
  $("login-password").focus();
}

function loggedIn(r) {
  localStorage.setItem("domiot-studio-session", r.session);
  $("login").hidden = true;
  fail("");
  hello().then(start, (e) => fail(e.message));
}

function login(e) {
  e.preventDefault();
  call("login", { password: $("login-password").value }).then((r) => {
    $("login-password").value = "";
    loggedIn(r);
  }, (err) => fail(err.message));
}

function wire() {
  socket.onmessage = (e) => {
    const msg = JSON.parse(e.data);
    const w = waiting.get(msg.id);
    if (!w) { pushed(msg); return; }
    waiting.delete(msg.id);
    msg.ok ? w.resolve(msg) : w.reject(new Error(msg.error));
  };
  socket.onclose = () => { setState("disconnected", "failed"); $("save").disabled = true; };
}

function call(cmd, args = {}) {
  const id = ++ids;
  socket.send(JSON.stringify({ id, cmd, ...args }));
  return new Promise((resolve, reject) => waiting.set(id, { resolve, reject }));
}

function fail(text) { $("message").textContent = text; }
function setState(text, kind = "") { const s = $("state"); s.textContent = text; s.className = `pill ${kind}`; }

function start(msg) {
  cat = msg.catalogue;
  studio = !!msg.studio;
  $("go-home").hidden = !studio;
  $("brand").textContent = studio ? "domIOT studio" : "domIOT editor";
  if (studio) { projectsList = msg.projects || []; $("root").textContent = msg.root || ""; }
  if (!msg.project) { show("home"); return; }
  loadProject(msg);
}

function loadProject(msg) {
  project = msg.project;
  selected = null;
  layout = { nodes: {}, view: { x: 0, y: 0, zoom: 1 } };
  files = msg.files || [];
  openFile = null;
  codeDirty = false;
  $("file-text").value = "";
  showFile();
  header = msg.header || "";
  if (msg.layout && typeof msg.layout === "object") {
    layout = { nodes: msg.layout.nodes || {}, view: msg.layout.view || { x: 0, y: 0, zoom: 1 } };
  }
  project.parts = Array.isArray(project.parts) ? project.parts : [];
  document.title = `${project.name || "project"} · domIOT editor`;
  fillBoards();
  fillPalette();
  fillScenarios(msg.scenarios || []);
  $("name").value = project.name || "";
  setState(msg.exists ? "saved" : "new file", msg.exists ? "saved" : "dirty");
  dirty = !msg.exists;
  $("save").disabled = false;
  if (msg.opened) {
    document.title = `${msg.opened} · domIOT studio`;
    sessionStorage.setItem("domiot-studio-open", msg.opened);
  }
  setRunning(!!msg.running);
  if (msg.running === "live") refresh();
  setBroken(msg.broken);
  if (broken) {
    show("code");
    readFile("domiot.yaml");
    return;
  }
  show("wiring");
  draw();
  check();
}

// --- The studio (phase 4): the projects, and each project's text files ------------------

let studio = false;
let view = "wiring";       // "home" | "wiring" | "code"
let projectsList = [];
let files = [];            // [{path, size}]
let openFile = null;       // the path in the code editor
let codeDirty = false;
let broken = null;         // why domiot.yaml cannot be drawn, or null

function setBroken(why) {
  broken = why || null;
  $("run").disabled = !!broken || runActive || !$("scenario").options.length;
  if (broken) { setState("not valid", "failed"); fail(broken); }
}

function show(which) {
  if (which === "wiring" && broken) { fail(`Fix domiot.yaml first. ${broken}`); return; }
  view = which;
  $("home").hidden = which !== "home";
  $("system").hidden = which !== "system";
  $("wiring").hidden = which !== "wiring";
  $("code").hidden = which !== "code";
  const inProject = which !== "home" && which !== "system";
  for (const id of ["tabs", "name", "board", "state"]) $(id).hidden = !inProject;
  for (const id of ["import", "add-i2c", "add-spi", "save"]) $(id).hidden = which !== "wiring";
  document.querySelector(".runbar").hidden = !inProject;
  $("tab-wiring").classList.toggle("on", which === "wiring");
  $("tab-code").classList.toggle("on", which === "code");
  if (which === "home") { document.title = "domIOT studio"; fillProjects(); }
  if (which === "code") {
    if (openFile === "domiot.yaml" && !codeDirty) readFile(openFile, true);  // the drawing may have changed it
    fillFiles();
  }
  if (which === "wiring") applyView();
}

function leaving() {
  if (view === "system" && sysDirty) { fail("system.yaml is not saved: save it first (Ctrl+S)."); return false; }
  if (runActive) { fail("A run is going: stop it first."); return false; }
  if (dirty) { fail("The wiring is not saved: save it first (Ctrl+S)."); return false; }
  if (codeDirty) { fail(`${openFile} is not saved: save it first (Ctrl+S).`); return false; }
  fail("");
  return true;
}

function goHome() {
  if (!leaving()) return;
  call("projects").then((r) => { projectsList = r.projects; sessionStorage.removeItem("domiot-studio-open"); show("home"); }, (e) => fail(e.message));
}

function fillProjects() {
  const list = $("projects");
  list.replaceChildren();
  if (!projectsList.length) {
    const li = document.createElement("li");
    li.className = "system";
    li.textContent = "No project yet: create one.";
    list.appendChild(li);
  }
  for (const p of projectsList) {
    const li = document.createElement("li");
    const title = document.createElement("strong");
    title.textContent = p.name;
    const small = document.createElement("small");
    if (p.kind === "system") {
      li.className = "system";
      small.textContent = `system of ${p.devices.length} devices: ${p.devices.join(", ")}`;
      li.title = "Open this system: its devices, system.yaml, and a run of all of them";
      li.addEventListener("click", () => openSystem(p.name));
    } else {
      if (p.system) li.className = "device";
      small.textContent = `${p.board || "no board"} · ${p.firmware || "no firmware"} · ${p.parts} part${p.parts === 1 ? "" : "s"}`;
      li.title = "Open this project";
      li.addEventListener("click", () => openProject(p.name));
    }
    li.append(title, small);
    list.appendChild(li);
  }
}

function openProject(name) {
  fail("");
  call("open", { name }).then(loadProject, (e) => fail(e.message));
}

function createProject(e) {
  e.preventDefault();
  fail("");
  const name = $("new-name").value.trim();
  call("new_project", { name, chip: $("new-chip").value }).then((r) => {
    $("new-name").value = "";
    projectsList = r.projects || projectsList;
    loadProject(r);
  }, (err) => fail(err.message));
}

// --- Systems in the studio: several devices on one clock ------------------------------

let sys = null;            // the open system's view
let sysDirty = false;
let sysRunning = false;

function openSystem(name) {
  if (!leaving()) return;
  call("open_system", { name }).then((r) => {
    project = null;
    showSystem(r);
    $("system-out").textContent = "";
    setSystemRunning(!!r.running);
    show("system");
    document.title = `${name} · domIOT studio`;
  }, (e) => fail(e.message));
}

function showSystem(r) {
  sys = r;
  sysDirty = false;
  $("system-title").textContent = `System ${r.system}`;
  $("system-text").value = r.text;
  $("system-state").textContent = "saved";
  $("system-state").className = "pill saved";
  const list = $("system-devs");
  list.replaceChildren();
  for (const d of r.devices) {
    const li = document.createElement("li");
    const t = document.createElement("strong");
    t.textContent = d.name;
    const s = document.createElement("small");
    s.textContent = `${d.board} · open its wiring and code`;
    li.append(t, s);
    li.addEventListener("click", () => { if (!sysDirty && !sysRunning) openProject(d.project); else fail("Save system.yaml and stop the run first."); });
    list.appendChild(li);
  }
  $("system-errors").textContent = (r.errors || []).join("\n");
  const sel = $("system-scenario");
  sel.replaceChildren();
  for (const n of r.scenarios || []) {
    const o = document.createElement("option");
    o.value = n; o.textContent = `scenario ${n}`;
    sel.appendChild(o);
  }
  $("system-run").disabled = sysRunning || !(r.scenarios || []).length || (r.errors || []).length > 0;
}

function saveSystem() {
  if (!sys) return;
  call("write_system", { name: sys.system, text: $("system-text").value }).then(showSystem, (e) => fail(e.message));
}

function setSystemRunning(on) {
  sysRunning = on;
  $("system-stop").disabled = !on;
  $("system-run").disabled = on || !sys || !(sys.scenarios || []).length || (sys.errors || []).length > 0;
}

function runSystem() {
  if (!sys) return;
  if (sysDirty) { fail("system.yaml is not saved: save it first."); return; }
  fail("");
  $("system-out").textContent = "";
  call("run_system", { name: sys.system, scenario: $("system-scenario").value }).then((r) => {
    setSystemRunning(true);
    appendOut(`$ domiot ${r.command}\n`);
  }, (e) => fail(e.message));
}

function appendOut(text) {
  const out = $("system-out");
  const atEnd = out.scrollTop + out.clientHeight >= out.scrollHeight - 4;
  out.textContent += text;
  if (out.textContent.length > 400000) out.textContent = out.textContent.slice(-300000);
  if (atEnd) out.scrollTop = out.scrollHeight;
}

function createSystem(e) {
  e.preventDefault();
  fail("");
  const devices = $("system-devices").value.split(",").map((s) => s.trim()).filter(Boolean);
  call("new_system", { name: $("system-name").value.trim(), devices, chip: $("system-chip").value }).then((r) => {
    $("system-name").value = ""; $("system-devices").value = "";
    projectsList = r.projects || projectsList;
    showSystem(r);
    $("system-out").textContent = "";
    setSystemRunning(false);
    show("system");
  }, (err) => fail(err.message));
}

function addDevice(e) {
  e.preventDefault();
  if (!sys) return;
  if (sysDirty) { fail("system.yaml is not saved: save it first."); return; }
  const device = $("add-device-name").value.trim();
  if (!device) return;
  call("add_device", { name: sys.system, device }).then((r) => {
    $("add-device-name").value = "";
    projectsList = r.projects || projectsList;
    showSystem(r);
  }, (err) => fail(err.message));
}

function fillFiles() {
  const list = $("files");
  list.replaceChildren();
  for (const f of files) {
    const li = document.createElement("li");
    li.textContent = f.path;
    if (f.path === openFile) li.className = "on";
    li.addEventListener("click", () => readFile(f.path));
    list.appendChild(li);
  }
  if (!openFile && files.length) {
    // The firmware first: what one comes here to write
    const fw = project && project.firmware && Object.values(project.firmware)[0];
    const first = files.find((f) => f.path === fw) || files.find((f) => f.path !== "domiot.yaml") || files[0];
    readFile(first.path);
  }
}

function showFile() {
  $("file-name").textContent = openFile || "Choose a file";
  $("file-text").disabled = !openFile;
  $("file-save").disabled = !openFile;
  $("file-delete").disabled = !openFile || openFile === "domiot.yaml";
  const s = $("file-state");
  s.textContent = !openFile ? "–" : codeDirty ? "not saved" : "saved";
  s.className = `pill ${!openFile ? "" : codeDirty ? "dirty" : "saved"}`;
}

function readFile(path, again = false) {
  if (path === openFile && !again) return;
  if (codeDirty) { fail(`${openFile} is not saved: save it first (Ctrl+S).`); return; }
  if (path === "domiot.yaml" && dirty) { fail("The wiring is not saved: save it first, then edit domiot.yaml."); return; }
  fail("");
  call("read_file", { path }).then((r) => {
    openFile = r.path;
    codeDirty = false;
    $("file-text").value = r.text;
    showFile();
    fillFiles();
    if (broken) fail(broken);
  }, (e) => fail(e.message));
}

function afterFiles(r) {
  files = r.files;
  fillScenarios(r.scenarios || []);
  if (r.project) {
    // domiot.yaml was written as text: the drawing follows it
    project = r.project;
    project.parts = Array.isArray(project.parts) ? project.parts : [];
    header = r.header || "";
    dirty = false;
    setState("saved", "saved");
    $("name").value = project.name || "";
    fillBoards();
    draw();
  }
  setBroken(r.broken);
  // The problems depend on the other files too (the firmware, the scenarios)
  if (project && !r.broken) check();
  fillFiles();
}

function saveFile() {
  if (!openFile) return;
  fail("");
  call("write_file", { path: openFile, text: $("file-text").value }).then((r) => {
    codeDirty = false;
    showFile();
    afterFiles(r);
  }, (e) => fail(e.message));
}

function deleteFile() {
  if (!openFile || openFile === "domiot.yaml") return;
  const path = openFile;
  // Two clicks, no dialog: the button asks once
  const b = $("file-delete");
  if (b.dataset.armed !== path) { b.dataset.armed = path; b.textContent = "Delete? Click again"; return; }
  b.dataset.armed = ""; b.textContent = "Delete";
  call("delete_file", { path }).then((r) => {
    openFile = null; codeDirty = false; $("file-text").value = ""; showFile(); afterFiles(r);
  }, (e) => fail(e.message));
}

function newFile(e) {
  e.preventDefault();
  const path = $("new-file-name").value.trim();
  if (!path) return;
  if (codeDirty) { fail(`${openFile} is not saved: save it first (Ctrl+S).`); return; }
  if (files.some((f) => f.path === path)) { readFile(path); return; }
  call("write_file", { path, text: "" }).then((r) => {
    $("new-file-name").value = "";
    afterFiles(r);
    readFile(path);
  }, (err) => fail(err.message));
}

function newScenario(e) {
  e.preventDefault();
  const name = $("new-scenario-name").value.trim();
  if (!name) return;
  if (codeDirty) { fail(`${openFile} is not saved: save it first (Ctrl+S).`); return; }
  call("new_scenario", { name }).then((r) => {
    $("new-scenario-name").value = "";
    afterFiles(r);
    readFile(r.path);
  }, (err) => fail(err.message));
}

function codeKeys(e) {
  if (e.key === "Tab" && !e.ctrlKey && !e.altKey && !e.metaKey) {
    // Two spaces, as YAML wants; Esc then Tab leaves the text
    e.preventDefault();
    const t = e.target;
    const at = t.selectionStart;
    t.setRangeText("  ", at, t.selectionEnd, "end");
    t.dispatchEvent(new Event("input"));
  }
}

// --- Changes ---------------------------------------------------------------------------

function changed() {
  dirty = true;
  setState("not saved", "dirty");
  draw();
  clearTimeout(checking);
  checking = setTimeout(check, 350);
}

function check() {
  const seq = ++checkSeq;
  call("check", { project, header }).then((r) => {
    if (seq === checkSeq) showIssues(r.issues);
  }, (e) => fail(e.message));
}

function save() {
  if (!project) return;
  if (codeDirty && openFile === "domiot.yaml") { fail("domiot.yaml is changed in Code: save or reload it there first."); return; }
  fail("");
  call("save", { project, header, layout }).then((r) => {
    dirty = false;
    setState("saved", "saved");
    showIssues(r.issues);
  }, (e) => { setState("not saved", "failed"); fail(e.message); });
}

const type = (part) => cat.parts[part.type] || null;
const board = () => cat.boards[project.board] || null;
const partById = (id) => project.parts.find((p) => p.id === id);
const buses = () => (project.buses && typeof project.buses === "object" ? project.buses : {});

function freshId(base) {
  const stem = String(base).toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^[^a-z]+/, "") || "part";
  const taken = new Set([...project.parts.map((p) => p.id), ...Object.keys(buses())]);
  if (!taken.has(stem)) return stem;
  for (let n = 2; ; n++) if (!taken.has(`${stem}_${n}`)) return `${stem}_${n}`;
}

function addPart(typeName, x, y) {
  if (runActive) return;
  const t = cat.parts[typeName];
  const part = { id: freshId(typeName), type: typeName };
  for (const [key, p] of Object.entries(t.params)) {
    // A required choice starts on its first value; other required values stay empty
    // so that the problems list asks for them.
    if (p.required && p.enum) part[key] = p.enum[0];
  }
  project.parts.push(part);
  layout.nodes[`part:${part.id}`] = { x: snap(x), y: snap(y) };
  selected = { kind: "part", id: part.id };
  changed();
  showForm();
}

function addBus(kind) {
  project.buses = buses();
  const id = freshId(`${kind}0`);
  project.buses[id] = { type: kind };
  const b = layout.nodes.board || { x: 40, y: 40 };
  layout.nodes[`bus:${id}`] = { x: b.x + 230, y: b.y + 20 + 90 * (Object.keys(project.buses).length - 1) };
  selected = { kind: "bus", id };
  changed();
  showForm();
}

function renamePart(part, id) {
  const old = part.id;
  if (id === old) return true;
  if (!ID_RE.test(id)) { fail("A part's name starts with a letter, then lowercase letters, digits or _."); return false; }
  if (partById(id) || id in buses()) { fail(`${id} is already used.`); return false; }
  part.id = id;
  for (const link of project.power || []) {
    for (const end of ["from", "to"]) {
      const [name, port] = String(link[end]).split(".");
      if (name === old) link[end] = port ? `${id}.${port}` : id;
    }
  }
  layout.nodes[`part:${id}`] = layout.nodes[`part:${old}`];
  delete layout.nodes[`part:${old}`];
  selected = { kind: "part", id };
  return true;
}

function renameBus(old, id) {
  if (id === old) return true;
  if (!ID_RE.test(id)) { fail("A bus's name starts with a letter, then lowercase letters, digits or _."); return false; }
  if (partById(id) || id in buses()) { fail(`${id} is already used.`); return false; }
  const all = {};
  for (const [k, v] of Object.entries(buses())) all[k === old ? id : k] = v;  // keeps the order
  project.buses = all;
  for (const p of project.parts) if (p.bus === old) p.bus = id;
  layout.nodes[`bus:${id}`] = layout.nodes[`bus:${old}`];
  delete layout.nodes[`bus:${old}`];
  selected = { kind: "bus", id };
  return true;
}

function removePart(id) {
  project.parts = project.parts.filter((p) => p.id !== id);
  if (project.power) {
    project.power = project.power.filter((l) => !(String(l.from).split(".")[0] === id || String(l.to).split(".")[0] === id));
    if (!project.power.length) delete project.power;
  }
  delete layout.nodes[`part:${id}`];
}

function removeBus(id) {
  delete project.buses[id];
  if (!Object.keys(project.buses).length) delete project.buses;
  for (const p of project.parts) if (p.bus === id) delete p.bus;
  delete layout.nodes[`bus:${id}`];
}

function removeSelected() {
  if (!selected || runActive) return;
  if (selected.kind === "part") removePart(selected.id);
  else if (selected.kind === "bus") removeBus(selected.id);
  else if (selected.kind === "wire") unwire(selected.wire);
  selected = null;
  showForm();
  changed();
}

// --- Wires: what the YAML says, as lines between connectors ----------------------------

// Connector keys: board:GPIO5, rail:3v3, part:<id>:pin, part:<id>:role:<r>,
// part:<id>:bus, part:<id>:port:<p>, bus:<id>:<role>, bus:<id>:parts.

function defaultPort(t, want) {
  const fit = Object.entries(t.ports).filter(([, d]) => d === want || d === "both").map(([p]) => p);
  const exact = fit.filter((p) => t.ports[p] === want);
  if (exact.length === 1) return exact[0];
  return fit.length === 1 ? fit[0] : null;
}

function endKey(text, want) {
  const [name, port] = String(text).split(".");
  if (name === "board") return `rail:${port}`;
  const part = partById(name);
  if (!part) return null;
  const t = type(part);
  const p = port || (t ? defaultPort(t, want) : null);
  return p ? `part:${name}:port:${p}` : null;
}

function wires() {
  const list = [];
  for (const part of project.parts) {
    if (typeof part.pin === "string") list.push({ kind: "gpio", a: `part:${part.id}:pin`, b: `board:${part.pin}`, part: part.id });
    if (part.pins && typeof part.pins === "object") {
      for (const [role, pin] of Object.entries(part.pins)) {
        list.push({ kind: "gpio", a: `part:${part.id}:role:${role}`, b: `board:${pin}`, part: part.id, role });
      }
    }
    if (typeof part.bus === "string") list.push({ kind: "bus", a: `part:${part.id}:bus`, b: `bus:${part.bus}:parts`, part: part.id });
  }
  for (const [id, bus] of Object.entries(buses())) {
    for (const role of busRoles(bus.type)) {
      if (typeof bus[role] === "string") list.push({ kind: "gpio", a: `bus:${id}:${role}`, b: `board:${bus[role]}`, bus: id, role });
    }
  }
  (project.power || []).forEach((link, i) => {
    const a = endKey(link.from, "out");
    const b = endKey(link.to, "in");
    if (a && b) list.push({ kind: "power", a, b, power: i });
  });
  return list;
}

function busRoles(kind) {
  return kind === "i2c" ? ["sda", "scl"] : kind === "spi" ? ["mosi", "sclk", "miso"] : [];
}

function unwire(w) {
  if (w.power !== undefined) {
    project.power.splice(w.power, 1);
    if (!project.power.length) delete project.power;
  } else if (w.bus !== undefined) {
    delete project.buses[w.bus][w.role];
  } else if (w.kind === "bus") {
    delete partById(w.part).bus;
  } else if (w.role !== undefined) {
    const part = partById(w.part);
    delete part.pins[w.role];
    if (!Object.keys(part.pins).length) delete part.pins;
  } else {
    delete partById(w.part).pin;
  }
}

function wireUp(from, to) {
  // Put the two ends in a known order: the board or bus second
  let [a, b] = [from, to];
  const rank = { board: 3, rail: 3, busparts: 2 };
  if ((rank[a.kind] || 0) > (rank[b.kind] || 0)) [a, b] = [b, a];
  if (b.kind === "board" && (a.kind === "gpio" || a.kind === "buspin")) {
    if (a.kind === "buspin") project.buses[a.owner][a.role] = b.pin;
    else {
      const part = partById(a.owner);
      if (a.role) { part.pins = part.pins || {}; part.pins[a.role] = b.pin; } else part.pin = b.pin;
    }
    return true;
  }
  if (a.kind === "partbus" && b.kind === "busparts") {
    const part = partById(a.owner);
    const want = type(part).bus;
    const have = project.buses[b.owner].type;
    if (want !== have) { fail(`${part.id} needs an ${want.toUpperCase()} bus, ${b.owner} is ${have.toUpperCase()}.`); return false; }
    part.bus = b.owner;
    return true;
  }
  if (a.kind === "power" && (b.kind === "power" || b.kind === "rail")) {
    if (b.kind === "power" && a.owner === b.owner) { fail("Wire a part's power to another part."); return false; }
    // The link goes from an output to an input; a "both" port can be either end
    let [src, dst] = [a, b];
    if (b.kind === "rail" || src.dir === "in" || dst.dir === "out") {
      if (b.kind !== "rail") [src, dst] = [dst, src];
    }
    if (src.dir === "in" || (dst.kind !== "rail" && dst.dir === "out")) {
      fail(`${label(src)} and ${label(dst)} cannot be linked: an output goes to an input.`);
      return false;
    }
    const name = (c, want) => (c.kind === "rail" ? `board.${c.rail}` :
      defaultPort(type(partById(c.owner)), want) === c.port ? c.owner : `${c.owner}.${c.port}`);
    project.power = project.power || [];
    project.power.push({ from: name(src, "out"), to: name(dst, "in") });
    return true;
  }
  fail(`${label(from)} cannot be wired to ${label(to)}.`);
  return false;
}

function label(c) {
  if (c.kind === "board") return c.pin;
  if (c.kind === "rail") return `the ${c.rail} rail`;
  if (c.kind === "busparts") return `bus ${c.owner}`;
  return `${c.owner}.${c.role || c.port || c.kind}`;
}

// --- Drawing ---------------------------------------------------------------------------

function el(name, attrs = {}, parent = null) {
  const e = document.createElementNS(SVG, name);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}

function text(parent, x, y, value, cls = "", anchor = "start") {
  const t = el("text", { x, y, class: cls, "text-anchor": anchor, "dominant-baseline": "middle" }, parent);
  t.textContent = value;
  return t;
}

const snap = (v) => Math.round(v / 10) * 10;

function pos(key, fallback) {
  if (!layout.nodes[key]) layout.nodes[key] = fallback();
  return layout.nodes[key];
}

function draw() {
  if (!project) return;
  const nodes = $("nodes");
  nodes.replaceChildren();
  conns = new Map();
  const bad = issueOwners();
  drawBoard(nodes);
  let n = 0;
  for (const [id, bus] of Object.entries(buses())) {
    const p = pos(`bus:${id}`, () => ({ x: 270, y: 40 + 100 * n }));
    drawBus(nodes, id, bus, p, bad.has(`bus:${id}`));
    n++;
  }
  let stack = 40;
  for (const part of project.parts) {
    const p = pos(`part:${part.id}`, () => {
      const at = { x: 460, y: stack };
      return at;
    });
    stack = Math.max(stack, p.y + 60 + ROW * connectorsOf(part).length);
    drawPart(nodes, part, p, bad.has(`part:${part.id}`));
  }
  const ws = $("wires");
  ws.replaceChildren();
  const used = new Set();
  for (const w of wires()) {
    const a = conns.get(w.a);
    const b = conns.get(w.b);
    if (!a || !b) continue;  // a pin the board doesn't have: the problems list says so
    used.add(w.a); used.add(w.b);
    const d = curve(a, b);
    const sel = selected && selected.kind === "wire" && sameWire(selected.wire, w);
    const high = live && w.kind === "gpio" && w.part && levelOf(w.part) === 1 ? " high" : "";
    el("path", { d, class: `wire ${w.kind}${sel ? " selected" : ""}${high}` }, ws);
    const hit = el("path", { d, class: "wire-hit" }, ws);
    hit.addEventListener("pointerdown", (e) => {
      e.stopPropagation();
      selected = { kind: "wire", wire: w };
      showForm();
      draw();
    });
  }
  for (const key of used) conns.get(key).g.classList.add("used");
  applyView();
}

function sameWire(x, y) { return x.a === y.a && x.b === y.b && x.power === y.power; }

function curve(a, b) {
  const pull = Math.max(40, Math.abs(b.x - a.x) / 2);
  const out = (c) => ({ l: [-pull, 0], r: [pull, 0], t: [0, -pull] })[c.side];
  const [ax, ay] = out(a);
  const [bx, by] = out(b);
  return `M${a.x},${a.y} C${a.x + ax},${a.y + ay} ${b.x + bx},${b.y + by} ${b.x},${b.y}`;
}

function nodeGroup(parent, key, p, cls) {
  const g = el("g", { class: `node ${cls}`, transform: `translate(${p.x},${p.y})` }, parent);
  g.dataset.node = key;
  return g;
}

function connector(g, p, x, y, side, info, name, cls = "", title = "") {
  const c = el("g", { class: `pin ${cls}` }, g);
  el("circle", { cx: x, cy: y, r: 5 }, c);
  if (name) {
    const lx = side === "l" ? x + 9 : side === "r" ? x - 9 : x;
    const ly = side === "t" ? y + 13 : y;
    text(c, lx, ly, name, "", side === "r" ? "end" : side === "t" ? "middle" : "start");
  }
  if (title) el("title", {}, c).textContent = title;
  const conn = { ...info, x: p.x + x, y: p.y + y, side, g: c };
  c.dataset.conn = info.key;
  conns.set(info.key, conn);
  c.addEventListener("pointerdown", (e) => startWire(e, conn));
  return c;
}

function drawBoard(parent) {
  const b = board();
  const p = pos("board", () => ({ x: 40, y: 40 }));
  const g = nodeGroup(parent, "board", p, "board");
  const pins = b ? Object.keys(b.pins) : [];
  // One column of pins on the right, where the parts are: the wires don't cross the board
  const w = 190;
  const h = HEAD + 30 + pins.length * ROW;
  el("rect", { class: "body", width: w, height: h }, g);
  text(g, 10, 14, b ? b.name : `unknown board ${project.board}`, "head");
  text(g, 10, 29, b ? `${b.chip}${b.emulated ? "" : " · not simulated yet"}` : "", "kind");
  const rails = b ? b.rails : [];
  rails.forEach((r, i) => {
    connector(g, p, 30 + i * ((w - 60) / Math.max(1, rails.length - 1)), HEAD + 4, "t",
      { key: `rail:${r}`, kind: "rail", rail: r }, r, "power");
  });
  pins.forEach((pin, i) => {
    const info = b.pins[pin];
    const warn = info.strapping || info.reserved || info.board ? "warn" : "";
    const note = [info.strapping, info.reserved && `reserved: ${info.reserved}`, info.board, info.note,
      info.adc ? `ADC${info.adc}` : "", info.wake ? "can wake the chip" : ""].filter(Boolean).join(" · ");
    const c = connector(g, p, w, HEAD + 34 + i * ROW, "r", { key: `board:${pin}`, kind: "board", pin },
      pin, warn, `${pin}${note ? ": " + note : ""}`);
    if (note) text(c, 10, HEAD + 34 + i * ROW, note.length > 22 ? `${note.slice(0, 21)}…` : note, "kind");
  });
  grab(g, "board", w, 34);
}

function drawBus(parent, id, bus, p, bad) {
  const roles = busRoles(bus.type);
  const w = 130;
  const sel = selected && selected.kind === "bus" && selected.id === id;
  const g = nodeGroup(parent, `bus:${id}`, p, `bus${sel ? " selected" : ""}${bad ? " issue" : ""}`);
  el("rect", { class: "body", width: w, height: HEAD + roles.length * ROW + 4 }, g);
  text(g, 10, 14, id, "head");
  text(g, 10, 29, `${String(bus.type).toUpperCase()} bus`, "kind");
  connector(g, p, w, 20, "r", { key: `bus:${id}:parts`, kind: "busparts", owner: id }, "", "bus", "Wire the bus's parts here");
  roles.forEach((role, i) => connector(g, p, 0, HEAD + 6 + i * ROW, "l",
    { key: `bus:${id}:${role}`, kind: "buspin", owner: id, role }, role + (role === "miso" ? "?" : "")));
  grab(g, `bus:${id}`, w, 34, { kind: "bus", id });
}

function connectorsOf(part) {
  const t = type(part);
  const list = [];
  if (!t) {
    if (part.pin !== undefined) list.push({ kind: "gpio", name: "pin" });
    return list;
  }
  if (t.pin !== "none") list.push({ kind: "gpio", name: "pin" });
  for (const r of t.roles) list.push({ kind: "gpio", name: r, role: r.replace("?", "") });
  if (t.bus) list.push({ kind: "partbus", name: t.bus.toUpperCase() });
  for (const [port, dir] of Object.entries(t.ports)) list.push({ kind: "power", name: port, port, dir });
  return list;
}

function drawPart(parent, part, p, bad) {
  const w = 150;
  const list = connectorsOf(part);
  const sel = selected && selected.kind === "part" && selected.id === part.id;
  const g = nodeGroup(parent, `part:${part.id}`, p, `part${sel ? " selected" : ""}${bad ? " issue" : ""}`);
  el("rect", { class: "body", width: w, height: HEAD + list.length * ROW + 4 }, g);
  text(g, 10, 14, part.id, "head");
  text(g, 10, 29, part.type + (type(part) ? "" : " (custom)"), "kind");
  const shown = liveText(part.id);
  if (shown) text(g, 0, HEAD + list.length * ROW + 16, shown, "live");
  list.forEach((c, i) => {
    const y = HEAD + 6 + i * ROW;
    const key = c.kind === "power" ? `part:${part.id}:port:${c.port}` : c.kind === "partbus" ? `part:${part.id}:bus`
      : c.role ? `part:${part.id}:role:${c.role}` : `part:${part.id}:pin`;
    const side = c.kind === "power" && c.dir !== "in" ? "r" : "l";
    const name = c.kind === "power" ? `${c.name} (${c.dir === "both" ? "in/out" : c.dir})` : c.name;
    connector(g, p, side === "l" ? 0 : w, y, side,
      { key, kind: c.kind, owner: part.id, role: c.role, port: c.port, dir: c.dir }, name,
      c.kind === "power" ? "power" : c.kind === "partbus" ? "bus" : "");
  });
  grab(g, `part:${part.id}`, w, 34, { kind: "part", id: part.id });
}

function grab(g, key, w, h, select = null) {
  const r = el("rect", { class: "grab", width: w, height: h }, g);
  r.addEventListener("pointerdown", (e) => startMove(e, key, select));
}

// --- Mouse -----------------------------------------------------------------------------

function svgPoint(e) {
  const r = $("canvas").getBoundingClientRect();
  const v = layout.view;
  return { x: v.x + (e.clientX - r.left) / v.zoom, y: v.y + (e.clientY - r.top) / v.zoom };
}

function applyView() {
  const c = $("canvas");
  const r = c.getBoundingClientRect();
  const v = layout.view;
  c.setAttribute("viewBox", `${v.x} ${v.y} ${Math.max(1, r.width / v.zoom)} ${Math.max(1, r.height / v.zoom)}`);
}

function follow(e, move, end) {
  e.preventDefault();
  const up = (ev) => {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    end(ev);
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
}

function startMove(e, key, select) {
  e.stopPropagation();
  $("canvas").focus();
  if (select) { selected = select; showForm(); }
  const p = layout.nodes[key];
  const from = svgPoint(e);
  const at = { x: p.x, y: p.y };
  let moved = false;
  draw();
  follow(e, (ev) => {
    const now = svgPoint(ev);
    p.x = snap(at.x + now.x - from.x);
    p.y = snap(at.y + now.y - from.y);
    moved = true;
    draw();
  }, () => {
    if (moved) { dirty = true; setState("not saved", "dirty"); }
  });
}

function startWire(e, conn) {
  e.stopPropagation();
  if (runActive) return;
  $("canvas").focus();
  fail("");
  const path = $("drag-wire");
  let target = null;
  follow(e, (ev) => {
    const at = svgPoint(ev);
    path.setAttribute("d", curve(conn, { x: at.x, y: at.y, side: at.x < conn.x ? "r" : "l" }));
    const under = document.elementFromPoint(ev.clientX, ev.clientY);
    const g = under && under.closest("[data-conn]");
    if (target) target.classList.remove("target");
    target = g && g.dataset.conn !== conn.key ? g : null;
    if (target) target.classList.add("target");
  }, () => {
    path.setAttribute("d", "");
    if (target) {
      target.classList.remove("target");
      const other = conns.get(target.dataset.conn);
      if (other && wireUp(conn, other)) changed();
    }
  });
}

function startPan(e) {
  if (e.button !== 0) return;
  selected = null;
  showForm();
  draw();
  const from = { x: e.clientX, y: e.clientY };
  const v = layout.view;
  const at = { x: v.x, y: v.y };
  follow(e, (ev) => {
    v.x = at.x - (ev.clientX - from.x) / v.zoom;
    v.y = at.y - (ev.clientY - from.y) / v.zoom;
    applyView();
  }, () => {});
}

function zoom(e) {
  e.preventDefault();
  const v = layout.view;
  const before = svgPoint(e);
  v.zoom = Math.min(3, Math.max(0.3, v.zoom * (e.deltaY < 0 ? 1.1 : 1 / 1.1)));
  const after = svgPoint(e);
  v.x += before.x - after.x;
  v.y += before.y - after.y;
  applyView();
}

// --- Palette, form, problems -----------------------------------------------------------

function group(t) {
  if (Object.keys(t.ports).length && !t.bus) return "Power";
  if (t.bus) return `${t.bus.toUpperCase()} parts`;
  if (t.roles.length) return "Several pins";
  return "One pin";
}

function fillPalette() {
  const box = $("types");
  const filter = $("filter").value.trim().toLowerCase();
  box.replaceChildren();
  const groups = new Map();
  for (const [name, t] of Object.entries(cat.parts)) {
    if (filter && !`${name} ${t.description}`.toLowerCase().includes(filter)) continue;
    const g = group(t);
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push([name, t]);
  }
  for (const [g, list] of groups) {
    const h = document.createElement("h3");
    h.textContent = g;
    box.appendChild(h);
    for (const [name, t] of list) {
      const d = document.createElement("div");
      d.className = "type";
      d.draggable = true;
      d.title = t.description;
      d.textContent = name;
      const small = document.createElement("small");
      small.textContent = t.description.split(/[.(;]/)[0];
      d.appendChild(small);
      d.addEventListener("dragstart", (e) => e.dataTransfer.setData("text/x-domiot-part", name));
      d.addEventListener("dblclick", () => {
        const v = layout.view;
        addPart(name, v.x + 460, v.y + 60);
      });
      box.appendChild(d);
    }
  }
}

function fillBoards() {
  const sel = $("board");
  sel.replaceChildren();
  const known = Object.entries(cat.boards);
  if (!cat.boards[project.board]) known.unshift([project.board, { name: project.board, emulated: false }]);
  for (const [id, b] of known) {
    const o = document.createElement("option");
    o.value = id;
    o.textContent = `${b.name}${b.emulated ? "" : " (not simulated yet)"}`;
    sel.appendChild(o);
  }
  sel.value = project.board;
}

function field(form, labelText, input, help = "") {
  const l = document.createElement("label");
  const s = document.createElement("span");
  s.textContent = labelText;
  if (help) l.title = help;
  l.append(s, input);
  form.appendChild(l);
  return input;
}

function inputFor(spec, value) {
  if (spec.enum) {
    const s = document.createElement("select");
    const options = spec.required ? spec.enum : ["", ...spec.enum];
    for (const v of options) {
      const o = document.createElement("option");
      o.value = String(v);
      o.textContent = v === "" ? `default${spec.default !== undefined ? ` (${spec.default})` : ""}` : String(v);
      s.appendChild(o);
    }
    s.value = value === undefined ? "" : String(value);
    return s;
  }
  const i = document.createElement("input");
  if (spec.type === "boolean") {
    i.type = "checkbox";
    i.checked = value === true;
    return i;
  }
  i.value = value === undefined ? "" : spec.type === "integer" && /address/.test(spec.description || "") ? hex(value) : String(value);
  const def = spec.default !== undefined ? `default ${spec.type === "integer" && spec.minimum === 0 && spec.maximum === 127 ? hex(spec.default) : spec.default}` : "";
  i.placeholder = [spec.required ? "required" : def, spec.unit ? `in ${spec.unit}` : ""].filter(Boolean).join(", ");
  return i;
}

const hex = (v) => (typeof v === "number" ? `0x${v.toString(16)}` : String(v));

function readValue(spec, input) {
  if (spec.type === "boolean") return input.checked ? true : undefined;
  const raw = input.value.trim();
  if (raw === "") return undefined;
  if (spec.enum) {
    const hit = spec.enum.find((v) => String(v) === raw);
    return hit === undefined ? raw : hit;
  }
  if (spec.type === "integer") {
    const n = /^0x[0-9a-f]+$/i.test(raw) ? parseInt(raw, 16) : /^-?\d+$/.test(raw) ? parseInt(raw, 10) : NaN;
    return Number.isNaN(n) ? raw : n;
  }
  if (spec.type === "number") {
    const n = Number(raw);
    return Number.isNaN(n) ? raw : n;
  }
  if (spec.unit && /^-?\d+(\.\d+)?$/.test(raw)) return `${raw} ${spec.unit}`;  // 330 -> 330 ohm
  return raw;
}

function showForm() {
  const form = $("form");
  form.replaceChildren();
  fail("");
  if (!selected) {
    $("form-title").textContent = "Selection";
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Click a part or a bus to set it up.";
    form.appendChild(p);
    return;
  }
  if (selected.kind === "wire") {
    $("form-title").textContent = "Wire";
    const w = selected.wire;
    const p = document.createElement("p");
    p.textContent = `${describe(w.a)} → ${describe(w.b)}`;
    form.append(p, buttons([["Delete the wire", removeSelected, "danger"]]));
    return;
  }
  if (selected.kind === "bus") return busForm(form, selected.id);
  const part = partById(selected.id);
  if (!part) { selected = null; return showForm(); }
  const t = type(part);
  $("form-title").textContent = part.id;
  if (t) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = t.description;
    form.appendChild(p);
  }
  const name = field(form, "name", document.createElement("input"));
  name.value = part.id;
  name.addEventListener("change", () => {
    if (renamePart(part, name.value.trim())) { changed(); showForm(); } else name.value = part.id;
  });
  if (t) {
    for (const [key, spec] of Object.entries(t.params)) {
      const input = field(form, key, inputFor(spec, part[key]), spec.description || "");
      input.addEventListener("change", () => {
        const v = readValue(spec, input);
        if (v === undefined) delete part[key]; else part[key] = v;
        changed();
      });
    }
  }
  const known = new Set(["id", "type", "pin", "pins", "bus", ...(t ? Object.keys(t.params) : [])]);
  const others = Object.keys(part).filter((k) => !known.has(k));
  if (others.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = `Kept as written in the file: ${others.join(", ")}.`;
    form.appendChild(p);
  }
  if (runActive) {
    for (const input of form.querySelectorAll("input, select")) input.disabled = true;
    const actions = liveActions(part.id);
    if (actions.length) {
      const row = buttons(actions.map((a) => [a, () => runCall("trigger", { action: `${part.id}.${a}` })]));
      row.className = "actions-row";
      form.appendChild(row);
    }
    const shown = liveText(part.id);
    if (shown) {
      const p = document.createElement("p");
      p.textContent = `Now: ${shown}`;
      form.appendChild(p);
    }
  } else {
    form.appendChild(buttons([["Delete the part", removeSelected, "danger"]]));
  }
}

function busForm(form, id) {
  const bus = buses()[id];
  $("form-title").textContent = id;
  const name = field(form, "name", document.createElement("input"));
  name.value = id;
  name.addEventListener("change", () => {
    if (renameBus(id, name.value.trim())) { changed(); showForm(); } else name.value = id;
  });
  const spec = { unit: bus.type === "i2c" ? "kHz" : "MHz", default: bus.type === "i2c" ? "100 kHz" : "10 MHz" };
  const freq = field(form, "frequency", inputFor(spec, bus.frequency));
  freq.addEventListener("change", () => {
    const v = readValue(spec, freq);
    if (v === undefined) delete bus.frequency; else bus.frequency = v;
    changed();
  });
  const p = document.createElement("p");
  p.className = "muted";
  p.textContent = `Wire ${busRoles(bus.type).join(", ")} to the board, then the parts to the bus's right connector.`;
  form.append(p, buttons([["Delete the bus", removeSelected, "danger"]]));
}

function buttons(list) {
  const row = document.createElement("div");
  row.className = "row";
  for (const [textValue, fn, cls] of list) {
    const b = document.createElement("button");
    b.textContent = textValue;
    b.className = cls || "";
    b.addEventListener("click", fn);
    row.appendChild(b);
  }
  return row;
}

function describe(key) {
  const c = conns.get(key);
  return c ? label(c) : key;
}

function issueOwners() {
  const owners = new Set();
  for (const i of issues) {
    if (i.severity !== "error" || i.file !== "domiot.yaml") continue;
    const part = /^parts\[(\d+)\]/.exec(i.where || "");
    if (part && project.parts[+part[1]]) owners.add(`part:${project.parts[+part[1]].id}`);
    const bus = /^buses\.([a-z0-9_]+)/.exec(i.where || "");
    if (bus) owners.add(`bus:${bus[1]}`);
  }
  return owners;
}

function showIssues(list) {
  issues = list || [];
  const ul = $("issues");
  ul.replaceChildren();
  const errors = issues.filter((i) => i.severity === "error").length;
  $("count").textContent = String(issues.length);
  $("count").className = `pill ${errors ? "bad" : issues.length ? "dirty" : "saved"}`;
  for (const i of issues) {
    const li = document.createElement("li");
    li.className = i.severity;
    const b = document.createElement("b");
    b.textContent = `${i.where || i.file}: `;
    li.append(b, document.createTextNode(i.message));
    const m = /^parts\[(\d+)\]/.exec(i.where || "");
    if (m && project.parts[+m[1]]) {
      li.addEventListener("click", () => { selected = { kind: "part", id: project.parts[+m[1]].id }; showForm(); draw(); });
    }
    ul.appendChild(li);
  }
  if (!issues.length) {
    const li = document.createElement("li");
    li.className = "muted";
    li.textContent = "domiot check finds nothing to fix.";
    ul.appendChild(li);
  }
  draw();
}

// --- Running (M15): the run's state on the drawing -------------------------------------

function fillScenarios(names) {
  const sel = $("scenario");
  sel.replaceChildren();
  for (const n of names) {
    const o = document.createElement("option");
    o.value = n;
    o.textContent = `scenario ${n}`;
    sel.appendChild(o);
  }
  $("run").disabled = !names.length;
  $("run").title = names.length ? "Saves, then runs the scenario in the emulator" : "Add a scenario in scenarios/ to run";
}

function startRun() {
  if (codeDirty) { fail(`${openFile} is not saved: save it first, the run reads the files.`); return; }
  fail("");
  $("run").disabled = true;
  $("run-note").textContent = "Saving, then starting the run (the first build of the firmware can take minutes)…";
  call("run_start", { project, header, layout, scenario: $("scenario").value }).then(() => {
    dirty = false;
    setState("saved", "saved");
    setRunning(true);
  }, (e) => { $("run").disabled = false; $("run-note").textContent = ""; fail(e.message); });
}

// Play, Pause and the speed go to the run: not before it listens (its firmware is built first)
function setReady(on) {
  for (const id of ["run-play", "run-pause", "run-speed"]) $(id).disabled = !on;
}

function setRunning(on) {
  if (on && !runActive) {
    setReady(false);
    $("run-state").textContent = "starting";
    $("run-state").className = "pill";
  }
  runActive = on;
  document.body.classList.toggle("running", on);
  $("run-live").hidden = !on;
  $("run").disabled = on;
  if (on) { $("events").replaceChildren(); $("events-card").hidden = false; }
  if (!on) { live = null; clearTimeout(stateTimer); }
  showForm();
  draw();
}

function runCall(cmd, args = {}) {
  const id = `r${++runIds}`;
  return new Promise((resolve, reject) => {
    runWaiting.set(id, { resolve, reject });
    call("run_cmd", { run: { id, cmd, ...args } }).catch((e) => { runWaiting.delete(id); reject(e); fail(e.message); });
  });
}

function refresh() {
  clearTimeout(stateTimer);
  stateTimer = setTimeout(() => runCall("state").then((r) => showLive(r.state), () => {}), 150);
}

function pushed(msg) {
  switch (msg.msg) {
    case "system_line":
      if (sys && msg.system === sys.system) appendOut(msg.line + "\n");
      return;
    case "system_exit":
      if (sys && msg.system === sys.system) {
        appendOut(`\n(the run ended, code ${msg.code})\n`);
        setSystemRunning(false);
      }
      return;
    case "run_starting":
      if (!runActive) setRunning(true);  // started from another page on this project
      $("run-note").textContent = `Building the firmware, then starting the run: Play comes when it is ready (the first build can take many minutes). Its log: ${msg.out}`;
      return;
    case "run_started":
      setReady(true);
      $("run-note").textContent = "Press Play.";
      $("run-state").textContent = "paused";
      $("run-state").className = "pill paused";
      refresh();
      return;
    case "run_exit":
      setRunning(false);
      $("run").disabled = !$("scenario").options.length;
      $("run-note").textContent = msg.code === 0 ? "The run ended: its checks passed." : `The run ended with code ${msg.code}.`;
      if (msg.code !== 0 && msg.tail) fail(msg.tail.split("\n").slice(-6).join("\n"));
      return;
    case "run": return runMessage(msg.data);
  }
}

function runMessage(m) {
  if (m.msg === "reply") {
    const w = runWaiting.get(m.id);
    if (m.id === "state" && m.ok) { showLive(m.state); return; }
    if (!w) { if (!m.ok) fail(m.error); return; }
    runWaiting.delete(m.id);
    m.ok ? w.resolve(m) : w.reject(new Error(m.error));
    if (!m.ok) fail(m.error);
    return;
  }
  if (m.msg === "event") { logEvent(m.event); refresh(); return; }
  if (m.msg === "paused" || m.msg === "resumed") {
    const paused = m.msg === "paused";
    $("run-state").textContent = paused ? (m.at_end ? "at the end" : "paused") : "running";
    $("run-state").className = `pill ${paused ? "paused" : "running"}`;
    if (paused && m.at_end) $("run-note").textContent = "The scenario is over: Play ends the run.";
    refresh();
  }
}

const SHOWN_KINDS = new Set(["wake", "sleep", "scenario", "mqtt", "ha", "output", "check"]);

function logEvent(e) {
  if (e.time) $("run-time").textContent = e.time;
  if (!SHOWN_KINDS.has(e.kind)) return;
  const li = document.createElement("li");
  const t = document.createElement("span");
  t.className = "t";
  t.textContent = e.time || "";
  const b = document.createElement("b");
  b.textContent = e.kind;
  const rest = Object.entries(e).filter(([k]) => !["t_ns", "time", "wall", "kind"].includes(k))
    .map(([k, v]) => (typeof v === "object" ? `${k}: ${JSON.stringify(v)}` : `${k}: ${v}`)).join(", ");
  li.append(t, b, document.createTextNode(rest));
  const ul = $("events");
  const bottom = ul.scrollTop + ul.clientHeight >= ul.scrollHeight - 4;
  ul.appendChild(li);
  while (ul.children.length > 300) ul.firstChild.remove();
  if (bottom) ul.scrollTop = ul.scrollHeight;
}

function showLive(state) {
  if (!runActive || !state) return;
  live = state;
  if ($("run-state").textContent === "starting" && "paused" in state) {  // a page reloaded during the run
    setReady(true);
    $("run-state").textContent = state.paused ? "paused" : "running";
    $("run-state").className = `pill ${state.paused ? "paused" : "running"}`;
  }
  $("run-time").textContent = state.time;
  draw();
  if (selected && selected.kind === "part") showForm();
}

function levelOf(id) {
  const p = live && (live.parts || []).find((x) => x.id === id);
  return p ? p.level : null;
}

function liveActions(id) {
  const p = live && (live.parts || []).find((x) => x.id === id);
  return p ? p.actions : [];
}

function liveText(id) {
  if (!live) return "";
  const bits = [];
  const p = (live.parts || []).find((x) => x.id === id);
  if (p && p.state) bits.push(p.state);
  else if (p && p.level !== null) bits.push(p.level ? "high" : "low");
  const out = live.outputs && live.outputs[id];
  if (out && out.shows) bits.push(out.shows);
  const sensor = live.sensors && live.sensors[id];
  if (sensor) bits.push(Object.entries(sensor).map(([k, v]) => `${k} ${typeof v === "number" ? +v.toFixed(2) : v}`).join(", "));
  if (live.battery && live.battery.part === id) bits.push(`${live.battery.soc_pct.toFixed(1)} %, ${live.battery.voltage_v.toFixed(3)} V`);
  const shown = bits.join(" · ");
  return shown.length > 40 ? `${shown.slice(0, 39)}…` : shown;
}

// --- Wokwi ------------------------------------------------------------------------------

function importWokwi(file) {
  file.text().then((textValue) => call("import_wokwi", { diagram: textValue })).then((r) => {
    // The wiring comes from the diagram; the firmware, services and the rest stay
    for (const key of ["board", "buses", "parts", "power"]) {
      if (key in r.project) project[key] = r.project[key]; else delete project[key];
    }
    layout.nodes = {};
    selected = null;
    fillBoards();
    showForm();
    changed();
    $("run-note").textContent = r.notes.length ? `Imported, with notes: ${r.notes.join("; ")}` : "Imported: check the wiring, then save.";
  }, (e) => fail(e.message));
}

// --- Start -----------------------------------------------------------------------------

function setup() {
  const canvas = $("canvas");
  canvas.addEventListener("pointerdown", startPan);
  canvas.addEventListener("wheel", zoom, { passive: false });
  canvas.addEventListener("dragover", (e) => e.preventDefault());
  canvas.addEventListener("drop", (e) => {
    e.preventDefault();
    const name = e.dataTransfer.getData("text/x-domiot-part");
    if (name && cat && cat.parts[name]) {
      const at = svgPoint(e);
      addPart(name, at.x, at.y);
    }
  });
  window.addEventListener("resize", applyView);
  window.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      if (view === "code") saveFile(); else if (view === "wiring") save(); else if (view === "system") saveSystem();
      return;
    }
    if (view !== "wiring") return;
    const typing = /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement.tagName);
    if (!typing && (e.key === "Delete" || e.key === "Backspace") && selected) { e.preventDefault(); removeSelected(); }
    if (e.key === "Escape") { selected = null; showForm(); draw(); }
  });
  window.addEventListener("beforeunload", (e) => { if (dirty || codeDirty || sysDirty) e.preventDefault(); });
  $("go-home").addEventListener("click", goHome);
  $("tab-wiring").addEventListener("click", () => show("wiring"));
  $("tab-code").addEventListener("click", () => show("code"));
  $("login-form").addEventListener("submit", login);
  $("new-form").addEventListener("submit", createProject);
  $("new-system").addEventListener("submit", createSystem);
  $("add-device").addEventListener("submit", addDevice);
  $("system-save").addEventListener("click", saveSystem);
  $("system-run").addEventListener("click", runSystem);
  $("system-stop").addEventListener("click", () => call("stop_system").catch((e) => fail(e.message)));
  $("system-text").addEventListener("input", () => {
    sysDirty = true; $("system-state").textContent = "not saved"; $("system-state").className = "pill dirty";
  });
  $("system-text").addEventListener("keydown", codeKeys);
  $("file-save").addEventListener("click", saveFile);
  $("file-delete").addEventListener("click", deleteFile);
  $("file-text").addEventListener("input", () => { if (!codeDirty) { codeDirty = true; showFile(); } });
  $("file-text").addEventListener("keydown", codeKeys);
  $("new-file").addEventListener("submit", newFile);
  $("new-scenario").addEventListener("submit", newScenario);
  $("save").addEventListener("click", save);
  $("run").addEventListener("click", startRun);
  $("run-play").addEventListener("click", () => runCall("resume").catch(() => {}));
  $("run-pause").addEventListener("click", () => runCall("pause").catch(() => {}));
  $("run-stop").addEventListener("click", () => call("run_stop").catch((e) => fail(e.message)));
  $("run-speed").addEventListener("change", (e) => {
    const v = e.target.value;
    runCall("speed", { x: v === "max" ? null : Number(v) }).catch(() => {});
  });
  $("import").addEventListener("click", () => $("import-file").click());
  $("import-file").addEventListener("change", (e) => {
    const f = e.target.files[0];
    e.target.value = "";
    if (f) importWokwi(f);
  });
  $("filter").addEventListener("input", () => cat && fillPalette());
  $("name").addEventListener("change", () => { project.name = $("name").value.trim(); changed(); });
  $("board").addEventListener("change", () => { project.board = $("board").value; changed(); });
  $("add-i2c").addEventListener("click", () => project && addBus("i2c"));
  $("add-spi").addEventListener("click", () => project && addBus("spi"));
  connect();
}

setup();
