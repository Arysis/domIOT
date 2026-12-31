"""The emulator side of a run: files QEMU needs, its command line and QMP.

The emulator is ``qemu-system-riscv32`` built from DomIOT-qemu
(https://github.com/Arysis/DomIOT-qemu, branch domiot/main): the machine
``esp32c3-picsimlab`` with deep sleep, the time gate, pause-on-sleep, fast idle,
the serial lines and the wake-ups as QMP events (DOMIOT_SERIAL, DOMIOT_WAKE).
``domiot emulator install`` puts the tested pre-release in domIOT's data folder.

domiot drives the machine over one of two links (``--link``):

- ``qmp``: QEMU's monitor protocol, polling QOM properties at each pause;
- ``bridge``: DomIOT-qemu's ``domiot-bridge`` object (ADR 0011), one JSON object
  per line; each pause comes with the machine's state, so domiot asks nothing.

Both go the other way round from QEMU's habit: domiot listens on a port of its
own and QEMU connects to it (``-qmp tcp:127.0.0.1:PORT``, or a socket chardev for
the bridge). The port is held from the start, and QEMU listens on nothing that
another program could use to drive it (phase 1 review, finding 21; ADR 0012).
"""

from __future__ import annotations

import collections
import contextlib
import hashlib
import json
import os
import queue
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from . import adc, buildcache, emulator_release

QEMU_SOURCE = "https://github.com/Arysis/DomIOT-qemu (branch domiot/main)"


@dataclass(frozen=True)
class Chip:
    """What differs from one emulated chip to the other: the emulator, and for QEMU its
    machine, the ROM it loads and the names of its devices."""

    name: str  # the board file's chip
    target: str  # its archive (emulator_release.TARGETS)
    qemu: str
    machine: str = ""
    rom: str = ""
    device: str = ""  # the prefix of its QEMU devices (misc.<device>.rtc_cntl)
    wifi_model: str = ""
    efuse: bool = False  # domiot writes its eFuse file (the MAC ESPHome needs)
    sleep: bool = True  # its RTC skips deep sleeps on the virtual clock (domIOT's port)
    program: str = ""  # domIOT's own emulators boot PlatformIO's file: firmware<program>

    @property
    def own(self) -> bool:
        """Its program is one file, not a flash image: played by an emulator of domIOT's, in
        emulators/, not by QEMU, or by none (REAL_ONLY)."""
        return bool(self.program)

    @property
    def image(self) -> str:
        """What its emulator boots: a flash image, or the program."""
        return f"firmware{self.program}" if self.own else "flash.bin"


CHIPS = {
    "esp32c3": Chip(
        "esp32c3", "riscv32", "qemu-system-riscv32", "esp32c3-picsimlab", "esp32c3-rom.bin",
        "esp32c3", "esp32c3_wifi", True,
    ),
    # The classic ESP32 (M10, ADR 0018): its own eFuse defaults give a valid MAC
    "esp32": Chip(
        "esp32", "xtensa", "qemu-system-xtensa", "esp32-picsimlab", "esp32-v3-rom.bin",
        "esp32", "esp32_wifi", False,
    ),
    # The ESP32-S3 (M11): Espressif's machine, without Wi-Fi: its network is the
    # OpenCores Ethernet MAC (ESPHome's ethernet type OPENETH). No deep sleep yet
    "esp32s3": Chip(
        "esp32s3", "xtensa", "qemu-system-xtensa", "esp32s3", "esp32s3_rev0_rom.bin",
        "esp32s3", "open_eth", True, sleep=False,
    ),
    # Arduino's boards (ADR 0025): domiot-avr, in emulators/avr/
    "atmega328p": Chip("atmega328p", "avr", "domiot-avr", sleep=False, program=".hex"),
    "atmega2560": Chip("atmega2560", "avr", "domiot-avr", sleep=False, program=".hex"),
    # The Raspberry Pi Pico (ADR 0027): domiot-rp2040, in emulators/rp2040/
    "rp2040": Chip("rp2040", "rp2040", "domiot-rp2040", sleep=False, program=".bin"),
}  # fmt: skip
# Built and sent to the real board, never run here (ADR 0028)
REAL_ONLY = {"esp8266": Chip("esp8266", "", "", sleep=False, program=".bin")}
C3 = CHIPS["esp32c3"]
QEMU_NAME = C3.qemu
ROM_NAME = C3.rom


def chip_of(project: dict) -> Chip:
    """The emulated chip of the project's board (the ESP32-C3 without a board)."""
    from . import catalogue

    board = catalogue.boards().get(str(project.get("board") or ""))
    return (CHIPS | REAL_ONLY).get(board.chip if board else "esp32c3", C3)


FLASH_SIZE = 4 * 1024 * 1024
# Samples per i2s_in message: 4 hex digits each, well under the bridge's 64 KiB lines
I2S_IN_SAMPLES = 8000
EFUSE_BASE = 0x2C  # EFUSE_RD_WR_DIS: first register stored in the eFuse file
GATE = "/machine/timegate"
# What domiot drives, checked when the emulator starts
NEEDED = {
    GATE: ("deadline-ns", "fired", "clock-ns", "fast-idle", "serial-events", "net-activity-ns"),
    "/machine/rtccntl": (
        "sleep-state",
        "wake-deadline-ns",
        "wake-gpio-high",
        "wake-gpio-low",
        "wake-cause",
    ),
    "/machine/gpio": ("gpio0",),
}


