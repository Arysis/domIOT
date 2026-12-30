// Writing a program on a real board, over Web Serial (ADR 0028). ESP boards go through
// Espressif's esptool-js (esptool.js, loaded when it is needed); Arduino's bootloaders speak
// STK500, which is here. A Pico takes a file on its drive: nothing to write from here.
"use strict";

// The port as bytes to send and to wait for
class SerialLine {
  constructor(port, got = null) {
    this.port = port;
    this.got = got;          // the serial monitor reads as it comes
    this.bytes = [];
    this.on = false;
    this.wake = () => {};
  }

  async open(baudRate) {
    await openPort(this.port, baudRate);
    this.on = true;
    this.over = this.read();
  }

  async read() {
    while (this.on && this.port.readable) {
      this.reader = this.port.readable.getReader();
      try {
        for (;;) {
          const { value, done } = await this.reader.read();
          if (done) break;
          if (this.got) this.got(value); else this.bytes.push(...value);
          this.wake();
        }
      } catch {
        // Noise on the line: the port gives a new stream. Unplugged: it gives none
        await pause(10);
      } finally {
        this.reader.releaseLock();
      }
    }
    this.on = false;
    this.wake();
  }

  async write(bytes) {
    if (!this.port.writable) throw new Error(UNPLUGGED);
    const writer = this.port.writable.getWriter();
    try { await writer.write(Uint8Array.from(bytes)); } finally { writer.releaseLock(); }
  }

  // The next n bytes, or null when they do not come in time
  async take(n, ms) {
    const end = Date.now() + ms;
    while (this.bytes.length < n) {
      const left = end - Date.now();
      if (!this.on) throw new Error(UNPLUGGED);
      if (left <= 0) return null;
      await new Promise((resolve) => {
        const timer = setTimeout(resolve, left);
        this.wake = () => { clearTimeout(timer); resolve(); };
      });
    }
    return this.bytes.splice(0, n);
  }

  async close() {
    this.on = false;
    try { if (this.reader) await this.reader.cancel(); } catch { /* already let go */ }
    await this.over;
    try { await this.port.close(); } catch { /* unplugged */ }
  }
}

const UNPLUGGED = T("La carte s'est débranchée. Vérifie le câble USB et recommence.");
const SILENT_ARDUINO = T("La carte ne répond pas. Vérifie que c'est bien la carte du projet, que rien n'est relié aux broches 0 et 1, et recommence.");
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function openPort(port, baudRate) {
  try {
    await port.open({ baudRate, bufferSize: 65536 });
  } catch {
    throw new Error(T("Ce port ne s'ouvre pas : un autre programme s'en sert peut-être (l'IDE Arduino, un moniteur série, un autre onglet). Ferme-le et recommence."));
  }
}

// --- Arduino: the bootloader, just after a reset ------------------------------------------

async function resetArduino(line) {
  await line.port.setSignals({ dataTerminalReady: false, requestToSend: false });
  await pause(250);
  await line.port.setSignals({ dataTerminalReady: true, requestToSend: true });
  await pause(100);
  line.bytes.length = 0;
}

// Uno, Nano, Pro Mini (optiboot, and the older one at 57600): AVR061's STK500
class Stk500v1 {
  static speeds = [115200, 57600];
  static page = 128;
  static signatures = [[0x1e, 0x95, 0x0f], [0x1e, 0x95, 0x14], [0x1e, 0x95, 0x16]];  // ATmega328P, 328, 328PB

  constructor(line) { this.line = line; }

  async ask(command, size = 0, ms = 1000) {
    await this.line.write([...command, 0x20]);
    const reply = await this.line.take(size + 2, ms);
    if (!reply || reply[0] !== 0x14 || reply[size + 1] !== 0x10) throw new Error(SILENT_ARDUINO);
    return reply.slice(1, -1);
  }

  async start() {
    for (let i = 0; i < 6; i++) {
      this.line.bytes.length = 0;
      try { await this.ask([0x30], 0, 250); } catch (e) { if (!this.line.on) throw e; continue; }
      await pause(50);  // the answers to the calls before this one
      this.line.bytes.length = 0;
      return true;
    }
    return false;
  }

  signature() { return this.ask([0x75], 3); }
  async enter() { await this.ask([0x50]); }
  async at(address) { await this.ask([0x55, (address >> 1) & 0xff, address >> 9]); }
  async write(data) { await this.ask([0x64, data.length >> 8, data.length & 0xff, 0x46, ...data], 0, 3000); }
  async read(size) { return this.ask([0x74, size >> 8, size & 0xff, 0x46], size, 3000); }
  async leave() { await this.ask([0x51]); }
}

// Mega 2560: AVR068's STK500v2, in numbered and checked messages
class Stk500v2 {
  static speeds = [115200];
  static page = 256;
  static signatures = [[0x1e, 0x98, 0x01]];

  constructor(line) { this.line = line; this.count = 0; }

  async ask(body, ms = 1000) {
    const count = this.count = (this.count + 1) & 0xff;
    const message = [0x1b, count, body.length >> 8, body.length & 0xff, 0x0e, ...body];
    await this.line.write([...message, message.reduce((sum, b) => sum ^ b, 0)]);
    const head = await this.line.take(5, ms);
    if (!head || head[0] !== 0x1b || head[1] !== count || head[4] !== 0x0e) throw new Error(SILENT_ARDUINO);
    const rest = await this.line.take(head[2] * 256 + head[3] + 1, ms);
    if (!rest || [...head, ...rest].reduce((sum, b) => sum ^ b, 0) || rest[0] !== body[0] || rest[1] !== 0) throw new Error(SILENT_ARDUINO);
    return rest.slice(2, -1);
  }

