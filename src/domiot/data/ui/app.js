// domIOT's web UI (M5): it only talks to the run's control API (M4, ADR 0012).
"use strict";

const $ = (id) => document.getElementById(id);
const KINDS = ["wake", "scenario", "chip", "mqtt", "ha", "output", "check", "extend"];
const SHOWN = new Set(["wake", "scenario", "mqtt", "ha", "output", "check", "extend"]);
const MAX_LINES = 3000;
const NS_PER_H = 3600e9;

let socket = null;
let ids = 0;
const waiting = new Map();
let run = null;           // the last state
let samples = [];         // [t_ns, soc %, V]
let ended = false;
let paused = true;
let polling = null;
const mine = [];          // actions this page triggered, to tell them apart

// --- Words -------------------------------------------------------------------------------

const KIND_NAMES = { wake: T("réveil"), scenario: T("scénario"), chip: T("puce"), mqtt: "mqtt", ha: "ha",
  output: T("sortie"), check: T("vérification"), extend: T("prolongation"), you: T("toi") };
// The parts' and actions' names, in the catalogue's words
let words = { parts: {}, actions: {} };
const partName = (type) => words.parts[type]?.name || type.replaceAll("_", " ");
const actionName = (name) => words.actions[name]?.[0] || name.replaceAll("_", " ");
const kindName = (kind) => KIND_NAMES[kind] || kind;
const CHECK_STATES = { ok: T("réussi"), failed: T("échoué"), later: T("plus tard"), none: T("non vérifié") };
const CHIP_STATES = { active: T("active"), awake: T("active"), "light-sleep": T("en veille légère"),
  "modem-sleep": T("en veille radio"), "deep-sleep": T("en veille profonde") };
const chipState = (state) => CHIP_STATES[state] || state;
const dayCount = (n) => n > 1 ? T`${n} jours` : T`${n} jour`;
// The run's times ("day 2 07:00:00") and messages come in English
const when = (time) => LANG === "fr" ? time.replace(/^day /, "jour ") : time;
const said = (message) => LANG === "fr" ? fr(message) : message;

function checkText(e) {
  return `${CHECK_STATES[e.status] || e.status}${T(" : ")}${e.check}${e.detail ? ` (${e.detail})` : ""}`;
}

// --- Connection ------------------------------------------------------------------------

function connect() {
  const token = new URLSearchParams(location.hash.slice(1)).get("token")
    || sessionStorage.getItem("domiot-token");
  if (!token) {
    fail(T("Cette page a besoin du lien de la simulation, avec son jeton : domiot ctl ui l'affiche."));
    return;
  }
  sessionStorage.setItem("domiot-token", token);
  history.replaceState(null, "", location.pathname);  // the token leaves the address bar
  socket = new WebSocket(`ws://${location.host}/api?token=${encodeURIComponent(token)}`);
  socket.onmessage = (e) => receive(JSON.parse(e.data));
  socket.onclose = () => {
    if (!ended) setStatus(T("déconnecté"), "failed");
    enable(false);
    clearInterval(polling);
  };
}

function call(cmd, args = {}) {
  const id = ++ids;
  socket.send(JSON.stringify({ id, cmd, ...args }));
  return new Promise((resolve, reject) => waiting.set(id, { resolve, reject }));
}

function act(cmd, args) {
  $("message").textContent = "";
  return call(cmd, args).catch((err) => { $("message").textContent = said(err.message); });
}

function receive(msg) {
  switch (msg.msg) {
    case "reply": {
      const w = waiting.get(msg.id);
      if (!w) { if (!msg.ok) $("message").textContent = said(msg.error); return; }
      waiting.delete(msg.id);
      msg.ok ? w.resolve(msg) : w.reject(new Error(msg.error));
      return;
    }
    case "hello":
      showState(msg);
      enable(true);
      setPaused(msg.paused, msg.at_end);
      polling = setInterval(poll, 700);
      return;
    case "event": return event(msg.event);
    case "paused":
      setPaused(true, msg.at_end);
      setTime(msg.t_ns, msg.time);
      poll();
      return;
    case "resumed": setPaused(false); return;
    case "battery":
      if (msg.from <= samples.length) {
        samples = samples.slice(0, msg.from).concat(msg.samples);
        if (run) chart(run);
      }
      return;
    case "display": return drawScreen(msg.part, msg);
    case "output": return showOutput(msg.part, msg.state);
    case "end": return finish(msg.code);
  }
}

