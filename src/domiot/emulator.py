"""The emulator side of a run: files QEMU needs, its command line and QMP.

The emulator is ``qemu-system-riscv32`` built from DomIOT-qemu
(https://github.com/Arysis/DomIOT-qemu, branch domiot/main): the machine
``esp32c3-picsimlab`` with deep sleep, the time gate and pause-on-sleep.
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import shutil
import socket
import struct
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

QEMU_NAME = "qemu-system-riscv32"
ROM_NAME = "esp32c3-rom.bin"
FLASH_SIZE = 4 * 1024 * 1024
# Arduino-ESP32 on the ESP32-C3: where each piece goes in flash
FLASH_LAYOUT = (
    (0x0, "bootloader.bin"),
    (0x8000, "partitions.bin"),
    (0xE000, "boot_app0.bin"),
    (0x10000, "firmware.bin"),
)
EFUSE_BASE = 0x2C  # EFUSE_RD_WR_DIS: first register stored in the eFuse file


class SetupError(Exception):
    """Something the run needs is missing; the message says how to get it."""


# --- Files ---------------------------------------------------------------------------


def find_qemu(given: str | None) -> Path:
    """The emulator: --qemu, then DOMIOT_QEMU, then qemu-system-riscv32 on the PATH."""
    candidates = [given, os.environ.get("DOMIOT_QEMU"), shutil.which(QEMU_NAME)]
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate)
        if path.is_dir():
            for name in (QEMU_NAME, QEMU_NAME + ".exe"):
                if (path / name).is_file():
                    return path / name
        elif path.is_file():
            return path
        elif candidate in (given, os.environ.get("DOMIOT_QEMU")):
            raise SetupError(f"emulator not found: {candidate}")
    raise SetupError(
        f"emulator not found. Give its path with --qemu (the {QEMU_NAME} built from "
        "https://github.com/Arysis/DomIOT-qemu), or set DOMIOT_QEMU, or put it on the PATH."
    )


def rom_dir(qemu: Path) -> Path | None:
    """The folder of the ESP32-C3 ROM, for -L, when it is next to the emulator."""
    for folder in (qemu.parent, qemu.parent / "pc-bios", qemu.parent.parent / "pc-bios"):
        if (folder / ROM_NAME).is_file():
            return folder
    return None


def make_efuse(path: Path, mac: bytes = bytes([0x02, 0xD0, 0x10, 0, 0, 1])) -> None:
    """An eFuse file for chip rev v0.3 and block rev v1.3, which ESP-IDF 5 and 6 accept.

    The same as tools/phase0/make_efuse_c3.py, which the CI uses without installing
    domIOT.
    """
    data = bytearray(1024)
    data[0x44 - EFUSE_BASE : 0x44 - EFUSE_BASE + 6] = mac  # EFUSE_RD_MAC_SPI_SYS_0/1
    struct.pack_into("<I", data, 0x50 - EFUSE_BASE, (3 << 18) | (3 << 24))  # wafer/blk minor
    struct.pack_into("<I", data, 0x6C - EFUSE_BASE, 1)  # BLK_VERSION_MAJOR
    path.write_bytes(data)


def platformio_home() -> Path:
    return Path(os.environ.get("PLATFORMIO_CORE_DIR") or Path.home() / ".platformio")


def find_boot_app0() -> Path | None:
    packages = platformio_home() / "packages"
    if not packages.is_dir():
        return None
    found = sorted(packages.glob("framework-arduinoespressif32*/tools/partitions/boot_app0.bin"))
    return found[0] if found else next(packages.rglob("boot_app0.bin"), None)


def merge_flash(build: Path, out: Path, boot_app0: Path | None = None) -> None:
    """One 4 MB flash image from a PlatformIO build folder, like esptool merge-bin."""
    image = bytearray(b"\xff" * FLASH_SIZE)
    for offset, name in FLASH_LAYOUT:
        part = boot_app0 if name == "boot_app0.bin" else build / name
        if part is None or not part.is_file():
            raise SetupError(f"{name} not found (looked in {part or 'PlatformIO packages'})")
        data = part.read_bytes()
        if offset + len(data) > FLASH_SIZE:
            raise SetupError(f"{name} does not fit in 4 MB of flash at 0x{offset:x}")
        image[offset : offset + len(data)] = data
    out.write_bytes(image)


def default_env(firmware: Path) -> str:
    """default_envs of platformio.ini, else the first [env:...]."""
    ini = firmware / "platformio.ini"
    first = None
    if ini.is_file():
        for line in ini.read_text(encoding="utf-8").splitlines():
            line = line.split(";", 1)[0].strip()
            if line.startswith("default_envs") and "=" in line:
                return line.split("=", 1)[1].split(",")[0].strip()
            if first is None and line.startswith("[env:"):
                first = line[5:].rstrip("]").strip()
    if first is None:
        raise SetupError(f"no PlatformIO environment in {ini}")
    return first


def find_pio() -> str | None:
    for name in ("pio", "platformio"):
        if found := shutil.which(name):
            return found
    home_bin = platformio_home() / "penv" / ("Scripts" if os.name == "nt" else "bin")
    for name in ("pio", "pio.exe", "platformio", "platformio.exe"):
        if (home_bin / name).is_file():
            return str(home_bin / name)
    return None


def build_firmware(firmware: Path, env: str, build: bool, say: Callable[[str], None]) -> Path:
    """Build with PlatformIO when it is installed, and return the build folder."""
    folder = firmware / ".pio" / "build" / env
    pio = find_pio() if build else None
    if pio:
        say(f"Building the firmware: pio run -e {env} (in {firmware})")
        done = subprocess.run([pio, "run", "-e", env], cwd=firmware, check=False)
        if done.returncode:
            raise SetupError(f"the firmware build failed (pio run -e {env})")
    if not (folder / "firmware.bin").is_file():
        hint = (
            "install PlatformIO (pip install platformio) so that domiot can build it"
            if not pio
            else "the build did not produce it"
        )
        raise SetupError(
            f"no firmware in {folder}: {hint}, or give a ready flash image with --flash"
        )
    if not pio and build:
        say(f"PlatformIO not found: using the firmware already built in {folder}")
    return folder


# --- QMP ---------------------------------------------------------------------------


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


class Qmp:
    """A QMP client over TCP; events go to a queue, commands wait for their reply."""

    def __init__(self, port: int, events: queue.Queue, alive: Callable[[], bool]):
        end = time.monotonic() + 30
        while True:
            try:
                self.sock = socket.create_connection(("127.0.0.1", port), timeout=2)
                break
            except OSError:
                if not alive() or time.monotonic() > end:
                    raise SetupError("could not connect to the emulator's QMP socket") from None
                time.sleep(0.1)
        self.sock.settimeout(None)
        self.file = self.sock.makefile("rw", encoding="utf-8", newline="\n")
        self.events = events
        self.replies: queue.Queue = queue.Queue()
        self.lock = threading.Lock()
        self.file.readline()  # greeting
        threading.Thread(target=self._read, name="qmp", daemon=True).start()
        self.command("qmp_capabilities")

    def _read(self) -> None:
        try:
            for line in self.file:
                message = json.loads(line)
                if "event" in message:
                    self.events.put(("qmp", message))
                else:
                    self.replies.put(message)
        except (OSError, ValueError):
            pass
        self.replies.put({"error": {"desc": "QMP connection closed"}})

    def command(self, execute: str, **arguments: Any) -> Any:
        with self.lock:
            self.file.write(json.dumps({"execute": execute, "arguments": arguments}) + "\n")
            self.file.flush()
            reply = self.replies.get(timeout=60)
        if "error" in reply:
            raise RuntimeError(f"QMP {execute}: {reply['error'].get('desc', reply['error'])}")
        return reply.get("return")

    def get(self, path: str, prop: str) -> Any:
        return self.command("qom-get", path=path, property=prop)

    def set(self, path: str, prop: str, value: Any) -> None:
        self.command("qom-set", path=path, property=prop, value=value)

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


# --- The machine -----------------------------------------------------------------------


def qemu_command(
    qemu: Path,
    flash: Path,
    efuse: Path,
    qmp_port: int,
    seed: int | None = None,
    extra: list[str] | None = None,
) -> list[str]:
    cmd = [
        str(qemu),
        "-M",
        "esp32c3-picsimlab",
        "-S",  # paused until the orchestrator has armed the time gate
        "-display",
        "none",
        # "mon:" matters: a plain stdio serial stays silent when stdin is not a tty
        "-serial",
        "mon:stdio",
        "-icount",
        "shift=3,align=off,sleep=on",
        "-drive",
        f"file={flash},if=mtd,format=raw,snapshot=on",
        "-drive",
        f"file={efuse},if=none,format=raw,id=efuse,snapshot=on",
        "-global",
        "driver=nvram.esp32c3.efuse,property=drive,value=efuse",
        "-global",
        "driver=timer.esp32c3.timg,property=wdt_disable,value=true",
        "-global",
        "driver=misc.esp32c3.rtc_cntl,property=sleep-mode,value=jump",
        "-global",
        "driver=misc.esp32c3.rtc_cntl,property=pause-on-sleep,value=on",
        "-qmp",
        f"tcp:127.0.0.1:{qmp_port},server=on,wait=off",
        "-nic",
        "user,model=esp32c3_wifi,net=192.168.4.0/24",
    ]
    if (rom := rom_dir(qemu)) is not None:
        cmd += ["-L", str(rom)]
    if seed is not None:
        cmd += ["-seed", str(seed)]
    return cmd + list(extra or [])


class Machine:
    """QEMU running the firmware; serial lines and QMP events land in one queue."""

    def __init__(self, cmd: list[str], inbox: queue.Queue, qmp_port: int):
        self.cmd = cmd
        self.inbox = inbox
        # Ctrl+C goes to domiot only, which then stops QEMU cleanly
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=flags,
            start_new_session=os.name != "nt",
        )
        threading.Thread(target=self._read, name="serial", daemon=True).start()
        try:
            self.qmp = Qmp(qmp_port, inbox, self.alive)
        except BaseException:
            self.close()
            raise

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for raw in self.proc.stdout:
            self.inbox.put(("serial", raw.decode("utf-8", "replace").rstrip("\r\n")))
        self.inbox.put(("exit", self.proc.wait()))

    def alive(self) -> bool:
        return self.proc.poll() is None

    # The parts of the machine domIOT drives
    def clock(self) -> int:
        value: int = self.qmp.get("/machine/timegate", "clock-ns")
        return value

    def gate(self, deadline_ns: int) -> None:
        self.qmp.set("/machine/timegate", "deadline-ns", deadline_ns)

    def gate_fired(self) -> int:
        value: int = self.qmp.get("/machine/timegate", "fired")
        return value

    def rtc(self, prop: str) -> Any:
        return self.qmp.get("/machine/rtccntl", prop)

    def set_pin(self, pin: int, level: bool) -> None:
        self.qmp.set("/machine/gpio", f"gpio{pin}", level)

    def resume(self) -> None:
        self.qmp.command("cont")

    def close(self) -> None:
        if hasattr(self, "qmp"):
            with contextlib.suppress(Exception):  # already gone
                self.qmp.command("quit")
            self.qmp.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