LINKS = ("qmp", "bridge")
BRIDGE_VERSION = 1
BRIDGE_FEATURES = ("run_until", "sleep", "pins", "serial")
# The bridge's stop message gives the RTC's state under these names
BRIDGE_RTC = {
    "sleep-state": "sleep",
    "wake-deadline-ns": "wake_at",
    "wake-gpio-high": "gpio_high",
    "wake-gpio-low": "gpio_low",
}


class SetupError(Exception):
    """Something the run needs is missing; the message says how to get it."""


# --- Files ---------------------------------------------------------------------------


def _program_in(folder: Path, chip: Chip) -> Path | None:
    for name in (chip.qemu, chip.qemu + ".exe"):
        if (folder / name).is_file():
            return folder / name
    return None


def find_qemu(given: str | None, chip: Chip = C3) -> Path:
    """The emulator of the chip: --qemu, then DOMIOT_QEMU, then the one ``domiot
    emulator install`` put in domIOT's data folder, then the program on the PATH.

    --qemu and DOMIOT_QEMU may name a folder, or the emulator of another chip: the
    one of this chip is then looked for next to it (a build folder, or the bin
    folder of an archive).
    """
    installed = emulator_release.installed_binary(chip.target)
    candidates = [
        given,
        os.environ.get("DOMIOT_QEMU"),
        str(installed) if installed else None,
        shutil.which(chip.qemu),
    ]
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate)
        if path.is_dir():
            if (found := _program_in(path, chip)) is not None:
                return found
        elif path.is_file():
            if path.stem == chip.qemu or path.stem not in {c.qemu for c in CHIPS.values()}:
                return path
            # Another chip's emulator: this chip's next to it, or in its own build folder
            for folder in (path.parent, path.parent.parent / f"build-{chip.target}"):
                if (found := _program_in(folder, chip)) is not None:
                    return found
            if candidate in (given, os.environ.get("DOMIOT_QEMU")):
                raise SetupError(
                    f"{path.name} emulates another chip: the board's {chip.name} needs "
                    f"{chip.qemu}, which is not next to it"
                )
        elif candidate in (given, os.environ.get("DOMIOT_QEMU")):
            raise SetupError(f"emulator not found: {candidate}")
    raise SetupError(
        "emulator not found. Install the one this domiot was tested with: "
        f"domiot emulator install. Or give a {chip.qemu} built from "
        f"https://github.com/{emulator_release.repository(chip.target)} with --qemu, "
        "or set DOMIOT_QEMU."
    )


def rom_dir(qemu: Path, chip: Chip | None = None) -> Path | None:
    """The folder of the chip's ROM, for -L: next to the emulator, in the source
    tree (pc-bios) or in the layout of the release archives (bin/ and share/qemu/)."""
    rom = (chip or next((c for c in CHIPS.values() if c.qemu == qemu.stem), C3)).rom
    for folder in (
        qemu.parent,
        qemu.parent / "pc-bios",
        qemu.parent.parent / "pc-bios",
        qemu.parent.parent / "share" / "qemu",
    ):
        if (folder / rom).is_file():
            return folder
    return None


# The chip's factory MAC, as the firmware reads it (its Wi-Fi station's address): a
# locally administered unicast address. Home Assistant knows an ESPHome device by it.
DEVICE_MAC = bytes([0x02, 0xD0, 0x10, 0, 0, 1])


def make_efuse(path: Path, mac: bytes = DEVICE_MAC) -> None:
    """An eFuse file for chip rev v0.3 and block rev v1.3, which ESP-IDF 5 and 6 accept.

    The same as tools/phase0/make_efuse_c3.py, which the CI uses without installing
    domIOT.
    """
    data = bytearray(1024)
    # EFUSE_RD_MAC_SPI_SYS_0/1. ESP-IDF takes the MAC's first byte from bits 40 to 47
    # (esp_efuse_table.c of the C3): the bytes go in reversed. Written in order, the
    # first byte read was 0x01, a multicast address that ESPHome refuses.
    data[0x44 - EFUSE_BASE : 0x44 - EFUSE_BASE + 6] = mac[::-1]
    struct.pack_into("<I", data, 0x50 - EFUSE_BASE, (3 << 18) | (3 << 24))  # wafer/blk minor
    struct.pack_into("<I", data, 0x6C - EFUSE_BASE, 1)  # BLK_VERSION_MAJOR
    path.write_bytes(data)


def platformio_home() -> Path:
    return Path(os.environ.get("PLATFORMIO_CORE_DIR") or Path.home() / ".platformio")


def _offset(text: object) -> int:
    value = str(text).strip().lower()
    return int(value, 16) if value.startswith("0x") else int(value)


def flash_parts(metadata: dict[str, Any], chip: Chip = C3) -> list[tuple[int, Path]]:
    """Where each image goes in flash, from PlatformIO's build metadata.

    The same images and addresses as PlatformIO's own upload: the bootloader, the
    partition table and what the framework adds (boot_app0.bin for Arduino,
    ota_data_initial.bin for an ESP-IDF project with OTA), then the application at
    the offset of its partition. An Arduino or a Pico has its program only.
    """
    if chip.own:
        return [(0, Path(metadata["prog_path"]).with_suffix(chip.program))]
    extra = metadata.get("extra") or {}
    parts = [(_offset(i["offset"]), Path(i["path"])) for i in extra.get("flash_images") or []]
    app = Path(metadata["prog_path"]).with_suffix(".bin")
    parts.append((_offset(extra.get("application_offset", "0x10000")), app))
    return sorted(parts)