function poll() {
  if (!socket || socket.readyState !== WebSocket.OPEN || ended) return;
  call("state", { samples_from: samples.length }).then((r) => showState(r.state), () => {});
}

// --- Controls ----------------------------------------------------------------------------

function enable(on) {
  for (const id of ["play", "pause", "speed", "goto-time", "goto-button", "stop"]) {
    $(id).disabled = !on || ended;
  }
  for (const b of document.querySelectorAll(".part button, .keyboard button, .keyboard input")) {
    b.disabled = !on || ended;
  }
}

function setPaused(value, atEnd = false) {
  paused = value;
  if (!ended) {
    setStatus(atEnd ? T("fin du scénario") : paused ? T("en pause") : T("en marche"),
      paused ? "paused" : "running");
  }
  $("play").disabled = ended || !paused || atEnd;
  $("pause").disabled = ended || paused;
  $("goto-time").disabled = $("goto-button").disabled = ended || atEnd;
  $("at-end").hidden = !atEnd || ended;
  if (atEnd && run) {
    const days = Math.round(run.duration_ns / (24 * NS_PER_H));
    $("at-end-text").textContent = T`Fin du scénario, après ${dayCount(days)}. Continue avec des jours de plus, ou termine la simulation pour voir ses vérifications :`;
  }
}

function setStatus(text, cls) {
  const s = $("status");
  s.textContent = text;
  s.className = `pill ${cls || ""}`;
}

$("play").onclick = () => { $("help").hidden = true; act("resume"); };
$("pause").onclick = () => act("pause");
const more = (days) => { $("at-end").hidden = true; act("extend", { days }).then(poll); };
$("more-1").onclick = () => more(1);
$("more-7").onclick = () => more(7);
$("finish").onclick = () => { $("at-end").hidden = true; act("finish"); };
$("stop").onclick = () => act("stop");
$("speed").onchange = (e) => {
  const v = e.target.value;
  act("speed", { x: v === "max" ? null : Number(v) });
};
$("goto").onsubmit = (e) => {
  e.preventDefault();
  const t = $("goto-time").value.trim();
  if (t) { $("help").hidden = true; act("run_until", { t: t.replace(/^jour\b/i, "day") }); }
};

// --- What the run shows ----------------------------------------------------------------

function showState(state) {
  run = state;
  $("project").textContent = T`${state.project} · scénario ${state.scenario}`;
  document.title = `domIOT · ${state.project}`;
  setTime(state.t_ns, state.time);
  $("chip").textContent = chipState(state.chip);
  showParts(state.parts || []);
  showSensors(state.sensors);
  for (const [id, out] of Object.entries(state.outputs || {})) showOutput(id, out);
  for (const [id, frame] of Object.entries(state.displays || {})) drawScreen(id, frame);
  const next = state.next_actions || [];
  $("next").textContent = next.length
    ? T`Ensuite dans le scénario : ${next[0].action} à ${when(next[0].time)}`
    : (state.actions === "api" ? T("Les actions du scénario sont à toi de jouer.") : "");
  if (state.battery) {
    const b = state.battery;
    if (b.samples_from <= samples.length) {
      samples = samples.slice(0, b.samples_from).concat(b.samples);
    }
    $("battery-figures").innerHTML =
      `<span><b>${b.soc_pct.toFixed(1)} %</b> ${T("charge")}</span><span><b>${b.voltage_v.toFixed(3)} V</b></span>`;
    chart(state);
  }
}

// --- I2C sensors and screens (M8) --------------------------------------------------------

const QUANTITY = {
  temperature: [T("température"), (v) => `${v.toFixed(2)} °C`],
  humidity: [T("humidité"), (v) => `${v.toFixed(1)} %`],
  pressure: [T("pression"), (v) => `${(v / 100).toFixed(1)} hPa`],
  light: [T("lumière"), (v) => `${v.toFixed(0)} lx`],
  voltage: [T("tension"), (v) => `${v.toFixed(3)} V`],
  current: [T("courant"), (v) => `${(v * 1000).toFixed(2)} mA`],
};

