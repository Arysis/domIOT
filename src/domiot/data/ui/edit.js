// domIOT's studio (the page of domiot edit and domiot studio): the code on the left, the
// plan on the right. The page holds the project as the YAML's data; the plan is drawn
// from it after every change, so what is drawn is always what will be saved. Places go
// in editor.json, next to domiot.yaml. The page is in French: fr.json has the names of
// the parts and settings, fr.js turns domIOT's messages into French.
"use strict";

const $ = (id) => document.getElementById(id);
const SVG = "http://www.w3.org/2000/svg";
const ID_RE = /^[a-z][a-z0-9_]*$/;
const LAYOUT = 2;          // editor.json's version: the older one had places for plain boxes

let socket = null;
let ids = 0;
const waiting = new Map();

let cat = null;            // {parts, boards, art, fr}
let project = null;        // the YAML's data
let header = "";           // comment lines at the top of domiot.yaml, kept as they are
let layout = freshLayout();
let issues = [];
let dirty = false;         // the drawing is not saved
let selected = null;       // {kind: "part", id} | {kind: "wire", wire} | {kind: "board"} | {kind: "group", keys} (group.js)
let checking = null;       // debounce timer
let checkSeq = 0;
let conns = new Map();     // connector key -> connector, filled by draw()
let runActive = false;     // a run started from here is going: the drawing is read-only
let live = null;           // the run's last state
let runIds = 0;
const runWaiting = new Map();
let stateTimer = null;

function freshLayout() { return { v: LAYOUT, nodes: {}, jumpers: [], wires: {}, view: null, world: {} }; }

function make(tag, props = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "data") Object.assign(e.dataset, v);
    else if (k === "class") e.className = v;
    else e[k] = v;
  }
  e.append(...children);
  return e;
}

// One of edit.html's icons
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

// --- Connection ------------------------------------------------------------------------

let lost = 0;              // tries since the connection was cut
let met = false;         // this page has been connected: it comes back by itself

// The online studio (domiot online): no account, nothing kept
const VISITOR = "visitor" in document.documentElement.dataset;
let visiting = false;      // this page has its visit
let over = false;          // the visit ended: no connecting again by itself
let toKeep = false;        // a project that is only here, not downloaded since it changed
let moving = false;        // the page is reloaded by its own button

function connect() {
  if (VISITOR) {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    socket = new WebSocket(`${scheme}://${location.host}/editor`);
    socket.onopen = visit;
    listen();
    return;
  }
  const token = new URLSearchParams(location.hash.slice(1)).get("token")
    || sessionStorage.getItem("domiot-editor-token");
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const url = `${scheme}://${location.host}/editor`;
  if (token) {
    sessionStorage.setItem("domiot-editor-token", token);
    history.replaceState(null, "", location.pathname);
    socket = new WebSocket(`${url}?token=${encodeURIComponent(token)}`);
    socket.onopen = greet;
  } else {
    // The studio on a server: a password, then the session the page keeps
    socket = new WebSocket(url);
    socket.onopen = () => {
      const session = localStorage.getItem("domiot-studio-session");
      if (session) call("session", { session }).then(loggedIn, () => askLogin());
      else askLogin();
    };
    socket.onerror = () => { if (!met) fail(T("Cette page a besoin du lien complet affiché par domiot studio (ou domiot edit).")); };
  }
  listen();
}

function visit() {
  const before = sessionStorage.getItem("domiot-visitor") || "";
  call("visit", { visitor: before, session: session() }).then((r) => {
    visiting = true;
    sessionStorage.setItem("domiot-visitor", r.visitor);
    if (view === "full") show("home");
    $("visitor").hidden = false;
    joined(r);
    greet();
  }, (e) => {
    if (socket.readyState !== WebSocket.OPEN) return;  // cut: listen() tries again
    if (project) { fail(e.message); return; }
    $("full-text").textContent = `${e.message[0].toUpperCase()}${e.message.slice(1)}.`;
    show("full");
    setTimeout(() => { if (socket.readyState === WebSocket.OPEN) visit(); }, 10000);
  });
}

// Too long without anyone, or the longest visit
function visitOver() {
  over = true;
  toKeep = false;
  sessionStorage.removeItem("domiot-visitor");
  sessionStorage.removeItem("domiot-studio-open");
  setRunning(false);
  fail(T("Ta visite est terminée et le projet est effacé du serveur. Copie d'ici le code que tu veux garder."),
    [[T("Recommencer"), () => { moving = true; location.reload(); }]]);
}

const zipBytes = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));

function download(name) {
  return call("export_project", { name }).then((r) => {
    const url = URL.createObjectURL(new Blob([zipBytes(r.zip)], { type: "application/zip" }));
    const a = make("a", { href: url, download: `${r.name}.zip` });
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    toKeep = false;
  }).catch((e) => fail(e.message));
}

// The visitor's button: what is on the page, then the file
async function keep() {
  if (unsaved()) await save();
  if (!unsaved()) await download(sessionStorage.getItem("domiot-studio-open"));
}

async function bring(file) {
  if (!file) return;
  fail("");
  const bytes = new Uint8Array(await file.arrayBuffer());
  if (bytes.length > 700 * 1024) { fail(T("Ce fichier est trop gros pour un projet de l'atelier.")); return; }
  let text = "";
  for (const b of bytes) text += String.fromCharCode(b);
  const name = freeName(slug(file.name.replace(/( ?\(\d+\))?\.zip$/i, "")) || T("mon-projet"));
  call("import_project", { name, zip: btoa(text) }).then((r) => {
    projectsList = r.projects || projectsList;
    loadProject(r);
  }, (e) => fail(e.message));
}

function greet() {
  hello().then((msg) => {
    const back = met;
    met = true;
    lost = 0;
    if (back) resume(msg); else start(msg);
  }, (e) => fail(e.message));
}

// The connection is back (a phone that slept, a network that changed): the page stays as
// it is, with what is not saved. Only what went on without it is taken again.
function resume(msg) {
  fail("");
  cat = msg.catalogue || cat;
  if (!project) {
    if (view !== "system" || !sysDirty) start(msg);
    return;
  }
  if (!msg.project) { fail(T("Ce projet n'est plus ouvert dans l'atelier : copie ce que tu veux garder, puis recharge la page.")); return; }
  if (msg.version !== versions.get(YAML) && !unsaved()) { loadProject(msg); return; }
  if (!msg.running && runActive) { watchBuild(""); setRunning(false); setNote(T("La simulation s'est terminée pendant la coupure.")); }
  if (msg.running && !runActive) setRunning(true);
  if (msg.running === "live") refresh();
  if (msg.running === "starting") watchBuild("run", msg.running_for);
  showState();
  $("run").disabled = !canRun();
}

// The project this page showed before it was reloaded opens again (and its run, if any)
function hello() { return call("hello", { lang: LANG, open: sessionStorage.getItem("domiot-studio-open") || "" }); }

function askLogin() {
  show("login");
  $("login-password").focus();
}

function loggedIn(r) {
  localStorage.setItem("domiot-studio-session", r.session);
  fail("");
  greet();
}

function login(e) {
  e.preventDefault();
  call("login", { password: $("login-password").value }).then((r) => {
    $("login-password").value = "";
    loggedIn(r);
  }, (err) => fail(err.message));
}

function listen() {
  socket.onmessage = (e) => {
    const msg = JSON.parse(e.data);
    const w = waiting.get(msg.id);
    if (!w) { pushed(msg); return; }
    waiting.delete(msg.id);
    msg.ok ? w.resolve(msg) : w.reject(Object.assign(new Error(fr(msg.error)), { conflict: msg.conflict }));
  };
  socket.onclose = () => {
    clearInterval(buildTimer);
    $("save").disabled = $("run").disabled = true;
    for (const w of waiting.values()) w.reject(new Error(CUT));
    waiting.clear();
    for (const w of runWaiting.values()) w.reject(new Error(CUT));
    runWaiting.clear();
    if (over || (!met && !VISITOR)) { setState(T("déconnecté"), "failed"); return; }
    setState(T("reconnexion…"), "dirty");
    lost++;
    if (lost === 5) fail(T("L'atelier ne répond plus. Ton travail reste dans cette page, qui se reconnecte toute seule. Si tu l'as arrêté, relance-le et ouvre son nouveau lien."));
    setTimeout(connect, Math.min(5000, 300 * 2 ** (lost - 1)));
  };
}

const CUT = T("La connexion avec domIOT est coupée : la page se reconnecte toute seule, réessaie dans un instant.");

// The commands after which the server copies the projects to the account (members.py)
const SAVED_BY = new Set(["save", "write_file", "delete_file", "new_scenario", "new_project", "import_project",
  "rename_project", "duplicate_project", "delete_project", "restore_project", "run_start", "send_build"]);

function call(cmd, args = {}) {
  const id = ++ids;
  if (socket.readyState !== WebSocket.OPEN) return Promise.reject(new Error(CUT));
  socket.send(JSON.stringify({ id, cmd, ...args }));
  if (member && SAVED_BY.has(cmd)) saveWaits = true;
  return new Promise((resolve, reject) => waiting.set(id, { resolve, reject }));
}

// choices: [[label, what a click does]], buttons beside the message
function fail(text, choices = []) {
  const said = text ? text[0].toUpperCase() + text.slice(1) : "";
  $("message-choices").replaceChildren(...choices.map(([label, act]) => {
    const b = make("button", { type: "button" }, label);
    b.addEventListener("click", () => { fail(""); act(); });
    return b;
  }));
  $("message-text").textContent = said;
  $("message").hidden = !said;
}

function setState(text, kind = "") { const s = $("state"); s.textContent = text; s.className = kind; }

// The top bar's word: disconnected, broken, running, saved or not
function showState() {
  if (socket.readyState !== WebSocket.OPEN) return;
  const typed = [...buffers.values()].some(isTyped);
  if (runActive) setState(T("Simulation en cours"), "running");
  else if (broken && !typed) setState(T("domiot.yaml à corriger"), "failed");
  else if (saving || (member && saveWaits && !dirty && !typed)) setState(VISITOR && !member ? T("Un instant…") : T("Enregistrement…"), "dirty");
  else if (dirty || typed) setState(VISITOR && !member ? T("Modifié") : T("Non enregistré"), "dirty");
  else setState(VISITOR && !member ? T("Temporaire") : T("Enregistré"), VISITOR && !member ? "saved temporary" : "saved");
  if (VISITOR && project && (dirty || typed)) toKeep = true;
  $("save").disabled = false;
}

function start(msg) {
  cat = msg.catalogue;
  studio = !!msg.studio;
  fillGroups();
  fillPicker();
  if (studio) { projectsList = msg.projects || []; trash = msg.trash || []; $("root").textContent = msg.root || ""; showTools(msg.tools); }
  if (!msg.project) { show("home"); return; }
  loadProject(msg);
}

function loadProject(msg) {
  project = msg.project;
  selected = null;
  layout = freshLayout();
  if (msg.layout && msg.layout.v === LAYOUT) layout = { ...layout, ...msg.layout };
  files = msg.files || [];
  buffers.clear();
  versions.clear();
  versions.set(YAML, msg.version ?? null);
  code.forget();
  openFile = null;
  buildErrors = [];
  header = msg.header || "";
  project.parts = Array.isArray(project.parts) ? project.parts : [];
  broken = msg.broken || null;
  program = "";
  watchBuild(msg.building_for == null ? "" : "ahead", msg.building_for || 0);
  past = [];
  future = [];
  current = "";
  letGo();
  fillBoards();
  fillScenarios(msg.scenarios || []);
  $("name").value = project.name || "";
  placeAll();
  throughBoard = netWires();
  remember();
  showSteps();
  dirty = !msg.exists;
  savedProject = msg.exists ? JSON.stringify([project, header]) : "";
  document.title = `${msg.opened || project.name || "projet"} · domIOT`;
  if (msg.opened) sessionStorage.setItem("domiot-studio-open", msg.opened);
  if (VISITOR && !member) toKeep = true;
  show("workshop");
  setRunning(!!msg.running);
  if (!runActive) { $("panel").hidden = true; setNote(""); }
  if (msg.running === "live") refresh();
  if (msg.running === "starting") watchBuild("run", msg.running_for);
  if (broken) fail(fr(broken));
  readFile("domiot.yaml", false).then(() => openTab(broken ? "domiot.yaml" : firmwareFile() || "domiot.yaml"));
  draw();
  if (!layout.view || layout.view.auto) fit(); else applyView();
  if (!broken) check();
  showState();
}

// --- The studio: the projects ------------------------------------------------------------

let studio = false;
let view = "";             // "login" | "home" | "system" | "workshop"
let projectsList = [];
let files = [];            // [{path, size}]
let broken = null;         // why domiot.yaml cannot be drawn, or null

// The other language: the page starts again in it, on the same project
function changeLanguage() {
  if (view === "workshop" && unsaved() || view === "system" && sysDirty) {
    fail(T("Enregistre d'abord (Ctrl+S) : la page se recharge pour changer de langue."));
    return;
  }
  localStorage.setItem("domiot-lang", LANG === "fr" ? "en" : "fr");
  moving = true;
  location.reload();
}

function show(which) {
  view = which;
  for (const id of ["login", "full", "home", "system", "workshop"]) $(id).hidden = which !== id;
  $("visitor-keep").hidden = which !== "workshop";
  const inProject = which === "workshop";
  for (const id of ["name", "board", "import", "save"]) $(id).hidden = !inProject;
  $("state").hidden = !inProject && socket.readyState === WebSocket.OPEN;
  $("go-home").hidden = !studio || which === "home" || which === "login" || which === "full";
  if (which === "home") { document.title = T("Atelier domIOT"); fillProjects(); }
}

function leaving() {
  if (view === "system" && sysDirty) { fail(T("system.yaml n'est pas enregistré : enregistre-le d'abord (Ctrl+S).")); return false; }
  if (view === "workshop" && runActive) { fail(T("Une simulation tourne : arrête-la d'abord.")); return false; }
  if (view === "workshop" && unsaved()) { fail(T("Le projet n'est pas enregistré : enregistre-le d'abord (Ctrl+S).")); return false; }
  fail("");
  return true;
}

function goHome() {
  if (!leaving()) return;
  call("projects").then((r) => { homeNote(""); listed(r); sessionStorage.removeItem("domiot-studio-open"); show("home"); }, (e) => fail(e.message));
}

function entry(title, small, open, cls = "", image = "") {
  const b = make("button", { type: "button" }, ...(image ? [make("img", { src: image, alt: "" })] : []),
    make("span", {}, make("strong", {}, title), make("small", {}, small)));
  b.addEventListener("click", open);
  return make("li", { class: cls }, b);
}

const agoWords = new Intl.RelativeTimeFormat(LANG, { numeric: "auto" });
function ago(seconds) {
  const s = Date.now() / 1000 - seconds;
  if (s < 60) return T("à l'instant");
  for (const [unit, size, next] of [["minute", 60, 3600], ["hour", 3600, 86400], ["day", 86400, 7 * 86400]]) {
    if (s < next) return agoWords.format(-Math.floor(s / size), unit);
  }
  return T`le ${new Date(seconds * 1000).toLocaleDateString(LOCALE, { day: "numeric", month: "long", year: "numeric" })}`;
}

let trash = [];            // [{key, name, deleted}]

// The list as the server gives it after each change
function listed(r) {
  projectsList = r.projects;
  trash = r.trash || [];
  if (r.tools) showTools(r.tools);
  fillProjects();
}

function fillProjects() {
  const list = $("projects");
  const some = projectsList.length > 0;
  $("welcome").hidden = some;
  $("projects-head").hidden = !some;
  $("projects-search").hidden = projectsList.length < 9;
  if ($("projects-search").hidden) $("projects-filter").value = "";
  const words = plainText($("projects-filter").value).split(/\s+/).filter(Boolean);
  const shown = projectsList.filter((p) => words.every((w) => plainText(p.name).includes(w)));
  list.replaceChildren();
  if (some && !shown.length) list.append(make("li", { class: "empty" }, T("Aucun projet ne correspond.")));
  for (const p of shown) {
    const when = p.changed ? ` · ${ago(p.changed)}` : "";
    if (p.kind === "system") {
      const row = entry(p.name, T`Système de ${p.devices.length} appareils : ${p.devices.join(", ")}${when}`, () => openSystem(p.name), "system");
      list.append(row);
      projectMenu(row, p.name);
      continue;
    }
    const b = cat.boards[p.board];
    const parts = p.parts === 0 ? T("aucun composant") : p.parts === 1 ? T("1 composant") : T`${p.parts} composants`;
    const kind = { platformio: "C++", esphome: "ESPHome", idf: "ESP-IDF" }[p.firmware];
    const row = entry(p.name, `${[b ? b.name : p.board || T("sans carte"), kind, parts].filter(Boolean).join(" · ")}${when}`,
      () => openProject(p.name), p.system ? "device" : "", cat.art[p.board] ? `/art/${p.board}.svg` : "");
    list.append(row);
    if (!p.system) projectMenu(row, p.name);
  }
  $("trash").hidden = !trash.length;
  $("trash-count").textContent = trash.length;
  delete $("trash-empty").dataset.armed;
  $("trash-empty").textContent = T("Vider la corbeille");
  $("trash-list").replaceChildren(...trash.map((t) => {
    const b = make("button", { type: "button" }, T("Restaurer"));
    b.addEventListener("click", () => restore(t.key));
    return make("li", {}, make("span", {}, t.name, make("small", { class: "muted" }, T` · supprimé ${ago(t.deleted)}`)), b);
  }));
}

function closeMenus() {
  for (const m of document.querySelectorAll(".projects .menu")) m.remove();
  for (const b of document.querySelectorAll(".projects .more")) b.setAttribute("aria-expanded", "false");
}

function projectMenu(row, name) {
  const more = make("button", { type: "button", class: "more", title: T("Renommer, dupliquer, télécharger, supprimer") });
  more.setAttribute("aria-label", T`Actions sur ${name}`);
  more.setAttribute("aria-expanded", "false");
  more.append(icon("dots"));
  more.addEventListener("click", () => {
    const open = more.getAttribute("aria-expanded") === "true";
    closeMenus();
    if (open) return;
    const item = (text, act) => {
      const b = make("button", { type: "button" }, text);
      b.addEventListener("click", () => { closeMenus(); fail(""); homeNote(""); act(); });
      return b;
    };
    more.setAttribute("aria-expanded", "true");
    row.append(make("div", { class: "menu" },
      item(T("Renommer"), () => renameForm(row, name)),
      item(T("Dupliquer"), () => call("duplicate_project", { name }).then((r) => { listed(r); homeNote(T`« ${name} » est copié dans « ${r.made} ».`); }, (e) => fail(e.message))),
      item(T("Télécharger"), () => download(name)),
      item(T("Supprimer"), () => call("delete_project", { name }).then((r) => {
        listed(r);
        homeNote(T`« ${name} » est dans la corbeille.`, T("Annuler"), () => restore(r.key));
      }, (e) => fail(e.message)))));
    row.querySelector(".menu button").focus();
  });
  row.append(more);
}

function renameForm(row, name) {
  const input = make("input", { value: name, spellcheck: false, maxLength: 60 });
  input.setAttribute("aria-label", T("Nouveau nom"));
  const cancel = make("button", { type: "button" }, T("Annuler"));
  const form = make("form", { class: "rename" }, input, make("button", { type: "submit", class: "primary" }, T("Renommer")), cancel);
  cancel.addEventListener("click", fillProjects);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const to = slug(input.value);
    if (!to || to === name) { fillProjects(); return; }
    fail("");
    call("rename_project", { name, new: to }).then(listed, (err) => fail(err.message));
  });
  row.replaceChildren(form);
  input.focus();
  input.select();
}

const restore = (key) => call("restore_project", { key }).then((r) => { fail(""); homeNote(""); listed(r); }, (e) => fail(e.message));

