// « Envoyer sur ma carte » : the dialog that builds the program for a real board, asks for
// its network, writes it (flash.js) and then shows what the board prints (ADR 0028).
"use strict";

let sendPhase = "";          // "" | "ask" | "build" | "ready" | "write" | "done"
let sendImage = null;
let sendMonitor = null;    // the SerialLine that listens to the board
let sendSince = 0;
let sendTimer = null;
const sendValues = {};     // the network's settings: in this page only, until it closes

const SEND_FIELDS = {
  wifi_ssid: T("Nom du Wi-Fi"), wifi_password: T("Mot de passe du Wi-Fi"),
  mqtt_host: T("Adresse du serveur MQTT"), mqtt_user: T("Utilisateur MQTT"), mqtt_password: T("Mot de passe MQTT"),
};

function sendSay(text, error = "") {
  $("send-text").textContent = text;
  $("send-error").textContent = error;
}

// The button that goes on, or none
function sendGo(text) {
  $("send-go").hidden = !text;
  $("send-go").textContent = text;
}

function sendBar(done) {
  $("send-bar").hidden = done === null;
  if (done === undefined) $("send-bar").removeAttribute("value"); else $("send-bar").value = done || 0;
}

const sendIsPico = () => (cat.boards[project.board] || {}).chip === "rp2040";

async function openSend() {
  if (!canRun() || sendPhase) return;
  closePicker();
  if (!await save()) return;
  if (issues.some((i) => i.severity === "error")) { openPanel("issues"); fail(T("Corrige d'abord les erreurs de la liste des problèmes.")); return; }
  $("send-fields").replaceChildren();
  $("send-out").hidden = true;
  $("send-out").textContent = "";
  sendBar(null);
  sendGo("");
  sendSay("");
  $("send-box").showModal();
  if (!navigator.serial && !sendIsPico()) {
    sendSay(window.isSecureContext
      ? T("Ce navigateur ne sait pas parler à une carte branchée en USB. Ouvre l'atelier dans Chrome, Edge ou Firefox (151 ou plus récent), sur un ordinateur.")
      : T("Le navigateur ne donne accès à l'USB qu'à une page sûre : ouvre l'atelier en https, ou sur l'ordinateur où il tourne."));
    return;
  }
  try {
    const needs = await call("send_needs", { project, header });
    if (!$("send-box").open) return;
    if (!needs.fields.length && !needs.in_code) { await sendBuild(); return; }
    sendPhase = "ask";
    sendAsk(needs);
  } catch (e) { sendFailed(e); }
}

function sendAsk({ fields, in_code: inCode }) {
  sendGo(T("Préparer le programme"));
  if (inCode) {
    sendSay(T("Ton programme contient le réseau de la simulation (« Espressif » ou 192.168.4.2). Sur une vraie carte, mets d'abord ton Wi-Fi et tes adresses dans le code, sinon elle ne se connectera pas."));
    return;
  }
  sendSay(`${T("La simulation a son propre réseau. Pour la vraie carte, donne le tien (Wi-Fi 2,4 GHz). Ton projet n'est pas modifié.")} ${VISITOR
    ? T("Le serveur s'en sert pour compiler, puis tout disparaît avec ta visite.") : T("Ces réglages restent sur l'ordinateur où tourne domIOT.")}`);
  for (const name of fields) {
    const secret = /pass|secret|token|key/.test(name);
    const input = make("input", { type: secret ? "password" : "text", autocomplete: "off", spellcheck: false, maxLength: 200, data: { field: name } });
    input.value = sendValues[name] || "";
    $("send-fields").append(make("label", {}, make("span", {}, SEND_FIELDS[name] || name), input));
  }
  $("send-fields").querySelector("input").focus();
}

async function sendBuild() {
  for (const input of $("send-fields").querySelectorAll("input")) sendValues[input.dataset.field] = input.value;
  const values = Object.fromEntries([...$("send-fields").querySelectorAll("input")].map((i) => [i.dataset.field, i.value]));
  sendPhase = "build";
  sendSince = Date.now();
  sendGo("");
  sendBar(undefined);
  sendStage();
  clearInterval(sendTimer);
  sendTimer = setInterval(sendStage, 1000);
  try {
    const r = await call("send_build", { project, header, layout, ...base(YAML), values });
    versions.set(YAML, r.version);
  } catch (e) { sendFailed(e, $("send-fields").childElementCount ? "ask" : ""); }
}

let sendStep = "";

function sendStage(line = "") {
  const stage = STAGES.find(([pattern]) => pattern.test(line));
  if (stage) sendStep = stage[1];
  if (sendPhase !== "build") return;
  const s = Math.round((Date.now() - sendSince) / 1000);
  sendSay(T`Le programme se prépare${sendStep ? ` : ${sendStep}` : ""} (${s} s)…`);
}

