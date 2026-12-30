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
    "nodemcu-v2": "TX=1 RX=3 D0=16 D1=5 D2=4 D3=0 D4=2 D5=14 D6=12 D7=13 D8=15",
    "wemos-d1-mini": "TX=1 RX=3 D0=16 D1=5 D2=4 D3=0 D4=2 D5=14 D6=12 D7=13 D8=15",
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
    if spec is not None and name == "A0" and name in spec.pins:  # an ESP8266's
        return name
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


def _board_in(by_id: dict[str, dict[str, Any]]) -> tuple[dict[str, Any], str]:
    """The diagram's board, and domiot's id of it."""
    boards = [
        p
        for p in by_id.values()
        if str(p.get("type", "")).startswith(
            ("board-", "wokwi-esp32", "wokwi-arduino-", "wokwi-pi-pico")
        )
    ]
    if not boards:
        raise WokwiError("the diagram has no ESP32, Arduino or Pico board")
    for part in boards:  # some parts are "board-" too
        if (board := _board_id(str(part["type"]))) is not None:
            return part, board
    raise WokwiError(
        f"the board {boards[0]['type']} is not emulated by domiot: "
        f"{', '.join(b.id for b in catalogue.boards().values() if b.emulated)}"
    )


def _pull(rail: str | None) -> str:
    """The resistor that holds a contact's pin while it is open."""
    return "down" if rail in ("3v3", "5v") else "up"