// Two clicks, no dialog: the button asks once
function emptyTrash() {
  const b = $("trash-empty");
  if (!b.dataset.armed) { b.dataset.armed = "1"; b.textContent = T("Tout supprimer pour de bon ? Clique encore"); return; }
  homeNote("");
  call("empty_trash", { keys: trash.map((t) => t.key) }).then(listed, (e) => fail(e.message));
}

function homeNote(text, action, act) {
  const n = $("home-note");
  n.hidden = !text;
  n.replaceChildren(text);
  if (!action) return;
  const b = make("button", { type: "button" }, action);
  b.addEventListener("click", act);
  n.append(b);
}

// "Ma Lampe d'été" -> ma-lampe-d-ete: a folder's and a device's name
const slug = (text) => plainText(text).replace(/[^a-z0-9]+/g, "-").replace(/^-+/, "").slice(0, 32).replace(/-+$/, "");

function freeName(base) {
  const taken = new Set(projectsList.map((p) => p.name));
  let name = base;
  for (let n = 2; taken.has(name); n++) name = `${base}-${n}`;
  return name;
}

function openProject(name) {
  fail("");
  call("open", { name }).then(loadProject, (e) => fail(e.message));
}

function createProject(e) {
  e.preventDefault();
  fail("");
  const name = slug($("new-name").value) || freeName(T("mon-projet"));
  call("new_project", { name, chip: $("new-chip").value, firmware: $("new-firmware").value, starter: $("new-starter").value }).then((r) => {
    $("new-name").value = "";
    $("new-starter").value = "led";
    projectsList = r.projects || projectsList;
    loadProject(r);
  }, (err) => fail(err.message));
}

// The build tools, installed before the first project instead of during its first run
function showTools(tools) {
  const going = tools && tools.going;
  $("ahead").hidden = !tools || (tools.arduino && tools.esphome && !going);
  for (const kind of ["arduino", "esphome"]) $(`ahead-${kind}`).hidden = !!going || !tools || tools[kind];
  if (going) { if (watching !== "tools") watchBuild("tools", going.for); return; }
  if (watching === "tools") watchBuild("");
  $("ahead-text").textContent = tools && tools.arduino
    ? T("Les outils C++ sont prêts. Ceux d'ESPHome s'installent à part (plusieurs Go).")
    : T("Le premier programme a besoin d'environ 4 Go d'outils. Installe-les maintenant : tes projets se lanceront ensuite en quelques secondes.");
}

function installTools(kind) {
  fail("");
  call("prepare", { firmware: kind }).then((r) => showTools(r.tools), (e) => fail(e.message));
}

// --- What a build is doing, and for how long ---------------------------------------------

let watching = "";         // "" | "run" | "tools": who builds
let buildStage = "";
let buildFiles = 0;
let buildStart = 0;
let buildTimer = null;