def merge_flash(parts: list[tuple[int, Path]], out: Path) -> None:
    """One 4 MB flash image, like esptool merge-bin --pad-to-size 4MB."""
    image = bytearray(b"\xff" * FLASH_SIZE)
    for offset, part in parts:
        if not part.is_file():
            raise SetupError(f"{part.name} not found: {part}")
        data = part.read_bytes()
        if offset + len(data) > FLASH_SIZE:
            raise SetupError(f"{part.name} does not fit in 4 MB of flash at 0x{offset:x}")
        image[offset : offset + len(data)] = data
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(out.name + ".part")
    partial.write_bytes(image)
    partial.replace(out)


def _copy_program(program: Path, out: Path) -> None:
    if not program.is_file():
        raise SetupError(f"{program.name} not found: {program}")
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(out.name + ".part")
    shutil.copyfile(program, partial)
    partial.replace(out)


def ready_flash(image: Path, cache: Path, chip: Chip = C3) -> Path:
    """A flash image QEMU accepts: exactly 4 MB. A smaller merged image (ESPHome's
    firmware.factory.bin, idf.py merge-bin) is padded into the cache. An Arduino's or a
    Pico's is its program, as it is."""
    if not image.is_file():
        raise SetupError(f"flash image not found: {image}")
    if chip.own:
        if image.suffix.lower() != chip.program:
            raise SetupError(
                f"{image.name} is not a program for this board: give its {chip.program} file"
            )
        return image
    size = image.stat().st_size
    if size == FLASH_SIZE:
        return image
    if size > FLASH_SIZE:
        raise SetupError(f"{image} is larger than the 4 MB flash of the emulated {chip.name}")
    data = image.read_bytes()
    padded = cache / "images" / f"{image.stem}-{hashlib.sha256(data).hexdigest()[:12]}.bin"
    if not padded.is_file():
        merge_flash([(0, image)], padded)
    return padded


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


def pio_metadata(
    pio: str, firmware: Path, env: str, environ: dict[str, str] | None = None
) -> dict[str, Any]:
    """``pio project metadata`` of one environment (needs a build first)."""
    done = subprocess.run(
        [pio, "project", "metadata", "-e", env, "--json-output"],
        cwd=firmware,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env={**(environ or os.environ), "PYTHONIOENCODING": "utf-8"},
        check=False,
    )
    if done.returncode == 0:
        for line in reversed(done.stdout.splitlines()):
            if line.startswith("{"):
                with contextlib.suppress(ValueError):
                    data = json.loads(line)
                    if isinstance(data.get(env), dict):
                        found: dict[str, Any] = data[env]
                        return found
    detail = (done.stderr or done.stdout).strip()[-800:]
    raise SetupError(f"pio project metadata -e {env} gave no flash layout:\n{detail}")


WAITING = "Waiting for the build that is already going"


class _Pio:
    """PlatformIO on one environment of a firmware, and what its last build was made of."""

    def __init__(
        self,
        pio: str,
        firmware: Path,
        env: str,
        cache: Path,
        chip: Chip,
        say: Callable[[str], None],
    ):
        self.pio, self.firmware, self.env, self.chip = pio, firmware, env, chip
        self.waiting = lambda: say(WAITING)
        self.record = buildcache.Record(cache / env / "build.json")
        self.tools = [buildcache.tool(pio), buildcache.environment("PLATFORMIO_"), env]
        self.settings = buildcache.fingerprint(firmware, *self.tools, settings=True)
        self.shared = self._shared()
        self.environ = {**os.environ, "PYTHONUNBUFFERED": "1"}
        if self.shared is not None:
            self.environ["PLATFORMIO_BUILD_CACHE_DIR"] = str(self.shared)

    def sources(self) -> str | None:
        return buildcache.fingerprint(self.firmware, *self.tools)

    def _checksum(self) -> str | None:
        """PlatformIO's own summary of the settings of the build in .pio."""
        try:
            return (self.firmware / ".pio" / "build" / "project.checksum").read_text("utf-8")
        except (OSError, ValueError):
            return None

    def _alone(self) -> contextlib.AbstractContextManager[None]:
        """No other project builds with the shared objects meanwhile: SCons fails when two
        builds write their index together."""
        if self.shared is None:
            return contextlib.nullcontext()
        return buildcache.alone(self.shared.with_name(f"{self.shared.name}.lock"), self.waiting)

    def _shared(self) -> Path | None:
        """The objects shared by the projects. PlatformIO starts a build over when this
        setting changes: a build made without it (by VS Code, say) goes on without it."""
        now, last = self._checksum(), self.record.data
        ours = now == last.get("checksum") and last.get("shared")
        anew = "settings" in last and last["settings"] != self.settings
        if now is not None and not ours and not anew:
            return None
        return buildcache.shared_objects(self.firmware.glob("*.ini"))

    def run(self) -> None:
        from . import libraries

        try:
            libraries.bring(self.firmware, self.env)
        except libraries.LibraryError as exc:
            raise SetupError(str(exc)) from None
        cmd = [self.pio, "run", "-e", self.env]
        with self._alone():
            if subprocess.run(cmd, cwd=self.firmware, env=self.environ, check=False).returncode:
                raise SetupError(f"the firmware build failed (pio run -e {self.env})")
            if self.shared is not None:
                buildcache.prune(self.shared)

    def last_parts(self) -> list[tuple[int, Path]]:
        """The images of the last build, as they were written down."""
        try:
            return [(int(offset), Path(path)) for offset, path in self.record.data["parts"]]
        except (KeyError, TypeError, ValueError):
            return []

    def parts(self) -> list[tuple[int, Path]]:
        """Where the images go: PlatformIO takes a second or two to say it, and says the
        same while the settings do not change."""
        parts = self.last_parts()
        same = self.record.matches("settings", self.settings) and parts
        if same and all(path.is_file() for _, path in parts):
            return parts
        with self._alone():
            metadata = pio_metadata(self.pio, self.firmware, self.env, self.environ)
        return flash_parts(metadata, self.chip)

    def done(self, sources: str | None, parts: list[tuple[int, Path]]) -> None:
        self.record.write(
            sources=sources,
            settings=self.settings,
            parts=[[offset, str(path)] for offset, path in parts],
            checksum=self._checksum(),
            shared=self.shared is not None,
        )