  async start() {
    for (let i = 0; i < 6; i++) {
      this.line.bytes.length = 0;
      try { await this.ask([0x01], 250); return true; } catch (e) { if (!this.line.on) throw e; }
    }
    return false;
  }

  async signature() {
    const bytes = [];
    for (const i of [0, 1, 2]) bytes.push((await this.ask([0x1d, 4, 4, 0, 0x30, 0, i, 0])).at(-2));
    return bytes;
  }

  async enter() { await this.ask([0x10, 200, 100, 25, 32, 0, 0x53, 3, 0xac, 0x53, 0, 0]); }

  async at(address) {
    const word = address >> 1;
    await this.ask([0x06, 0x80 | (word >> 24), (word >> 16) & 0xff, (word >> 8) & 0xff, word & 0xff]);
  }

  async write(data) { await this.ask([0x13, data.length >> 8, data.length & 0xff, 0xc1, 10, 0x40, 0x4c, 0x20, 0, 0, ...data], 3000); }
  async read(size) { return (await this.ask([0x14, size >> 8, size & 0xff, 0x20], 3000)).slice(0, size); }
  async leave() { await this.ask([0x11, 1, 1]); }
}

async function writeArduino(port, Protocol, data, tell) {
  let line = null;
  let board = null;
  try {
    for (const speed of Protocol.speeds) {
      line = new SerialLine(port);
      await line.open(speed);
      await resetArduino(line);
      board = new Protocol(line);
      if (await board.start()) break;
      board = null;
      await line.close();
    }
    if (!board) throw new Error(SILENT_ARDUINO);
    const signature = await board.signature();
    if (!Protocol.signatures.some((s) => s.every((b, i) => b === signature[i]))) {
      throw new Error(T("Cette carte n'est pas celle du projet : sa puce est différente. Rien n'a été écrit."));
    }
    await board.enter();
    const pages = [];
    for (let at = 0; at < data.length; at += Protocol.page) {
      const page = new Uint8Array(Protocol.page).fill(0xff);
      page.set(data.subarray(at, at + Protocol.page));
      pages.push([at, page]);
    }
    for (const [i, [at, page]] of pages.entries()) {
      await board.at(at);
      await board.write(page);
      tell((i + 1) / pages.length / 2);
    }
    for (const [i, [at, page]] of pages.entries()) {
      await board.at(at);
      const written = await board.read(page.length);
      if (page.some((b, k) => b !== written[k])) throw new Error(T("La carte n'a pas gardé le programme tel qu'il a été envoyé. Recommence, avec un autre câble USB si ça se répète."));
      tell(0.5 + (i + 1) / pages.length / 2);
    }
    await board.leave();
  } finally {
    if (line && line.on) await line.close();
  }
}

// --- ESP32 and ESP8266 ---------------------------------------------------------------------

function loadEsptool() {
  if (window.ESPTOOL) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "/esptool.js";
    script.onload = resolve;
    script.onerror = () => reject(new Error(T("L'outil d'envoi ne s'est pas chargé. Recharge la page et recommence.")));
    document.head.append(script);
  });
}

async function writeEsp(port, image, tell, log) {
  await loadEsptool();
  await openPort(port, 115200);  // says what is wrong when it does not open
  await port.close();
  const transport = new window.ESPTOOL.Transport(port);
  const terminal = { clean() {}, writeLine: log, write: log };
  const loader = new window.ESPTOOL.ESPLoader({ transport, baudrate: 460800, romBaudrate: 115200, terminal });
  try {
    try {
      await loader.main();
    } catch (e) {
      log(String(e && e.message));
      throw new Error(T("La carte ne passe pas en mode envoi. Tiens son bouton BOOT (ou FLASH) enfoncé, relance l'envoi, et lâche-le quand l'écriture commence."));
    }
    const found = loader.chip.CHIP_NAME;
    if (found.toLowerCase().replaceAll("-", "") !== image.chip) {
      await loader.after("hard_reset");
      throw new Error(T`Cette carte n'est pas celle du projet : elle a une puce ${found}. Rien n'a été écrit.`);
    }
    const files = image.parts.map((p) => ({ address: p.address, data: p.bytes }));
    const total = files.reduce((sum, f) => sum + f.data.length, 0);
    const before = files.map((_, i) => files.slice(0, i).reduce((sum, f) => sum + f.data.length, 0));
    const flashSize = (await loader.detectFlashSize()) ? "detect" : "keep";
    try {
      await loader.writeFlash({
        fileArray: files, flashMode: "keep", flashFreq: "keep", flashSize, eraseAll: false, compress: true,
        reportProgress: (i, written) => tell(Math.min(1, (before[i] + written) / total)),
      });
    } catch (e) {
      log(String(e && e.message));
      if (/doesn't fit/.test(e.message)) throw new Error(T("Le programme est trop gros pour la mémoire de cette carte."));
      throw new Error(T`L'écriture s'est arrêtée en route (${e.message}). Recommence, avec un autre câble USB si ça se répète.`);
    }
    await loader.after("hard_reset");
  } finally {
    try { await transport.disconnect(); } catch { /* unplugged */ }
  }
}

// image: what send_image gave, its parts as bytes. tell(0 to 1), log(a line of the tool)
async function writeBoard(port, image, tell, log) {
  if (image.tool === "esp") return writeEsp(port, image, tell, log);
  return writeArduino(port, image.tool === "stk500v2" ? Stk500v2 : Stk500v1, image.parts[0].bytes, tell);
}