// PlatformIO's, ESPHome's, ESP-IDF's and Docker's lines -> what it means here
const STAGES = [
  [/^(Tool|Platform) Manager: (Installing|Updating)|Unable to find image|Pulling from|Pulling fs layer|Downloading (?!0%)\S+\.(tar|zip)|Installing ESP-IDF/i, T("téléchargement des outils, la première fois seulement")],
  [/^Library Manager: Installing/, T("installation des bibliothèques")],
  [/^(Compiling|Archiving|Indexing) |^Retrieved `/, T("compilation")],
  [/^Linking |^Building \S+\.(bin|elf)|Generating binary image/, T("assemblage du programme")],
  [/^Waiting for the build/, T("la compilation déjà commencée se termine")],
  [/^INFO (Generating|Reading|Compiling)/, T("préparation d'ESPHome")],
];

// since: the seconds it has been going. A run that waits for the build ahead goes on with
// that one's clock and count.
function watchBuild(who, since = 0) {
  const ahead = who === "run" && watching === "ahead";
  watching = who;
  clearInterval(buildTimer);
  if (!who) { showProgram(); return; }
  if (!ahead) {
    buildStage = "";
    buildFiles = 0;
    buildStart = Date.now() - since * 1000;
  }
  buildTimer = setInterval(showBuild, 1000);
  showBuild();
}

// How long the last builds took, a few files or the whole program, to say it beforehand
const pastBuilds = JSON.parse(localStorage.getItem("domiot-builds") || "{}");
const buildSize = () => `${(project && project.firmware && Object.keys(project.firmware)[0]) || ""} ${buildFiles > 5 ? "full" : "small"}`;
const elapsed = () => Math.max(0, (Date.now() - buildStart) / 1000);

function buildDone() {
  if (watching === "tools" || !watching || !buildFiles) return;
  pastBuilds[buildSize()] = Math.round(elapsed());
  localStorage.setItem("domiot-builds", JSON.stringify(pastBuilds));
}

// The program as the build ahead left it: "" unknown, "ready", "bad"
let program = "";

function showProgram() {
  const said = { ready: T("Programme prêt"), bad: T("Le programme ne compile pas") };
  const text = watching === "ahead" ? T`Compilation… ${Math.round(elapsed())} s` : said[program] || "";
  $("program").textContent = text;
  $("program").className = watching === "ahead" ? "going" : program;
  $("program").hidden = !text;
}

function buildLines(lines) {
  if (!watching) return;
  for (const line of lines) {
    const ninja = /^\[(\d+)\/(\d+)\] /.exec(line);
    if (ninja) { buildStage = T`compilation, ${Math.floor((100 * ninja[1]) / ninja[2])} %`; continue; }
    const stage = STAGES.find(([pattern]) => pattern.test(line));
    if (!stage) continue;
    buildStage = stage[1];
    if (stage[1] !== STAGES[2][1]) continue;
    if (/^(Compiling|Retrieved) /.test(line)) buildFiles++;
    if (buildFiles) buildStage += buildFiles > 1 ? T`, ${buildFiles} fichiers` : T(", 1 fichier");
  }
  showBuild();
}

function showBuild() {
  const s = Math.round(elapsed());
  const say = (n) => (n < 60 ? `${n} s` : `${Math.floor(n / 60)} min ${String(n % 60).padStart(2, "0")} s`);
  const what = buildStage ? T` : ${buildStage}` : "";
  if (watching === "ahead") { showProgram(); return; }
  if (watching === "tools") {
    $("ahead-text").textContent = T`Installation des outils${what} (${say(s)}). Tu peux créer un projet pendant ce temps.`;
    return;
  }
  const usual = buildFiles || buildStage ? pastBuilds[buildSize()] : 0;
  setNote(T`La simulation se prépare${what} (${say(s)}${usual > s ? T` sur ${say(usual)} environ` : ""})`, "building");
  // A bar that fills when the time is known, that slides when it is not
  $("run-note").classList.toggle("known", usual > s);
  $("run-note").style.setProperty("--done", usual > s ? String(s / usual) : "1");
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
    document.title = `${name} · domIOT`;
  }, (e) => fail(e.message));
}

function showSystem(r) {
  sys = r;
  setSystemDirty(false);
  $("system-title").textContent = r.system;
  $("system-text").value = r.text;
  $("system-devs").replaceChildren(...r.devices.map((d) => entry(d.name, T`${cat.boards[d.board]?.name || d.board} · ouvrir`, () => {
    if (!sysDirty && !sysRunning) openProject(d.project); else fail(T("Enregistre system.yaml et arrête la simulation d'abord."));
  })));
  $("system-errors").textContent = (r.errors || []).map(fr).join("\n");
  $("system-scenario").replaceChildren(...(r.scenarios || []).map((n) => make("option", { value: n }, n)));
  setSystemRunning(sysRunning);
}

function setSystemDirty(on) {
  sysDirty = on;
  $("system-state").textContent = on ? T("Non enregistré") : T("Enregistré");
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
  if (sysDirty) { fail(T("system.yaml n'est pas enregistré : enregistre-le d'abord.")); return; }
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
    sysRunning = false;
    showSystem(r);
    $("system-out").textContent = "";
    show("system");
  }, (err) => fail(err.message));
}

function addDevice(e) {
  e.preventDefault();
  if (!sys) return;
  if (sysDirty) { fail(T("system.yaml n'est pas enregistré : enregistre-le d'abord.")); return; }
  const device = $("add-device-name").value.trim();
  if (!device) return;
  call("add_device", { name: sys.system, device }).then((r) => {
    $("add-device-name").value = "";
    projectsList = r.projects || projectsList;
    showSystem(r);
  }, (err) => fail(err.message));
}

// --- The code --------------------------------------------------------------------------

const YAML = "domiot.yaml";
const buffers = new Map(); // path -> {text, saved}: the files opened in this page
const versions = new Map(); // path -> the version this page read or wrote: the server refuses to save over another
let openFile = null;       // the path in the editor; "" shows the list of files
let savedProject = "";     // the project as domiot.yaml has it on the disk

const isTyped = (b) => b.text !== b.saved;
const typedYaml = () => buffers.has(YAML) && isTyped(buffers.get(YAML));
const unsaved = () => dirty || [...buffers.values()].some(isTyped);

// The file one comes here to write: ESPHome's, or the main source of the firmware's folder
function firmwareFile() {
  const fw = project.firmware && Object.values(project.firmware)[0];
  if (typeof fw !== "string") return null;
  const paths = files.map((f) => f.path);
  if (paths.includes(fw)) return fw;
  const inside = paths.filter((p) => p.startsWith(`${fw}/`) && /\.(cpp|c|ino)$/.test(p));
  return inside.find((p) => /\/main\.\w+$/.test(p)) || inside[0] || null;
}

// PlatformIO's settings, with the libraries of the program
function libraries() {
  const path = `${(project.firmware || {}).platformio}/platformio.ini`;
  return files.some((f) => f.path === path) ? path : null;
}

const scenarioFile = () => ($("scenario").value ? `scenarios/${$("scenario").value}.yaml` : null);

let code = null;           // the code editor (code.js), made by setup()

function readFile(path, open = true) {
  if (buffers.has(path)) { if (open) { openFile = path; showFile(); } return Promise.resolve(); }
  return call("read_file", { path }).then((r) => {
    buffers.set(r.path, { text: r.text, saved: r.text, disk: r.text });
    versions.set(r.path, r.version);
    if (open) { openFile = r.path; showFile(); } else showTabs();
  }, (e) => { if (open || path !== YAML) fail(e.message); });
}

function openTab(path) {
  if (path) readFile(path);
  else { openFile = ""; showFile(); fillFiles(); }
}

function showTabs() {
  const nav = $("code-tabs");
  const fw = firmwareFile();
  const tabs = [];
  if (fw) tabs.push([fw, fw.split("/").pop()]);
  if (libraries()) tabs.push([libraries(), "platformio.ini"]);
  tabs.push([YAML, T("Schéma")]);
  if (scenarioFile()) tabs.push([scenarioFile(), T("Scénario")]);
  for (const path of buffers.keys()) {
    if ((path === openFile || isTyped(buffers.get(path))) && !tabs.some(([p]) => p === path)) tabs.push([path, path.split("/").pop()]);
  }
  tabs.push(["", T("Tous les fichiers")]);
  nav.replaceChildren(...tabs.map(([path, name]) => {
    const b = make("button", { type: "button", title: path || T("Tous les fichiers du projet"), data: { tab: path } }, name);
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", String(path === openFile));
    b.classList.toggle("on", path === openFile);
    b.classList.toggle("dirty", !!path && buffers.has(path) && isTyped(buffers.get(path)));
    b.addEventListener("click", () => openTab(path));
    return b;
  }));
}

function showFile() {
  showTabs();
  const b = buffers.get(openFile);
  $("files-pane").hidden = openFile !== "";
  $("editor-pane").hidden = openFile === "";
  if (b) code.open(openFile, b.text); else code.close();
  $("file-name").textContent = openFile || "";
  const fixed = !b || openFile === YAML;
  $("file-delete").hidden = fixed;
  $("file-delete").textContent = T("Supprimer le fichier");
  $("file-delete").dataset.armed = "";
  showLine();
}

function showLine() { $("file-line").textContent = openFile ? T`Ligne ${code.line()}` : ""; }

function typed(text) {
  const b = buffers.get(openFile);
  if (!b) return;
  const was = isTyped(b);
  b.text = text;
  if (program && isTyped(b)) { program = ""; showProgram(); }  // it was the text before
  if (was !== isTyped(b)) { showTabs(); showState(); }
}

// domiot.yaml follows the drawing, unless it is being typed. Back to the saved project,
// it shows the file itself, with its author's comments.
function followDrawing(text) {
  const b = buffers.get(YAML);
  if (!b || isTyped(b)) return;
  b.text = b.saved = JSON.stringify([project, header]) === savedProject ? b.disk : text;
  if (openFile === YAML) showFile();
}

function fillFiles() {
  $("files").replaceChildren(...files.map((f) => {
    const b = make("button", { type: "button" }, f.path);
    b.addEventListener("click", () => openTab(f.path));
    return make("li", {}, b);
  }));
}

function afterFiles(r) {
  files = r.files;
  fillScenarios(r.scenarios || []);
  const was = broken;
  broken = r.broken || null;
  if (r.project && !broken) {
    // domiot.yaml was written as text: the drawing follows it
    remember();
    project = r.project;
    project.parts = Array.isArray(project.parts) ? project.parts : [];
    header = r.header || "";
    savedProject = JSON.stringify([project, header]);
    current = snapshot();
    dirty = false;
    dropMissing();
    $("name").value = project.name || "";
    fillBoards();
    draw();
    if (was) fit();
    showForm();
  }
  $("run").disabled = !canRun();
  if (broken) fail(fr(broken));
  // The problems depend on the other files too (the firmware, the scenarios)
  else if (project) check();
  fillFiles();
  showTabs();
  showState();
}

let saving = null;         // "Enregistré" is said once the last file is written, not before

// Saves everything: the files typed here, then the drawing. True when all of it is saved.
async function save() {
  while (saving) await saving;  // asked again meanwhile: what changed since is saved too
  if (!project) return false;
  fail("");
  if (runActive) return saveCode();
  saving = saveAll();
  const done = await saving;
  saving = null;
  showState();
  return done;
}

async function saveAll() {
  try {
    for (const [path, b] of buffers) {
      if (!isTyped(b)) continue;
      const text = b.text;
      const r = await call("write_file", { path, text, ...base(path) });
      versions.set(path, r.version);
      b.saved = b.disk = text;
      afterFiles(r);
    }
    if (broken) return false;
    const drawn = () => snapshot() + JSON.stringify(layout.world);  // not where one looks
    const sent = drawn();
    const sentProject = JSON.stringify([project, header]);
    const r = await call("save", { project, header, layout, ...base(YAML) });
    versions.set(YAML, r.version);
    savedProject = sentProject;
    const again = await call("read_file", { path: YAML });
    dirty = drawn() !== sent;  // moved or wired meanwhile: still to save
    const b = buffers.get(YAML);
    if (b && !isTyped(b)) {
      b.disk = again.text;
      if (!dirty) b.text = b.saved = again.text;
    } else if (!b) buffers.set(YAML, { text: again.text, saved: again.text, disk: again.text });
    if (openFile === YAML) showFile();
    showIssues(r.issues);
    showTabs();
    return true;
  } catch (e) {
    saveFailed(e, save);
    return false;
  }
}

const base = (path) => (versions.has(path) ? { base: versions.get(path) } : {});

// Two pages on one project, or a text editor beside this one: neither version is lost
// without a choice
function saveFailed(e, again) {
  if (!e.conflict) { fail(e.message); return; }
  const path = e.conflict;
  fail(T`${e.message}. Quelle version garder ?`, [
    [T("L'autre version"), () => takeOther(path)],
    [T("La mienne"), () => { versions.delete(path); again(); }],
  ]);
}

function takeOther(path) {
  buffers.delete(path);
  code.forget(path);
  const read = () => readFile(path, openFile === path);
  if (path !== YAML) { read().then(showState); return; }
  call("files", { path }).then(async (r) => { await read(); afterFiles(r); }).catch((e) => fail(e.message));
}

// During a run, the drawing waits, but the code can be kept: the next run takes it
async function saveCode() {
  try {
    for (const [path, b] of buffers) {
      if (!isTyped(b) || path === YAML) continue;
      const text = b.text;
      const r = await call("write_file", { path, text, ...base(path) });
      versions.set(path, r.version);
      afterFiles(r);
      b.saved = b.disk = text;
      setNote(T("Enregistré. Relance la simulation pour essayer ce programme."));
    }
  } catch (e) { saveFailed(e, saveCode); }
  showTabs();
  showState();
  return false;
}

function deleteFile() {
  const path = openFile;
  if (!path || path === YAML) return;
  // Two clicks, no dialog: the button asks once
  const b = $("file-delete");
  if (b.dataset.armed !== path) { b.dataset.armed = path; b.textContent = T("Supprimer ? Clique encore"); return; }
  call("delete_file", { path }).then((r) => {
    buffers.delete(path);
    code.forget(path);
    openTab("");
    afterFiles(r);
  }, (e) => fail(e.message));
}

function newFile(e) {
  e.preventDefault();
  const path = $("new-file-name").value.trim();
  if (!path) return;
  if (files.some((f) => f.path === path)) { openTab(path); return; }
  call("write_file", { path, text: "", base: null }).then((r) => {
    $("new-file-name").value = "";
    afterFiles(r);
    openTab(path);
  }, (err) => fail(err.message));
}

function newScenario(e) {
  e.preventDefault();
  const name = $("new-scenario-name").value.trim();
  if (!name) return;
  call("new_scenario", { name }).then((r) => {
    $("new-scenario-name").value = "";
    afterFiles(r);
    $("scenario").value = name;
    openTab(r.path);
  }, (err) => fail(err.message));
}

function codeKeys(e) {
  if (e.key === "Tab" && !e.ctrlKey && !e.altKey && !e.metaKey && !e.shiftKey) {
    // Two spaces, as YAML wants; Shift+Tab leaves the text
    e.preventDefault();
    const t = e.target;
    t.setRangeText("  ", t.selectionStart, t.selectionEnd, "end");
    t.dispatchEvent(new Event("input"));
  }
}

// --- Changes ---------------------------------------------------------------------------

let past = [];             // what Ctrl+Z goes back to
let future = [];           // what Ctrl+Y brings back
let current = "";          // the drawing as it is now, for the next step of `past`

const snapshot = () => JSON.stringify({ project, header, nodes: layout.nodes, jumpers: layout.jumpers, wires: layout.wires });

function remember() {
  const now = project ? snapshot() : "";
  if (now === current) return;
  if (current && project) { past.push(current); if (past.length > 100) past.shift(); }
  future = [];
  current = now;
  showSteps();
}

function showSteps() {
  $("undo").disabled = !past.length;
  $("redo").disabled = !future.length;
}

function locked() {
  if (runActive) { fail(T("La simulation tourne : arrête-la pour changer le montage.")); return true; }
  if (broken) { fail(T("Corrige d'abord domiot.yaml, à gauche.")); return true; }
  if (typedYaml()) { fail(T("domiot.yaml est modifié à gauche : enregistre-le d'abord (Ctrl+S).")); return true; }
  return false;
}

function changed() {
  draw();
  forgetCables();
  remember();
  dirty = true;
  showState();
  clearTimeout(checking);
  checking = setTimeout(check, 250);
}

function undo() { step(past, future); }
function redo() { step(future, past); }

// The drawing as a snapshot has it
function putBack(text) {
  const back = JSON.parse(text);
  ({ project, header } = back);
  layout.nodes = back.nodes;
  layout.jumpers = back.jumpers;
  layout.wires = back.wires;
  throughBoard = netWires();
}

function step(from, to) {
  if (!from.length || locked()) return;
  letGo();
  to.push(current);
  putBack(from.pop());
  current = snapshot();
  showSteps();
  dropMissing();
  if (selected && selected.kind === "wire") selected = null;
  $("name").value = project.name || "";
  fillBoards();
  dirty = true;
  showState();
  draw();
  showForm();
  check();
}

function check() {
  const seq = ++checkSeq;
  call("check", { project, header }).then((r) => {
    if (seq !== checkSeq) return;
    followDrawing(r.text);
    showIssues(r.issues);
  }, (e) => fail(e.message));
}

const type = (part) => cat.parts[part.type] || null;
const board = () => cat.boards[project.board] || null;
const partById = (id) => project.parts.find((p) => p.id === id);
const buses = () => (project.buses && typeof project.buses === "object" ? project.buses : {});
const named = (typeName) => cat.words.parts[typeName] || TOOLS[typeName] || { name: typeName, text: T("Composant à toi"), group: "", words: "" };
const isPower = (t) => !!t && Object.keys(t.ports).length > 0 && !t.bus;

function freshId(base) {
  const stem = String(base).toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^[^a-z]+/, "") || "part";
  const taken = new Set([...project.parts.map((p) => p.id), ...Object.keys(buses())]);
  if (!taken.has(stem)) return stem;
  for (let n = 2; ; n++) if (!taken.has(`${stem}_${n}`)) return `${stem}_${n}`;
}

function addPart(typeName, at = null) {
  if (typeName in TOOLS) { addBreadboard(at); return; }
  if (locked()) return;
  fail("");
  const t = cat.parts[typeName];
  const part = { id: freshId(typeName), type: typeName };
  for (const [key, p] of Object.entries(t.params)) {
    // A required choice starts on its first value; other required values stay empty
    // so that the problems list asks for them.
    if (p.required && p.enum) part[key] = p.enum[0];
  }
  // The ESP32-C3 has no UART2, the Minitel's usual one
  if (t.params.uart?.default === 2 && /^esp32c/.test(cat.boards[project.board]?.chip)) part.uart = 1;
  if (t.bus) {
    // On the bus the project has already, the usual case
    const same = Object.entries(buses()).find(([, b]) => b.type === t.bus);
    if (same) part.bus = same[0];
  }
  project.parts.push(part);
  if (at) {
    const art = shape(part.type, 0);
    const [x, y] = plug(part, at.x - art.w / 2, at.y - art.h / 2);
    layout.nodes[`part:${part.id}`] = { x, y };
    syncNets();
  }
  selected = { kind: "part", id: part.id };
  closePicker();
  changed();
  showForm();
  reveal(`part:${part.id}`);
}

function renamePart(part, id) {
  const old = part.id;
  if (id === old) return true;
  if (!ID_RE.test(id)) { fail(T("Un nom de composant commence par une lettre, puis des minuscules, des chiffres ou _.")); return false; }
  if (partById(id) || id in buses()) { fail(T`« ${id} » est déjà pris.`); return false; }
  part.id = id;
  for (const link of project.power || []) {
    for (const end of ["from", "to"]) {
      const [name, port] = String(link[end]).split(".");
      if (name === old) link[end] = port ? `${id}.${port}` : id;
    }
  }
  for (const other of project.parts) mapFeeds(other, (ref) => (ref.split(".")[0] === old ? ref.replace(old, id) : ref));
  layout.jumpers = layout.jumpers.map((j) => j.map((k) => (k.startsWith(`part:${old}:`) ? k.replace(old, id) : k)));
  renameCables(old, id);
  layout.nodes[`part:${id}`] = layout.nodes[`part:${old}`];
  delete layout.nodes[`part:${old}`];
  throughBoard = netWires();
  selected = { kind: "part", id };
  return true;
}

function removePart(id) {
  const part = partById(id);
  project.parts = project.parts.filter((p) => p.id !== id);
  if (part.bus) dropEmptyBus(part.bus);
  if (project.power) {
    project.power = project.power.filter((l) => !(String(l.from).split(".")[0] === id || String(l.to).split(".")[0] === id));
    if (!project.power.length) delete project.power;
  }
  delete layout.nodes[`part:${id}`];
  for (const other of project.parts) mapFeeds(other, (ref) => (ref.split(".")[0] === id ? null : ref));
  layout.jumpers = layout.jumpers.filter((j) => !j.some((k) => k.startsWith(`part:${id}:`)));
  syncNets();
}

// The switches that feed a load (`through`), each changed by fn; null takes it away
function mapFeeds(part, fn) {
  if (typeof part.through === "string") part.through = fn(part.through);
  else if (part.through) {
    part.through = Object.fromEntries(Object.entries(part.through).map(([r, ref]) => [r, fn(ref)]).filter(([, ref]) => ref));
    if (!Object.keys(part.through).length) part.through = null;
  }
  if (part.through === null) delete part.through;
}

function dropEmptyBus(id) {
  if (!(id in buses()) || project.parts.some((p) => p.bus === id)) return;
  delete project.buses[id];
  if (!Object.keys(project.buses).length) delete project.buses;
}

function removeSelected() {
  if (!selected || selected.kind === "board" || locked()) return;
  if (selected.point !== undefined) { removePoint(selected.wire.key, selected.point); return; }
  if (selected.kind === "wire" && selected.wire.kind === "supply") { fail(T("Ce câble d'alimentation se pose tout seul : il part avec son composant.")); return; }
  if (selected.kind === "wire") unwire(selected.wire);
  // The board stays: a project always has one
  for (const key of chosen()) if (isPart(key)) removePart(key.slice(5)); else if (isBreadboard(key)) removeBreadboard(key);
  selected = null;
  showForm();
  changed();
}

// The same parts again, with their settings, below: their pins are still to wire
function copySelected() {
  const from = chosen().filter(isPart);
  if (!from.length || locked()) return;
  const boxes = from.map((k) => ({ ...layout.nodes[k], ...sizeOf(k) }));
  const down = Math.max(...boxes.map((b) => b.y + b.h)) - Math.min(...boxes.map((b) => b.y)) + 48;
  const at = boxes.map((b) => ({ x: snap(b.x + 24), y: snap(b.y + down), w: b.w, h: b.h }));
  const taken = () => Object.entries(layout.nodes).some(([k, n]) => {
    const s = sizeOf(k);
    return s && at.some((a) => a.x < n.x + s.w + 8 && n.x < a.x + a.w + 8 && a.y < n.y + s.h + 24 && n.y < a.y + a.h + 24);
  });
  while (taken()) for (const a of at) a.y += 24;
  const copies = from.map((key, i) => {
    const { pin, pins, through, ...rest } = structuredClone(partById(key.slice(5)));
    const part = { ...rest, id: freshId(rest.id.replace(/_\d+$/, "")) };
    project.parts.push(part);
    layout.nodes[`part:${part.id}`] = { ...layout.nodes[key], x: at[i].x, y: at[i].y };
    return `part:${part.id}`;
  });
  choose(copies);
  fail("");
  syncNets();
  changed();
  showForm();
  reveal(copies[copies.length - 1]);
}

// The arrows move what is selected; one Ctrl+Z takes back the whole move
let nudging = false;

function nudge(key) {
  const [dx, dy] = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[key];
  const keys = chosen();
  const inBoard = pluggedIn();
  const inHoles = keys.find((k) => inBoard.has(k) && !keys.includes(inBoard.get(k)));
  const by = inHoles ? PITCH : 8;
  mover(keys, inHoles || keys[0])(dx * by, dy * by);
  nudging = true;
  draw();
}

function nudged() {
  if (!nudging) return;
  nudging = false;
  placed(chosen());
}

function turnSelected() {
  if (!selected || selected.kind !== "part" || locked()) return;
  const n = layout.nodes[`part:${selected.id}`];
  n.r = ((n.r || 0) + 1) % 4;
  [n.x, n.y] = plug(partById(selected.id), n.x, n.y);
  syncNets();
  changed();
}

// --- Wires: what the YAML says, as lines between connectors ----------------------------

// Connector keys: board:GPIO5, rail:3v3 (rail:3v3#2 for the next pin of that rail),
// part:<id>:pin, part:<id>:role:<r>, part:<id>:bus:<role>, part:<id>:port:<p>,
// part:<id>:out:<o> (what a relay feeds), and the breadboard's holes (breadboard.js).

function defaultPort(t, want) {
  const fits = Object.entries(t.ports).filter(([, d]) => d === want || d === "both").map(([p]) => p);
  const exact = fits.filter((p) => t.ports[p] === want);
  if (exact.length === 1) return exact[0];
  return fits.length === 1 ? fits[0] : null;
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
    for (const [role, ref] of feedsOf(part)) {
      const [name, out] = String(ref).split(".");
      const outputs = outsOf(partById(name) && type(partById(name)));
      list.push({ kind: "gpio", a: `part:${part.id}:${role === "pin" ? "pin" : `role:${role}`}`, b: `part:${name}:out:${out || outputs[0]}`, part: part.id, role, through: true });
    }
    const bus = buses()[part.bus];
    for (const role of bus ? busRoles(bus.type) : []) {
      if (typeof bus[role] === "string") list.push({ kind: "bus", a: `part:${part.id}:bus:${role}`, b: `board:${bus[role]}`, part: part.id, role });
    }
  }
  (project.power || []).forEach((link, i) => {
    const a = endKey(link.from, "out");
    const b = endKey(link.to, "in");
    if (a && b) list.push(b.startsWith("rail:") || !a.startsWith("rail:") ? { kind: "power", a, b, power: i } : { kind: "power", a: b, b: a, power: i });
  });
  return list;
}

// What feeds a load behind a switch: [["pin", "relais.no"]]
function feedsOf(part) {
  if (typeof part.through === "string") return [["pin", part.through]];
  return part.through && typeof part.through === "object" ? Object.entries(part.through) : [];
}

function unfeed(part, role) {
  if (typeof part.through === "string") delete part.through;
  if (!part.through) return;
  delete part.through[role];
  if (!Object.keys(part.through).length) delete part.through;
}

// The connectors a part offers to others: a relay's outputs, a converter's inputs
const outsOf = (t) => !t ? [] : t.outputs.length ? t.outputs : t.channels;

// A pin that another part's output can take: a load's, or a sensor's on an expander
function feedable(c) {
  const t = c.kind === "gpio" && partById(c.owner) && type(partById(c.owner));
  return !!t && t.fed.includes(c.role || "pin");
}

// Why this output cannot take this pin; "" when it can
function misfit(c, out) {
  const from = type(partById(out.owner));
  if (!feedable(c)) return T("Ce fil va à une broche de la carte : ce composant ne se branche pas derrière un autre.");
  const { signal } = type(partById(c.owner));
  if (signal === "contact" && from.reads !== signal) return T("Un contact se lit sur une broche de la carte, d'un MCP23017 ou d'un PCF8574.");
  if (signal === "analog" && from.reads !== signal) return T("Ce capteur se lit sur une entrée analogique de la carte ou d'un ADS1115.");
  if (!signal && !from.outputs.length) return T("Cette borne est une entrée : elle lit un capteur, elle ne commande rien.");
  return "";
}

function busRoles(kind) {
  return kind === "i2c" ? ["sda", "scl"] : kind === "spi" ? ["mosi", "sclk", "miso"] : [];
}

function unwire(w) {
  if (w.jumper !== undefined) { layout.jumpers.splice(w.jumper, 1); syncNets(); return; }
  const part = partById(w.part);
  if (w.power !== undefined) {
    project.power.splice(w.power, 1);
    if (!project.power.length) delete project.power;
  } else if (w.through) {
    unfeed(part, w.role);
  } else if (w.kind === "bus") {
    // Alone on its bus, the part loses this wire; with others, it leaves the bus
    const bus = part.bus;
    if (project.parts.filter((p) => p.bus === bus).length === 1) {
      delete project.buses[bus][w.role];
      if (busRoles(project.buses[bus].type).some((r) => project.buses[bus][r])) return;
    }
    delete part.bus;
    dropEmptyBus(bus);
  } else if (w.role !== undefined) {
    delete part.pins[w.role];
    if (!Object.keys(part.pins).length) delete part.pins;
  } else {
    delete part.pin;
  }
}

// SDA, SCL… of a part on a pin of the board: the bus of that pin, or the part's own
function wireBus(part, role, pin) {
  const kind = type(part).bus;
  project.buses = buses();
  const mine = project.buses[part.bus] ? part.bus : null;
  const there = Object.entries(project.buses).find(([id, b]) => id !== mine && b.type === kind && b[role] === pin);
  if (there) {
    part.bus = there[0];
    if (mine) dropEmptyBus(mine);
    return;
  }
  if (mine) { project.buses[mine][role] = pin; return; }
  const half = Object.entries(project.buses).find(([, b]) => b.type === kind && !b[role]);
  const id = half ? half[0] : freshId(`${kind}0`);
  if (!half) project.buses[id] = { type: kind };
  project.buses[id][role] = pin;
  part.bus = id;
}

function wireUp(from, to) {
  let [a, b] = [from, to];
  if (a.kind === "hole" || b.kind === "hole") return addJumper(a, b);
  if (a.kind === "out") [a, b] = [b, a];  // the switch second
  if (b.kind === "out") {
    const why = misfit(a, b);
    if (why) { fail(why); return false; }
    const part = partById(a.owner);
    const ref = outsOf(type(partById(b.owner))).length > 1 ? `${b.owner}.${b.role}` : b.owner;
    if (a.role) {
      part.through = { ...part.through, [a.role]: ref };
      if (part.pins) delete part.pins[a.role];
      if (part.pins && !Object.keys(part.pins).length) delete part.pins;
    } else { part.through = ref; delete part.pin; }
    selected = { kind: "part", id: part.id };
    return true;
  }
  const onBoard = (c) => c.kind === "board" || c.kind === "rail";
  if (onBoard(a) && !onBoard(b)) [a, b] = [b, a];  // the board second
  if (b.kind === "board" && (a.kind === "gpio" || a.kind === "partbus")) {
    const part = partById(a.owner);
    unfeed(part, a.role);
    if (a.kind === "partbus") wireBus(part, a.role, b.pin);
    else if (a.role) { part.pins = part.pins || {}; part.pins[a.role] = b.pin; } else part.pin = b.pin;
    selected = { kind: "part", id: part.id };
    return true;
  }
  if (a.kind === "power" && (b.kind === "power" || b.kind === "rail")) {
    if (b.kind === "power" && a.owner === b.owner) { fail(T("Relie l'alimentation à un autre composant.")); return false; }
    // The link goes from an output to an input; a "both" port can be either end
    let [src, dst] = [a, b];
    if (b.kind !== "rail" && (src.dir === "in" || dst.dir === "out")) [src, dst] = [dst, src];
    if (src.dir === "in" || (dst.kind !== "rail" && dst.dir === "out")) {
      fail(T`${label(src)} et ${label(dst)} ne peuvent pas être reliés : une sortie va vers une entrée.`);
      return false;
    }
    const name = (c, want) => (c.kind === "rail" ? `board.${c.rail}` :
      defaultPort(type(partById(c.owner)), want) === c.port ? c.owner : `${c.owner}.${c.port}`);
    project.power = project.power || [];
    project.power.push({ from: name(src, "out"), to: name(dst, "in") });
    return true;
  }
  if (b.kind === "rail") fail(T("Une broche de signal va sur un GPIO de la carte. L'alimentation (3V3, 5V, GND) se relie toute seule."));
  else if (b.kind === "board" && a.kind === "power") fail(T("Une alimentation va sur 3V3, 5V ou une autre borne d'alimentation, pas sur un GPIO."));
  else if (onBoard(a)) fail(T("Tire le fil jusqu'à la broche d'un composant."));
  else fail(T("Tire le fil jusqu'à une broche de la carte."));
  return false;
}

function label(c) {
  if (c.kind === "board") return c.pin;
  if (c.kind === "rail") return c.rail.toUpperCase();
  if (c.kind === "hole") return T`breadboard, trou ${c.key.split(":")[2]}`;
  const what = { gpio: c.role, out: c.role, partbus: c.role, power: c.port }[c.kind];
  return what ? `${c.owner} (${String(what).toUpperCase()})` : c.owner;
}

// --- Drawing ---------------------------------------------------------------------------

function el(name, attrs = {}, parent = null) {
  const e = document.createElementNS(SVG, name);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}

const snap = (v) => Math.round(v / 8) * 8;
const pens = document.createElement("canvas").getContext("2d");
function textWidth(s, bold) { pens.font = `${bold ? 600 : 400} 8px system-ui, sans-serif`; return pens.measureText(s).width; }

// A part's or a board's drawing, turned: its size and its pins, each on a side
const shapes = new Map();
function shape(name, turn) {
  const key = `${name}/${turn}`;
  if (shapes.has(key)) return shapes.get(key);
  let art = cat.art[name];
  if (!art) art = { w: 96, h: 54, pins: [["", "pin", 0, 27]], plain: true };  // a custom part, an unknown board
  const at = [(x, y) => [x, y], (x, y) => [art.h - y, x], (x, y) => [art.w - x, art.h - y], (x, y) => [y, art.w - x]][turn];
  const [w, h] = turn % 2 ? [art.h, art.w] : [art.w, art.h];
  const pins = art.pins.map(([text, to, px, py]) => {
    const [x, y] = at(px, py);
    const far = { l: x, r: w - x, t: y, b: h - y };
    const side = Object.keys(far).reduce((s, k) => (far[k] < far[s] ? k : s), "l");
    return { label: text, to, x, y, side };
  });
  const move = ["", `translate(${art.h},0) rotate(90)`, `translate(${art.w},${art.h}) rotate(180)`, `translate(0,${art.w}) rotate(270)`][turn];
  const out = { w, h, pins, move, art };
  shapes.set(key, out);
  return out;
}

function pinKeys(part) {
  // A custom part's pins: what domiot.yaml gives it
  const s = shape(part.type, (layout.nodes[`part:${part.id}`] || {}).r || 0);
  if (!s.art.plain || !part.pins) return s.pins;
  return Object.keys(part.pins).map((r, i) => ({ label: r, to: `role:${r}`, x: 0, y: 8 + i * 10, side: "l" }));
}

// Where a part without a place goes: beside the board, on the side of its pins; the
// batteries and chargers go below
function placeAll() {
  const b = shape(project.board, 0);
  if (!layout.nodes.board) layout.nodes.board = { x: 0, y: 0 };
  const bp = layout.nodes.board;
  const boardPins = new Map(b.pins.map((p) => [p.to, p]));
  const placed = project.parts.filter((p) => layout.nodes[`part:${p.id}`]).map((p) => {
    const n = layout.nodes[`part:${p.id}`];
    return { x: n.x, y: n.y, ...size(p) };
  });
  for (const key of breadboards()) placed.push({ ...layout.nodes[key], ...sizeOf(key) });
  function size(p) { const s = shape(p.type, (layout.nodes[`part:${p.id}`] || {}).r || 0); return { w: s.w, h: s.h }; }
  const free = (x, y, w, h) => !placed.some((o) => x < o.x + o.w + 18 && o.x < x + w + 18 && y < o.y + o.h + 44 && o.y < y + h + 44);
  const todo = project.parts.filter((p) => !layout.nodes[`part:${p.id}`]).map((p) => {
    const bus = buses()[p.bus] || {};
    const used = [p.pin, ...Object.values(p.pins || {}), ...["sda", "scl", "mosi", "sclk", "miso"].map((r) => bus[r])]
      .map((g) => boardPins.get(g)).filter(Boolean);
    const right = used.filter((u) => u.side === "r").length;
    const y = used.length ? used.reduce((s, u) => s + u.y, 0) / used.length : 1e6;
    return { p, y, side: !used.length ? "" : right * 2 >= used.length ? "r" : "l" };
  }).sort((x, y) => x.y - y.y);
  const depth = (side) => placed.filter((o) => (side === "l" ? o.x + o.w < bp.x : o.x > bp.x + b.w) && o.y < bp.y + b.h + 200).reduce((s, o) => s + o.h + 44, 0);
  const row = todo.filter(({ p }) => isPower(type(p)) && !p.pin);
  let floor = 0;
  for (const { p, side } of [...todo.filter((x) => !row.includes(x)), ...row]) {
    if (row.length && row[0].p === p) {
      // A new line below everything, or the line of the ones there already
      const there = project.parts.filter((x) => isPower(type(x)) && !x.pin && layout.nodes[`part:${x.id}`])
        .map((x) => layout.nodes[`part:${x.id}`].y + size(x).h);
      floor = there.length ? Math.max(...there)
        : Math.max(bp.y + b.h, ...placed.map((o) => o.y + o.h)) + 74 + Math.max(172, ...row.map((x) => size(x.p).h));
    }
    const { w, h } = size(p);
    let at = null;
    if (isPower(type(p)) && !p.pin) {
      // Side by side, their feet on one line, away from the wires that go down the board
      const y = floor - h;
      const clear = (x) => [bp.x - 72, bp.x + b.w].every((x0) => x + w < x0 || x > x0 + 72);
      for (let x = bp.x - 240; !at; x += 8) if (clear(x) && free(x, y, w + 24, h)) at = { x, y };
      placed.push({ ...at, w, h });
    } else {
      const s = side || (depth("l") < depth("r") ? "l" : "r");
      for (let column = 0; !at; column++) {
        const x = s === "r" ? bp.x + b.w + 112 + column * 190 : bp.x - 112 - w - column * 190;
        for (let y = bp.y; !at && y + h <= bp.y + Math.max(b.h + 190, h); y += 8) if (free(x, y, w, h)) at = { x, y };
      }
      placed.push({ ...at, w, h });
    }
    const node = { x: snap(at.x), y: snap(at.y) };
    // A contact turns its signal to the board
    const pin = shape(p.type, 0).pins.find((c) => c.to === "pin");
    if (["reed_switch", "push_button"].includes(p.type) && (pin.side === "l") === (node.x < bp.x)) node.r = 2;
    layout.nodes[`part:${p.id}`] = node;
  }
}

const images = new Map();  // kept from one drawing to the next: they don't blink

function picture(node, href, w, h) {
  const key = `${node} ${href}`;
  let i = images.get(key);
  if (!i) { i = el("image", { href, width: w, height: h }); images.set(key, i); }
  return i;
}

function draw() {
  if (!project || !cat) return;
  placeAll();
  conns = new Map();
  const bad = issueOwners();
  const layers = Object.fromEntries(["nodes", "wires", "pins", "tags"].map((id) => [id, document.createDocumentFragment()]));
  const supplies = [];
  for (const key of breadboards()) drawBreadboard(layers, key);
  drawBoard(layers);
  for (const part of project.parts) drawPart(layers, part, bad.has(part.id), supplies);
  drawWires(layers, supplies);
  for (const [id, f] of Object.entries(layers)) $(id).replaceChildren(f);
  $("canvas").classList.toggle("running", runActive);
  showHint();
}

function showHint() {
  const hint = pulling && pulling.said ? pulling.said
    : project && !project.parts.length && !broken ? T("Ajoute un premier composant avec le bouton +.") : "";
  $("hint").textContent = hint;
  $("hint").hidden = !hint;
}

function addConn(layer, conn, title) {
  const g = el("g", { class: `pin ${conn.kind}` }, layer);
  g.dataset.conn = conn.key;
  el("circle", { cx: conn.x, cy: conn.y, r: 3.4, class: "ring" }, g);
  el("circle", { cx: conn.x, cy: conn.y, r: 4.8, class: "hit" }, g);
  if (title) el("title", {}, g).textContent = title;
  conn.g = g;
  conns.set(conn.key, conn);
  g.addEventListener("pointerdown", (e) => startWire(e, conn));
}

function pinNote(info) {
  const said = (t) => cat.words.notes[t] || t;
  return [info.strapping && T`au démarrage : ${said(info.strapping)}`, info.reserved && T`à ne pas utiliser : ${said(info.reserved)}`,
    info.board && said(info.board), info.console && said(info.console), info.note && said(info.note),
    info.adc && T`entrée analogique (ADC${info.adc})`, info.wake && T("peut réveiller la puce")].filter(Boolean).join(" · ");
}

function drawBoard(layers) {
  const b = board();
  const s = shape(project.board, 0);
  const p = layout.nodes.board;
  const g = el("g", { class: `node board${isChosen("board") ? " selected" : ""}`, transform: `translate(${p.x},${p.y})` }, layers.nodes);
  g.dataset.node = "board";
  if (s.art.plain) {
    el("rect", { class: "box", width: s.w, height: s.h, rx: 4 }, g);
    el("text", { x: s.w / 2, y: s.h / 2 + 3, "text-anchor": "middle" }, g).textContent = project.board || T("carte ?");
  } else g.append(picture("board", `/art/${project.board}.svg`, s.w, s.h));
  el("rect", { class: "frame", x: -4, y: -4, width: s.w + 8, height: s.h + 8, rx: 5 }, g);
  grab(g, "board", s);
  const seen = {};
  for (const pin of s.pins) {
    if (s.art.plain || !pin.to) continue;
    // A wire goes round the board to a pin of its top or bottom edge (edge)
    const upright = pin.side === "t" || pin.side === "b";
    const at = { x: p.x + pin.x, y: p.y + pin.y, side: upright ? (pin.x < s.w / 2 ? "l" : "r") : pin.side, edge: upright ? pin.side : "", node: "board" };
    if (/^(GPIO|D|A)\d/.test(pin.to)) {
      const note = pinNote((b && b.pins[pin.to]) || {});
      addConn(layers.pins, { key: `board:${pin.to}`, kind: "board", pin: pin.to, ...at }, note ? T`${pin.to} : ${note}` : pin.to);
    } else {
      const n = (seen[pin.to] = (seen[pin.to] || 0) + 1);
      addConn(layers.pins, { key: `rail:${pin.to}${n > 1 ? `#${n}` : ""}`, kind: "rail", rail: pin.to, ...at }, pin.to.toUpperCase());
    }
  }
}

const SUPPLIES = new Set(["3v3", "5v", "gnd", "rest"]);

// The other end of a DIP switch's or a LED bar's row that is not in use
function unusedRow(part, pin) {
  const row = { dip_switch: "sw", led_bar: "led" }[part.type];
  return pin.to === "rest" && row && !(part.pins || {})[row + String(pin.label).replace(/\D/g, "")];
}

// Which supply the other leg of a contact or a LED goes to
function restOf(part, t) {
  const value = (key) => part[key] ?? (t.params[key] || {}).default;
  if ("pull" in t.params) return value("pull") === "down" ? "3v3" : "gnd";
  if ("common" in t.params) return value("common") === "anode" ? "3v3" : "gnd";
  if (part.type === "transistor") return value("kind")[0] === "p" ? "3v3" : "gnd";  // its emitter
  return value("active") === "low" ? "3v3" : "gnd";
}

// The parts a click on their drawing acts on, during a run
const HANDS = new Set(["push_button", "limit_switch", "touch_sensor", "slide_switch", "dip_switch", "rotary_encoder", "joystick", "potentiometer", "slide_potentiometer", "touch_ft6206", "fingerprint", "keypad", "sd_card"]);

function drawPart(layers, part, bad, supplies) {
  const t = type(part);
  const key = `part:${part.id}`;
  const p = layout.nodes[key];
  const s = shape(part.type, p.r || 0);
  const g = el("g", { class: `node${isChosen(key) ? " selected" : ""}${bad ? " issue" : ""}${HANDS.has(part.type) ? " press" : ""}`, transform: `translate(${p.x},${p.y})` }, layers.nodes);
  g.dataset.node = key;
  const inside = el("g", { transform: s.move }, g);
  if (s.art.plain) {
    el("rect", { class: "box", width: s.w, height: s.h, rx: 4 }, g);
    el("text", { x: s.w / 2, y: s.h / 2 + 3, "text-anchor": "middle" }, g).textContent = part.type;
  } else drawLook(inside, part, s.art);
  el("rect", { class: "frame", x: -4, y: -4, width: s.w + 8, height: s.h + 8, rx: 5 }, g);
  grab(g, key, s);
  for (const [i, pin] of pinKeys(part).entries()) {
    if (!pin.to || unusedRow(part, pin)) continue;
    const at = { x: p.x + pin.x, y: p.y + pin.y, side: pin.side, node: key, box: { x: p.x, y: p.y, w: s.w, h: s.h } };
    const [what, name] = pin.to.split(":");
    if (SUPPLIES.has(what)) {
      if (t && !isPower(t)) supplies.push({ ...at, key: `${key}:leg:${i}`, net: what === "rest" ? restOf(part, t) : what });
      continue;
    }
    const conn = { key: `${key}:${pin.to}`, owner: part.id, ...at };
    if (what === "pin") Object.assign(conn, { kind: "gpio" });
    if (what === "role") Object.assign(conn, { kind: "gpio", role: name });
    if (what === "bus") Object.assign(conn, { kind: "partbus", role: name });
    if (what === "out") Object.assign(conn, { kind: "out", role: name });
    if (what === "port") Object.assign(conn, { kind: "power", port: name, dir: t ? t.ports[name] : "both" });
    addConn(layers.pins, conn, T`${part.id} : ${pin.label || what}`);
  }
  drawTag(layers.tags, part, p, s, key);
}

const LIGHTS = { red: "#ff3b30", yellow: "#ffd23b", orange: "#ff9a2e", green: "#39e07a", blue: "#4aa3ff", white: "#ffffff" };
const STRIP = { x: 25, y: 16.5, step: 20 };  // the LEDs of the drawn strip
// The screens' places on their drawings: x, y, width, height
const SCREENS = { ssd1306: [11.4, 26, 128, 64], lcd1602: [47, 47.4, 212.4, 43.5], tft: [6.1, 25.7, 163.6, 234], epaper: [12, 11, 94, 94], minitel: [27, 21, 116, 78],
  sh1107: [8, 16, 96, 96], nokia5110: [13, 24, 92, 54], max7219: [4, 4, 88, 88] };
const MEET = new Set(["tft", "max7219"]);  // screens that keep their proportions

// The segments a to g of a drawn digit, then its point (tools/part_art.py, _segments)
const SEGMENTS = ["M0.5 0l2 -2h15l2 2l-2 2h-15z", "M20 0.5l2 2v18l-2 2l-2 -2v-18z", "M20 23.5l2 2v18l-2 2l-2 -2v-18z", "M0.5 46l2 -2h15l2 2l-2 2h-15z", "M0 23.5l2 2v18l-2 2l-2 -2v-18z", "M0 0.5l2 2v18l-2 2l-2 -2v-18z", "M0.5 23l2 -2h15l2 2l-2 2h-15z", "M21.5 44a2 2 0 1 0 4 0a2 2 0 1 0 -4 0z"];

// The left of each digit of a TM1637 (tools/part_art.py)
const TM_DIGITS = [13, 43, 89, 119];
// The keys of a keypad, and what an action calls them (parts/keypad.py)
const KEYPAD = ["123A", "456B", "789C", "*0#D"];
const keyAction = (key) => `press_${{ "*": "star", "#": "hash" }[key] || key.toLowerCase()}`;
const keysOf = (part) => KEYPAD.flatMap((line, r) => [...line].filter((_, c) => (part.pins || {})[`r${r + 1}`] && (part.pins || {})[`c${c + 1}`]));

// A light's glow: one gradient for each colour
function halo(colour) {
  const id = `halo-${colour.slice(1)}`;
  if (!$(id)) {
    const g = el("radialGradient", { id }, $("canvas").querySelector("defs"));
    el("stop", { offset: 0, "stop-color": colour, "stop-opacity": .8 }, g);
    el("stop", { offset: 1, "stop-color": colour, "stop-opacity": 0 }, g);
  }
  return `url(#${id})`;
}

function drawLook(g, part, art) {
  const out = live && live.outputs && live.outputs[part.id];
  const glow = (cx, cy, r, colour, strength) => {
    el("circle", { cx, cy, r, fill: halo(colour), opacity: Math.max(.25, strength), class: "halo" }, g);
  };
  if (part.type === "led") {
    const c = part.color in LIGHTS ? part.color : "red";
    const lit = out ? out.brightness || 0 : 0;
    if (lit > .05) glow(24, 14, 34, LIGHTS[c], lit / 100);
    g.append(picture(part.id, `/art/led-${c}${lit > .05 ? "-on" : ""}.svg`, art.w, art.h));
    return;
  }
  g.append(picture(part.id, `/art/${part.type}.svg`, art.w, art.h));
  if (part.type === "rgb_led" && out && out.rgb && out.rgb !== "#000000") glow(21, 16, 34, out.rgb, 1);
  if (part.type === "ws2812" && out) {
    // The drawn strip has 8 LEDs: the first ones of the real one
    (out.leds || []).slice(0, 8).forEach((c, i) => {
      if (c === "#000000") return;
      glow(STRIP.x + i * STRIP.step, STRIP.y, 13, c, 1);
      el("circle", { cx: STRIP.x + i * STRIP.step, cy: STRIP.y, r: 3.2, fill: c, class: "halo" }, g);
    });
  }
  if (part.type === "led_bar" && out) {
    (out.bar || []).forEach((v, i) => {
      if (v > .05) el("rect", { x: 9.6, y: 1.6 + i * 9.6, width: 19, height: 6.6, fill: "#5dff6e", opacity: .3 + .7 * v / 100, class: "halo" }, g);
    });
  }
  if (part.type === "seven_segment" && out) {
    (out.digits || []).forEach((lit, n) => SEGMENTS.forEach((d, i) => {
      if (lit >> i & 1) el("path", { d, transform: `translate(${8 + n * 32} 16)`, fill: LIGHTS[part.color] || LIGHTS.red, class: "halo" }, g);
    }));
  }
  if (part.type === "tm1637" && out) {
    (out.digits || []).forEach((lit, n) => SEGMENTS.forEach((d, i) => {
      if (lit >> i & 1) el("path", { d, transform: `translate(${TM_DIGITS[n]} 17)`, fill: LIGHTS.red, class: "halo" }, g);
    }));
    if (out.colon) for (const cy of [32, 48]) el("circle", { cx: 76, cy, r: 2.6, fill: LIGHTS.red, class: "halo" }, g);
  }
  drawPosition(g, part);
  const frame = live && live.displays && live.displays[part.id];
  const place = SCREENS[part.type];
  if (frame && place) {
    const [x, y, width, height] = place;
    const href = screenPicture(part.id, frame);
    if (href) el("image", { x, y, width, height, href, preserveAspectRatio: MEET.has(part.type) ? "xMidYMid meet" : "none" }, g);
  }
}

// Where a hand left a part: a knob's mark, a switch's lever, a finger
function drawPosition(g, part) {
  const now = (live && (live.parts || []).find((x) => x.id === part.id)) || {};
  if (part.type === "potentiometer") {
    const turn = knobAt(part) * 2.7 - 135;
    el("rect", { x: 36.9, y: 8, width: 1.8, height: 12, rx: .6, fill: "#2a2c2f", transform: `rotate(${turn} 37.6 30.6)` }, g);
  }
  if (part.type === "slide_potentiometer") {
    const x = 47.2 + 1.134 * knobAt(part);
    el("rect", { x: x - 22.7, y: 18.9, width: 45.4, height: 71.8, rx: 1.5, fill: "#26282a" }, g);
    el("rect", { x: x - 9, y: 18.9, width: 18, height: 71.8, fill: "#4d5053" }, g);
    el("rect", { x: x - 1.1, y: 18.9, width: 2.2, height: 71.8, fill: "#efefef" }, g);
  }
  if (part.type === "push_button" && (held.has(part.id) || now.state === "press")) {
    el("circle", { cx: 33.6, cy: 22.4, r: 14.5, fill: "#000", opacity: .45, class: "pushed" }, g);
  }
  if (part.type === "slide_switch" && now.state === "on") el("circle", { cx: 16, cy: 14, r: 2.6, fill: "#39e07a", class: "halo" }, g);
  for (const n of now.closed || []) el("rect", { x: 5.3 + (n - 1) * 9.6, y: 20, width: 5.8, height: 6, fill: "#ffd23b", class: "halo" }, g);
  const joy = part.type === "joystick" && live && live.sensors && live.sensors[part.id];
  if (joy) el("circle", { cx: 51.4 + (50 - joy.x) * .5, cy: 50 + (50 - joy.y) * .5, r: 13, fill: "#8b9096", stroke: "#4a4f55" }, g);
  if (part.type === "fingerprint" && /^present_/.test(held.get(part.id) || now.state || "")) {
    el("rect", { x: 20, y: 8, width: 34, height: 44, rx: 3, fill: "#39e07a", opacity: .4, class: "halo" }, g);
  }
  if (part.type === "keypad") {
    const down = held.get(part.id) || now.state || "";
    KEYPAD.forEach((line, r) => [...line].forEach((key, c) => {
      if (down === keyAction(key)) el("rect", { x: 9 + c * 32, y: 9 + r * 33, width: 26, height: 27, rx: 3, fill: "#000", opacity: .45, class: "pushed" }, g);
    }));
  }
  if (part.type === "sd_card" && now.state === "remove") el("rect", { x: 23, y: 0, width: 28, height: 26, fill: "#c9ced2" }, g);
  const finger = part.type === "touch_ft6206" && /^touch_(\d+)_(\d+)$/.exec(now.state || "");
  if (finger) el("circle", { cx: 5 + finger[1] / 1.5, cy: 5 + finger[2] / 1.5, r: 7, fill: "#ffd23b", opacity: .8, class: "halo" }, g);
}

const isKnob = (part) => part.type === "potentiometer" || part.type === "slide_potentiometer";

function knobAt(part) {
  const now = live && live.sensors && live.sensors[part.id];
  return now ? now.position : Math.min(100, Math.max(0, parseFloat(part.position ?? "50") || 0));
}

// What letting go of a part does: a button springs back, a stick goes back to its middle
const SPRINGS = { press: "release", touch: "release", left: "center", right: "center", up: "center", down: "center" };
const springOf = (action) => SPRINGS[action] || (action.startsWith("press_") ? "release" : undefined);
const held = new Map();  // part -> the action a hand holds it in

// A part held in a position for as long as the hand stays on it. Gives how to let go
function hold(part, down, up) {
  trigger(`${part.id}.${down}`);
  held.set(part.id, down);
  draw();
  return () => {
    trigger(`${part.id}.${up}`);
    held.delete(part.id);
    draw();
  };
}

// What a press on a part's drawing does during a run. at: its place on the drawing
function handOn(part, at) {
  const now = (live && (live.parts || []).find((x) => x.id === part.id)) || {};
  const pins = part.pins || {};
  const holding = (down) => ({ up: hold(part, down, SPRINGS[down] || "release") });
  if (["push_button", "limit_switch"].includes(part.type)) return holding("press");
  if (part.type === "touch_sensor") return holding("touch");
  if (part.type === "fingerprint") {  // the first finger it knows, for as long as it is held
    return { up: hold(part, `present_${Object.keys(part.fingers || {})[0] || "unknown"}`, "remove") };
  }
  if (part.type === "keypad") {
    const key = (KEYPAD[Math.floor((at.y - 6) / 33)] || "")[Math.floor((at.x - 6) / 32)];
    return key && keysOf(part).includes(key) ? holding(keyAction(key)) : null;
  }
  if (part.type === "sd_card") trigger(`${part.id}.${now.state === "remove" ? "insert" : "remove"}`);
  if (part.type === "slide_switch") trigger(`${part.id}.${now.state === "on" ? "off" : "on"}`);
  if (part.type === "dip_switch") {
    const n = Math.min(8, Math.max(1, Math.round((at.x - 8.1) / 9.6) + 1));
    if (pins[`sw${n}`]) flip(part, n);
  }
  if (part.type === "rotary_encoder") {
    if (at.x > 10 && at.x < 62) {
      if (pins.sw && Math.hypot(at.x - 37, at.y - 29) < 10) return holding("press");
      trigger(`${part.id}.turn_${at.x > 37 ? "right" : "left"}`);
    }
  }
  if (part.type === "joystick") {
    const [x, y] = [at.x - 51.4, at.y - 50];
    if (Math.hypot(x, y) < 14) return pins.sw ? holding("press") : null;
    return holding(Math.abs(x) > Math.abs(y) ? (x < 0 ? "left" : "right") : y < 0 ? "up" : "down");
  }
  if (part.type === "touch_ft6206" && at.y < 220) {
    const [x, y] = [Math.round((at.x - 5) * 1.5), Math.round((at.y - 5) * 1.5)];
    return holding(`touch_${Math.min(239, Math.max(0, x))}_${Math.min(319, Math.max(0, y))}`);
  }
  if (isKnob(part)) {
    const turn = (p) => setKnob(part.id, part.type === "potentiometer"
      ? (Math.atan2(p.x - 37.6, 30.6 - p.y) * 180 / Math.PI + 135) / 2.7 : (p.x - 47.2) / 1.134);
    turn(at);
    return { move: turn };
  }
  return null;
}

function flip(part, n) {
  const now = (live && (live.parts || []).find((x) => x.id === part.id)) || {};
  trigger(`${part.id}.${(now.closed || []).includes(n) ? "off" : "on"}_${n}`);
}

// A knob being turned sends its last place, one message at a time
const turning = new Map();
function setKnob(id, percent) {
  const value = Math.round(Math.min(100, Math.max(0, percent)));
  const busy = turning.has(id);
  turning.set(id, value);
  if (busy || isStarting()) { if (!busy) turning.delete(id); return; }
  const send = () => {
    const v = turning.get(id);
    quietly("trigger", { action: `${id}.set_${v}` }).then(() => { if (turning.get(id) !== v) send(); else { turning.delete(id); refresh(); } });
  };
  send();
}

// What a screen shows, as a picture; drawn again only when it changed
const shown = new Map();
function screenPicture(id, frame) {
  if (frame.format === "png") return `data:image/png;base64,${frame.png}`;
  const key = JSON.stringify(frame);
  const last = shown.get(id);
  if (last && last.key === key) return last.href;
  const c = document.createElement("canvas");
  const ctx = c.getContext("2d");
  if (frame.format === "text" || frame.format === "videotex") {
    const lines = frame.lines || [];
    const tele = frame.format === "videotex";
    const [cw, ch] = tele ? [12, 20] : [14, 26];
    c.width = Math.max(1, frame.columns || 0, ...lines.map((l) => l.length)) * cw;
    c.height = Math.max(1, lines.length) * ch;
    ctx.fillStyle = tele ? "#15181a" : frame.backlight === false ? "#4c6a18" : "#6cb201";
    ctx.fillRect(0, 0, c.width, c.height);
    ctx.fillStyle = tele ? "#e8efe9" : "#15240a";
    ctx.font = `${tele ? 17 : 21}px ui-monospace, Consolas, monospace`;
    ctx.textBaseline = "top";
    lines.forEach((line, row) => [...line].forEach((letter, col) => ctx.fillText(letter, col * cw + 1, row * ch + 2)));
  } else {
    if (!frame.width || !frame.bits) return "";
    c.width = frame.width; c.height = frame.height;
    ctx.fillStyle = frame.ink ? "#f7f6f1" : "#0a0c0e";
    ctx.fillRect(0, 0, c.width, c.height);
    ctx.fillStyle = frame.ink ? "#1a1a1a" : "#8fdcff";
    const stride = Math.ceil(frame.width / 8);
    for (let y = 0; y < frame.height; y++) {
      for (let x = 0; x < frame.width; x++) {
        if ((parseInt(frame.bits.substr((y * stride + (x >> 3)) * 2, 2), 16) >> (7 - (x & 7))) & 1) ctx.fillRect(x, y, 1, 1);
      }
    }
  }
  const href = c.toDataURL();
  shown.set(id, { key, href });
  return href;
}

function drawTag(layer, part, p, s, key) {
  const where = typeof part.pin === "string" ? part.pin : typeof part.through === "string" ? T`par ${part.through}` : "";
  const now = liveText(part.id);
  const w1 = textWidth(part.id, true) + (where ? textWidth(where, false) + 4 : 0);
  const w = Math.max(w1, now ? textWidth(now, true) : 0) + 12;
  const h = now ? 26 : 15;
  const g = el("g", { class: "tag", transform: `translate(${p.x + s.w / 2 - w / 2},${p.y - h - 7})` }, layer);
  el("rect", { width: w, height: h, rx: 3.5 }, g);
  const t = el("text", { x: 6, y: 10.4 }, g);
  t.textContent = part.id;
  if (where) el("tspan", { class: "on-pin", dx: 4 }, t).textContent = where;
  if (now) el("text", { x: 6, y: 21, class: "live" }, g).textContent = now;
  g.addEventListener("pointerdown", (e) => startMove(e, key));
}

function grab(g, key, s) {
  const r = el("rect", { class: "grab", width: s.w, height: s.h, fill: "transparent" }, g);
  r.addEventListener("pointerdown", (e) => startMove(e, key));
}

// --- The wires' way: straight lines with round corners, side by side along the board ----

const COLOURS = ["#1c9a55", "#2f6fdf", "#d63a8a", "#e8890c", "#8a4fd0", "#0d95a3", "#b08900"];

function drawWires(layers, supplies) {
  const list = [];
  const b = layout.nodes.board;
  const s = shape(project.board, 0);
  const box = { l: b.x, r: b.x + s.w, t: b.y, b: b.y + s.h };
  const used = new Set();
  const found = nets();
  const colourOf = (pin) => {
    const n = +pin.replace(/\D/g, "") + (pin.startsWith("A") ? 3 : 0);
    return COLOURS[(3 * n + Math.floor(n / 7)) % COLOURS.length];
  };
  const inBoard = netWires(found);
  layout.jumpers.forEach(([a, b], i) => {
    let [from, to] = [a, b].map((k) => (HOLE.test(k) ? holeConn(k) : conns.get(k)));
    if (!from || !to) return;  // another board
    if (from.node === "board") [from, to] = [to, from];
    const net = found.of(a);
    const colour = net.gpios.length ? colourOf(net.gpios[0].slice(6)) : net.rails.includes("gnd") ? "var(--wire-gnd)" : net.rails.length || net.outs.length ? "var(--wire-hot)" : COLOURS[i % COLOURS.length];
    used.add(a); used.add(b);
    list.push({ w: { kind: "jumper", a, b, jumper: i }, from, to, colour });
  });
  for (const w of wires()) {
    if (inBoard.get(w.a) === w.b) { used.add(w.a); used.add(w.b); continue; }  // in the holes
    const from = conns.get(w.a);
    let to = conns.get(w.b);
    // The pin the person put it on, among those of the same supply
    const kept = conns.get((layout.wires[`${w.a}|${w.b}`] || {}).rail);
    if (kept && to && to.kind === "rail" && kept.rail === to.rail) to = kept;
    if (!from || !to) continue;  // a pin the board doesn't have: the problems list says so
    used.add(w.a); used.add(w.b);
    const pin = to.kind === "board" ? to.pin : null;
    list.push({ w, from, to, colour: pin === null ? "var(--wire-hot)" : colourOf(pin) });
  }
  if (layout.supply !== false) {
    const taken = new Map();
    const holes = new Set([...layout.jumpers.flat(), ...found.plugged.values()]);
    for (const from of supplies) {
      const hole = holeAt(from, 2);
      if (hole) {
        // In the breadboard: nothing to add when its column has the supply, else a short
        // wire from one of the lines
        if (found.of(hole).rails.includes(from.net)) continue;
        const to = supplyHole({ y: from.y, hole, bb: hole.split(":").slice(0, 2).join(":") }, from.net, found, holes);
        if (to) { list.push({ w: { kind: "supply", key: `${from.key}|hole` }, from: { ...from, kind: "hole" }, to, colour: from.net === "gnd" ? "var(--wire-gnd)" : "var(--wire-hot)" }); continue; }
      }
      const key = `${from.key}|rail`;
      const kept = conns.get((layout.wires[key] || {}).rail);
      let best = kept && kept.rail === from.net ? { c: kept } : null;
      const left = from.x < (box.l + box.r) / 2;
      for (const c of best ? [] : conns.values()) {
        if (c.kind !== "rail" || c.rail !== from.net) continue;
        const cost = ((c.side === "l") === left ? 0 : 1000) + Math.abs(c.y - from.y) + (taken.get(c.key) || 0) * 60;
        if (!best || cost < best.cost) best = { c, cost };
      }
      if (!best) continue;
      taken.set(best.c.key, (taken.get(best.c.key) || 0) + 1);
      list.push({ w: { kind: "supply", key }, from, to: best.c, colour: from.net === "gnd" ? "var(--wire-gnd)" : "var(--wire-hot)" });
    }
  }
  routes(list, box);
  drawn = new Map();
  for (const r of list) {
    const { w, from, to } = r;
    let key = w.key || `${w.a}|${w.b}`;
    while (drawn.has(key)) key += "'";  // two jumper wires between the same holes
    w.key = key;
    const look = layout.wires[key] || {};
    followEnds(look, from, to);
    const loose = from.kind === "hole" && to.kind === "hole" && !look.points;
    const points = look.points ? [[from.x, from.y], ...look.points, [to.x, to.y]] : loose ? hanging(from, to) : tidy(r.points);
    if (look.points) r.joined = false;
    if (look.colour) r.colour = look.colour;
    drawn.set(key, { w, from, to, points, curved: loose });
  }
  const on = (w) => !!selected && selected.kind === "wire" && selected.wire.key === w.key;
  const mine = partCables(found);
  const order = (r) => (on(r.w) ? 2 : r.w.kind === "supply" ? 0 : 1);  // the last one is above
  for (const { w, colour, joined } of [...list].sort((x, y) => order(x) - order(y))) {
    const { points } = drawn.get(w.key);
    const d = rounded(points);
    const high = live && w.kind === "gpio" && w.part && levelOf(w.part) === 1 ? " high" : "";
    const far = mine && !mine(drawn.get(w.key)) ? " far" : "";
    if (on(w)) el("path", { d, class: "wire glow" }, layers.wires);
    if (!joined) el("path", { d, class: `wire under${far}` }, layers.wires);
    const path = el("path", { d, class: `wire ${w.kind}${on(w) ? " selected" : ""}${w.key === hovered ? " hover" : ""}${high}${far}` }, layers.wires);
    path.style.stroke = colour;
    path.dataset.key = w.key;
    const hit = el("path", { d, class: w.kind === "supply" ? "supply-hit" : "wire-hit" }, layers.wires);
    hit.addEventListener("pointerdown", cableDown);
    hit.addEventListener("pointermove", hoverCable);
    hit.addEventListener("pointerleave", () => hoverCable(null));
  }
  drawPoints(layers.tags);
  drawEnds(layers.tags);
  for (const conn of conns.values()) conn.g.classList.toggle("free", !used.has(conn.key) && !["board", "rail", "out"].includes(conn.kind));
}

// Which cables are the selected parts', to show them among the others; null: no part selected
function partCables(found) {
  const nodes = chosen().filter(isPart);
  if (!nodes.length) return null;
  const nets = new Set([...found.plugged.keys()].filter((leg) => nodes.some((n) => leg.startsWith(`${n}:`))).map((leg) => found.of(leg)));
  return ({ w, from, to }) => nodes.includes(from.node) || nodes.includes(to.node) || (w.kind === "jumper" && nets.has(found.of(w.a)));
}

function routes(list, box) {
  const middle = (box.l + box.r) / 2;
  const lanes = { l: [], r: [] };  // the vertical runs beside the board
  const mine = new Map();          // a part's wires leaving from the same side
  let under = 0, over = 0;
  const trunks = new Map();        // a supply on the board's other side: one wire for all
  for (const r of list) {
    r.toBoard = r.to.node === "board";
    if (!r.toBoard) continue;
    const { from, to } = r;
    const cx = from.box.x + from.box.w / 2;
    r.near = cx < middle ? "l" : "r";
    // Below the board, either side does
    if (from.box.y > box.b && from.box.x < box.r + 60 && from.box.x + from.box.w > box.l - 60) r.near = to.side;
    r.side = to.edge ? r.near : to.side;
    r.lane = r.near === "l" ? box.l - 60 : box.r + 60;
    const key = `${from.node} ${from.side} ${from.x < r.lane}`;
    if (!mine.has(key)) mine.set(key, []);
    mine.get(key).push(r);
  }
  // Out of the part: the wire nearest to the board's side turns first
  for (const group of mine.values()) {
    const { from, lane } = group[0];
    const upright = from.side === "t" || from.side === "b";
    const facing = !upright && (lane < from.x) === (from.side === "l");
    group.sort((x, y) => (upright ? (lane < from.x ? x.from.x - y.from.x : y.from.x - x.from.x) : y.from.y - x.from.y));
    group.forEach((r, i) => {
      const { x, y } = r.from;
      const b = r.from.box;
      const step = 9 + 6 * i;
      if (from.side === "b") r.exit = [[x, y], [x, b.y + b.h + step]];
      else if (from.side === "t") r.exit = [[x, y], [x, b.y - step]];
      else if (facing) r.exit = [[x, y]];
      else {
        const out = from.side === "l" ? b.x - step : b.x + b.w + step;
        r.exit = [[x, y], [out, y], [out, b.y + b.h + step]];
      }
      r.level = r.exit[r.exit.length - 1][1];
      // Where it leaves the lane: at the pin's height, or along the board's edge
      const edge = () => (r.to.edge === "t" ? box.t - 12 - 7 * over++ : r.to.edge ? box.b + 14 + 7 * under++ : r.to.y);
      if (r.near === r.side) {
        r.entry = edge();
        lanes[r.near].push({ r, at: "lane", y1: r.level, y2: r.entry });
      }
      else {
        const same = r.w.kind === "supply" ? `${r.near} ${r.from.net}` : r;
        const trunk = trunks.get(same);
        if (trunk) { trunk.also.push(r); trunk.run.y1 = Math.min(trunk.run.y1, r.level); return; }
        r.bottom = box.b + 14 + 7 * under++;
        r.also = [];
        r.entry = r.to.y;
        lanes[r.side].push({ r, at: "lane", y1: r.bottom, y2: r.entry });
        const run = { r, at: "lane2", y1: r.level, y2: r.bottom, last: true };
        lanes[r.near].push(run);
        trunks.set(same, { also: r.also, run });
      }
    });
  }
  for (const [side, runs] of Object.entries(lanes)) {
    const rank = (l) => (l.last ? 1e9 + l.y1 : l.y1 < l.y2 ? l.y2 : 1e5 - l.y2);
    runs.sort((x, y) => rank(x) - rank(y));
    const filled = [];
    for (const run of runs) {
      const top = Math.min(run.y1, run.y2) - 5, bottom = Math.max(run.y1, run.y2) + 5;
      let k = 0;
      while ((filled[k] || []).some(([a, b]) => top < b && a < bottom)) k++;
      (filled[k] = filled[k] || []).push([top, bottom]);
      run.r[run.at] = side === "l" ? box.l - 14 - 7 * k : box.r + 14 + 7 * k;
    }
  }
  for (const r of list) for (const o of r.also || []) Object.assign(o, { joined: true, lane: r.lane, lane2: r.lane2, bottom: r.bottom, entry: r.entry, side: r.side, to: r.to });
  let nth = 0;
  for (const r of list) {
    if (r.toBoard) {
      const way = r.near === r.side ? [[r.lane, r.level], [r.lane, r.entry]]
        : [[r.lane2, r.level], [r.lane2, r.bottom], [r.lane, r.bottom], [r.lane, r.entry]];
      if (r.to.edge) way.push([r.to.x, r.entry]);
      r.points = [...r.exit, ...way, [r.to.x, r.to.y]];
    } else r.points = between(r.from, r.to, 10 + 6 * (nth++ % 5));
  }
}

// From a part to another one (the power links)
function between(a, b, out) {
  const leave = (c) => ({ t: [c.x, c.box.y - out], b: [c.x, c.box.y + c.box.h + out], l: [c.box.x - out, c.y], r: [c.box.x + c.box.w + out, c.y] })[c.side];
  const [ax, ay] = leave(a);
  const [bx, by] = leave(b);
  const upA = a.side === "t" || a.side === "b", upB = b.side === "t" || b.side === "b";
  let way;
  if (upA && upB) {
    // Along the lower of the two ends, then up beside the other part: not over the board
    const beside = ([x1, y1], [x2, y2], part) => {
      const side = x1 < x2 ? part.box.x - out : part.box.x + part.box.w + out;
      return [[x1, y1], [side, y1], [side, y2], [x2, y2]];
    };
    const [upper, lower] = a.side === "t" ? [by, ay] : [ay, by];
    if (a.side === "b" && b.side === "b") way = [[ax, Math.max(ay, by)], [bx, Math.max(ay, by)]];
    else if (a.side !== b.side && upper < lower) way = [[ax, (ay + by) / 2], [bx, (ay + by) / 2]];
    else if (a.side === b.side && Math.abs(ay - by) < 40) way = [[ax, Math.min(ay, by)], [bx, Math.min(ay, by)]];
    else if (a.side === "t" && (b.side === "b" || ay > by)) way = beside([ax, ay], [bx, by], b);
    else way = beside([bx, by], [ax, ay], a).reverse();
  } else if (upA) way = [[ax, ay], [bx, ay], [bx, by]];
  else if (upB) way = [[ax, ay], [ax, by], [bx, by]];
  else way = [[(ax + bx) / 2, ay], [(ax + bx) / 2, by]];
  return [[a.x, a.y], ...way, [b.x, b.y]];
}

function rounded(all) {
  const points = tidy(all);
  let d = `M${points[0][0]} ${points[0][1]}`;
  for (let i = 1; i < points.length - 1; i++) {
    const p = points[i];
    const toward = (q) => {
      const far = Math.hypot(q[0] - p[0], q[1] - p[1]) || 1;
      const k = Math.min(5, far / 2) / far;
      return `${(p[0] + (q[0] - p[0]) * k).toFixed(1)} ${(p[1] + (q[1] - p[1]) * k).toFixed(1)}`;
    };
    d += `L${toward(points[i - 1])}Q${p[0]} ${p[1]} ${toward(points[i + 1])}`;
  }
  const end = points[points.length - 1];
  return `${d}L${end[0]} ${end[1]}`;
}

// --- Mouse -----------------------------------------------------------------------------

function svgPoint(e) {
  const r = $("canvas").getBoundingClientRect();
  const v = layout.view;
  return { x: v.x + (e.clientX - r.left) / v.zoom, y: v.y + (e.clientY - r.top) / v.zoom };
}

// The plan's place on the screen changed: it stays whole, unless the person moved it
function resized() {
  if (project && layout.view && layout.view.auto) fit(); else applyView();
}

function applyView() {
  if (!project || !layout.view) return;
  const r = $("canvas").getBoundingClientRect();
  const v = layout.view;
  $("canvas").setAttribute("viewBox", `${v.x} ${v.y} ${Math.max(1, r.width / v.zoom)} ${Math.max(1, r.height / v.zoom)}`);
}

// The size of what is at layout.nodes[key], or null when it is no longer in the project
function sizeOf(key) {
  if (key === "board") return shape(project.board, 0);
  if (isBreadboard(key)) return { w: 308, h: 184 };
  const part = partById(key.slice(5));
  return part ? shape(part.type, (layout.nodes[key] || {}).r || 0) : null;
}

function bounds() {
  const all = Object.entries(layout.nodes).filter(([k]) => sizeOf(k)).map(([k, n]) => {
    const s = sizeOf(k);
    return [n.x - 30, n.y - 30, n.x + s.w + 30, n.y + s.h + 30];
  });
  for (const look of Object.values(layout.wires)) for (const [x, y] of look.points || []) all.push([x - 20, y - 20, x + 20, y + 20]);
  return [0, 1, 2, 3].map((i) => all.map((b) => b[i]).reduce(i < 2 ? (a, b) => Math.min(a, b) : (a, b) => Math.max(a, b)));
}

// Everything in view, under the buttons
function fit() {
  if (!project) return;
  const r = $("canvas").getBoundingClientRect();
  if (!r.width || !r.height) { layout.view = { x: -200, y: -80, zoom: 1.4 }; return; }
  const [x1, y1, x2, y2] = bounds();
  const top = Math.min(84, r.height / 4);
  const zoom = Math.min(2, Math.max(.3, Math.min((r.width - 20) / (x2 - x1), (r.height - top - 10) / (y2 - y1))));
  layout.view = { auto: true, zoom, x: (x1 + x2) / 2 - r.width / 2 / zoom, y: (y1 + y2) / 2 - (r.height + top - 10) / 2 / zoom };
  applyView();
}

function reveal(key) {
  const n = layout.nodes[key];
  const v = layout.view;
  const r = $("canvas").getBoundingClientRect();
  if (n.x < v.x || n.y < v.y || n.x + 60 > v.x + r.width / v.zoom || n.y + 60 > v.y + r.height / v.zoom) fit();
}

// While something is moved or a cable pulled, the settings let see and reach what is under them
const busy = (on) => $("sheet").classList.toggle("busy", on);

function follow(e, move, end) {
  e.preventDefault();
  const up = (ev) => {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    window.removeEventListener("pointercancel", up);
    window.removeEventListener("blur", up);
    end(ev);
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
  window.addEventListener("pointercancel", up);
  window.addEventListener("blur", up);  // another window took the mouse: nothing stays held
}

// A hand on a part, until it lets go
function handle(e, key, part) {
  const place = $("canvas").querySelector(`[data-node="${key}"] > g`).getScreenCTM().inverse();
  const onDrawing = (ev) => new DOMPoint(ev.clientX, ev.clientY).matrixTransform(place);
  const hand = handOn(part, onDrawing(e));
  if (hand) follow(e, (ev) => { if (hand.move) hand.move(onDrawing(ev)); }, () => { if (hand.up) hand.up(); });
}

function startMove(e, key) {
  e.stopPropagation();
  $("canvas").focus();
  closePicker();
  const part = isPart(key) ? partById(key.slice(5)) : null;
  // During a run, a press on the drawn button is a press on the button: no settings open.
  // Its name still opens them
  if (runActive && part && HANDS.has(part.type) && e.currentTarget.classList.contains("grab")) {
    if (e.button === 0) handle(e, key, part);
    return;
  }
  const adding = multi(e);
  // The parts are on them: from there, a frame
  if (adding && !part) { startFrame(e, key); return; }
  let click = null;
  if (isChosen(key)) {
    if (adding) click = () => choose(toggled(key)); else if (selected.kind === "group") click = () => choose([key]);
  } else { choose(adding ? toggled(key) : [key]); showForm(); }
  draw();
  if (runActive) return;
  const keys = chosen();
  const from = svgPoint(e);
  const move = mover(keys, key);
  let moved = false;
  follow(e, (ev) => {
    const now = svgPoint(ev);
    if (!move(now.x - from.x, now.y - from.y)) return;
    moved = true;
    busy(true);
    draw();
  }, () => {
    busy(false);
    if (moved) placed(keys); else if (click) { click(); draw(); showForm(); }
  });
}

// Which pins light up while a wire is pulled
function fits(a, b) {
  const signal = (c) => c.kind === "gpio" || c.kind === "partbus";
  if (a.owner && a.owner === b.owner) return false;
  if (a.kind === "hole") return b.kind !== "power";
  if (a.kind === "out") return feedable(b) && !misfit(b, a);
  if (signal(a)) return b.kind === "board" || (b.kind === "out" && !misfit(a, b));
  if (a.kind === "board") return signal(b);
  return a.kind === "rail" ? b.kind === "power" : b.kind === "power" || b.kind === "rail";
}

const fingers = new Map();  // two fingers zoom, one moves the plan

function startPan(e) {
  if (e.button !== 0) return;
  if (multi(e) && !pulling) { startFrame(e); return; }
  $("canvas").focus({ preventScroll: true });
  closePicker();
  fingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
  if (fingers.size === 1 && selected) { selected = null; showForm(); draw(); }
  const id = e.pointerId;
  const move = (ev) => {
    if (ev.pointerId !== id) return;
    const v = layout.view;
    const was = fingers.get(id);
    const other = [...fingers.entries()].find(([k]) => k !== id);
    v.auto = false;
    fingers.set(id, { x: ev.clientX, y: ev.clientY });
    if (other) {
      const o = other[1];
      const far = (p) => Math.hypot(p.x - o.x, p.y - o.y) || 1;
      zoomBy(far(ev.clientX === undefined ? was : { x: ev.clientX, y: ev.clientY }) / far(was), { clientX: (ev.clientX + o.x) / 2, clientY: (ev.clientY + o.y) / 2 });
      return;
    }
    v.x -= (ev.clientX - was.x) / v.zoom;
    v.y -= (ev.clientY - was.y) / v.zoom;
    applyView();
  };
  const up = (ev) => {
    if (ev.pointerId !== id) return;
    fingers.delete(id);
    for (const [name, fn] of [["pointermove", move], ["pointerup", up], ["pointercancel", up]]) window.removeEventListener(name, fn);
  };
  for (const [name, fn] of [["pointermove", move], ["pointerup", up], ["pointercancel", up]]) window.addEventListener(name, fn);
}

function zoomBy(factor, at = null) {
  const v = layout.view;
  const r = $("canvas").getBoundingClientRect();
  const e = at || { clientX: r.left + r.width / 2, clientY: r.top + r.height / 2 };
  const before = svgPoint(e);
  v.zoom = Math.min(5, Math.max(.3, v.zoom * factor));
  const after = svgPoint(e);
  v.x += before.x - after.x;
  v.y += before.y - after.y;
  v.auto = false;
  applyView();
}

// --- The + button: the parts, by group ---------------------------------------------------

let groupShown = "lumiere";

const plainText = (s) => s.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");

function openPicker() {
  if (locked()) return;
  $("picker").hidden = false;
  $("add").setAttribute("aria-expanded", "true");
  $("add").title = T("Fermer");
  $("filter").value = "";
  selected = null;
  showForm();
  fillPicker();
  $("filter").focus();
}

function closePicker() {
  $("picker").hidden = true;
  $("add").setAttribute("aria-expanded", "false");
  $("add").title = T("Ajouter un composant");
}

function fillGroups() {
  const names = [...Object.keys(cat.parts), ...Object.keys(TOOLS)];
  $("filter").placeholder = T`Chercher parmi ${names.length} composants : écran, relais, mouvement…`;
  $("groups").replaceChildren(...Object.entries(cat.words.groups).map(([id, title]) => {
    const n = names.filter((t) => named(t).group === id).length;
    const b = make("button", { type: "button", data: { group: id } }, title, make("span", {}, String(n)));
    b.addEventListener("click", () => { groupShown = id; $("filter").value = ""; fillPicker(); });
    return b;
  }));
}

function fillPicker() {
  const words = plainText($("filter").value.trim()).split(/\s+/).filter(Boolean);
  const list = [...Object.keys(cat.words.parts).filter((name) => cat.parts[name]), ...Object.keys(TOOLS)].filter((name) => {
    const n = named(name);
    if (!words.length) return n.group === groupShown;
    const all = plainText(`${name} ${n.name} ${n.text} ${n.words} ${cat.words.groups[n.group]} ${(cat.parts[name] || {}).description || ""}`);
    return words.every((w) => all.includes(w));
  });
  for (const b of $("groups").children) b.classList.toggle("on", !words.length && b.dataset.group === groupShown);
  const cards = list.map((name) => {
    const n = named(name);
    const image = make("img", { src: name === "led" ? "/art/led-red.svg" : `/art/${name}.svg`, alt: "" });
    const b = make("button", { type: "button", class: "type", draggable: true, title: (cat.parts[name] || {}).bus ? T`Sur un bus ${cat.parts[name].bus.toUpperCase()}` : "", data: { type: name } },
      image, make("strong", {}, n.name), make("small", {}, n.text));
    b.addEventListener("click", () => addPart(name));
    b.addEventListener("dragstart", (e) => {
      e.dataTransfer.setData("text/x-domiot-part", name);
      e.dataTransfer.setDragImage(image, 60, 50);
      // Out of the way, so that the part can go anywhere
      setTimeout(() => $("picker").classList.add("dragging"), 0);
    });
    b.addEventListener("dragend", () => $("picker").classList.remove("dragging"));
    return b;
  });
  if (!cards.length) cards.push(make("p", { class: "muted" }, T("Aucun composant ne correspond.")));
  $("types").replaceChildren(...cards);
  $("types").scrollTop = 0;
}

function fillBoards() {
  const option = ([id, b]) => make("option", { value: id }, `${b.name}${b.emulated ? "" : b.real_only ? T(" (sans simulation)") : T(" (pas encore simulée)")}`);
  const known = Object.entries(cat.boards).sort((x, y) => x[1].name.localeCompare(y[1].name));
  const groups = Object.entries({ esp32: "ESP32", esp32s3: "ESP32-S3", esp32c3: "ESP32-C3", esp32c6: "ESP32-C6", atmega328p: "Arduino (ATmega328P)", atmega2560: "Arduino (ATmega2560)", rp2040: "Raspberry Pi (RP2040)", esp8266: "ESP8266" })
    .map(([chip, name]) => make("optgroup", { label: name }, ...known.filter(([, b]) => b.chip === chip).map(option)));
  if (!cat.boards[project.board]) groups.unshift(option([project.board, { name: project.board, emulated: false }]));
  $("board").replaceChildren(...groups);
  $("board").value = project.board;
}

// --- The selection's settings -------------------------------------------------------------

function field(form, labelText, input, help = "", cls = "") {
  const l = make("label", { class: cls, title: help }, make("span", {}, labelText));
  if (cls.includes("check")) l.prepend(input); else l.append(input);
  form.append(l);
  return input;
}

const said = (v) => cat.words.values[v] || String(v);
const isAddress = (spec) => spec.type === "integer" && spec.maximum === 127;
const hex = (v) => (typeof v === "number" ? `0x${v.toString(16)}` : String(v));

function inputFor(spec, value) {
  if (spec.enum) {
    const options = spec.required ? spec.enum : ["", ...spec.enum];
    const s = make("select", {}, ...options.map((v) => make("option", { value: String(v) },
      v === "" ? (spec.default !== undefined ? T`${said(spec.default)} (par défaut)` : T("par défaut")) : said(v))));
    s.value = value === undefined ? "" : String(value);
    return s;
  }
  if (spec.type === "boolean") return make("input", { type: "checkbox", checked: value === true });
  if (spec.type === "object") {
    const lines = value && typeof value === "object" ? Object.entries(value).map(([k, v]) => `${k}: ${v}`) : [];
    return make("textarea", { rows: Math.max(2, lines.length + 1), value: lines.join("\n") });
  }
  const i = make("input", { value: value === undefined ? "" : isAddress(spec) ? hex(value) : String(value) });
  const usual = spec.default === undefined ? "" : isAddress(spec) ? hex(spec.default) : String(spec.default);
  i.placeholder = spec.required ? (spec.unit ? T`à remplir, en ${spec.unit}` : T("à remplir")) : usual || (spec.unit ? T`en ${spec.unit}` : "");
  return i;
}

function readValue(spec, input) {
  if (spec.type === "boolean") return input.checked ? true : undefined;
  const raw = input.value.trim();
  if (raw === "") return undefined;
  if (spec.enum) {
    const hit = spec.enum.find((v) => String(v) === raw);
    return hit === undefined ? raw : hit;
  }
  if (spec.type === "object") {
    return Object.fromEntries(raw.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
      const at = l.indexOf(":");
      return at < 0 ? [l, ""] : [l.slice(0, at).trim(), l.slice(at + 1).trim()];
    }));
  }
  if (spec.type === "integer") {
    const n = /^0x[0-9a-f]+$/i.test(raw) ? parseInt(raw, 16) : /^-?\d+$/.test(raw) ? parseInt(raw, 10) : NaN;
    return Number.isNaN(n) ? raw : n;
  }
  if (spec.type === "number") {
    const n = Number(raw.replace(",", "."));
    return Number.isNaN(n) ? raw : n;
  }
  const number = raw.replace(/^(-?\d+),(\d+)/, "$1.$2");  // 3,3 V is 3.3 V
  if (spec.unit && /^-?\d+(\.\d+)?$/.test(number)) return `${number} ${spec.unit}`;  // 330 -> 330 ohm
  return spec.unit ? number : raw;
}

function fact(form, name, value) {
  form.append(make("div", { class: "fact" }, make("span", {}, name), make("span", {}, value)));
}

function showForm() {
  fillForm();
  placeForm();
}

// The settings open at the bottom right, or in the corner where they hide the least of what is
// selected: a cable has to be whole to be arranged, a third of a part may be hidden
function placeForm() {
  const box = $("inspector");
  box.classList.remove("left", "high");
  if (!selected || box.hidden) return;
  const v = layout.view;
  const sheet = $("sheet").getBoundingClientRect();
  const onScreen = ([x1, y1], [x2, y2]) => [sheet.left + (Math.min(x1, x2) - v.x) * v.zoom, sheet.top + (Math.min(y1, y2) - v.y) * v.zoom,
    sheet.left + (Math.max(x1, x2) - v.x) * v.zoom, sheet.top + (Math.max(y1, y2) - v.y) * v.zoom];
  const cable = selected.kind === "wire" ? drawn.get(selected.wire.key) : null;
  const pieces = cable ? cable.points.slice(1).map((p, i) => onScreen(cable.points[i], p)) : chosen().map((key) => {
    const n = layout.nodes[key];
    return onScreen([n.x, n.y - 22], [n.x + sizeOf(key).w, n.y + sizeOf(key).h]);
  });
  const hidden = () => {
    const r = box.getBoundingClientRect();
    return pieces.reduce((sum, [x1, y1, x2, y2]) => {
      const w = Math.min(x2, r.right) - Math.max(x1, r.left), h = Math.min(y2, r.bottom) - Math.max(y1, r.top);
      return w < 0 || h < 0 ? sum : sum + (w + 1) * (h + 1);
    }, 0);
  };
  const enough = cable ? 0 : pieces.reduce((sum, [x1, y1, x2, y2]) => sum + (x2 - x1 + 1) * (y2 - y1 + 1), 0) / 3;
  let best = null;
  for (const [left, high] of [[false, false], [true, false], [false, true], [true, true]]) {
    box.classList.toggle("left", left);
    box.classList.toggle("high", high);
    const area = hidden();
    if (!best || area < best.area) best = { area, left, high };
    if (area <= enough) return;
  }
  box.classList.toggle("left", best.left);
  box.classList.toggle("high", best.high);
}

function fillForm() {
  const form = $("form");
  form.replaceChildren();
  sliders = sliders.filter((s) => s.box !== form);
  if (project) dropMissing();
  const part = selected && selected.kind === "part" ? partById(selected.id) : null;
  $("inspector").hidden = !selected;
  $("turn").hidden = !part || runActive;
  $("copy").hidden = !chosen().some(isPart) || runActive;
  $("remove").hidden = !selected || selected.kind === "board" || runActive || (selected.kind === "wire" && selected.wire.kind === "supply");
  if (!selected) return;
  if (selected.kind === "board") return boardForm(form);
  if (selected.kind === "breadboard") {
    $("form-title").textContent = TOOLS.breadboard.name;
    $("form-kind").textContent = TOOLS.breadboard.text;
    form.append(make("p", { class: "wide" }, T("Pose un composant dessus : ses pattes entrent dans les trous. Tire un fil d'un trou à un autre trou ou à une broche de la carte.")),
      make("p", { class: "wide muted" }, T("Les cinq trous d'une demi-colonne sont reliés entre eux. Les lignes + et − le sont sur toute la longueur ; elles partent du 3V3 et du GND de la carte.")));
    return;
  }
  if (selected.kind === "wire") return cableForm(form);
  if (selected.kind === "group") return groupForm(form);
  const t = type(part);
  $("form-title").textContent = part.id;
  $("form-kind").textContent = `${named(part.type).name}, ${named(part.type).text.replace(/^\p{Lu}(?=\p{Ll}|[ '])/u, (c) => c.toLowerCase())}`;
  if (runActive) return liveForm(form, part, t);
  const quantities = t ? worldOf([part]) : [];
  if (quantities.length) addSliders(form, quantities);
  const name = field(form, T("Nom"), make("input", { value: part.id, spellcheck: false, data: { param: "id" } }));
  name.addEventListener("change", () => {
    if (!locked() && renamePart(part, name.value.trim())) { fail(""); changed(); showForm(); } else name.value = part.id;
  });
  if (typeof part.pin === "string" && !Object.keys((t && t.params) || {}).length) fact(form, T("Broche"), part.pin);
  for (const [key, spec] of Object.entries((t && t.params) || {})) {
    const [title, help] = cat.words.params[key] || [key, spec.description || ""];
    const cls = spec.type === "boolean" ? "check" : spec.type === "object" ? "wide" : "";
    const input = field(form, title, inputFor(spec, part[key]), help, cls);
    input.dataset.param = key;
    input.addEventListener("change", () => {
      if (locked()) { showForm(); return; }
      const v = readValue(spec, input);
      if (v === undefined) delete part[key]; else part[key] = v;
      if (!spec.enum && spec.type !== "boolean" && spec.type !== "object" && v !== undefined) input.value = isAddress(spec) ? hex(v) : String(v);
      changed();
    });
  }
  if (part.bus in buses()) busFields(form, part.bus);
  const known = new Set(["id", "type", "pin", "pins", "through", "bus", ...(t ? Object.keys(t.params) : [])]);
  const others = Object.keys(part).filter((k) => !known.has(k));
  if (others.length) form.append(make("p", { class: "muted wide" }, T`Gardé tel quel dans domiot.yaml : ${others.join(", ")}.`));
  if (t) guideOf(form, part, t.guide);
}

// What the part is for, how to wire it, and its example for a C++ program
function guideOf(form, part, guide) {
  if (!guide.use) return;
  const box = make("section", { class: "wide guide" },
    make("h3", {}, T("À quoi ça sert")), make("p", {}, guide.use),
    make("h3", {}, T("Pour le brancher")), make("p", {}, guide.wiring));
  if (guide.code && isSketch(firmwareFile()) && libraries()) {
    const b = make("button", { type: "button", id: "insert-code" }, T("Insérer le code"));
    b.addEventListener("click", () => insertCode(part));
    box.append(make("div", { class: "bar" }, b, make("span", { class: "muted" }, T("Un exemple prêt à lancer, dans ton main.cpp."))));
  }
  form.append(box);
}

const isSketch = (path) => /\.(cpp|ino)$/.test(path || "");

// The example goes in the program as if it had been typed: Ctrl+Z takes it back
async function insertCode(part) {
  if (locked()) return;
  const sketch = firmwareFile(), ini = libraries();
  try {
    await readFile(ini, false);
    await readFile(sketch);
    const before = { [sketch]: buffers.get(sketch).text, [ini]: buffers.get(ini).text };
    const r = await call("insert_example", { project, part: part.id, sketch: before[sketch], ini: before[ini] });
    if (buffers.get(sketch).text !== before[sketch] || buffers.get(ini).text !== before[ini]) return;  // typed meanwhile
    buffers.get(sketch).text = r.sketch;
    buffers.get(ini).text = r.ini;
    if (r.ini !== before[ini]) { code.open(ini, before[ini]); code.open(ini, r.ini); }  // Ctrl+Z works there too
    openFile = sketch;
    showFile();
    showState();
    const at = r.sketch.split("\n").findIndex((line) => line.startsWith(`// ${part.id} : `));
    code.goTo(at < 0 ? 1 : at + 1);
    showSide("code");
    fail("");
    setNote(r.ini === before[ini] ? T`Code de ${part.id} ajouté.` : T`Code de ${part.id} ajouté, avec sa bibliothèque dans platformio.ini.`);
  } catch (e) { fail(fr(e.message)); }
}

function busFields(form, id) {
  const bus = buses()[id];
  const i2c = bus.type === "i2c";
  const spec = { unit: i2c ? "kHz" : "MHz", default: i2c ? "100 kHz" : "10 MHz" };
  const with_ = project.parts.filter((p) => p.bus === id).map((p) => p.id);
  const f = field(form, T`Vitesse du bus ${bus.type.toUpperCase()}`, inputFor(spec, bus.frequency), T`Le bus ${id}, partagé par : ${with_.join(", ") || T("aucun composant")}`);
  f.dataset.bus = id;
  f.addEventListener("change", () => {
    if (locked()) { showForm(); return; }
    const v = readValue(spec, f);
    if (v === undefined) delete bus.frequency; else bus.frequency = v;
    changed();
  });
}

function boardForm(form) {
  const b = board();
  $("form-title").textContent = b ? b.name : project.board;
  $("form-kind").textContent = b ? T`Carte ${b.chip.toUpperCase()}${b.emulated ? "" : b.real_only ? T(", envoi sur la carte seulement") : T(", pas encore simulée")}` : T("Carte inconnue");
  const wiresOn = field(form, T("Montrer les fils d'alimentation"), make("input", { type: "checkbox", checked: layout.supply !== false }),
    T("Les fils 3V3, 5V et GND des composants, posés automatiquement"), "check wide");
  wiresOn.addEventListener("change", () => {
    if (wiresOn.checked) delete layout.supply; else layout.supply = false;
    dirty = true;
    showState();
    draw();
  });
  if (!runActive) for (const id of Object.keys(buses())) busFields(form, id);
}

// --- Problems -----------------------------------------------------------------------------

function ownerOf(issue) {
  const m = /^parts\[(\d+)\]/.exec(issue.where || "");
  return issue.file === YAML && m && project.parts[+m[1]] ? project.parts[+m[1]].id : null;
}

function issueOwners() {
  return new Set(issues.filter((i) => i.severity === "error").map(ownerOf).filter(Boolean));
}

let buildErrors = [];      // the compiler's, until the next run

// An issue's file as the project's list has it: a check only gives its name
const pathOf = (issue) => (files.find((f) => f.path === issue.file) || files.find((f) => f.path.endsWith(`/${issue.file}`)) || {}).path;

function showIssues(list) {
  const checked = (list || []).filter((i) => !i.build);
  issues = [...buildErrors, ...checked].sort((a, b) => (b.severity === "error") - (a.severity === "error"));
  const byFile = new Map();
  for (const i of issues) {
    const path = i.line && pathOf(i);
    if (path) byFile.set(path, [...(byFile.get(path) || []), { ...i, message: fr(i.message) }]);
  }
  code.marks(byFile);
  const errors = issues.filter((i) => i.severity === "error").length;
  const warnings = issues.length - errors;
  const count = (n, word) => `${n} ${word}${n > 1 ? "s" : ""}`;
  $("count").textContent = String(issues.length);
  $("problems").textContent = [errors && count(errors, T("erreur")), warnings && count(warnings, T("remarque"))].filter(Boolean).join(", ") || T("Aucune erreur");
  $("problems").className = `link ${errors ? "error" : warnings ? "warning" : "ok"}`;
  $("issues").replaceChildren(...issues.map((i) => {
    const id = ownerOf(i);
    const param = /^parts\[\d+\]\.(\w+)/.exec(i.where || "");
    const setting = param && cat.words.params[param[1]] ? `, ${cat.words.params[param[1]][0].toLowerCase()}` : "";
    const b = make("button", { type: "button" }, make("b", {}, T`${id ? id + setting : [i.file, i.build ? T`ligne ${i.line}` : i.where].filter(Boolean).join(", ")} : `), fr(i.message));
    b.addEventListener("click", () => {
      if (id) { selected = { kind: "part", id }; showForm(); draw(); reveal(`part:${id}`); } else showProblem(i);
    });
    return make("li", { class: i.severity }, b);
  }), ...(issues.length ? [] : [make("li", { class: "muted" }, T("Rien à corriger."))]));
  $("run").disabled = !canRun();
  draw();
}

// The problem's line, in its file
function showProblem(issue) {
  const path = pathOf(issue);
  if (!path) return;
  showSide("code");
  readFile(path).then(() => { if (issue.line) code.goTo(issue.line, issue.col); });
}

// Text that comes in quickly (the program's prints, the build): written once per frame
const LINES = 2000;
const coming = new Map();  // id -> the lines to show

function print(id, lines) {
  if (!coming.size) requestAnimationFrame(printed);
  const all = coming.get(id) || [];
  all.push(...lines.map((l) => l.replace(/\u001b\[[\d;]*m/g, "")));  // ESPHome's colours
  coming.set(id, all.slice(-LINES));
}

function printed() {
  for (const [id, lines] of coming) {
    const pre = $(id);
    const bottom = pre.hidden || pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 24;
    for (const l of lines) pre.append(`${l}\n`);
    while (pre.childNodes.length > LINES) pre.firstChild.remove();
    if (bottom) pre.scrollTop = pre.scrollHeight;
  }
  coming.clear();
}

function showLog(which) {
  for (const id of ["events", "serial", "build", "ha", "issues"]) $(id).hidden = id !== which;
  for (const b of document.querySelectorAll("[data-log]")) b.classList.toggle("on", b.dataset.log === which);
  const list = $(which);
  if (which !== "issues") list.scrollTop = list.scrollHeight;
}

function openPanel(which = null) {
  if ($("panel").hidden) { $("panel").hidden = false; }
  if (which) showLog(which);
}

// --- Running: the run's state on the drawing --------------------------------------------

let speed = localStorage.getItem("domiot-speed") || "1";
let stopping = false;
let ended = false;         // the scenario is over, the run waits

function canRun() { return !!project && !broken && !runActive && !starting; }
let starting = false;
let scenarioFree = true;

function fillScenarios(names) {
  const sel = $("scenario");
  const was = sel.value;
  const known = sel.options.length > 0;
  sel.replaceChildren(...names.map((n) => make("option", { value: n }, n)), make("option", { value: "" }, T("Sans scénario")));
  if (names.includes(was) || (known && was === "" && !scenarioFree)) sel.value = was;
  scenarioFree = !names.length;  // no choice: a first scenario will be chosen by itself
  sel.hidden = !names.length || runActive;
  $("run").disabled = !canRun();
}

let noteTimer = null;

function setNote(text, kind = "") {
  clearTimeout(noteTimer);
  if (kind === "brief") noteTimer = setTimeout(() => setNote(""), 4000); const n = $("run-note"); n.textContent = text; n.className = kind; n.hidden = !text; n.setAttribute("aria-live", kind === "building" ? "off" : "polite");
}

async function startRun() {
  if (!canRun()) return;
  if ((cat.boards[project.board] || {}).real_only) {
    setNote(T("Cette carte ne se simule pas : branche-la en USB et clique sur « Envoyer sur ma carte »."), "lost");
    return;
  }
  closePicker();
  starting = true;
  buildErrors = [];
  showIssues(issues);
  $("run").disabled = true;
  try {
    if (!await save()) return;
    if (issues.some((i) => i.severity === "error")) { openPanel("issues"); fail(T("Corrige d'abord les erreurs de la liste des problèmes.")); return; }
    watchBuild("run");
    await call("run_start", { project, header, layout, ...base(YAML), scenario: $("scenario").value });
    setRunning(true);
  } catch (e) {
    watchBuild("");
    setNote("");
    saveFailed(e, startRun);
  } finally {
    starting = false;
    $("run").disabled = !canRun();
  }
}

function setRunning(on) {
  if (on) {
    letGo();
    setPicking(false);
    if (selected && selected.kind === "group") selected = null;
  }
  $("pick").hidden = on;
  if (on && !runActive) {
    for (const id of ["events", "ha", "serial", "build"]) $(id).replaceChildren();
    coming.clear(); 
    $("run-time").textContent = "–";
    runState("starting");
  }
  runActive = on;
  ended = false;
  if (!on) { live = null; clearTimeout(stateTimer); }
  for (const id of ["run", "add", "send"]) $(id).hidden = on;
  for (const id of ["run-stop", "run-live"]) $(id).hidden = !on;
  $("run").disabled = !canRun();
  $("scenario").hidden = on || $("scenario").options.length < 2;
  if (on) { closePicker(); openPanel("build"); }
  $("act").hidden = !on;
  if (on) fillAct(); else { sliders = sliders.filter((s) => s.box !== $("sliders")); runState(""); }
  showForm();
  showState();
  draw();
}

function runState(what) {
  $("run-state").dataset.state = what;
  $("run-state").textContent = { starting: T("démarrage…"), paused: T("en pause"), end: T("fin du scénario") }[what] || "";
  $("run-play").hidden = !["paused", "end"].includes(what);
  $("run-pause").hidden = what !== "running";
  for (const b of document.querySelectorAll("[data-action]")) b.disabled = what === "starting";
  $("run-play").title = what === "end" ? T("Voir le bilan") : T("Reprendre");
}

function runCall(cmd, args = {}) {
  const id = `r${++runIds}`;
  return new Promise((resolve, reject) => {
    runWaiting.set(id, { resolve, reject });
    call("run_cmd", { run: { id, cmd, ...args } }).catch((e) => { runWaiting.delete(id); reject(e); fail(e.message); });
  });
}

const quietly = (cmd, args) => runCall(cmd, args).catch(() => {});
// While the firmware is built, no run listens yet: it takes neither actions nor values
const isStarting = () => runActive && $("run-state").dataset.state === "starting";
const trigger = (action) => { if (runActive && !isStarting()) quietly("trigger", { action }); };

function refresh() {
  if (stateTimer) return;
  stateTimer = setTimeout(() => { stateTimer = null; if (runActive) runCall("state").then((r) => showLive(r.state), () => {}); }, 120);
}

function setSpeed() { return quietly("speed", { x: speed === "max" ? null : Number(speed) }); }

// The run is ready: the sensors as they were set, the speed, then it plays
async function runStarted() {
  buildDone();
  program = "ready";
  watchBuild("");
  setNote("");
  // A program's own prints first; ESPHome's log is long, the journal says more
  openPanel((project.firmware || {}).esphome ? "events" : "serial");
  for (const [quantity, value] of Object.entries(layout.world || {})) await quietly("set", { quantity, value });
  await setSpeed();
  await quietly("resume");
  runState("running");
  refresh();
}

function stopRun() {
  // At the end of the scenario, resuming ends the run with its checks
  if (ended) { quietly("resume"); return; }
  stopping = true;
  watchBuild("");
  setNote(T("La simulation s'arrête…"));
  call("run_stop").catch((e) => fail(e.message));
}

function pushed(msg) {
  switch (msg.msg) {
    case "visit_ending":
      fail(T`Ta visite se termine dans ${msg.minutes} min : télécharge ton projet pour le garder.`,
        project ? [[T("Télécharger mon projet"), keep]] : []);
      return;
    case "account_saved": accountSaved(msg); return;
    case "visit_over": visitOver(); return;
    case "system_line":
      if (sys && msg.system === sys.system) appendOut(msg.line + "\n");
      return;
    case "system_exit":
      if (sys && msg.system === sys.system) {
        appendOut(msg.code === 0 ? T("\n(simulation terminée, tout est bon)\n") : T`\n(simulation terminée, code ${msg.code})\n`);
        setSystemRunning(false);
      }
      return;
    case "run_starting":
      if (!project) return;
      if (!runActive) setRunning(true);  // started from another page on this project
      if (watching !== "run") watchBuild("run");
      return;
    case "run_output":
      if (project) { print("build", msg.lines); if (watching === "run") buildLines(msg.lines); }
      return;
    case "send_line": case "send_exit": if (project) sendPushed(msg); return;
    case "ahead_start":
      if (!project || runActive || starting || watching) return;
      program = "";
      watchBuild("ahead");
      return;
    case "ahead_line":
      if (project && (watching === "ahead" || watching === "run")) buildLines(msg.lines);
      return;
    case "ahead_exit":
      if (!project) return;
      program = msg.code === 0 ? "ready" : msg.errors.length ? "bad" : "";
      if (watching === "ahead") { if (msg.code === 0) buildDone(); watchBuild(""); }
      showProgram();
      if (runActive || starting) return;
      // The mistakes on their lines, without opening anything: the person is writing
      buildErrors = msg.errors.map((e) => ({ ...e, severity: "error", build: true }));
      showIssues(issues);
      return;
    case "prepare_line":
      if (watching === "tools") buildLines([msg.line]);
      return;
    case "prepare_exit":
      showTools(msg.tools);
      if (msg.code !== 0) {
        const why = (/^(Cannot (prepare|install):|The emulator is installed but)[^]*/m.exec(msg.tail) || [""])[0];
        fail(why ? fr(why) : T`L'installation des outils a échoué :\n${msg.tail.split("\n").slice(-6).join("\n")}`);
      }
      return;
    case "run_started":
      if (project) runStarted();
      return;
    case "run_exit": {
      if (!project) return;
      const failed = [...$("events").querySelectorAll(".check.bad")].length;
      watchBuild("");
      setRunning(false);
      if (msg.errors && msg.errors.length && !stopping) { stopping = false; buildFailed(msg.errors); return; }
      if (stopping) setNote(T("Simulation arrêtée."), "brief");
      else if (msg.code === 0) setNote($("events").querySelector(".check") ? T("Simulation terminée : toutes les vérifications du scénario sont bonnes.") : T("Simulation terminée."), "passed");
      else if (failed) setNote(failed > 1
        ? T`Simulation terminée : ${failed} vérifications ont échoué. Le détail est dans le journal.`
        : T("Simulation terminée : une vérification a échoué. Le détail est dans le journal."), "lost");
      else setNote(T("La simulation s'est arrêtée sur une erreur."), "lost");
      if (msg.code !== 0 && msg.tail && !stopping && !failed) {
        const why = msg.tail.split("\n").find((l) => l.startsWith("Cannot start:"));
        fail(why ? fr(why) : msg.tail.split("\n").slice(-6).join("\n"));
      }
      stopping = false;
      return;
    }
    case "run": if (project) runMessage(msg.data);
  }
}

// The compiler refused the program: its errors, on their lines
function buildFailed(errors) {
  buildErrors = errors.map((e) => ({ ...e, severity: "error", build: true }));
  showIssues(issues);
  openPanel("issues");
  program = "bad";
  showProgram();
  setNote(errors.length > 1
    ? T`Le programme ne compile pas : ${errors.length} erreurs à corriger.` : T("Le programme ne compile pas : une erreur à corriger."), "lost");
  showProblem(buildErrors[0]);
}

function runMessage(m) {
  if (m.msg === "reply") {
    const w = runWaiting.get(m.id);
    if (m.id === "state" && m.ok) { showLive(m.state); return; }
    if (!w) { if (!m.ok) fail(fr(m.error)); return; }
    runWaiting.delete(m.id);
    m.ok ? w.resolve(m) : w.reject(new Error(fr(m.error)));
    if (!m.ok) fail(fr(m.error));
    return;
  }
  if (m.msg === "event") {
    if (m.event.kind === "firmware") print("serial", [m.event.line ?? ""]);
    logEvent(m.event);
    refresh();
    return;
  }
  if (m.msg === "output" || m.msg === "display") { refresh(); return; }
  if (m.msg === "paused" || m.msg === "resumed") {
    ended = m.msg === "paused" && !!m.at_end;
    if ($("run-state").dataset.state !== "starting" || ended) runState(m.msg === "resumed" ? "running" : ended ? "end" : "paused");
    if (ended) setNote(T("Le scénario est fini. Appuie sur ▶ pour voir le bilan.")); else if (m.msg === "resumed") setNote("");
    refresh();
  }
}

// "day 2 06:00:04.250" -> "Jour 2, 06:00:04"
function clock(label, short = false) {
  const m = /^day (\d+) (\d\d:\d\d:\d\d)(?:\.(\d))?/.exec(label || "");
  if (!m) return label || "";
  return short ? `${LANG === "fr" ? "J" : "D"}${m[1]} ${m[2]}${LANG === "fr" ? "," : "."}${m[3] || 0}` : `${m[1] === "1" ? "" : T`Jour ${m[1]}, `}${m[2]}`;
}

// What a part's text says, in the page's language: "on", "turned left 20 %", "played 1.5 s"
function spoken(text) {
  const words = cat.words.texts;
  if (LANG !== "fr") return String(text);
  if (text in words) return words[text];
  return String(text)
    .replace(/^off, (\S+) mL given$/, "éteint, $1 mL donnés").replace(/^([\dq, ]+) on$/, "$1 en marche")
    .replace(/^(nobody|moving|still)\b/, (w) => words[w]).replace(/^finger unknown \(unknown\)/, "doigt inconnu").replace(/^finger /, "doigt ").replace(/^no finger, /, "aucun doigt, ").replace(/ known$/, " connus")
    .replace(/^stopped at /, "arrêté à ")
    .replace(/\b([AB]) (forward|reverse|stopped)\b/g, (_, motor, way) => `${motor} ${words[way]}`)
    .replace(/^(\d+) of (\d+) lit, /, "$1 sur $2 allumées, ").replace(/^(\d+) of (\d+) lit$/, "$1 sur $2 allumées")
    .replace(/^no finger$/, "aucun doigt").replace(/ and others$/, " et autres")
    .replace(/^(forward|backward|reverse)\b/, (w) => words[w] || w).replace(/^card /, "badge ").replace(/^no card$/, "pas de badge")
    .replace(/^playing track (\d+), volume (\d+)/, "joue le titre $1, volume $2").replace(/^played (\S+) s/, "a joué $1 s")
    .replace(/^fix /, "position ").replace(/ deg$/, "°").replace(/ turns$/, " tours").replace(/^blank$/, "écran vide");
}

const did = (action) => (cat.words.actions[action] || cat.words.actions[String(action).split("_")[0]] || [action, action])[1]
  + (cat.words.actions[action] || !String(action).includes("_") ? "" : ` ${String(action).split("_").slice(1).join("_")}`);

// An event of the run: who, what, and its colour
function told(e) {
  switch (e.kind) {
    case "wake": return [T("carte"), e.cause === "timer" ? T("se réveille à l'heure prévue") : T`se réveille par ${[].concat(e.pins || []).map((p) => (typeof p === "number" ? `GPIO${p}` : p)).join(", ") || T("une broche")}`];
    case "chip": case "sleep": return [T("carte"), T("s'endort")];
    case "scenario": { const [who, what] = String(e.action || "").split("."); return [who, did(what)]; }
    case "world": { const w = cat.words.world[e.quantity]; return w ? [w[0], e.value === null ? T("selon le scénario") : worldText(e.quantity, e.value)] : null; }
    case "output": return [e.part, spoken(e.shows ?? "")];
    case "mqtt": return ["MQTT", T`${e.topic} : ${e.payload}`];
    case "ha": return ["Notification", [e.title, e.message].filter(Boolean).join(" : ")];
    // The serial monitor has them all; the journal, those meant for domIOT
    case "firmware": return String(e.line).startsWith("[domiot]") ? [T("programme"), e.line] : null;
    case "stall": return [T("carte"), T`ne répond plus : ${e.why || ""}`, "bad"];
    case "check": {
      const word = { ok: T("réussie"), failed: T("échouée"), later: T("pas encore vérifiable"), none: T("non vérifiée") }[e.status] || e.status;
      return [T("Vérification"), T`${word} : ${e.check}${e.detail ? ` (${fr(e.detail)})` : ""}`, e.status === "ok" ? "good" : e.status === "failed" ? "bad" : ""];
    }
  }
  return null;
}

function logEvent(e) {
  if (e.time) $("run-time").textContent = clock(e.time);
  const line = told(e);
  if (!line) return;
  const [who, what, cls = ""] = line;
  for (const id of ["mqtt", "ha"].includes(e.kind) ? ["events", "ha"] : ["events"]) {
    const ul = $(id);
    const bottom = ul.hidden || ul.scrollTop + ul.clientHeight >= ul.scrollHeight - 24;
    ul.append(make("li", { class: `${e.kind} ${cls}`, data: { ref: e.action || "" } },
      make("span", { class: "t" }, clock(e.time, true)), make("b", {}, who), make("span", { class: `what ${cls}` }, String(what))));
    while (ul.children.length > 400) ul.firstChild.remove();
    if (bottom) ul.scrollTop = ul.scrollHeight;
  }
}

function showLive(state) {
  if (!runActive || !state) return;
  live = state;
  ended = !!(state.paused && state.at_end);
  if ($("run-state").dataset.state === "starting" && state.t_ns > 0) runState(state.paused ? "paused" : "running");  // a page reloaded during the run
  $("run-time").textContent = clock(state.time);
  draw();
  syncSliders();
  syncKnobs();
  const now = $("form").querySelector(".now");
  if (now && selected && selected.kind === "part") now.textContent = liveText(selected.id) || "–";
}

// The clock moves between two events too
setInterval(() => { if (runActive && $("run-state").dataset.state === "running") refresh(); }, 500);

function levelOf(id) {
  const p = live && (live.parts || []).find((x) => x.id === id);
  return p ? p.level : null;
}

// A part's actions, with the names domiot.yaml gives them (a badge, a code, a sound)
function actionsOf(part) {
  const t = type(part);
  if (isKnob(part) || part.type === "touch_ft6206") return [];  // a slider; a click on the panel
  const wired = part.pins || {};
  if (part.type === "dip_switch") return Array.from({ length: 8 }, (_, i) => [`flip_${i + 1}`, String(i + 1)]).filter((_, i) => wired[`sw${i + 1}`]);
  if (part.type === "keypad") return keysOf(part).map((key) => [keyAction(key), key]);
  const names = { rc522: "cards", ir_receiver: "codes", rf_receiver: "codes", microphone: "sounds", fingerprint: "fingers" }[part.type];
  return (t ? t.actions : []).flatMap((a) => {
    if (["press", "release"].includes(a) && "sw" in namedRoles(t) && !wired.sw) return [];
    if (t.actions.some((b) => SPRINGS[b] === a)) return [];  // letting go of the other buttons does it
    const text = (cat.words.actions[a] || [a])[0];
    if (!["present", "receive", "say"].includes(a)) return [[a, text]];
    const known = Object.keys(part[names] || {});
    if (part.type === "fingerprint") known.push("unknown");
    return known.map((n) => [`${a}_${n}`, T`${text} : ${n === "unknown" && part.type === "fingerprint" ? T("inconnu") : n}`]);
  });
}

const namedRoles = (t) => Object.fromEntries(t.roles.map((r) => [r.replace("?", ""), true]));

// A potentiometer's slider, during a run
function knobSlider(part) {
  const input = make("input", { type: "range", min: 0, max: 100, step: 1, value: knobAt(part), data: { knob: part.id } });
  input.setAttribute("aria-label", part.id);
  input.disabled = isStarting();
  input.style.setProperty("--at", `${input.value}%`);
  const text = make("b", {}, `${nicely(+input.value, 0)} %`);
  input.addEventListener("input", () => { setKnob(part.id, +input.value); showKnob(input, +input.value); });
  return make("div", { class: "slider" }, make("div", { class: "bar" }, make("span", { class: "muted" }, "Position"), make("span", { class: "grow" }), text), input);
}

function showKnob(input, value) {
  input.style.setProperty("--at", `${value}%`);
  input.previousSibling.lastChild.textContent = `${nicely(value, 0)} %`;
}

function syncKnobs() {
  for (const input of document.querySelectorAll("input[data-knob]")) {
    const part = partById(input.dataset.knob);
    input.disabled = isStarting();
    if (!part || turning.has(part.id) || input.matches(":active")) continue;
    input.value = knobAt(part);
    showKnob(input, +input.value);
  }
}

// A button of the page that acts like the real one: held as long as the mouse or the key is
function holdButton(b, part, action) {
  let letGo = null;
  const down = () => { if (!letGo) letGo = hold(part, action, springOf(action)); };
  const up = () => { if (letGo) letGo(); letGo = null; };
  b.title = T("Reste enfoncé tant que tu le tiens");
  b.addEventListener("pointerdown", (e) => { if (e.button === 0) { b.focus(); down(); follow(e, () => {}, up); } });
  b.addEventListener("keydown", (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); down(); } });
  b.addEventListener("keyup", up);
  b.addEventListener("blur", up);
}