def build_firmware(
    firmware: Path,
    env: str,
    build: bool,
    cache: Path,
    say: Callable[[str], None],
    chip: Chip,
    always: bool = False,
) -> tuple[Path, list[tuple[int, Path]]]:
    """Build with PlatformIO and merge the images into one 4 MB flash image, or take the
    program of an Arduino or a Pico.

    The image is kept in the cache (cache/<env>/). When nothing changed since it
    was built, it is used as it is, unless always; without PlatformIO the last one is.
    """
    image = cache / env / chip.image
    found = find_pio()
    if found is None:
        if image.is_file():
            say(f"PlatformIO not found: using the last flash image, {image}")
            return image, []
        raise SetupError(
            "PlatformIO not found: install it (pip install platformio) so that domiot "
            "can build the firmware, or give a ready flash image with --flash"
        )
    with buildcache.alone(cache / "lock", lambda: say(WAITING)):
        pio = _Pio(found, firmware, env, cache, chip, say)
        sources = pio.sources() if build else None
        if build:
            same = not always and pio.record.matches("sources", sources)
            whole = image.is_file() and (chip.own or image.stat().st_size == FLASH_SIZE)
            if same and whole:
                say("The firmware has not changed since its last build: using it")
                return image, pio.last_parts()
            say(f"Building the firmware: pio run -e {env} (in {firmware})")
            pio.run()
        parts = pio.parts()
        if not parts[-1][1].is_file():
            raise SetupError(
                f"no firmware in {parts[-1][1].parent}: build it (domiot build), "
                "or give a ready flash image with --flash"
            )
        if chip.own:
            _copy_program(parts[-1][1], image)
        else:
            merge_flash(parts, image)
        # A file saved while it was built: the next run builds again
        pio.done(sources if build and pio.sources() == sources else None, parts)
        return image, parts


def built_parts(cache: Path, env: str) -> list[tuple[int, Path]]:
    """The images of the last build_firmware, at their addresses: what a real board gets."""
    record = buildcache.Record(cache / env / "build.json")
    try:
        return [(int(offset), Path(path)) for offset, path in record.data["parts"]]
    except (KeyError, TypeError, ValueError):
        raise SetupError("build the program first (domiot build)") from None


def describe_parts(parts: list[tuple[int, Path]]) -> str:
    return ", ".join(f"0x{offset:x} {path.name}" for offset, path in parts)


# --- QMP ---------------------------------------------------------------------------


class QmpListener:
    """The port QEMU connects to (QMP or the bridge), held by domiot from before
    QEMU starts."""

    def __init__(self, what: str = "QMP") -> None:
        self.what = what
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port: int = self.sock.getsockname()[1]

    def accept(self, alive: Callable[[], bool], timeout: float = 30) -> socket.socket:
        """QEMU's connection; the port is closed then, nobody else can connect."""
        self.sock.settimeout(0.2)
        end = time.monotonic() + timeout
        try:
            while True:
                try:
                    conn, _ = self.sock.accept()
                    conn.settimeout(None)
                    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    return conn
                except TimeoutError:
                    if not alive():
                        raise SetupError("the emulator stopped at start-up") from None
                    if time.monotonic() > end:
                        raise SetupError(
                            f"the emulator did not connect to {self.what} (port {self.port}) "
                            f"within {timeout:g} s"
                        ) from None
        finally:
            self.close()

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.sock.close()


class Unresponsive(RuntimeError):
    """QEMU did not answer a QMP command in time: it is stuck."""


