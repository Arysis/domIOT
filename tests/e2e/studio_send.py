#!/usr/bin/env python3
"""The program on a real board, from the studio's page (ADR 0028): « Envoyer sur ma carte »
builds it and writes it over Web Serial. The browser's serial port is a stand-in that leads
to what answers for the board here:

- ESP32-C3 and ESP32: their real boot ROM in the emulator, in download mode;
- Uno, Nano and Mega: their real bootloaders, on simavr (emulators/avr/test/bootloader.c),
  which then run the program;
- ESP8266: tests/fake_esp8266.py.

Then the board's flash is compared with the program. PlatformIO is a stand-in too. Needs
`pip install playwright` and its Chromium (or --chrome PATH), `domiot emulator install`, and
`make -C emulators/avr bootloader`; the bootloaders are downloaded from Arduino's repository.

    python3 tests/e2e/studio_send.py [--only esp8266,uno] [--screenshot FILE] [--chrome PATH]
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import ClassVar

from domiot import emulator

ROOT = Path(__file__).resolve().parents[2]
CORE = "https://raw.githubusercontent.com/arduino/ArduinoCore-avr/1.8.6/bootloaders/"
BOOTLOADERS = {
    "uno": (
        "optiboot/optiboot_atmega328.hex",
        "3fe5f1e25110ba20ca8ec7b520c1146417bcf864c80ebd960edeb16efa5b9a61",
    ),
    "nano": (
        "atmega/ATmegaBOOT_168_atmega328.hex",
        "947270356140fc43db70e0bf86dee020df5f2117d8fc0c303fbae76dff957876",
    ),
    "mega": (
        "stk500v2/stk500boot_v2_mega2560.hex",
        "081bd53f385df747b03bdafe7e154c1f72589f490be8138f3c4cc5517c93253b",
    ),
}

# `pio run` gives the program prepared by this test, and keeps what it was asked
PIO = """\
#!{python}
import json, os, pathlib, shutil, sys
env = sys.argv[sys.argv.index("-e") + 1]
build = pathlib.Path(".pio/build").resolve() / env
if sys.argv[1] == "run":
    print("Compiling .pio/build/" + env + "/src/main.cpp.o", flush=True)
    shutil.copytree({images!r}, build, dirs_exist_ok=True)
    secrets = pathlib.Path("secrets.ini")
    asked = {{"env": env, "folder": os.getcwd(),
              "secrets": secrets.read_text(encoding="utf-8") if secrets.exists() else None}}
    pathlib.Path({asked!r}).write_text(json.dumps(asked), encoding="utf-8")
else:
    first = "0x1000" if "esp32dev" in pathlib.Path("platformio.ini").read_text() else "0x0"
    images = [{{"offset": first, "path": str(build / "bootloader.bin")}},
              {{"offset": "0x8000", "path": str(build / "partitions.bin")}}]
    print(json.dumps({{env: {{"prog_path": str(build / "firmware.elf"),
          "extra": {{"flash_images": images, "application_offset": "0x10000"}}}}}}))