function actionButtons(part) {
  return actionsOf(part).map(([a, text]) => {
    const b = make("button", { type: "button", class: text.length < 3 ? "small" : "", data: { action: `${part.id}.${a}` } }, text);
    b.disabled = isStarting();
    if (springOf(a)) holdButton(b, part, a);
    else b.addEventListener("click", () => { if (a.startsWith("flip_")) flip(part, +a.slice(5)); else trigger(`${part.id}.${a}`); });
    return b;
  });
}

function liveText(id) {
  if (!live) return "";
  const bits = [];
  const p = (live.parts || []).find((x) => x.id === id);
  if (p && p.closed) bits.push(p.closed.length ? T`marche : ${p.closed.join(", ")}` : T("tous sur arrêt"));
  else if (p && p.state && !/^(set|touch)_\d/.test(p.state)) bits.push(did(p.state));
  const out = live.outputs && live.outputs[id];
  if (out && out.shows) bits.push(spoken(out.shows));
  const sensor = live.sensors && live.sensors[id];
  if (sensor) {
    for (const [k, v] of Object.entries(sensor)) {
      const known = cat.words.quantities[k];
      if (known && typeof v === "number") bits.push(`${known[0]}${nicely(v * known[2], 1)} ${known[1]}`);
    }
  }
  if (live.battery && live.battery.part === id) bits.push(`${nicely(live.battery.soc_pct, 1)} %`, `${nicely(live.battery.voltage_v, 2)} V`);
  const text = bits.join(" · ");
  return text.length > 44 ? `${text.slice(0, 43)}…` : text;
}