function showSensors(sensors) {
  if (!sensors || !Object.keys(sensors).length) return;
  $("sensors-card").hidden = false;
  const table = $("sensors");
  table.replaceChildren();
  for (const [id, values] of Object.entries(sensors)) {
    for (const [name, value] of Object.entries(values)) {
      const [word, show] = QUANTITY[name] || [name, (v) => String(v)];
      const row = table.insertRow();
      row.insertCell().textContent = id;
      row.insertCell().textContent = word;
      const cell = row.insertCell();
      cell.textContent = show(value);
      cell.className = "num";
    }
  }
}

// --- Outputs the firmware drives (M9) ----------------------------------------------------

function showOutput(id, out) {
  $("outputs-card").hidden = false;
  let row = document.getElementById(`output-${id}`);
  if (!row) {
    row = document.createElement("div");
    row.id = `output-${id}`;
    row.className = "output";
    row.innerHTML = `<span class="lamps"></span><span class="name"></span><span class="shows"></span>`;
    row.querySelector(".name").textContent = id;
    $("outputs").append(row);
  }
  const lamps = row.querySelector(".lamps");
  let colours = [];
  if (out.leds) colours = out.leds;
  else if (out.rgb) colours = [out.rgb];
  else if ("brightness" in out) colours = [ledColour(out.color, out.brightness)];
  lamps.replaceChildren(...colours.map((c) => {
    const lamp = document.createElement("i");
    lamp.style.background = c === "#000000" ? "" : c;
    return lamp;
  }));
  row.querySelector(".shows").textContent = out.shows ?? "";
  row.title = `${out.type}, ${((out.current_a ?? 0) * 1000).toFixed(1)} mA`;
}

const LED_COLOURS = { red: [255, 40, 40], yellow: [255, 220, 0], orange: [255, 140, 0],
  green: [40, 220, 60], blue: [40, 120, 255], white: [255, 255, 255] };

function ledColour(name, brightness) {
  if (!brightness) return "#000000";
  const [r, g, b] = LED_COLOURS[name] || LED_COLOURS.red;
  const k = 0.25 + 0.75 * brightness / 100;
  const hex = (v) => Math.round(v * k).toString(16).padStart(2, "0");
  return `#${hex(r)}${hex(g)}${hex(b)}`;
}

function drawScreen(id, frame) {
  $("screens-card").hidden = false;
  let canvas = document.getElementById(`screen-${id}`);
  if (!canvas) {
    const figure = document.createElement("figure");
    canvas = document.createElement("canvas");
    canvas.id = `screen-${id}`;
    canvas.className = "screen";
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", T`L'écran ${id}`);
    const caption = document.createElement("figcaption");
    caption.textContent = id;
    figure.append(canvas, caption);
    $("screens").append(figure);
  }
  if (frame.format === "text") return drawText(canvas, frame);
  if (frame.format === "videotex") return drawVideotex(id, canvas, frame);
  if (frame.format === "png") return drawPicture(canvas, frame);
  const scale = 2;
  canvas.width = frame.width * scale;
  canvas.height = frame.height * scale;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = frame.ink ? "#f2f0e8" : "#000";  // an e-paper: black ink on white
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = frame.ink ? "#1a1a1a" : "#7fd4ff";
  const bits = frame.bits || "";
  const stride = Math.ceil(frame.width / 8);
  for (let y = 0; y < frame.height; y++) {
    for (let x = 0; x < frame.width; x++) {
      const byte = parseInt(bits.substr((y * stride + (x >> 3)) * 2, 2), 16);
      if ((byte >> (7 - (x & 7))) & 1) ctx.fillRect(x * scale, y * scale, scale, scale);
    }
  }
}

// A colour screen (TFT): the picture the run sends, as a PNG
function drawPicture(canvas, frame) {
  const image = new Image();
  image.onload = () => {
    canvas.width = frame.width;
    canvas.height = frame.height;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(image, 0, 0);
    if (!frame.on) {  // the screen is off: what it last showed, dimmed
      ctx.fillStyle = "rgba(0, 0, 0, 0.7)";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
    }
  };
  image.src = `data:image/png;base64,${frame.png}`;
}