"""

# The part of Web Serial that the page uses, as strict as the browser's: a port with a
# stream still held does not close, and one that is open does not open
SERIAL = """
class FakePort {
  async open({ baudRate }) {
    if (this.opened) throw new DOMException("already open", "InvalidStateError");
    if (!await boardOpen(baudRate)) throw new DOMException("Failed to open serial port.", "NetworkError");
    this.opened = true;
  }
  get readable() {
    if (!this.opened) return null;
    if (!this.input || this.input.over) {
      const input = { over: false };
      input.stream = new ReadableStream({
        pull: async (to) => {
          for (;;) {
            if (input.over) return;
            const text = await boardRead();
            if (text) { to.enqueue(Uint8Array.from(atob(text), (c) => c.charCodeAt(0))); return; }
            await new Promise((resolve) => setTimeout(resolve, 2));
          }
        },
        cancel: () => { input.over = true; },
      }, { highWaterMark: 0 });
      this.input = input;
    }
    return this.input.stream;
  }
  get writable() {
    if (!this.opened) return null;
    this.output ||= new WritableStream({ write: (bytes) => boardWrite(btoa(String.fromCharCode(...bytes))) });
    return this.output;
  }
  async setSignals({ dataTerminalReady: dtr = null, requestToSend: rts = null }) { await boardSignals(dtr, rts); }
  getInfo() { return {}; }
  async close() {
    if (this.input?.stream.locked || this.output?.locked) throw new TypeError("a stream is locked");
    if (this.input) this.input.over = true;
    this.input = this.output = null;
    this.opened = false;
    await boardClose();
  }
}
const port = new FakePort();
Object.defineProperty(navigator, "serial", { value: {
  requestPort: async () => {
    if (!await boardChosen()) throw new DOMException("No port selected by the user.", "NotFoundError");
    return port;
  },
} });
"""


class Board:
    """What is at the other end of the USB cable."""

    proc: subprocess.Popen[bytes]
    speed: int | None = None  # the only one it answers at, or any
    busy = False
    baud = 0
    dtr = False

    def __init__(self, folder: Path):
        self.flash = folder / "board-flash.bin"

    def open(self, baud: int) -> bool:
        if self.busy:
            return False
        self.baud = baud
        self.signals(True, True)  # as an operating system does
        return True

    def signals(self, dtr: bool | None, rts: bool | None) -> None:
        """DTR and RTS: a reset on the Arduinos."""

    def write(self, data: bytes) -> None:
        raise NotImplementedError

    def read(self) -> bytes:
        raise NotImplementedError

    def unplug(self) -> bytes:
        """What its flash holds."""
        raise NotImplementedError


class OverTcp(Board):
    sock: socket.socket

    def connect(self, port: int) -> None:
        for _ in range(100):
            with contextlib.suppress(OSError):
                self.sock = socket.create_connection(("127.0.0.1", port))
                self.sock.setblocking(False)
                return
            time.sleep(0.1)
        raise SystemExit("the board does not answer")

    def write(self, data: bytes) -> None:
        self.sock.setblocking(True)
        self.sock.sendall(data)
        self.sock.setblocking(False)

    def read(self) -> bytes:
        with contextlib.suppress(BlockingIOError):
            return self.sock.recv(65536)
        return b""


class Esp8266(OverTcp):
    def __init__(self, folder: Path):
        super().__init__(folder)
        fake = [sys.executable, str(ROOT / "tests" / "fake_esp8266.py"), str(self.flash)]
        self.proc = subprocess.Popen(fake, stdout=subprocess.PIPE)
        assert self.proc.stdout is not None
        self.connect(int(self.proc.stdout.readline()))

    def unplug(self) -> bytes:
        self.sock.close()
        self.proc.wait(10)
        return self.flash.read_bytes()


class Esp32(OverTcp):
    """The emulator with its strapping pins set for download, as BOOT and a reset do."""

    MACHINES: ClassVar = {
        "esp32c3": ("esp32c3", "driver=esp32c3.gpio,property=strap_mode,value=0x02"),
        "esp32": ("esp32-picsimlab", "driver=esp32.gpio,property=strap_mode,value=0x0f"),
    }

    def __init__(self, folder: Path, chip: str):
        super().__init__(folder)
        self.flash.write_bytes(b"\xff" * (4 << 20))
        qemu = emulator.find_qemu(None, emulator.CHIPS[chip])
        roms = emulator.rom_dir(qemu, emulator.CHIPS[chip])
        machine, strap = self.MACHINES[chip]
        with socket.create_server(("127.0.0.1", 0)) as free:
            port = free.getsockname()[1]
        self.proc = subprocess.Popen(
            [str(qemu), *(["-L", str(roms)] if roms else []), "-nographic", "-machine", machine,
             "-drive", f"file={self.flash},if=mtd,format=raw", "-global", strap,
             "-serial", f"tcp:127.0.0.1:{port},server,nowait", "-monitor", "none"],
            stdout=subprocess.DEVNULL,
        )  # fmt: skip
        self.connect(port)

    def unplug(self) -> bytes:
        self.proc.terminate()
        self.proc.wait(20)
        return self.flash.read_bytes()


class Arduino(Board):
    heard = False

    def __init__(self, folder: Path, name: str):
        super().__init__(folder)
        path, digest = BOOTLOADERS[name]
        with urllib.request.urlopen(CORE + path, timeout=60) as reply:
            data = reply.read()
        assert hashlib.sha256(data).hexdigest() == digest, f"{path}: another file"
        boot = folder / "bootloader.hex"
        boot.write_bytes(data)
        self.speed = 57600 if name == "nano" else 115200
        mcu = "atmega2560" if name == "mega" else "atmega328p"
        self.proc = subprocess.Popen(
            [str(ROOT / "emulators/avr/build/bootloader"), mcu, str(boot), str(self.flash)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
        )  # fmt: skip
        assert self.proc.stdout is not None
        os.set_blocking(self.proc.stdout.fileno(), False)
        time.sleep(0.5)

    def open(self, baud: int) -> bool:
        if baud == self.speed:  # its bootloader heard: the program after it talks at 115200
            self.heard = True
        return super().open(baud)

    def noise(self) -> bool:
        return self.baud != self.speed and not self.heard

    def signals(self, dtr: bool | None, rts: bool | None) -> None:
        if dtr and not self.dtr:
            self.proc.send_signal(signal.SIGUSR1)
        self.dtr = self.dtr if dtr is None else dtr

    def write(self, data: bytes) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(b"\xf8" * (len(data) // 2) if self.noise() else data)

    def read(self) -> bytes:
        assert self.proc.stdout is not None
        data = self.proc.stdout.read() or b""
        return b"\xf8" * (len(data) // 2) if self.noise() else data

    def unplug(self) -> bytes:
        assert self.proc.stdin is not None
        self.proc.stdin.close()
        assert self.proc.wait(20) == 0
        return self.flash.read_bytes()


def esp_image(chip_id: int, size: int, entry: int = 0x40080000) -> bytes:
    head = bytes([0xE9, 1, 2, 0x20]) + entry.to_bytes(4, "little") + bytes(4)
    head += chip_id.to_bytes(2, "little")
    body = b"".join(b"%d domIOT " % n * 3 for n in range(size // 20))
    return head + body[: size - len(head)]


def avr_program(size: int) -> bytes:
    """A program that says OK on the serial port at 115200, then what makes it long."""
    words = []
    for register, value in ((0xC0, 2), (0xC4, 16), (0xC1, 8), (0xC6, ord("O")), (0xC6, ord("K"))):
        words += [0xE000 | (value & 0xF0) << 4 | value & 0xF, 0x9300, register]
    code = b"".join(w.to_bytes(2, "little") for w in [*words, 0, 0xCFFE])
    return (code + bytes(n * 7 & 0xFF for n in range(size)))[:size]


def intel_hex(data: bytes) -> str:
    lines = []
    for at in range(0, len(data), 16):
        if at % 0x10000 == 0:
            lines.append(bytes([2, 0, 0, 2]) + (at >> 4).to_bytes(2, "big"))
        lines.append(bytes([len(data[at : at + 16])]) + (at & 0xFFFF).to_bytes(2, "big") + b"\0")
        lines[-1] += data[at : at + 16]
    records = [":" + (r + bytes([-sum(r) & 0xFF])).hex().upper() for r in lines]
    return "\n".join([*records, ":00000001FF", ""])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="", help="some of the boards, with commas")
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--chrome", help="a Chrome to use instead of Playwright's Chromium")
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    folder = Path(tempfile.mkdtemp())
    root, tools, images = folder / "projets", folder / "bin", folder / "images"
    asked = folder / "asked.json"
    tools.mkdir()
    pio = PIO.format(python=sys.executable, images=str(images), asked=str(asked))
    (tools / "pio").write_text(pio, encoding="utf-8")
    (tools / "pio").chmod(0o755)
    root.mkdir()
    shutil.copytree(
        ROOT / "examples" / "boite-aux-lettres", root / "boite",
        ignore=shutil.ignore_patterns(".domiot", ".pio", "secrets.ini"),
    )  # fmt: skip
    server = subprocess.Popen(
        [sys.executable, "-m", "domiot", "studio", str(root), "--no-browser"],
        stdout=subprocess.PIPE, text=True,
        env={**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"},
    )  # fmt: skip
    plugged: list[Board] = []
    chosen = [True]

    def builds(chip: str) -> dict[int, bytes]:
        """The files of the build to come, and what the flash must hold after it."""
        shutil.rmtree(images, ignore_errors=True)
        images.mkdir()
        if chip in BOOTLOADERS:
            program = avr_program(70_000 if chip == "mega" else 9_001)
            (images / "firmware.hex").write_text(intel_hex(program), encoding="ascii")
            return {0: program}
        if chip in ("esp8266", "pico"):
            program = esp_image(0, 300_001, entry=0x40100000)
            (images / "firmware.bin").write_bytes(program)
            return {0: program}
        chip_id = {"c3": 5, "esp32": 0}[chip]
        parts = {
            "bootloader": (0x1000 if chip == "esp32" else 0, esp_image(chip_id, 17_000)),
            "partitions": (0x8000, b"\xaa\x50" + b"domiot" * 500),
            "firmware": (0x10000, esp_image(chip_id, 400_001)),
        }
        for name, (_, data) in parts.items():
            (images / f"{name}.bin").write_bytes(data)
        return dict(parts.values())

    try:
        assert server.stdout is not None
        line = server.stdout.readline()
        if " at " not in line:
            print(f"domiot studio did not print its link: {line!r}")
            return 1
        url = line.split(" at ", 1)[1].strip()
        errors: list[str] = []
        with sync_playwright() as pw:
            launch = {"executable_path": args.chrome} if args.chrome else {}
            browser = pw.chromium.launch(**launch)
            page = browser.new_page(locale="fr-FR", viewport={"width": 1400, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: m.type == "error" and errors.append(m.text))
            page.set_default_timeout(20000)
            page.expose_function("boardChosen", lambda: chosen[0])
            page.expose_function("boardOpen", lambda baud: plugged[-1].open(baud))
            page.expose_function("boardClose", lambda: None)
            page.expose_function("boardSignals", lambda d, r: plugged[-1].signals(d, r))
            page.expose_function(
                "boardWrite", lambda text: plugged[-1].write(base64.b64decode(text))
            )
            page.expose_function("boardRead", lambda: base64.b64encode(plugged[-1].read()).decode())
            page.add_init_script(SERIAL)
            page.goto(url)

            def shot(name: str) -> None:
                if args.screenshot:
                    args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                    stem = f"{args.screenshot.stem}-{name}"
                    page.screenshot(path=str(args.screenshot.with_stem(stem)))

            def new(name: str, chip: str) -> None:
                if page.locator("#workshop").is_visible():
                    page.click("#go-home")
                page.fill("#new-name", name)
                page.select_option("#new-chip", chip)
                page.click("#new-form button[type=submit]")
                page.wait_for_selector("#state.saved")

            def said(words: str, where: str = "#send-text", ms: float = 60_000) -> None:
                try:
                    page.wait_for_selector(f'{where}:has-text("{words}")', timeout=ms)
                except Exception:
                    print("the dialog says:", page.locator("#send-box").inner_text())
                    raise

            def plug(chip: str) -> Board:
                board: Board
                if chip in BOOTLOADERS:
                    board = Arduino(folder, chip)
                elif chip == "esp8266":
                    board = Esp8266(folder)
                else:
                    board = Esp32(folder, "esp32c3" if chip == "c3" else chip)
                plugged.append(board)
                return board

            def holds(flash: bytes, parts: dict[int, bytes]) -> None:
                for at, data in parts.items():
                    assert flash[at : at + len(data)] == data, f"at {at:#x}"

            every = ["esp8266", "c3", "esp32", "uno", "nano", "mega"]
            for chip in [c for c in every if not args.only or c in args.only.split(",")]:
                start = time.monotonic()
                parts = builds(chip)
                new(f"carte-{chip}", chip)
                if chip == "esp8266":  # ▶ says why it does not play
                    page.click("#run")
                    page.wait_for_selector("#run-note:has-text('ne se simule pas')")
                    shot("esp8266")
                board = plug(chip)
                page.click("#send")
                said("Le programme est prêt")
                shot("ready")
                page.click("#send-go")
                said("C'est fait")
                if chip in BOOTLOADERS:  # the real board restarted with the program
                    said("OK", "#send-out", 20_000)
                shot("done")
                page.click("#send-close")
                holds(board.unplug(), parts)
                print(f"{chip}: written and read back, {time.monotonic() - start:.0f} s")

            if not args.only:
                # Another chip than the project's: nothing is written
                builds("c3")
                new("autre-puce", "c3")
                board = plug("esp8266")
                chosen[0] = False
                page.click("#send")
                said("Le programme est prêt")
                page.click("#send-go")
                said("Aucune carte choisie", "#send-error")
                chosen[0], board.busy = True, True
                page.click("#send-go")
                said("Ce port ne s'ouvre pas", "#send-error")
                board.busy = False
                page.click("#send-go")
                said("elle a une puce ESP8266", "#send-error")
                shot("other-chip")
                page.click("#send-close")
                assert set(board.unplug()) == {0xFF}
                print("another chip: refused")

                # A Pico takes a file
                program = builds("pico")[0]
                new("carte-pico", "pico")
                page.click("#send")
                said("BOOTSEL")
                with page.expect_download() as download:
                    page.click("#send-go")
                assert download.value.suggested_filename == "carte-pico.uf2"
                blocks = Path(download.value.path()).read_bytes()
                assert len(blocks) == 512 * -(-len(program) // 256)
                written = b"".join(blocks[i + 32 : i + 288] for i in range(0, len(blocks), 512))
                assert written.rstrip(b"\0") == program.rstrip(b"\0")
                page.click("#send-close")
                print("pico: its .uf2 file")

                # The mailbox: the real Wi-Fi is asked, and stays out of the project
                import json

                builds("c3")
                page.click("#go-home")
                page.click(".projects button:has-text('boite')")
                page.wait_for_selector("#state.saved")
                page.click("#send")
                said("donne le tien")
                for field in ("wifi_ssid", "wifi_password", "mqtt_host", "mqtt_password"):
                    page.fill(f"[data-field={field}]", f"mon-{field}")
                page.fill("[data-field=wifi_password]", 'avec "espace')
                shot("network")
                page.click("#send-go")
                said("wifi_password", "#send-error")
                page.fill("[data-field=wifi_password]", "secret-du-wifi")
                page.click("#send-go")
                said("Le programme est prêt")
                built = json.loads(asked.read_text(encoding="utf-8"))
                assert built["env"] == "real"
                assert "wifi_ssid = mon-wifi_ssid\n" in built["secrets"]
                assert "wifi_password = secret-du-wifi\n" in built["secrets"]
                assert Path(built["folder"]) == root / "boite/.domiot/board/firmware"
                page.click("#send-close")
                for path in (root / "boite").rglob("*"):
                    inside = path.relative_to(root / "boite").parts[0] == ".domiot"
                    if path.is_file() and not inside:
                        assert b"secret-du-wifi" not in path.read_bytes(), path
                print("the mailbox: built with the real network, in a copy")
            browser.close()
        assert not errors, errors
    finally:
        server.terminate()
        server.wait(20)
        for board in plugged:
            if board.proc.poll() is None:
                board.proc.kill()
        shutil.rmtree(folder, ignore_errors=True)
    print("OK: programs written on boards from the studio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