function sendFailed(e, back = "") {
  clearInterval(sendTimer);
  sendPhase = back;
  sendBar(null);
  sendSay("", e.message);
  sendGo({ ask: T("Préparer le programme"), ready: T("Réessayer") }[back] || "");
}

// The server's messages, while this page prepares a program (edit.js gives them)
async function sendPushed(msg) {
  if (sendPhase !== "build") return;
  if (msg.msg === "send_line") { for (const line of msg.lines) sendStage(line); return; }
  clearInterval(sendTimer);
  sendStep = "";
  if (msg.code !== 0) {
    if (msg.errors.length) { sendPhase = ""; $("send-box").close(); buildFailed(msg.errors); return; }
    const why = msg.tail.split("\n").find((l) => l.startsWith("Cannot build:"));
    sendFailed(new Error(why ? fr(why) : msg.tail.split("\n").slice(-6).join("\n")));
    return;
  }
  try {
    const r = await call("send_image", { project, header });
    if (sendPhase !== "build") return;
    sendImage = { ...r, parts: r.parts.map((p) => ({ address: p.address, bytes: Uint8Array.from(atob(p.data), (c) => c.charCodeAt(0)) })) };
  } catch (e) { sendFailed(e); return; }
  sendReady();
}

function sendReady() {
  sendPhase = "ready";
  sendBar(null);
  $("send-fields").replaceChildren();
  if (sendImage.tool === "uf2") {
    sendSay(T("Le programme est prêt. Débranche le Pico, tiens son bouton BOOTSEL enfoncé, rebranche-le : il apparaît comme une clé USB (RPI-RP2). Copie dessus le fichier téléchargé, le Pico redémarre avec."));
    sendGo(T("Télécharger le fichier .uf2"));
    return;
  }
  sendSay(T("Le programme est prêt. Branche la carte en USB, puis choisis son port dans la liste du navigateur. Ce qu'elle contient sera remplacé."));
  sendGo(T("Choisir la carte et envoyer"));
}

function sendUf2() {
  const link = make("a", { href: URL.createObjectURL(new Blob([sendImage.parts[0].bytes])), download: `${project.name || "domiot"}.uf2` });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10000);
}

async function sendWrite() {
  let port;
  try {
    port = await navigator.serial.requestPort();
  } catch (e) {
    if (e.name === "NotFoundError") sendFailed(new Error(T("Aucune carte choisie. Si la liste est vide, vérifie que le câble USB transmet les données (certains ne font que charger), ou installe le pilote de la carte (CP210x ou CH340).")), "ready");
    else sendFailed(e, "ready");
    return;
  }
  sendPhase = "write";
  $("send-close").disabled = true;  // half a program does not start
  sendGo("");
  sendBar(undefined);
  sendSay(T("Connexion à la carte…"));
  try {
    await writeBoard(port, sendImage, (done) => {
      sendBar(done);
      sendSay(T`Écriture sur la carte : ${Math.floor(done * 100)} %. Ne la débranche pas.`);
    }, (line) => console.debug("esptool:", line));
  } catch (e) {
    sendFailed(e, "ready");
    return;
  } finally {
    $("send-close").disabled = false;
  }
  sendPhase = "done";
  sendBar(null);
  sendSay(T("C'est fait : la carte tourne avec ton programme. Voici ce qu'elle écrit sur le port série :"));
  await sendListen(port);
}

async function sendListen(port) {
  const out = $("send-out");
  const words = new TextDecoder();
  out.hidden = false;
  const line = new SerialLine(port, (bytes) => {
    const low = out.scrollTop + out.clientHeight >= out.scrollHeight - 8;
    out.textContent = (out.textContent + words.decode(bytes, { stream: true })).slice(-50000);
    if (low) out.scrollTop = out.scrollHeight;
  });
  try {
    await line.open(sendImage.speed);
    // On an ESP board these two lines hold the chip in reset, or in its bootloader
    if (sendImage.tool === "esp") await port.setSignals({ dataTerminalReady: false, requestToSend: false });
  } catch { sendSay(T("C'est fait : la carte tourne avec ton programme.")); out.hidden = true; }
  if ($("send-box").open) sendMonitor = line; else line.close();
}

function sendClosed() {
  clearInterval(sendTimer);
  if (sendPhase === "build") call("send_stop").catch(() => {});
  sendPhase = "";
  sendImage = null;
  if (sendMonitor) sendMonitor.close();
  sendMonitor = null;
}

function setupSend() {
  $("send").addEventListener("click", openSend);
  $("send-close").addEventListener("click", () => $("send-box").close());
  $("send-box").addEventListener("cancel", (e) => { if (sendPhase === "write") e.preventDefault(); });
  $("send-box").addEventListener("close", sendClosed);
  $("send-form").addEventListener("submit", (e) => {
    e.preventDefault();
    if (sendPhase === "ask") sendBuild();
    else if (sendPhase === "ready" && sendImage.tool === "uf2") sendUf2();
    else if (sendPhase === "ready") sendWrite();
  });
}