class _Circuit:
    """A diagram's wires around its board, and what each of its parts is in domiot."""

    def __init__(self, by_id: dict[str, dict[str, Any]], wires: list[Any]):
        self.by_id = by_id
        self.board_part, self.board = _board_in(by_id)
        self.notes: list[str] = []
        self.out: list[dict[str, Any]] = []
        self.i2c: tuple[str, str] | None = None
        self.spi: dict[str, str] = {}
        # Two passes: the wires alone, then through the resistors as well
        self.direct, self.through = _Nets(), _Nets()
        for wire in wires:
            if isinstance(wire, list) and len(wire) >= 2:
                self.direct.join(str(wire[0]), str(wire[1]))
                self.through.join(str(wire[0]), str(wire[1]))
        self.resistors = [i for i, p in by_id.items() if p.get("type") == "wokwi-resistor"]
        for r in self.resistors:
            self.through.join(f"{r}:1", f"{r}:2")
        self.net_name = self._names()

    def _names(self) -> dict[str, str]:
        """What each net is on the board: a GPIO or a rail."""
        names: dict[str, str] = {}
        for pin in list(self.through.parent):
            part, _, pin_name = pin.partition(":")
            kind = (self.by_id.get(part) or {}).get("type")
            what = None
            if part == str(self.board_part.get("id")):
                what = _board_pin(self.board, pin_name) or _rail(pin_name)
            elif kind in ("wokwi-gnd", "wokwi-vcc"):
                what = "gnd" if kind == "wokwi-gnd" else "3v3"
            if what is not None:
                names.setdefault(self.through.find(pin), what)
        return names

    # What a part's pin is wired to

    def on(self, part: str, pin: str) -> str | None:
        return self.net_name.get(self.through.find(f"{part}:{pin}"))

    def gpio(self, part: str, pin: str) -> str | None:
        what = self.on(part, pin)
        return what if what in catalogue.boards()[self.board].pins else None

    def resistor(self, part: str, pins: tuple[str, ...]) -> str | None:
        nets = {self.direct.find(f"{part}:{p}") for p in pins}
        for r in self.resistors:
            if {self.direct.find(f"{r}:1"), self.direct.find(f"{r}:2")} & nets:
                return f"{_attrs(self.by_id[r]).get('value', '1000')} ohm"
        return None

    def pins_of(self, part: str, roles: dict[str, str]) -> dict[str, str] | None:
        """The GPIO of each role; None if one that is needed has none."""
        found = {role: self.gpio(part, pin) for role, pin in roles.items()}
        if any(g is None and not role.endswith("?") for role, g in found.items()):
            return None
        return {role.rstrip("?"): g for role, g in found.items() if g}

    def on_i2c(self, part: str, sda_pin: str, scl_pin: str) -> None:
        sda, scl = self.gpio(part, sda_pin), self.gpio(part, scl_pin)
        if sda is None or scl is None:
            self.notes.append(f"{part}: SDA or SCL is not wired to a GPIO")
            return
        self.i2c = self.i2c or (sda, scl)
        if (sda, scl) != self.i2c:
            self.notes.append(f"{part}: on a second I2C bus, which domiot does not import")

    def on_spi(self, part: str, mosi: str, sclk: str, miso: str) -> None:
        lines = {"mosi": self.gpio(part, mosi), "sclk": self.gpio(part, sclk)}
        if None in lines.values():
            self.notes.append(f"{part}: MOSI or SCK is not wired to a GPIO")
            return
        lines["miso"] = self.gpio(part, miso) if miso else None
        wired = {role: g for role, g in lines.items() if g}
        if any(self.spi.get(role, g) != g for role, g in wired.items()):
            self.notes.append(f"{part}: on a second SPI bus, which domiot does not import")
        for role, g in wired.items():
            self.spi.setdefault(role, g)

    # The parts: Wokwi's id and attributes, to domiot's part

    def led(self, part: str, attrs: dict[str, Any]) -> dict[str, Any]:
        anode, cathode = self.gpio(part, "A"), self.gpio(part, "C")
        item: dict[str, Any] = {"type": "led", "pin": anode or cathode}
        if anode is None and cathode is not None:
            item["active"] = "low"
        color = str(attrs.get("color", "red"))
        if color in LED_COLORS:
            item["color"] = color
        else:
            self.notes.append(f"{part}: the colour {color!r} is not one of domiot's, red instead")
        if value := self.resistor(part, ("A", "C")):
            item["resistor"] = value
        return item

    def button(self, part: str, attrs: dict[str, Any]) -> dict[str, Any]:
        sides = [("1.l", "1.r"), ("2.l", "2.r")]
        pins = [self.gpio(part, a) or self.gpio(part, b) for a, b in sides]
        rails = [self.on(part, a) or self.on(part, b) for a, b in sides]
        other = rails[1] if pins[0] else rails[0]
        return {"type": "push_button", "pin": pins[0] or pins[1], "pull": _pull(other)}

    def slide_switch(self, part: str, attrs: dict[str, Any]) -> dict[str, Any]:
        rail = self.on(part, "1") or self.on(part, "3")
        return {"type": "slide_switch", "pin": self.gpio(part, "2"), "pull": _pull(rail)}

    def dip_switch(self, part: str, attrs: dict[str, Any]) -> dict[str, Any]:
        sides = [(f"{n}a", f"{n}b") for n in range(1, 9)]
        contacts = {
            f"sw{n}": self.gpio(part, a) or self.gpio(part, b) for n, (a, b) in enumerate(sides, 1)
        }
        others = [self.on(part, side) for ab in sides for side in ab]
        rail = next((r for r in others if r in ("3v3", "5v", "gnd")), None)
        pins = {k: v for k, v in contacts.items() if v} or None
        return {"type": "dip_switch", "pins": pins, "pull": _pull(rail)}

    def led_bar(self, part: str, attrs: dict[str, Any]) -> dict[str, Any]:
        high = self.pins_of(part, {f"led{n}?": f"A{n}" for n in range(1, 11)})
        low = self.pins_of(part, {f"led{n}?": f"C{n}" for n in range(1, 11)})
        item: dict[str, Any] = {"type": "led_bar", "pins": high or low or None}
        return item | ({"active": "low"} if low and not high else {})

    def relay(self, part: str, attrs: dict[str, Any]) -> dict[str, Any]:
        coil = ("COIL1", "COIL2")
        item: dict[str, Any] = {
            "type": "relay_dpdt", "pin": self.gpio(part, coil[0]) or self.gpio(part, coil[1]),
        }  # fmt: skip
        powered = any(self.on(part, end) in ("3v3", "5v") for end in coil)
        return item | ({"active": "low"} if powered else {})

    def buzzer(self, part: str, attrs: dict[str, Any]) -> dict[str, Any]:
        pin = self.gpio(part, "2") or self.gpio(part, "1")
        return {"type": "buzzer", "pin": pin, "kind": "passive"}

    def pixels(self, part: str, attrs: dict[str, Any]) -> dict[str, Any]:
        count = 1
        kind = self.by_id[part]["type"]
        if kind == "wokwi-led-ring":
            count = int(attrs.get("pixels", 16))
        elif kind == "wokwi-neopixel-matrix":
            count = int(attrs.get("rows", 8)) * int(attrs.get("cols", 8))
        return {"type": "ws2812", "pin": self.gpio(part, "DIN"), "count": count}

    def simple(self, part: str, kind: str) -> dict[str, Any]:
        to, roles = _SIMPLE[kind]
        if "pin" in roles:
            return {"type": to, "pin": self.gpio(part, roles["pin"])}
        return {"type": to, "pins": self.pins_of(part, roles)}

    def i2c_part(self, part: str, kind: str) -> dict[str, Any]:
        to, sda, scl = _ON_I2C[kind]
        self.on_i2c(part, sda, scl)
        item: dict[str, Any] = {"bus": "i2c0", "type": to}
        if kind == "wokwi-lcd2004":
            item |= {"columns": 20, "rows": 4}
        if kind == "wokwi-mpu6050" and self.on(part, "AD0") in ("3v3", "5v"):
            item["address"] = 0x69
        return item

    def spi_part(self, part: str, kind: str, attrs: dict[str, Any]) -> dict[str, Any]:
        to, mosi, sclk, miso, roles = _ON_SPI[kind]
        item: dict[str, Any] = {"bus": "spi0", "type": to, "pins": self.pins_of(part, roles)}
        if item["pins"] is not None:
            self.on_spi(part, mosi, sclk, miso)
        if kind == "board-st7789":
            item["controller"] = "st7789"
        if kind == "wokwi-max7219-matrix" and int(attrs.get("chain", 1)) > 1:
            item["modules"] = int(attrs["chain"])
        return item

    def item(self, part: str, kind: str, attrs: dict[str, Any]) -> dict[str, Any] | None:
        """domiot's part; None for one it does not have."""
        if kind in _MADE_BY:
            made: dict[str, Any] = getattr(self, _MADE_BY[kind])(part, attrs)
            return made
        if kind in _SIMPLE:
            return self.simple(part, kind)
        if kind in _ON_I2C and (not kind.startswith("wokwi-lcd") or attrs.get("pins") == "i2c"):
            return self.i2c_part(part, kind)
        if kind in _ON_SPI:
            return self.spi_part(part, kind, attrs)
        return None

    def add(self, part: str) -> None:
        kind = str(self.by_id[part].get("type"))
        ident = re.sub(r"[^a-z0-9_]", "_", part.lower())
        if not re.match(r"[a-z]", ident):
            ident = "p_" + ident
        item = self.item(part, kind, _attrs(self.by_id[part]))
        if item is None:
            self.notes.append(f"{part} ({kind}): not a part domiot imports, left out")
            return
        if kind == "board-ili9341-cap-touch":
            self.on_i2c(part, "SDA", "SCL")
            self.out.append({"id": f"{ident}_touch", "bus": "i2c0", "type": "touch_ft6206"})
        if None in (item.get("pin", ""), item.get("pins", "")):
            self.notes.append(f"{part} ({kind}): its signal pin is not wired to a GPIO, left out")
            return
        self.out.append({"id": ident, **item})

    def buses(self) -> dict[str, Any]:
        found: dict[str, Any] = {}
        if self.i2c is not None:
            found["i2c0"] = {"type": "i2c", "sda": self.i2c[0], "scl": self.i2c[1]}
        if self.spi:
            found["spi0"] = {"type": "spi", **self.spi}
        return found