class Qmp:
    """QMP over a connection QEMU opened; events go to a queue, commands wait for
    their reply."""

    def __init__(self, sock: socket.socket, events: queue.Queue):
        self.sock = sock
        self.file = self.sock.makefile("rw", encoding="utf-8", newline="\n")
        self.events = events
        self.replies: queue.Queue = queue.Queue()
        self.lock = threading.Lock()
        self.last_id = 0
        self.closed = threading.Event()
        self.sock.settimeout(30)
        try:
            greeting = json.loads(self.file.readline() or "{}")
        except (OSError, ValueError):
            greeting = {}
        self.sock.settimeout(None)
        if "QMP" not in greeting:
            self.close()
            raise SetupError("something that is not QEMU connected to domiot's QMP port")
        threading.Thread(target=self._read, name="qmp", daemon=True).start()
        try:
            self.command("qmp_capabilities")
        except RuntimeError as exc:  # QEMU went away right after its greeting
            self.close()
            raise SetupError(f"the emulator closed QMP at start-up ({exc})") from None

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
        self.closed.set()
        self.replies.put({"error": {"desc": "QMP connection closed"}})

    def command(self, execute: str, timeout: float = 60, **arguments: Any) -> Any:
        """Send a command and wait for its reply. Each command has an id: the late
        reply to one that timed out is recognised and dropped."""
        with self.lock:
            if self.closed.is_set():
                raise RuntimeError(f"QMP {execute}: QMP connection closed")
            self.last_id += 1
            ident = self.last_id
            request = {"execute": execute, "arguments": arguments, "id": ident}
            self.file.write(json.dumps(request) + "\n")
            self.file.flush()
            end = time.monotonic() + timeout
            while True:
                try:
                    reply = self.replies.get(timeout=max(0.0, end - time.monotonic()))
                except queue.Empty:
                    raise Unresponsive(f"QMP {execute}: no answer in {timeout:g} s") from None
                if reply.get("id", ident) == ident:  # the closed connection has no id
                    break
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


class BridgeError(RuntimeError):
    """The emulator refused a message domiot sent over the bridge."""


class Bridge:
    """DomIOT-qemu's domiot-bridge (ADR 0011): one JSON object per line, both ways.

    The machine's messages land in the inbox in the shape of the QMP events, so
    that a run reads both links the same way: serial lines as DOMIOT_SERIAL, wake-ups
    as DOMIOT_WAKE, pauses as STOP. A pause's state (clock, gates fired, the RTC)
    comes with it and is kept in ``stopped`` until the machine resumes. Output pins
    and power states come as ("bridge", message)."""

    def __init__(self, sock: socket.socket, events: queue.Queue):
        self.sock = sock
        self.file = self.sock.makefile("rw", encoding="utf-8", newline="\n")
        self.events = events
        self.replies: queue.Queue = queue.Queue()
        self.lock = threading.Lock()  # one query at a time
        self.write_lock = threading.Lock()
        self.last_id = 0
        self.closed = threading.Event()
        self.stopped: dict[str, Any] | None = None
        self.sock.settimeout(30)
        try:
            hello = json.loads(self.file.readline() or "{}")
        except (OSError, ValueError):
            hello = {}
        self.sock.settimeout(None)
        if hello.get("msg") != "hello" or hello.get("bridge") != "domiot":
            self.close()
            raise SetupError("something that is not DomIOT-qemu connected to domiot's bridge port")
        if hello.get("version") != BRIDGE_VERSION:
            self.close()
            raise SetupError(
                f"this DomIOT-qemu speaks bridge version {hello.get('version')}, this domiot "
                f"version {BRIDGE_VERSION}: take matching versions ({QEMU_SOURCE})"
            )
        missing = sorted(set(BRIDGE_FEATURES) - set(hello.get("features", [])))
        if missing:
            self.close()
            raise SetupError(
                f"this DomIOT-qemu's bridge lacks {', '.join(missing)}: take a newer build "
                f"from {QEMU_SOURCE}"
            )
        self.hello = hello
        threading.Thread(target=self._read, name="bridge", daemon=True).start()
        self.send("hello", version=BRIDGE_VERSION)

    def _read(self) -> None:
        try:
            for line in self.file:
                self._take(json.loads(line))
        except (OSError, ValueError):
            pass
        self.closed.set()
        self.replies.put({"msg": "reply", "error": "the bridge closed"})

    def _take(self, msg: dict[str, Any]) -> None:
        kind = msg.get("msg")
        if kind == "serial":
            data = {"uart": msg["uart"], "clock-ns": msg["t"], "line": msg["line"],
                    "eol": msg["eol"]}  # fmt: skip
            self.events.put(("qmp", {"event": "DOMIOT_SERIAL", "data": data}))
        elif kind == "wake":
            data = {"cause": msg["cause"], "pins": msg["pins"], "deep": msg["deep"],
                    "clock-ns": msg["t"]}  # fmt: skip
            self.events.put(("qmp", {"event": "DOMIOT_WAKE", "data": data}))
        elif kind == "stop":
            self.stopped = msg  # before the STOP entry: the run reads it there
            self.events.put(("qmp", {"event": "STOP", "data": {}}))
        elif kind in ("pin", "power", "i2c", "pwm", "rmt", "spi", "uart", "i2s", "logic"):
            self.events.put(("bridge", msg))
        elif kind == "reply":
            self.replies.put(msg)
        elif kind == "error":
            self.events.put(("bridge-error", str(msg.get("text"))))

    def send(self, kind: str, **fields: Any) -> None:
        with self.write_lock:
            if self.closed.is_set():
                raise RuntimeError(f"bridge {kind}: the bridge closed")
            self.file.write(json.dumps({"msg": kind, **fields}) + "\n")
            self.file.flush()

    def query(self, what: str, timeout: float = 60) -> Any:
        """Ask the machine (clock, net_time, fired) and wait for the answer. The late
        answer to a query that timed out is recognised by its id and dropped."""
        with self.lock:
            self.last_id += 1
            ident = self.last_id
            self.send("query", id=ident, what=what)
            end = time.monotonic() + timeout
            while True:
                try:
                    reply = self.replies.get(timeout=max(0.0, end - time.monotonic()))
                except queue.Empty:
                    raise Unresponsive(f"bridge query {what}: no answer in {timeout:g} s") from None
                if reply.get("id", ident) == ident:  # the closed bridge has no id
                    break
        if "error" in reply:
            raise RuntimeError(f"bridge query {what}: {reply['error']}")
        return reply.get("value")

    def close(self) -> None:
        for closing in (self.file, self.sock):  # the socket closes with its last file
            with contextlib.suppress(OSError, ValueError):
                closing.close()