// A Minitel (M10): 40 x 25 cells, row 0 the status line, in the 8 Vidéotex colours
const VIDEOTEX = ["#000000", "#ff3b30", "#34c759", "#ffd60a", "#0a84ff", "#ff2dd4",
                  "#32d2ff", "#f2f2f2"];
function drawVideotex(id, canvas, frame) {
  const cw = 12, ch = 22, pad = 8;
  canvas.width = frame.columns * cw + 2 * pad;
  canvas.height = frame.chars.length * ch + 2 * pad;
  canvas.classList.add("minitel");
  const page = (frame.lines || []).filter((r) => r.trim());
  canvas.setAttribute("aria-label", T`Le Minitel : ${page.join(" / ")}`);
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.textBaseline = "bottom";
  ctx.font = "19px ui-monospace, Consolas, monospace";
  frame.chars.forEach((row, r) => {
    [...row].forEach((c, col) => {
      let fg = +frame.fg[r][col], bg = +frame.bg[r][col];
      if (frame.inverse[r][col] === "1") [fg, bg] = [bg, fg];
      const x = pad + col * cw, y = pad + r * ch;
      if (bg) { ctx.fillStyle = VIDEOTEX[bg]; ctx.fillRect(x, y, cw, ch); }
      if (c === " ") return;
      const size = frame.size[r][col];
      const sx = size === "w" || size === "s" ? 2 : 1, sy = size === "h" || size === "s" ? 2 : 1;
      ctx.save();
      ctx.translate(x, y + ch);  // the baseline: a tall character grows upwards
      ctx.scale(sx, sy);
      ctx.fillStyle = VIDEOTEX[fg];
      ctx.fillText(c, 0, 0);
      ctx.restore();
    });
  });
  if (frame.cursor) {
    const [r, col] = frame.cursor;
    ctx.fillStyle = "#f2f2f2";
    ctx.fillRect(pad + col * cw, pad + (r + 1) * ch - 3, cw, 2);
  }
  minitelKeyboard(id, canvas);
}

// Its keyboard: what is typed goes to the firmware's UART, the function keys too
const MINITEL_KEYS = ["envoi", "correction", "annulation", "retour", "suite", "repetition",
                      "sommaire", "guide", "connexion_fin"];
function minitelKeyboard(id, canvas) {
  const figure = canvas.parentElement;
  if (figure.querySelector(".keyboard")) return;
  const box = document.createElement("div");
  box.className = "keyboard";
  const input = document.createElement("input");
  input.type = "text";
  input.maxLength = 40;
  input.placeholder = T("Écrire sur le Minitel");
  input.setAttribute("aria-label", T`Texte à écrire sur ${id}`);
  const send = (text) => {
    if (!text) return Promise.resolve();
    mine.push(`${id}.type`);
    return act("type", { part: id, text }).then(poll);
  };
  input.onkeydown = (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    const text = input.value;
    input.value = "";
    send(text).then(() => {
      mine.push(`${id}.envoi`);
      return act("trigger", { action: `${id}.envoi` });
    }).then(poll);
  };
  const typeButton = document.createElement("button");
  typeButton.textContent = T("Écrire");
  typeButton.onclick = () => { send(input.value); input.value = ""; };
  box.append(input, typeButton);
  for (const name of MINITEL_KEYS) {
    const b = document.createElement("button");
    b.textContent = name.replace("_", " / ").replace(/^./, (c) => c.toUpperCase());
    b.onclick = () => { mine.push(`${id}.${name}`); act("trigger", { action: `${id}.${name}` }).then(poll); };
    box.append(b);
  }
  for (const b of box.querySelectorAll("button, input")) b.disabled = ended || !socket;
  figure.append(box);
}

