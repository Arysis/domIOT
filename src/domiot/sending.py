"""The program for a real board (ADR 0028): the studio builds it, and the page writes it on
the board that is plugged in, over Web Serial. This side says what to write and where.

A project that joins the simulator's network gets the real one first: ``real`` copies the
project in .domiot/board/, with the person's Wi-Fi in it, and that copy is built. The
person's own files are never changed, and the password stays in .domiot/, which git and the
studio's zip leave out.
"""

from __future__ import annotations

import base64
import configparser
import json
import re
import struct
from pathlib import Path
from typing import Any

from . import catalogue, emulator, esphome, studio

FOLDER = Path(".domiot") / "board"
SIMULATED_SSID = "Espressif"  # the emulator's access point
SIMULATED_HOST = "192.168.4.2"  # the run's MQTT broker, Home Assistant and NTP
_REAL_ENV = "real"  # the convention of the examples: [env:real], with [secrets]
# What a build flag in quotes cannot hold: PlatformIO, the shell and C all read it
_NOT_IN_FLAG = re.compile(r"[\s\"'\\$%;#`]")
_CODE = {".cpp", ".c", ".h", ".hpp", ".ino", ".ini"}
_CHIP_IDS = {0: "esp32", 5: "esp32c3", 9: "esp32s3"}  # esp_image_header_t.chip_id


class SendError(Exception):
    pass


# --- The network -----------------------------------------------------------------------------


def _ini(firmware: Path) -> configparser.ConfigParser:
    config = configparser.ConfigParser(
        interpolation=None, strict=False, inline_comment_prefixes=(" ;",)
    )
    try:
        config.read_string((firmware / "platformio.ini").read_text(encoding="utf-8"))
    except (OSError, ValueError, configparser.Error):
        pass  # PlatformIO says what is wrong with it
    return config


def _source(project: dict[str, Any]) -> tuple[str, str]:
    """("esphome", "lampe.yaml"): the kind of firmware, and where it is."""
    firmware = project.get("firmware")
    kind, rel = next(iter(firmware.items()), ("", "")) if isinstance(firmware, dict) else ("", "")
    return str(kind), str(rel)


def _blocks(text: str) -> list[tuple[str, str]]:
    """A YAML file cut at its top-level keys: (key, its lines), "" for what comes before."""
    out: list[tuple[str, str]] = [("", "")]
    for line in text.splitlines(keepends=True):
        if m := re.match(r"([A-Za-z_]\w*)\s*:", line):
            out.append((m[1], line))
        else:
            out[-1] = (out[-1][0], out[-1][1] + line)
    return out


def _simulated(key: str, block: str) -> bool:
    """This part of an ESPHome configuration is for the simulator's network."""
    bare = re.sub(r"(?m)(^|\s)#.*$", "", block)
    if key == "wifi":
        return (
            re.search(rf"\bssid:\s*[\"']?{SIMULATED_SSID}[\"']?\s*$", bare, re.MULTILINE)
            is not None
        )
    return key == "ethernet" and re.search(r"\btype:\s*[\"']?OPENETH\b", bare) is not None


def _without_dialing(block: str) -> str:
    """api: without outgoing_connection: on a real network, Home Assistant finds the device."""
    out: list[str] = []
    inside: int | None = None
    for line in block.splitlines(keepends=True):
        indent = len(line) - len(line.lstrip())
        if inside is not None and (not line.strip() or indent > inside):
            continue
        inside = indent if re.match(r"\s+outgoing_connection\s*:", line) else None
        if inside is None:
            out.append(line)
    return "".join(out)


def real_esphome(text: str, ssid: str, password: str) -> str:
    """The configuration on the person's Wi-Fi instead of the simulator's network."""
    out = []
    for key, block in _blocks(text):
        if _simulated(key, block):
            # JSON's quoted text is YAML's too
            name, secret = (json.dumps(x, ensure_ascii=False) for x in (ssid, password))
            block = f"wifi:\n  ssid: {name}\n  password: {secret}\n\n"
        elif key == "openeth_s3":
            block = ""
        elif key == "api":
            block = _without_dialing(block)
        out.append(block)
    return "".join(out)


