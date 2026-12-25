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

from . import catalogue

# Wokwi's boards: "board-" and domiot's id, but for these
BOARDS = {
    "board-esp32-devkit-c-v4": "esp32-devkitc-v4",
    "wokwi-esp32-devkit-v1": "esp32-devkit-v1",
    "wokwi-arduino-uno": "arduino-uno",
    "wokwi-arduino-nano": "arduino-nano",
    "wokwi-arduino-mega": "arduino-mega-2560",
    "wokwi-pi-pico": "raspberry-pi-pico",
    "board-pi-pico": "raspberry-pi-pico",
    "board-pi-pico-w": "raspberry-pi-pico-w",
}
# What Wokwi's boards print by their pins, when it is not the GPIO's number
_NAMED = {
    "esp32-devkitc-v4": "TX=1 TX0=1 RX=3 RX0=3 VP=36 VN=39",
    "esp32-devkit-v1": "TX0=1 RX0=3 TX2=17 RX2=16 VP=36 VN=39",
    "esp32-cam": "TX=1 RX=3",
    "esp32-2432s028r": "TX=1 RX=3",
    "wemos-lolin32-lite": "VP=36 VN=39",
    "mch2022-badge": "TX=1 TX0=1 RX=3 RX0=3 SDA=22 SCL=21",
    "esp32-c3-devkitm-1": "TX=21 RX=20",
    "aitewinrobot-esp32c3-supermini": "TX=21 RX=20",
    "xiao-esp32-c3": "D0=2 D1=3 D2=4 D3=5 D4=6 D5=7 D6=21 D7=20 D8=8 D9=9 D10=10",
    "esp32-s3-devkitc-1": "TX=43 RX=44",
    "xiao-esp32-s3": "D0=1 D1=2 D2=3 D3=4 D4=5 D5=6 D6=43 D7=44 D8=7 D9=8 D10=9",
    "arduino-nano-esp32": "D2=5 D3=6 D4=7 D5=8 D6=9 D7=10 D8=17 D9=18 D10=21 D11=38 D12=47 "
    "D13=48 A0=1 A1=2 A2=3 A3=4 A4=11 A5=12 A6=13 A7=14 B0=46 B1=0 RX0=44 TX1=43",
    "m5stack-core-s3": "SDA=2 SCL=1 RX=18 TX=17",
    "deneyap-kart-v2": "D0=1 D1=2 D4=42 D5=41 D6=40 D7=39 D8=38 D9=48 D12=11 D13=10 D14=9 "
    "D15=8 A0=4 A1=5 A2=6 A3=7 A4=15 A5=16 A6=17 A7=18 SDA=47 SCL=21 TX=43 RX=44",
    "esp32-c6-devkitc-1": "TX=16 RX=17",
    "nodemcu-32s": "TX=1 RX=3 VP=36 VN=39",
    "wemos-d1-mini32": "TXD=1 RXD=3 SVP=36 SVN=39",
    "waveshare-esp32-s3-zero": "TX=43 RX=44",
    "waveshare-esp32-c3-zero": "TX=21 RX=20",
    "adafruit-qtpy-esp32-c3": "A0=4 A1=3 A2=1 A3=0 SDA=5 SCL=6 TX=21 RX=20 SCK=10 MI=8 MO=7",
    "xiao-rp2040": "D0=26 D1=27 D2=28 D3=29 D4=6 D5=7 D6=0 D7=1 D8=2 D9=4 D10=3",
    "arduino-nano-rp2040-connect": "TX1=0 RX0=1 D2=25 D3=15 D4=16 D5=17 D6=18 D7=19 D8=20 "
    "D9=21 D10=5 D11=7 D12=4 D13=6 A0=26 A1=27 A2=28 A3=29 A4=12 A5=13",
}
_ARDUINO = {
    "arduino-nano": {"TX": "D1", "RX": "D0"},
    "arduino-pro-mini": {"TXO": "D1", "RXI": "D0"},
}
# Parts that only need their pins. Wokwi's type: (domiot's, {"pin" or a role: its pin})
_SIMPLE: dict[str, tuple[str, dict[str, str]]] = {
    "wokwi-pir-motion-sensor": ("pir", {"pin": "OUT"}),
    "wokwi-relay-module": ("relay", {"pin": "IN"}),
    "wokwi-servo": ("servo", {"pin": "PWM"}),
    "wokwi-dht22": ("dht22", {"pin": "SDA"}),
    "wokwi-ds18b20": ("ds18b20", {"pin": "DQ"}),
    "board-ds18b20": ("ds18b20", {"pin": "DQ"}),
    "wokwi-potentiometer": ("potentiometer", {"pin": "SIG"}),
    "wokwi-slide-potentiometer": ("slide_potentiometer", {"pin": "SIG"}),
    "wokwi-photoresistor-sensor": ("photoresistor", {"pin": "AO"}),
    "wokwi-ntc-temperature-sensor": ("ntc_thermistor", {"pin": "OUT"}),
    "wokwi-analog-joystick": ("joystick", {"x": "HORZ", "y": "VERT", "sw?": "SEL"}),
    "wokwi-ky-040": ("rotary_encoder", {"clk": "CLK", "dt": "DT", "sw?": "SW"}),
}
# On I2C: (domiot's type, its SDA and SCL)
_ON_I2C = {
    "board-ssd1306": ("ssd1306", "SDA", "SCL"),
    "wokwi-lcd1602": ("lcd1602", "SDA", "SCL"),
    "wokwi-lcd2004": ("lcd1602", "SDA", "SCL"),
    "board-bmp180": ("bmp180", "SDA", "SCL"),
    "wokwi-mpu6050": ("mpu6050", "SDA", "SCL"),
    "wokwi-ds1307": ("ds1307", "SDA", "SCL"),
    "board-grove-oled-sh1107": ("sh1107", "SDA", "SCL.1"),
}
# On SPI: (domiot's type, its MOSI, SCK and MISO, {role: its pin})
_TFT = {"cs": "CS", "dc": "D/C", "reset?": "RST", "backlight?": "LED"}
_ON_SPI: dict[str, tuple[str, str, str, str, dict[str, str]]] = {
    "wokwi-ili9341": ("tft", "MOSI", "SCK", "MISO", _TFT),
    "board-ili9341-cap-touch": ("tft", "MOSI", "SCK", "MISO", _TFT),
    "board-st7789": (
        "tft", "SDA", "SCL", "", {"cs": "CS", "dc": "DC", "reset?": "RST", "backlight?": "BL"},
    ),
    "board-nokia-5110": (
        "nokia5110", "DIN", "CLK", "", {"cs": "CE", "dc": "DC", "reset?": "RST", "backlight?": "BL"},
    ),
    "wokwi-max7219-matrix": ("max7219", "DIN", "CLK", "", {"cs": "CS"}),
    "board-mfrc522": ("rc522", "MOSI", "SCK", "MISO", {"cs": "SDA", "reset?": "RST", "irq?": "IRQ"}),
}  # fmt: skip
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
    """'2', 'D2', 'GPIO2' or 'TX' to 'GPIO2'; None for power and ground. On an Arduino,
    '2' to 'D2' and 'A0' as it is."""
    if (spec := catalogue.boards().get(board)) is not None and spec.arduino:
        text = _ARDUINO.get(board, {}).get(name, name.split(".")[0])
        pin = f"D{text}" if text.isdigit() else text
        return pin if pin in spec.pins else None
    named = dict(word.split("=") for word in _NAMED.get(board, "").split())
    for text in (name, name.split(".")[0]):  # "G9.2" is a second pin of the same GPIO
        if text in named:
            return f"GPIO{named[text]}"
        if m := re.fullmatch(r"(?:GPIO|IO|D|GP|G)?(\d+)", text):
            return f"GPIO{int(m.group(1))}"
    return None