const nicely = (v, digits) => v.toLocaleString(LOCALE, { maximumFractionDigits: digits });

function liveForm(form, part, t) {
  if (t) addSliders(form, worldOf([part]));
  const line = make("div", { class: "fact wide" }, make("span", {}, T("En ce moment")), make("span", { class: "now" }, liveText(part.id) || "–"));
  form.append(line);
  if (isKnob(part)) form.append(knobSlider(part));
  const acts = actionButtons(part);
  if (acts.length) form.append(make("div", { class: "bar wide actions-row" }, ...acts));
}

// --- Acting on the sensors: sliders for the world, buttons for the contacts ---------------

let sliders = [];          // {box, quantity, input, text, reset}
const sending = new Map(); // quantity -> the value to send next

// The world's quantities some parts measure
function worldOf(parts) {
  const all = new Set();
  for (const p of parts) for (const q of (type(p) || {}).quantities || []) if (q in cat.words.world && !isPower(type(p))) all.add(q);
  return [...all];
}

function worldText(quantity, value) {
  const [, unit, factor, , , , digits] = cat.words.world[quantity];
  return `${nicely(value * factor, digits)} ${unit}`;
}

// A wide range (light, CO2) has more room for its small values
function scaleOf(quantity) {
  const [, , factor, min, max, step] = cat.words.world[quantity];
  const power = max - min >= 4000 ? 3 : 1;
  return {
    toValue: (at) => { const v = min + (max - min) * (at / 1000) ** power; return Math.round(v / step) * step / factor; },
    toPlace: (v) => 1000 * Math.min(1, Math.max(0, (v * factor - min) / (max - min))) ** (1 / power),
  };
}