def network(folder: Path, project: dict[str, Any]) -> dict[str, Any]:
    """What the page asks before it sends. fields: the settings of the real network, empty when
    the program needs none. in_code: the program itself names the simulator's network, and only
    its author can change it."""
    kind, rel = _source(project)
    if kind == "esphome":
        try:
            blocks = _blocks((folder / rel).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"fields": [], "in_code": False}
        wanted = any(_simulated(key, block) for key, block in blocks)
        return {"fields": ["wifi_ssid", "wifi_password"] if wanted else [], "in_code": False}
    if kind != "platformio":
        return {"fields": [], "in_code": False}
    config = _ini(folder / rel)
    if config.has_section(f"env:{_REAL_ENV}") and config.has_section("secrets"):
        return {"fields": list(config["secrets"]), "in_code": False}
    named = re.compile(rf"\"{SIMULATED_SSID}\\?\"|{re.escape(SIMULATED_HOST)}")
    for file in studio.Files(folder / rel).list():
        path = folder / rel / file["path"]
        if path.suffix.lower() in _CODE and named.search(
            path.read_text(encoding="utf-8", errors="replace")
        ):
            return {"fields": [], "in_code": True}
    return {"fields": [], "in_code": False}


def _mirror(source: Path, dest: Path) -> None:
    """dest becomes a copy of source, but for what builds leave. A file that is the same is
    not written: the next build only compiles what changed."""

    def skipped(rel: Path) -> bool:
        return any(p in studio.SKIP_DIRS for p in rel.parts)

    wanted = set()
    for path in sorted(source.rglob("*")):
        rel = path.relative_to(source)
        if skipped(rel) or not path.is_file():
            continue
        wanted.add(rel)
        data, copy = path.read_bytes(), dest / rel
        if not copy.is_file() or copy.read_bytes() != data:
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_bytes(data)
    for path in sorted(dest.rglob("*")):
        rel = path.relative_to(dest)
        if path.is_file() and not skipped(rel) and rel not in wanted:
            path.unlink()


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def real(folder: Path, project: dict[str, Any], values: dict[str, str]) -> tuple[Path, list[str]]:
    """The folder to build, and domiot build's arguments, for these values of the fields."""
    fields = network(folder, project)["fields"]
    if not fields:
        return folder, []
    given = {name: str(values.get(name) or "") for name in fields}
    if not given.get("wifi_ssid", "x").strip():
        raise SendError("the Wi-Fi's name is missing")
    if any(ord(c) < 32 for text in given.values() for c in text):
        raise SendError("a setting of the network is one line of text")
    kind, rel = _source(project)
    copy = folder / FOLDER
    copy.mkdir(parents=True, exist_ok=True)
    copy.chmod(0o700)
    if kind == "esphome":
        text = real_esphome(
            (folder / rel).read_text(encoding="utf-8"), given["wifi_ssid"], given["wifi_password"]
        )
        _mirror(folder, copy)
        _write(copy / rel, text)
        return copy, []
    for name, text in given.items():
        if _NOT_IN_FLAG.search(text):
            raise SendError(
                f"{name}: this project passes it to the compiler, which takes no space, quote, "
                "backslash, $, %, ; or # there"
            )
    _mirror(folder, copy)
    lines = [f"{name} = {text}\n" for name, text in given.items()]
    _write(copy / rel / "secrets.ini", "[secrets]\n" + "".join(lines))
    return copy, ["--env", _REAL_ENV]


# --- What goes on the board --------------------------------------------------------------------