def _board_id(kind: str) -> str | None:
    board = BOARDS.get(kind, kind.removeprefix("board-"))
    return board if board in catalogue.boards() else None


def _rail(name: str) -> str | None:
    base = name.split(".")[0].upper()
    if base in ("GND", "VSS"):
        return "gnd"
    if base in ("3V3", "3V", "3.3V", "VCC", "VDD"):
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
        p
        for p in by_id.values()
        if str(p.get("type", "")).startswith(
            ("board-", "wokwi-esp32", "wokwi-arduino-", "wokwi-pi-pico")
        )
    ]
    boards.sort(key=lambda p: _board_id(str(p["type"])) is None)  # some parts are "board-" too
    if not boards:
        raise WokwiError("the diagram has no ESP32, Arduino or Pico board")
    board_part = boards[0]
    board = _board_id(str(board_part["type"]))
    notes: list[str] = []
    if board is None:
        raise WokwiError(
            f"the board {board_part['type']} is not emulated by domiot: "
            f"{', '.join(b.id for b in catalogue.boards().values() if b.emulated)}"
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
        return what if what in catalogue.boards()[board].pins else None

    def resistor(part_id: str, pins: tuple[str, ...]) -> str | None:
        nets = {direct.find(f"{part_id}:{p}") for p in pins}
        for r in resistors:
            if {direct.find(f"{r['id']}:1"), direct.find(f"{r['id']}:2")} & nets:
                value = str((r.get("attrs") or {}).get("value", "1000"))
                return f"{value} ohm"
        return None

    def pull(rail: str | None) -> str:
        """The resistor that holds a contact's pin while it is open."""
        return "down" if rail in ("3v3", "5v") else "up"

    def pins_of(part_id: str, roles: dict[str, str]) -> dict[str, str] | None:
        """The GPIO of each role; None if one that is needed has none."""
        found = {role: gpio(part_id, pin) for role, pin in roles.items()}
        if any(g is None and not role.endswith("?") for role, g in found.items()):
            return None
        return {role.rstrip("?"): g for role, g in found.items() if g}

    out: list[dict[str, Any]] = []
    i2c: tuple[str, str] | None = None
    spi: dict[str, str] = {}

    def on_i2c(part_id: str, sda_pin: str, scl_pin: str) -> None:
        nonlocal i2c
        sda, scl = gpio(part_id, sda_pin), gpio(part_id, scl_pin)
        if sda is None or scl is None:
            notes.append(f"{part_id}: SDA or SCL is not wired to a GPIO")
            return
        i2c = i2c or (sda, scl)
        if (sda, scl) != i2c:
            notes.append(f"{part_id}: on a second I2C bus, which domiot does not import")

    def on_spi(part_id: str, mosi: str, sclk: str, miso: str) -> None:
        lines = {"mosi": gpio(part_id, mosi), "sclk": gpio(part_id, sclk)}
        if None in lines.values():
            notes.append(f"{part_id}: MOSI or SCK is not wired to a GPIO")
            return
        lines["miso"] = gpio(part_id, miso) if miso else None
        wired = {role: g for role, g in lines.items() if g}
        if any(spi.get(role, g) != g for role, g in wired.items()):
            notes.append(f"{part_id}: on a second SPI bus, which domiot does not import")
        for role, g in wired.items():
            spi.setdefault(role, g)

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
            item["pull"] = pull(other)
        elif kind == "wokwi-slide-switch":
            item = {"id": ident, "type": "slide_switch", "pin": gpio(pid, "2")}
            item["pull"] = pull(on(pid, "1") or on(pid, "3"))
        elif kind == "wokwi-dip-switch-8":
            sides = [(f"{n}a", f"{n}b") for n in range(1, 9)]
            contacts = {f"sw{n}": gpio(pid, a) or gpio(pid, b) for n, (a, b) in enumerate(sides, 1)}
            item = {"id": ident, "type": "dip_switch"}
            item["pins"] = {k: v for k, v in contacts.items() if v} or None
            others = [on(pid, side) for ab in sides for side in ab]
            item["pull"] = pull(next((r for r in others if r in ("3v3", "5v", "gnd")), None))
        elif kind == "wokwi-led-bar-graph":
            high = pins_of(pid, {f"led{n}?": f"A{n}" for n in range(1, 11)})
            low = pins_of(pid, {f"led{n}?": f"C{n}" for n in range(1, 11)})
            item = {"id": ident, "type": "led_bar", "pins": high or low or None}
            if low and not high:
                item["active"] = "low"
        elif kind == "wokwi-ks2e-m-dc5":
            one, two = gpio(pid, "COIL1"), gpio(pid, "COIL2")
            item = {"id": ident, "type": "relay_dpdt", "pin": one or two}
            if "3v3" in (on(pid, "COIL1"), on(pid, "COIL2")) or "5v" in (
                on(pid, "COIL1"),
                on(pid, "COIL2"),
            ):
                item["active"] = "low"
        elif kind in _SIMPLE:
            to, roles = _SIMPLE[kind]
            item = {"id": ident, "type": to}
            if "pin" in roles:
                item["pin"] = gpio(pid, roles["pin"])
            else:
                item["pins"] = pins_of(pid, roles)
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
        elif kind in _ON_I2C and (not kind.startswith("wokwi-lcd") or attrs.get("pins") == "i2c"):
            to, sda, scl = _ON_I2C[kind]
            on_i2c(pid, sda, scl)
            item = {"id": ident, "bus": "i2c0", "type": to}
            if kind == "wokwi-lcd2004":
                item |= {"columns": 20, "rows": 4}
            if kind == "wokwi-mpu6050" and on(pid, "AD0") in ("3v3", "5v"):
                item["address"] = 0x69
        elif kind in _ON_SPI:
            to, mosi, sclk, miso, roles = _ON_SPI[kind]
            item = {"id": ident, "bus": "spi0", "type": to, "pins": pins_of(pid, roles)}
            if item["pins"] is not None:
                on_spi(pid, mosi, sclk, miso)
            if kind == "board-st7789":
                item["controller"] = "st7789"
            if kind == "wokwi-max7219-matrix" and int(attrs.get("chain", 1)) > 1:
                item["modules"] = int(attrs["chain"])
            if kind == "board-ili9341-cap-touch":
                on_i2c(pid, "SDA", "SCL")
                out.append({"id": f"{ident}_touch", "bus": "i2c0", "type": "touch_ft6206"})
        else:
            notes.append(f"{pid} ({kind}): not a part domiot imports, left out")
            continue
        if None in (item.get("pin", ""), item.get("pins", "")):
            notes.append(f"{pid} ({kind}): its signal pin is not wired to a GPIO, left out")
            continue
        out.append(item)

    project: dict[str, Any] = {"format": 1, "name": name, "board": board}
    project["firmware"] = {"binary": "firmware.bin"}
    buses: dict[str, Any] = {}
    if i2c is not None:
        buses["i2c0"] = {"type": "i2c", "sda": i2c[0], "scl": i2c[1]}
    if spi:
        buses["spi0"] = {"type": "spi", **spi}
    if buses:
        project["buses"] = buses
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