function addSliders(box, quantities) {
  for (const quantity of quantities) {
    const scale = scaleOf(quantity);
    const name = cat.words.world[quantity][0];
    const input = make("input", { type: "range", min: 0, max: 1000, step: 1, data: { world: quantity } });
    input.setAttribute("aria-label", name);
    const text = make("b", {});
    const reset = make("button", { type: "button", class: "link", title: T("Suivre de nouveau le scénario") }, T("scénario"));
    box.append(make("div", { class: "slider" }, make("div", { class: "bar" }, make("span", { class: "muted" }, name), reset, make("span", { class: "grow" }), text), input));
    input.addEventListener("input", () => setWorld(quantity, scale.toValue(+input.value)));
    reset.addEventListener("click", () => setWorld(quantity, null));
    sliders.push({ box, quantity, input, text, reset, scale });
  }
  syncSliders();
}

function setWorld(quantity, value) {
  if (!runActive) {
    // Before a run: where it starts from
    layout.world = layout.world || {};
    if (value === null) delete layout.world[quantity]; else layout.world[quantity] = value;
    dirty = true;
    showState();
    syncSliders();
    return;
  }
  if (live && live.world) live.world[quantity] = { value: value ?? cat.words.defaults[quantity], set: value !== null };
  syncSliders();
  const busy = sending.has(quantity);
  sending.set(quantity, value);
  if (busy) return;
  const send = () => {
    const v = sending.get(quantity);
    quietly("set", { quantity, value: v }).then(() => { if (sending.get(quantity) !== v) send(); else { sending.delete(quantity); refresh(); } });
  };
  send();
}