// A character LCD (HD44780): its lines on the module's background
function drawText(canvas, frame) {
  const cw = 14, ch = 24, pad = 10;
  const columns = Math.max(...frame.lines.map((l) => l.length));
  canvas.width = columns * cw + 2 * pad;
  canvas.height = frame.lines.length * ch + 2 * pad;
  canvas.setAttribute("aria-label", T`L'écran : ${frame.lines.join(" / ")}`);
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = frame.backlight ? "#3d7dd8" : "#1b2f4d";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = frame.backlight ? "#f2f6ff" : "#7f8fa8";
  ctx.font = "20px ui-monospace, Consolas, monospace";
  ctx.textBaseline = "top";
  frame.lines.forEach((line, row) => {
    [...line].forEach((c, col) => ctx.fillText(c, pad + col * cw, pad + row * ch + 2));
  });
}

function setTime(t_ns, label) {
  if (label) $("time").textContent = when(label).replace(/\.\d+$/, "");
}

function showParts(parts) {
  const box = $("parts");
  if (!parts.length) { box.textContent = T("Aucun composant sur lequel agir."); return; }
  const key = parts.map((p) => `${p.id}:${p.state}`).join(",");
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  box.textContent = "";
  for (const p of parts) {
    const row = document.createElement("div");
    row.className = "part";
    const active = p.state && p.state !== p.actions[p.actions.length - 1];
    row.innerHTML = `<span class="name"></span><span class="state${active ? " active" : ""}"></span>
      <span class="meta"></span><span class="buttons"></span>`;
    row.querySelector(".name").textContent = p.id;
    row.querySelector(".state").textContent = stateWord(p.state) || "?";
    row.querySelector(".meta").textContent = p.pin === null ? partName(p.type) : T`${partName(p.type)} sur ${p.pin_name}`;
    for (const name of p.actions) {
      const b = document.createElement("button");
      b.textContent = actionName(name);
      b.disabled = ended || !socket || p.pin !== null && p.state === name;
      b.onclick = () => {
        mine.push(`${p.id}.${name}`);
        act("trigger", { action: `${p.id}.${name}` }).then(poll);
      };
      row.querySelector(".buttons").append(b);
    }
    box.append(row);
  }
}

function stateWord(action) {
  return words.actions[action]?.[1] || action;
}

function chart(state) {
  const svg = $("battery-chart");
  const W = 320, H = 140, L = 34, R = 6, TOP = 8, B = 20;  // T is the translation
  const end = state.duration_ns || 1;
  const lo = 3.0, hi = 4.3;
  const x = (t) => L + (W - L - R) * Math.min(1, t / end);
  const y = (v) => TOP + (H - TOP - B) * (1 - (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo));
  const points = samples.map((s) => `${x(s[0]).toFixed(1)},${y(s[2]).toFixed(1)}`).join(" ");
  const days = Math.max(1, Math.round(end / (24 * NS_PER_H)));
  let ticks = "";
  for (let d = 0; d <= days; d++) {
    const tx = x(d * 24 * NS_PER_H);
    ticks += `<line class="axis" x1="${tx}" x2="${tx}" y1="${H - B}" y2="${H - B + 3}"/>`;
    if (d < days) ticks += `<text x="${tx + 2}" y="${H - 6}">${T`jour ${d + 1}`}</text>`;
  }
  for (const v of [3.3, 3.7, 4.2]) {
    ticks += `<line class="axis" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/>`
      + `<text x="2" y="${y(v) + 3}">${v.toFixed(1)} V</text>`;
  }
  const now = ended ? end : Math.max(state.t_ns, samples.length ? samples[samples.length - 1][0] : 0);
  svg.innerHTML = `${ticks}<line class="now" x1="${x(now)}" x2="${x(now)}" y1="${TOP}" y2="${H - B}"/>`
    + `<polyline class="curve" points="${points}"/>`;
}

// --- Events ------------------------------------------------------------------------------

const pinNames = () => Object.fromEntries((run?.parts || []).filter((p) => p.pin !== null).map((p) => [p.pin, p.id]));

function pins(mask) {
  const names = pinNames();
  const out = [];
  for (let i = 0; i < 32; i++) if (mask & (1 << i)) out.push(names[i] ? `${names[i]} (GPIO${i})` : `GPIO${i}`);
  return out.join(", ");
}