# --- The machine -----------------------------------------------------------------------


def qemu_command(
    qemu: Path,
    flash: Path,
    efuse: Path,
    port: int,
    seed: int | None = None,
    extra: list[str] | None = None,
    nic: str = "user,model=esp32c3_wifi,net=192.168.4.0/24,restrict=on",
    link: str = "qmp",
    chip: Chip = C3,
) -> list[str]:
    """QEMU's command line; it connects to domiot's port (QmpListener), for QMP or
    for the bridge."""
    if chip.own:
        if link != "bridge":
            raise SetupError("this board is played over the bridge only (--link bridge)")
        mcu = ["--mcu", chip.name] if chip.target == "avr" else []
        return [str(qemu), *mcu, "--port", str(port), *(extra or []), str(flash)]
    dev = chip.device
    cmd = [
        str(qemu),
        "-M",
        chip.machine,
        "-S",  # paused until the orchestrator has armed the time gate
        "-display",
        "none",
        # The serial lines come as DOMIOT_SERIAL events on QMP, stamped by the
        # emulator: QEMU's own output keeps only its messages
        "-serial",
        "null",
        "-monitor",
        "none",
        "-icount",
        "shift=3,align=off,sleep=on",
        "-drive",
        f"file={flash},if=mtd,format=raw,snapshot=on",
    ]
    if chip.efuse:
        cmd += [
            "-drive",
            f"file={efuse},if=none,format=raw,id=efuse,snapshot=on",
            "-global",
            f"driver=nvram.{dev}.efuse,property=drive,value=efuse",
        ]
    cmd += ["-global", f"driver=timer.{dev}.timg,property=wdt_disable,value=true"]
    if chip.sleep:
        cmd += [
            "-global",
            f"driver=misc.{dev}.rtc_cntl,property=sleep-mode,value=jump",
            "-global",
            f"driver=misc.{dev}.rtc_cntl,property=pause-on-sleep,value=on",
        ]
    cmd += [
        # A closed network by default; services.nic() adds the run's services
        "-nic",
        nic.replace("model=esp32c3_wifi", f"model={chip.wifi_model}"),
    ]
    # nodelay: events go out at once. With Nagle's algorithm, the events that follow
    # a reply wait for its delayed acknowledgement: 40 ms on Linux, up to 200 ms on
    # Windows, at every pause of the machine
    if link == "bridge":
        cmd += [
            "-chardev",
            f"socket,id=domiot,host=127.0.0.1,port={port},nodelay=on",
            "-object",
            "domiot-bridge,id=bridge,chardev=domiot",
        ]
    else:
        cmd += ["-qmp", f"tcp:127.0.0.1:{port},nodelay=on"]
    if (rom := rom_dir(qemu, chip)) is not None:
        cmd += ["-L", str(rom)]
    if seed is not None:
        cmd += ["-seed", str(seed)]
    return cmd + list(extra or [])