function syncSliders() {
  const world = (runActive && live && live.world) || {};
  for (const { quantity, input, text, reset, scale } of sliders) {
    const preset = (layout.world || {})[quantity];
    const now = runActive ? world[quantity] : { value: preset ?? cat.words.defaults[quantity], set: preset !== undefined };
    input.disabled = isStarting();
    if (!now) { text.textContent = "–"; continue; }
    if (sending.has(quantity) && runActive) continue;
    if (document.activeElement !== input || !input.matches(":active")) input.value = scale.toPlace(now.value);
    input.style.setProperty("--at", `${input.value / 10}%`);
    text.textContent = runActive || now.set ? worldText(quantity, now.value) : T("selon le scénario");
    reset.hidden = !now.set;
  }
}

function fillAct() {
  sliders = sliders.filter((s) => s.box !== $("sliders"));
  $("sliders").replaceChildren();
  addSliders($("sliders"), worldOf(project.parts));
  $("actions").replaceChildren(...project.parts.filter((p) => actionsOf(p).length || isKnob(p) && runActive).map((p) => make("div", { class: "of" }, make("span", {}, p.id), ...(isKnob(p) ? [knobSlider(p)] : actionButtons(p)))));
  if (!$("sliders").children.length && !$("actions").children.length) $("actions").append(make("p", { class: "muted" }, T("Ce montage n'a pas de capteur à régler.")));
}