_MADE_BY = {
    "wokwi-led": "led",
    "wokwi-pushbutton": "button",
    "wokwi-pushbutton-6mm": "button",
    "wokwi-slide-switch": "slide_switch",
    "wokwi-dip-switch-8": "dip_switch",
    "wokwi-led-bar-graph": "led_bar",
    "wokwi-ks2e-m-dc5": "relay",
    "wokwi-buzzer": "buzzer",
    "wokwi-neopixel": "pixels",
    "wokwi-led-ring": "pixels",
    "wokwi-neopixel-matrix": "pixels",
}


def _attrs(part: dict[str, Any]) -> dict[str, Any]:
    attrs = part.get("attrs")
    return attrs if isinstance(attrs, dict) else {}


def convert(diagram: dict[str, Any], name: str) -> Imported:
    parts = diagram.get("parts")
    wires = diagram.get("connections")
    if not isinstance(parts, list) or not isinstance(wires, list):
        raise WokwiError("not a Wokwi diagram: no parts or no connections")
    circuit = _Circuit({str(p.get("id")): p for p in parts if isinstance(p, dict)}, wires)
    for ident, part in circuit.by_id.items():
        wiring = part.get("type") in ("wokwi-resistor", "wokwi-gnd", "wokwi-vcc")
        if part is not circuit.board_part and not wiring:
            circuit.add(ident)
    project: dict[str, Any] = {"format": 1, "name": name, "board": circuit.board}
    project["firmware"] = {"binary": "firmware.bin"}
    if buses := circuit.buses():
        project["buses"] = buses
    project["parts"] = circuit.out
    return Imported(project, circuit.notes)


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