def intel_hex(text: str) -> bytes:
    """An Arduino's program: from address 0, what it does not say is 0xFF."""
    image, base = bytearray(), 0
    for line in text.split():
        try:
            record = bytes.fromhex(line.removeprefix(":"))
        except ValueError:
            raise SendError("the program's .hex file is damaged") from None
        if len(record) < 5 or len(record) != record[0] + 5 or sum(record) & 0xFF:
            raise SendError("the program's .hex file is damaged")
        at, kind, data = int.from_bytes(record[1:3], "big"), record[3], record[4:-1]
        if kind == 0:
            end = base + at + len(data)
            image.extend(b"\xff" * (end - len(image)))
            image[base + at : end] = data
        elif kind in (2, 4):
            base = int.from_bytes(data, "big") << (4 if kind == 2 else 16)
        elif kind == 1:
            break
    return bytes(image)


def uf2(program: bytes, base: int = 0x10000000, family: int = 0xE48BFF56) -> bytes:
    """The file that a Pico takes when it is copied on its drive (family: RP2040)."""
    pages = [program[i : i + 256].ljust(256, b"\0") for i in range(0, len(program), 256)]
    head = struct.Struct("<8I")
    return b"".join(
        head.pack(0x0A324655, 0x9E5D5157, 0x2000, base + 256 * n, 256, n, len(pages), family)
        + page.ljust(476, b"\0")
        + struct.pack("<I", 0x0AB16F30)
        for n, page in enumerate(pages)
    )


def _merged(image: Path) -> bytes:
    """A flash image without the empty end that pads it."""
    data = image.read_bytes()
    size = len(data.rstrip(b"\xff"))
    return data[: (size + 0xFFF) & ~0xFFF]


def _parts(folder: Path, project: dict[str, Any], env: str | None) -> list[tuple[int, bytes]]:
    kind, rel = _source(project)
    cache = folder / ".domiot" / "build"
    if kind == "esphome":
        return [(0, _merged(esphome.read(folder / rel).factory_bin))]
    if kind == "idf":
        return [(0, _merged(cache / "idf" / "flash.bin"))]
    if kind == "binary":
        return [(0, _merged(folder / rel))]
    env = env or emulator.default_env(folder / rel)
    return [(offset, path.read_bytes()) for offset, path in emulator.built_parts(cache, env)]


def _check_chip(parts: list[tuple[int, bytes]], board: catalogue.Board) -> None:
    """The board was changed on the plan, but not in platformio.ini: this program is another
    chip's. The application is the last image, the bootloader the first."""
    data = parts[-1][1] if len(parts) > 1 else parts[0][1].lstrip(b"\xff")
    if data[:1] != b"\xe9":
        return
    found = _CHIP_IDS.get(int.from_bytes(data[12:14], "little"))
    # An ESP8266's image has no such number: it starts in its own instruction RAM
    if int.from_bytes(data[4:8], "little") >> 16 == 0x4010:
        found = "esp8266"
    if found is not None and found != board.chip:
        raise SendError(
            f"the program is built for {found}, and {board.name} has another chip: change the "
            "board in platformio.ini too"
        )


def image(folder: Path, project: dict[str, Any], env: str | None = None) -> dict[str, Any]:
    """What the page writes, and how: tool is esp, stk500v1, stk500v2 or uf2."""
    board = catalogue.board_of(project)
    try:
        parts = _parts(folder, project, env)
    except (OSError, emulator.SetupError, esphome.EsphomeError) as exc:
        raise SendError(f"the program is not there: {exc}") from None
    if board.chip == "rp2040":
        tool, parts = "uf2", [(0, uf2(parts[0][1]))]
    elif board.arduino:
        tool = "stk500v2" if board.chip == "atmega2560" else "stk500v1"
        parts = [(0, intel_hex(parts[0][1].decode("ascii", errors="replace")))]
    else:
        tool = "esp"
        _check_chip(parts, board)
    kind, rel = _source(project)
    speed = ""
    if kind == "platformio":
        config = _ini(folder / rel)
        for section in (f"env:{env or emulator.default_env(folder / rel)}", "env", "common"):
            speed = speed or config.get(section, "monitor_speed", fallback="")
    return {
        "tool": tool,
        "chip": board.chip,
        "speed": int(speed) if speed.isdigit() else 115200,
        "parts": [
            {"address": address, "data": base64.b64encode(data).decode()} for address, data in parts
        ],
    }