// --- Wokwi ------------------------------------------------------------------------------

function importWokwi(file) {
  if (locked()) return;
  file.text().then((text) => call("import_wokwi", { diagram: text })).then((r) => {
    // The wiring comes from the diagram; the firmware, services and the rest stay
    for (const key of ["board", "buses", "parts", "power"]) {
      if (key in r.project) project[key] = r.project[key]; else delete project[key];
    }
    layout.nodes = {};
    selected = null;
    fillBoards();
    showForm();
    changed();
    fit();
    setNote(r.notes.length ? T`Câblage repris, avec des remarques : ${r.notes.map(fr).join(" ; ")}` : T("Câblage repris : vérifie-le, puis enregistre."));
  }, (e) => fail(e.message));
}

// --- Start -----------------------------------------------------------------------------

function splitter() {
  const w = $("workshop");
  const set = (px) => {
    const wide = Math.round(Math.min(w.clientWidth - 420, Math.max(260, px)));
    w.style.setProperty("--code-width", `${wide}px`);
    localStorage.setItem("domiot-code-width", String(wide));
    applyView();
  };
  const kept = +localStorage.getItem("domiot-code-width");
  if (kept && window.innerWidth > 1080) w.style.setProperty("--code-width", `${Math.min(kept, window.innerWidth - 420)}px`);
  $("split").addEventListener("pointerdown", (e) => follow(e, (ev) => set(ev.clientX), () => {}));
  $("split").addEventListener("keydown", (e) => {
    const step = { ArrowLeft: -24, ArrowRight: 24 }[e.key];
    if (step) { e.preventDefault(); set($("code").clientWidth + step); }
  });
}

function keys(e) {
  const at = document.activeElement;
  const typing = at.isContentEditable || (/^(INPUT|SELECT|TEXTAREA)$/.test(at.tagName) && at.type !== "range");
  const ctrl = e.ctrlKey || e.metaKey;
  if (ctrl && e.key.toLowerCase() === "s") {
    e.preventDefault();
    if (typing && document.activeElement.closest("#form")) document.activeElement.dispatchEvent(new Event("change"));
    if (view === "workshop") save(); else if (view === "system") saveSystem();
    return;
  }
  if (e.key === "Escape" && view === "home") { closeMenus(); return; }
  if (view !== "workshop") return;
  if (ctrl && e.key === "Enter") { e.preventDefault(); if (runActive) stopRun(); else startRun(); return; }
  if (at.closest(".cm-editor")) return;  // Escape and the rest are the editor's
  if (e.key === "Escape" && pulling) { letGo(); return; }
  if (e.key === "Escape") { closePicker(); setPicking(false); selected = null; showForm(); draw(); return; }
  if (typing) return;
  if ($("keys-box").open) return;
  const key = e.key.toLowerCase();
  if (ctrl && key === "z") { e.preventDefault(); if (e.shiftKey) redo(); else undo(); }
  if (ctrl && key === "y") { e.preventDefault(); redo(); }
  if (ctrl && key === "a") { e.preventDefault(); chooseAll(); }
  if (ctrl && key === "d") { e.preventDefault(); copySelected(); }
  if (ctrl || e.altKey) return;
  if ((e.key === "Delete" || e.key === "Backspace") && selected) { e.preventDefault(); removeSelected(); }
  if (key === "r") turnSelected();
  if (key === "?") $("keys-box").showModal();
  if (/^Arrow/.test(e.key) && at === $("canvas") && selected && selected.kind !== "wire" && !runActive) { e.preventDefault(); nudge(e.key); }
}

// On a phone, one side at a time
function showSide(side) {
  $("workshop").classList.toggle("show-code", side === "code");
  $("side-code").classList.toggle("on", side === "code");
  $("side-plan").classList.toggle("on", side === "plan");
  if (side === "code") code.measure(); else applyView();
}

function setup() {
  code = new CodeEditor($("editor-pane"), { changed: typed, moved: () => { if (code) showLine(); } });
  const canvas = $("canvas");
  canvas.addEventListener("pointerdown", pullDown, true);
  canvas.addEventListener("pointerdown", startPan);
  canvas.addEventListener("pointermove", (e) => { if (pulling && pulling.waiting) aim(e); });
  canvas.addEventListener("contextmenu", (e) => { if (pulling) { e.preventDefault(); letGo(); } else if (e.ctrlKey) e.preventDefault(); });  // a Mac's Ctrl+click
  canvas.addEventListener("wheel", (e) => { e.preventDefault(); if (project) zoomBy(e.deltaY < 0 ? 1.1 : 1 / 1.1, e); }, { passive: false });
  canvas.addEventListener("dragover", (e) => e.preventDefault());
  canvas.addEventListener("drop", (e) => {
    e.preventDefault();
    const name = e.dataTransfer.getData("text/x-domiot-part");
    if (name && cat && (cat.parts[name] || name in TOOLS)) addPart(name, svgPoint(e));
  });
  new ResizeObserver(resized).observe($("sheet"));
  window.addEventListener("keydown", keys);
  window.addEventListener("keyup", (e) => { if (/^Arrow/.test(e.key)) nudged(); });
  window.addEventListener("blur", nudged);
  // The plan's focus ring is for the keyboard: a click puts the focus there too
  window.addEventListener("keydown", (e) => { if (e.key === "Tab") document.body.classList.add("tabbing"); });
  window.addEventListener("pointerdown", () => document.body.classList.remove("tabbing"), true);
  window.addEventListener("beforeunload", (e) => { if (!moving && ((project && unsaved() && !over) || sysDirty || toKeep)) e.preventDefault(); });
  const on = (id, what, fn) => $(id).addEventListener(what, fn);
  on("message-close", "click", () => fail(""));
  on("go-home", "click", goHome);
  on("visitor-keep", "click", keep);
  on("bring", "click", () => $("bring-file").click());
  on("bring-file", "change", (e) => { bring(e.target.files[0]); e.target.value = ""; });
  startAccounts();
  if (VISITOR) {
    $("new-firmware").closest("label").hidden = $("new-system-card").hidden = $("where").hidden = true;
    $("save").textContent = T("Appliquer");
  }
  on("login-form", "submit", login);
  on("new-form", "submit", createProject);
  on("new-system", "submit", createSystem);
  on("add-device", "submit", addDevice);
  on("system-save", "click", saveSystem);
  on("system-run", "click", runSystem);
  on("system-stop", "click", () => call("stop_system").catch((e) => fail(e.message)));
  on("system-text", "input", () => setSystemDirty(true));
  on("system-text", "keydown", codeKeys);
  on("projects-filter", "input", fillProjects);
  on("trash-empty", "click", emptyTrash);
  on("new-firmware", "change", () => { $("new-starter-label").hidden = $("new-firmware").value !== "arduino"; });
  document.addEventListener("click", (e) => { if (!e.target.closest(".more, .menu")) closeMenus(); });
  on("lang", "click", changeLanguage);
  on("file-delete", "click", deleteFile);
  on("new-file", "submit", newFile);
  on("new-scenario", "submit", newScenario);
  on("save", "click", save);
  on("problems", "click", () => openPanel("issues"));
  on("panel-close", "click", () => { $("panel").hidden = true; });
  for (const b of document.querySelectorAll("[data-log]")) b.addEventListener("click", () => showLog(b.dataset.log));
  on("run", "click", startRun);
  setupSend();
  on("run-play", "click", () => quietly("resume"));
  on("run-pause", "click", () => quietly("pause"));
  on("run-stop", "click", stopRun);
  $("run-speed").value = speed;
  on("run-speed", "change", (e) => {
    speed = e.target.value;
    localStorage.setItem("domiot-speed", speed);
    if (runActive && !isStarting()) setSpeed();  // else runStarted() sends it
  });
  on("scenario", "change", showTabs);
  on("import", "click", () => $("import-file").click());
  on("import-file", "change", (e) => {
    const f = e.target.files[0];
    e.target.value = "";
    if (f) importWokwi(f);
  });
  on("add", "click", () => ($("picker").hidden ? openPicker() : closePicker()));
  on("filter", "input", fillPicker);
  on("undo", "click", undo);
  on("redo", "click", redo);
  on("copy", "click", copySelected);
  on("pick", "click", () => setPicking(!picking));
  on("help", "click", () => $("keys-box").showModal());
  on("ahead-arduino", "click", () => installTools("arduino"));
  on("ahead-esphome", "click", () => installTools("esphome"));
  on("zoom-in", "click", () => zoomBy(1.25));
  on("zoom-out", "click", () => zoomBy(1 / 1.25));
  on("fit", "click", fit);
  on("turn", "click", turnSelected);
  on("remove", "click", removeSelected);
  on("unselect", "click", () => { selected = null; showForm(); draw(); });
  on("name", "change", () => {
    if (locked()) { $("name").value = project.name || ""; return; }
    project.name = $("name").value.trim();
    changed();
  });
  on("board", "change", () => {
    if (locked()) { $("board").value = project.board; return; }
    project.board = $("board").value;
    changed();
    showForm();
  });
  for (const side of ["code", "plan"]) {
    on(`side-${side}`, "click", () => showSide(side));
  }
  splitter();
  connect();
}

setup();