class Machine:
    """QEMU running the firmware, over QMP or the bridge. Its events (STOP,
    DOMIOT_SERIAL, DOMIOT_WAKE) land in the inbox in the same shape for both links;
    QEMU's own messages go to a log file, and the last ones are kept for errors."""

    def __init__(
        self,
        cmd: list[str],
        inbox: queue.Queue,
        listener: QmpListener,
        output: Path | None = None,
        env: dict[str, str] | None = None,
        link: str = "qmp",
        chip: Chip = C3,
    ):
        self.cmd = cmd
        self.chip = chip
        self.link = link
        self.bridge: Bridge | None = None
        self.next_gate: int | None = None
        self.inbox = inbox
        self.output: collections.deque[str] = collections.deque(maxlen=40)
        self.output_file: IO[str] | None = (
            output.open("w", encoding="utf-8") if output is not None else None
        )
        # A Python script stands in for QEMU in the tests, on every system
        argv = [sys.executable, *cmd] if cmd[0].endswith(".py") else cmd
        # Ctrl+C goes to domiot only, which then stops QEMU cleanly
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            self.proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=flags,
                start_new_session=os.name != "nt",
                env={**os.environ, **env} if env else None,
            )
        except OSError as exc:
            listener.close()
            raise SetupError(f"cannot start the emulator {cmd[0]}: {exc}") from None
        self.reader = threading.Thread(target=self._read, name="qemu-output", daemon=True)
        self.reader.start()
        try:
            if link == "bridge":
                self.bridge = Bridge(listener.accept(self.alive), inbox)
            else:
                self.qmp = Qmp(listener.accept(self.alive), inbox)
                self.check()
        except SetupError as exc:
            self.close()
            raise SetupError(f"{exc}{self.messages()}") from None
        except BaseException:
            self.close()
            raise

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for raw in self.proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            self.output.append(line)
            if self.output_file is not None:
                with contextlib.suppress(ValueError):  # closed while QEMU was ending
                    self.output_file.write(line + "\n")
                    self.output_file.flush()
        self.inbox.put(("exit", self.proc.wait()))

    def messages(self) -> str:
        """QEMU's last messages for an error report, with its exit code if it ended."""
        if self.proc.poll() is not None:
            self.reader.join(timeout=2)  # let the reader take the last lines
        code = self.proc.poll()
        text = f" (exit code {code})" if code is not None else ""
        lines = [line for line in self.output if line.strip()][-15:]
        if not lines:
            return text + ", without a message." if text else ""
        report = text + ". Its last messages:\n" + "\n".join(f"  | {line}" for line in lines)
        if any(emulator_release.MISSING_LIBRARY in line for line in lines):
            report += "\n" + emulator_release.LINUX_HINT
        return report

    def check(self) -> None:
        """Is it DomIOT-qemu, recent enough for this domiot?"""
        for path, needed in NEEDED.items():
            try:
                found = {p["name"] for p in self.qmp.command("qom-list", path=path)}
            except RuntimeError:
                raise SetupError(
                    f"this emulator has no {path}: it is not DomIOT-qemu. "
                    f"Build or download qemu-system-riscv32 from {QEMU_SOURCE}"
                ) from None
            missing = [p for p in needed if p not in found]
            if missing:
                raise SetupError(
                    f"this DomIOT-qemu is too old for this domiot ({path} has no "
                    f"{', '.join(missing)}): take a newer build from {QEMU_SOURCE}"
                )

    def alive(self) -> bool:
        return self.proc.poll() is None

    # The parts of the machine domIOT drives
    def setup(
        self,
        fast_idle: bool,
        raw_uarts: list[int] | None = None,
        wiring: dict[str, Any] | None = None,
    ) -> None:
        """Serial lines as stamped events; idle time at once or in real time. The
        raw UARTs (a Minitel, M10) send their bytes as they are, over the bridge.
        wiring: what domIOT's own emulators want to know of the parts (domiot.wiring)."""
        wiring = wiring or {}
        if self.bridge is not None:
            if raw_uarts:
                if "uart" not in self.bridge.hello.get("features", []):
                    raise SetupError(
                        "this DomIOT-qemu has no raw UART for the Minitel: take a newer "
                        f"build from {QEMU_SOURCE}"
                    )
                self.bridge.send("setup", fast_idle=fast_idle, raw_uarts=raw_uarts, **wiring)
            else:
                self.bridge.send("setup", fast_idle=fast_idle, **wiring)
            return
        if raw_uarts:
            raise SetupError("the Minitel is played over the bridge (--link bridge)")
        self.qmp.set(GATE, "serial-events", True)
        self.qmp.set(GATE, "fast-idle", fast_idle)

    def clock(self, timeout: float = 60) -> int:
        if self.bridge is not None:
            if (stopped := self.bridge.stopped) is not None:
                return int(stopped["t"])
            return int(self.bridge.query("clock", timeout))
        value: int = self.qmp.command("qom-get", timeout, path=GATE, property="clock-ns")
        return value

    def net_time(self) -> int:
        """The virtual time of the guest's last network packet: when a message it
        sent left it (the clock may have jumped since, over idle time or a sleep)."""
        if self.bridge is not None:
            value = int(self.bridge.query("net_time"))
        else:
            value = self.qmp.get(GATE, "net-activity-ns")
        return value if value >= 0 else self.clock()

    def gate(self, deadline_ns: int) -> None:
        if self.bridge is not None:
            self.next_gate = deadline_ns  # sent with run_until
            return
        self.qmp.set(GATE, "deadline-ns", deadline_ns)

    def gate_fired(self) -> int:
        if self.bridge is not None:
            if (stopped := self.bridge.stopped) is not None:
                return int(stopped["gate"])
            return int(self.bridge.query("fired"))
        value: int = self.qmp.get(GATE, "fired")
        return value

    def rtc(self, prop: str) -> Any:
        if self.bridge is not None:
            if self.bridge.stopped is None or prop not in BRIDGE_RTC:
                raise RuntimeError(f"the bridge gives {prop} only at a pause")
            return self.bridge.stopped[BRIDGE_RTC[prop]]
        return self.qmp.get("/machine/rtccntl", prop)

    def set_pin(self, pin: int, level: bool) -> None:
        if self.bridge is not None:
            self.bridge.send("pin_in", gpio=pin, level=int(level))
            return
        self.qmp.set("/machine/gpio", f"gpio{pin}", level)

    def uart_in(self, uart: int, data: bytes) -> None:
        """Bytes for a UART's receiver (a key typed on the Minitel): the bridge only."""
        if self.bridge is None:
            raise RuntimeError("the UARTs are fed over the bridge (--link bridge)")
        self.bridge.send("uart_in", uart=uart, data=data.hex())

    def i2s_in(self, port: int, rate: int, samples: bytes) -> None:
        """16-bit mono samples for an I2S microphone (M11): the bridge only. Sent in
        pieces that keep each line of the bridge under its 64 KiB."""
        if self.bridge is None:
            raise RuntimeError("the microphones are fed over the bridge (--link bridge)")
        step = I2S_IN_SAMPLES * 2
        for i in range(0, len(samples), step):
            self.bridge.send("i2s_in", port=port, rate=rate, data=samples[i : i + step].hex())

    def _plays_parts(self) -> None:
        """Before "all_chips", the parts' peripherals reached the bridge on the C3 only."""
        assert self.bridge is not None
        if self.chip.name != C3.name and "all_chips" not in self.bridge.hello.get("features", []):
            raise SetupError(
                "this DomIOT-qemu plays the sensors, screens and remotes on the ESP32-C3 "
                "only: take the newer one with domiot emulator install"
            )

    def set_adc(self, gpio: int, raw: int) -> None:
        """The raw reading (0 to 4095) of an analog pin: the bridge only."""
        if self.bridge is None:
            raise RuntimeError("the ADC is driven over the bridge (--link bridge)")
        self._plays_parts()
        channel = adc.channel(self.chip.name, gpio)
        if channel is not None:
            self.bridge.send("adc_in", channel=channel, raw=raw)

    def i2c_dev(self, **fields: Any) -> None:
        """An I2C device's tables (M8): the bridge only, from DomIOT-qemu with "i2c"."""
        if self.bridge is None:
            raise RuntimeError("the I2C parts are played over the bridge (--link bridge)")
        if "i2c" not in self.bridge.hello.get("features", []):
            raise SetupError(
                f"this DomIOT-qemu's bridge has no I2C devices: take a newer build from "
                f"{QEMU_SOURCE}"
            )
        self._plays_parts()
        self.bridge.send("i2c_dev", **fields)

    def uart_dev(self, **fields: Any) -> None:
        """A device on a UART answered from tables (M17): DomIOT-qemu with "uart_dev"."""
        if self.bridge is None:
            raise RuntimeError("the UART parts are played over the bridge (--link bridge)")
        if "uart_dev" not in self.bridge.hello.get("features", []):
            raise SetupError(
                f"this DomIOT-qemu's bridge has no UART devices: take a newer build from "
                f"{QEMU_SOURCE}"
            )
        self.bridge.send("uart_dev", **fields)

    def rmt_in(self, gpio: int, pulses: list[int]) -> None:
        """Pulses for the RMT receive channel on a GPIO (M17: ns, positive high):
        DomIOT-qemu with "rmt_in"."""
        if self.bridge is None:
            raise RuntimeError("the receivers are played over the bridge (--link bridge)")
        if "rmt_in" not in self.bridge.hello.get("features", []):
            raise SetupError(
                f"this DomIOT-qemu's RMT receives nothing: take a newer build from {QEMU_SOURCE}"
            )
        self._plays_parts()
        self.bridge.send("rmt_in", gpio=gpio, pulses=pulses)

    def spi_dev(self, **fields: Any) -> None:
        """A device on SPI that answers the firmware (M17, the RC522): DomIOT-qemu
        with "spi_dev"."""
        if self.bridge is None:
            raise RuntimeError("the SPI devices are played over the bridge (--link bridge)")
        if "spi_dev" not in self.bridge.hello.get("features", []):
            raise SetupError(
                f"this DomIOT-qemu's bridge has no SPI devices: take a newer build from "
                f"{QEMU_SOURCE}"
            )
        if fields.get("type") == "sd" and "sd" not in self.bridge.hello.get("features", []):
            raise SetupError(
                "this emulator has no memory cards: take the newer one with domiot emulator install"
            )
        self._plays_parts()
        self.bridge.send("spi_dev", **fields)

    def logic_dev(self, **fields: Any) -> None:
        """A part that answers on the pins by itself (an echo, a keypad, pulses)."""
        if self.bridge is None:
            raise RuntimeError("these parts are played over the bridge (--link bridge)")
        if "logic" not in self.bridge.hello.get("features", []):
            raise SetupError(
                "this emulator does not play the distance sensors, scales, keypads and flow "
                "meters: take the newer one with domiot emulator install"
            )
        self._plays_parts()
        if fields["type"] == "wave":  # on an analog input: the bridge names its channel
            fields["channel"] = adc.channel(self.chip.name, fields.pop("gpio"))
            if fields["channel"] is None:
                return
        self.bridge.send("logic_dev", **fields)

    def wire_dev(self, **fields: Any) -> None:
        """A 1-Wire or DHT part on a GPIO (M9): DomIOT-qemu with the bridge's "wire"."""
        if self.bridge is None:
            raise RuntimeError("the 1-Wire and DHT parts are played over the bridge")
        if "wire" not in self.bridge.hello.get("features", []):
            raise SetupError(
                f"this DomIOT-qemu's bridge has no 1-Wire or DHT parts: take a newer build "
                f"from {QEMU_SOURCE}"
            )
        self._plays_parts()
        self.bridge.send("wire_dev", **fields)

    def resume(self) -> None:
        if self.bridge is not None:
            gate, self.next_gate = self.next_gate, None
            self.bridge.stopped = None
            self.bridge.send("run_until", **({} if gate is None else {"t": gate}))
            return
        self.qmp.command("cont")

    def close(self) -> None:
        if self.bridge is not None:
            with contextlib.suppress(Exception):  # already gone
                self.bridge.send("quit")
            self.bridge.close()
        if hasattr(self, "qmp"):
            with contextlib.suppress(Exception):  # already gone
                self.qmp.command("quit", 5)
            self.qmp.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.reader.join(timeout=2)
        if self.output_file is not None:
            self.output_file.close()
            self.output_file = None
