"""Import a Wokwi circuit (M12): diagram.json to a domiot.yaml.

Wokwi's diagram lists the parts and the wires between their pins. domiot follows the
wires (through resistors) from each part's signal pin to the board's GPIO, and
writes the parts it knows. What it cannot translate becomes a note, never a guess.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

BOARDS = {
    "board-esp32-c3-devkitm-1": "esp32-c3-devkitm-1",
    "board-esp32-c3-rust-1": "esp32-c3-devkitm-1",
    "board-esp32-devkit-c-v4": "esp32-devkitc-v4",
    "wokwi-esp32-devkit-v1": "esp32-devkitc-v4",
    "board-esp32-c6-devkitc-1": "esp32-c6-devkitc-1",
}
# Names of the classic ESP32's and the C3's UART pins on Wokwi's boards
_NAMED = {
    "esp32-devkitc-v4": {"TX": 1, "TX0": 1, "RX": 3, "RX0": 3, "VP": 36, "VN": 39},
    "esp32-c3-devkitm-1": {"TX": 21, "RX": 20},
    "esp32-c6-devkitc-1": {"TX": 16, "RX": 17},
}
LED_COLORS = ("red", "yellow", "orange", "green", "blue", "white")


class WokwiError(ValueError):
    """A diagram.json that cannot be read."""


@dataclass
class Imported:
    project: dict[str, Any]
    notes: list[str] = field(default_factory=list)


class _Nets:
    """Which pins the wires join: one name per net."""

    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, pin: str) -> str:
        self.parent.setdefault(pin, pin)
        while self.parent[pin] != pin:
            self.parent[pin] = self.parent[self.parent[pin]]
            pin = self.parent[pin]
        return pin

    def join(self, a: str, b: str) -> None:
        self.parent[self.find(a)] = self.find(b)


def _board_pin(board: str, name: str) -> str | None:
    """'2', 'D2', 'GPIO2' or 'TX' to 'GPIO2'; None for power and ground."""
    if m := re.fullmatch(r"(?:GPIO|D|IO)?(\d+)", name):
        return f"GPIO{int(m.group(1))}"
    if (n := _NAMED.get(board, {}).get(name)) is not None:
        return f"GPIO{n}"
    return None


def _rail(name: str) -> str | None:
    base = name.split(".")[0].upper()
    if base in ("GND", "VSS"):
        return "gnd"
    if base in ("3V3", "3.3V", "VCC", "VDD"):
        return "3v3"
    if base in ("5V", "VIN", "VBUS"):
        return "5v"
    return None


def convert(diagram: dict[str, Any], name: str) -> Imported:
    parts = diagram.get("parts")
    wires = diagram.get("connections")
    if not isinstance(parts, list) or not isinstance(wires, list):
        raise WokwiError("not a Wokwi diagram: no parts or no connections")
    by_id = {str(p.get("id")): p for p in parts if isinstance(p, dict)}
    boards = [
        p for p in by_id.values() if str(p.get("type", "")).startswith(("board-", "wokwi-esp32"))
    ]
    if not boards:
        raise WokwiError("the diagram has no ESP32 board")
    board_part = boards[0]
    board = BOARDS.get(str(board_part["type"]))
    notes: list[str] = []
    if board is None:
        raise WokwiError(
            f"the board {board_part['type']} is not emulated by domiot: "
            f"{', '.join(sorted(set(BOARDS.values())))}"
        )
    esp = str(board_part["id"])

    # Two passes: the wires alone, then through the resistors as well
    direct, through = _Nets(), _Nets()
    for wire in wires:
        if isinstance(wire, list) and len(wire) >= 2:
            direct.join(str(wire[0]), str(wire[1]))
            through.join(str(wire[0]), str(wire[1]))
    resistors = [p for p in by_id.values() if p.get("type") == "wokwi-resistor"]
    for r in resistors:
        through.join(f"{r['id']}:1", f"{r['id']}:2")

    # What each net is on the board: a GPIO or a rail
    net_name: dict[str, str] = {}
    for pin in list(through.parent):
        part, _, pin_name = pin.partition(":")
        if part == esp:
            what = _board_pin(board, pin_name) or _rail(pin_name)
            if what is not None:
                net_name.setdefault(through.find(pin), what)
        elif (by_id.get(part) or {}).get("type") in ("wokwi-gnd", "wokwi-vcc"):
            net_name.setdefault(through.find(pin), "gnd" if "gnd" in by_id[part]["type"] else "3v3")

    def on(part_id: str, pin: str) -> str | None:
        return net_name.get(through.find(f"{part_id}:{pin}"))

    def gpio(part_id: str, pin: str) -> str | None:
        what = on(part_id, pin)
        return what if what and what.startswith("GPIO") else None

    def resistor(part_id: str, pins: tuple[str, ...]) -> str | None:
        nets = {direct.find(f"{part_id}:{p}") for p in pins}
        for r in resistors:
            if {direct.find(f"{r['id']}:1"), direct.find(f"{r['id']}:2")} & nets:
                value = str((r.get("attrs") or {}).get("value", "1000"))
                return f"{value} ohm"
        return None

    out: list[dict[str, Any]] = []
    i2c: tuple[str, str] | None = None
    for pid, p in by_id.items():
        kind = str(p.get("type"))
        attrs = p.get("attrs") or {}
        if p is board_part or kind in ("wokwi-resistor", "wokwi-gnd", "wokwi-vcc"):
            continue
        ident = re.sub(r"[^a-z0-9_]", "_", pid.lower())
        if not re.match(r"[a-z]", ident):
            ident = "p_" + ident
        item: dict[str, Any] | None = None
        if kind == "wokwi-led":
            anode, cathode = gpio(pid, "A"), gpio(pid, "C")
            item = {"id": ident, "type": "led", "pin": anode or cathode}
            if anode is None and cathode is not None:
                item["active"] = "low"
            color = str(attrs.get("color", "red"))
            if color in LED_COLORS:
                item["color"] = color
            else:
                notes.append(f"{pid}: the colour {color!r} is not one of domiot's, red instead")
            if value := resistor(pid, ("A", "C")):
                item["resistor"] = value
        elif kind in ("wokwi-pushbutton", "wokwi-pushbutton-6mm"):
            sides = [("1.l", "1.r"), ("2.l", "2.r")]
            pins = [next((g for g in (gpio(pid, a), gpio(pid, b)) if g), None) for a, b in sides]
            rails = [on(pid, a) or on(pid, b) for a, b in sides]
            sig = next((x for x in pins if x), None)
            other = rails[1] if pins[0] else rails[0]
            item = {"id": ident, "type": "push_button", "pin": sig}
            item["pull"] = "down" if other in ("3v3", "5v") else "up"
        elif kind == "wokwi-pir-motion-sensor":
            item = {"id": ident, "type": "pir", "pin": gpio(pid, "OUT")}
        elif kind == "wokwi-relay-module":
            item = {"id": ident, "type": "relay", "pin": gpio(pid, "IN")}
        elif kind == "wokwi-servo":
            item = {"id": ident, "type": "servo", "pin": gpio(pid, "PWM")}
        elif kind == "wokwi-buzzer":
            item = {"id": ident, "type": "buzzer", "pin": gpio(pid, "2") or gpio(pid, "1")}
            item["kind"] = "passive"
        elif kind in ("wokwi-neopixel", "wokwi-led-ring", "wokwi-neopixel-matrix"):
            count = 1
            if kind == "wokwi-led-ring":
                count = int(attrs.get("pixels", 16))
            elif kind == "wokwi-neopixel-matrix":
                count = int(attrs.get("rows", 8)) * int(attrs.get("cols", 8))
            item = {"id": ident, "type": "ws2812", "pin": gpio(pid, "DIN"), "count": count}
        elif kind == "wokwi-dht22":
            item = {"id": ident, "type": "dht22", "pin": gpio(pid, "SDA")}
        elif kind in ("wokwi-ds18b20", "board-ds18b20"):
            item = {"id": ident, "type": "ds18b20", "pin": gpio(pid, "DQ")}
        elif kind in ("board-ssd1306", "wokwi-lcd1602", "wokwi-lcd2004") and (
            kind == "board-ssd1306" or attrs.get("pins") == "i2c"
        ):
            sda, scl = gpio(pid, "SDA"), gpio(pid, "SCL")
            if sda and scl:
                i2c = i2c or (sda, scl)
                if (sda, scl) != i2c:
                    notes.append(f"{pid}: on a second I2C bus, which domiot does not import")
            item = {"id": ident, "bus": "i2c0"}
            if kind == "board-ssd1306":
                item["type"] = "ssd1306"
            else:
                item["type"] = "lcd1602"
                if kind == "wokwi-lcd2004":
                    item |= {"columns": 20, "rows": 4}
            if sda is None or scl is None:
                notes.append(f"{pid}: SDA or SCL is not wired to a GPIO")
        else:
            notes.append(f"{pid} ({kind}): not a part domiot imports, left out")
            continue
        if "pin" in item and item["pin"] is None:
            notes.append(f"{pid} ({kind}): its signal pin is not wired to a GPIO, left out")
            continue
        out.append(item)

    project: dict[str, Any] = {"format": 1, "name": name, "board": board}
    project["firmware"] = {"binary": "firmware.bin"}
    if i2c is not None:
        project["buses"] = {"i2c0": {"type": "i2c", "sda": i2c[0], "scl": i2c[1]}}
    project["parts"] = out
    return Imported(project, notes)


def firmware_source(folder: Path) -> tuple[dict[str, str], str | None]:
    """The firmware next to the diagram, as domiot builds it, and a note if none."""
    if (folder / "platformio.ini").is_file():
        return {"platformio": "."}, None
    if (folder / "CMakeLists.txt").is_file():
        return {"idf": "."}, None
    for config in sorted(folder.glob("*.yaml")):
        if config.name != "domiot.yaml" and "esphome:" in config.read_text(encoding="utf-8"):
            return {"esphome": config.name}, None
    if list(folder.glob("*.ino")):
        return {"binary": "firmware.bin"}, (
            "the sketch (.ino) is not built by domiot: put it in a PlatformIO project, or "
            "export Wokwi's merged image (esptool merge-bin) to firmware.bin"
        )
    return {"binary": "firmware.bin"}, "no firmware found: give a merged flash image, firmware.bin"


def import_diagram(diagram: Path, out: Path) -> Imported:
    """Write out/domiot.yaml from diagram (Wokwi's diagram.json)."""
    try:
        data = json.loads(diagram.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise WokwiError(f"{diagram} cannot be read: {exc}") from None
    if not isinstance(data, dict):
        raise WokwiError(f"{diagram}: not a Wokwi diagram")
    name = re.sub(r"[^a-z0-9-]+", "-", out.resolve().name.lower()).strip("-") or "wokwi"
    result = convert(data, name)
    source, note = firmware_source(diagram.parent)
    rel = Path(os.path.relpath(diagram.parent.resolve(), out.resolve()))
    result.project["firmware"] = {k: (rel / v).as_posix() for k, v in source.items()}
    if note:
        result.notes.append(note)
    out.mkdir(parents=True, exist_ok=True)
    head = f"# Imported from Wokwi's {diagram.name} by domiot import-wokwi\n"
    text = yaml.safe_dump(result.project, sort_keys=False, allow_unicode=True)
    (out / "domiot.yaml").write_text(head + text, encoding="utf-8")
    return result