function describe(e) {
  switch (e.kind) {
    case "wake": return T`réveil : ${e.cause === "timer" ? T("minuterie") : pins(e.pins) || e.cause}`;
    case "scenario": return e.action;
    case "chip": {
      const ways = [];
      if (e.wake_deadline_ns >= 0) ways.push(T`dans ${span(e.wake_deadline_ns - e.t_ns)}`);
      if (e.wake_gpio_high) ways.push(T`quand ${pins(e.wake_gpio_high)} passe à 1`);
      if (e.wake_gpio_low) ways.push(T`quand ${pins(e.wake_gpio_low)} passe à 0`);
      return T`${chipState(e.state)}, réveil ${ways.join(T(" ou ")) || T("jamais")}`;
    }
    case "mqtt": return `${e.topic}${e.retain ? T(" (retenu)") : ""} ${e.payload}`;
    case "ha": return e.entity_id
      ? `${e.entity_id}: ${e.old || "–"} → ${e.new}`
      : T`notification : ${e.title ? e.title + ": " : ""}${e.message}`;
    case "output": return `${e.part} ${e.shows}`;
    case "extend": return T`${dayCount(e.days)} de plus`;
    case "check": return checkText(e);
    default: return "";
  }
}

function span(ns) {
  const s = ns / 1e9;
  if (s < 60) return `${s.toFixed(1)} s`;
  const m = Math.round(s / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? " " + (m % 60) + " min" : ""}`;
}

function event(e) {
  setTime(e.t_ns, e.time);
  if (e.kind === "firmware") return line($("console"), `${when(e.time)}  ${e.line}`);
  if (!KINDS.includes(e.kind)) return;
  let kind = e.kind;
  if (kind === "scenario" && mine.length && mine[0] === e.action) { mine.shift(); kind = "you"; }
  const li = document.createElement("li");
  li.dataset.kind = e.kind;
  li.hidden = !SHOWN.has(e.kind);
  li.innerHTML = `<span class="t"></span><span class="k"></span><span class="x"></span>`;
  li.querySelector(".t").textContent = when(e.time);
  const k = li.querySelector(".k");
  k.textContent = kindName(kind);
  k.className = `k k-${kind} ${e.status || ""}`;
  li.querySelector(".x").textContent = describe(e);
  append($("timeline"), li);
  if (e.kind === "check") check(e);
}

function check(e) {
  $("checks-card").hidden = false;
  const li = document.createElement("li");
  li.className = e.status;
  li.textContent = checkText(e);
  $("checks").append(li);
}

function line(box, text) {
  append(box, document.createTextNode(text + "\n"));
}

function append(box, node) {
  const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 30;
  box.append(node);
  while (box.childNodes.length > MAX_LINES) box.firstChild.remove();
  if (atEnd) box.scrollTop = box.scrollHeight;
}

function finish(code) {
  ended = true;
  $("next").textContent = "";
  if (run) chart(run);
  clearInterval(polling);
  const failed = document.querySelectorAll("#checks .failed").length;
  if (code === 0) setStatus(T("fini : tout est vérifié"), "ended");
  else if (code === 130) setStatus(T("arrêté"), "paused");
  else setStatus(failed ? T`fini : ${failed} échec(s)` : T`arrêté (code ${code})`, "failed");
  enable(false);
  $("help").hidden = false;
  $("help").textContent = T("La simulation est finie. Son journal et la courbe de la batterie sont dans son dossier (events.jsonl, energy.csv).");
}

function fail(text) {
  setStatus(T("pas de connexion"), "failed");
  $("message").textContent = text;
}

function filters() {
  const box = $("filters");
  for (const kind of KINDS) {
    const label = document.createElement("label");
    const box_ = document.createElement("input");
    box_.type = "checkbox";
    box_.checked = SHOWN.has(kind);
    box_.onchange = () => {
      box_.checked ? SHOWN.add(kind) : SHOWN.delete(kind);
      for (const li of $("timeline").children) li.hidden = !SHOWN.has(li.dataset.kind);
    };
    label.append(box_, ` ${kindName(kind)}`);
    box.append(label);
  }
}

$("lang").onclick = () => {
  localStorage.setItem("domiot-lang", LANG === "fr" ? "en" : "fr");
  location.reload();
};
filters();
// Without the words the names stay in English: the run still works
fetch(`/${LANG}.json`).then((r) => r.json()).then((all) => { words = all; }).catch(() => {}).then(connect);
