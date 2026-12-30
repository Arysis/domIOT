"""What a new C++ project of the studio starts with: the button and the LED of
`domiot new`, or that and one more part, wired on free pins with its guide's example in
the program. tools/run_guides.py builds and runs the same examples, on the same pins."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import catalogue, guides, newproject, yaml12
from .yamltext import header_of, patch

# By chip: the pins left by the new project's button and LED, and those of its buses. On an
# ESP32, any of them reads a voltage; an Arduino has its own for that (ANALOG), and only some
# of the others dim a LED or interrupt the chip: D3 does both
_ARDUINO = ["D3", "D5", "D6", "D9", "D2", "D4", "D10", "D11", "D12"]
FREE = {
    "c3": ["GPIO4", "GPIO1", "GPIO5", "GPIO0", "GPIO6", "GPIO7", "GPIO18", "GPIO19"],
    "s3": ["GPIO6", "GPIO7", "GPIO15", "GPIO16", "GPIO17", "GPIO18", "GPIO21", "GPIO1", "GPIO2"],
    "esp32": [
        "GPIO32",
        "GPIO33",
        "GPIO25",
        "GPIO26",
        "GPIO4",
        "GPIO16",
        "GPIO17",
        "GPIO23",
        "GPIO5",
    ],
    "uno": _ARDUINO,
    "nano": _ARDUINO,
    "mega": _ARDUINO,
    "pico": ["GPIO6", "GPIO7", "GPIO10", "GPIO11", "GPIO12", "GPIO13", "GPIO2", "GPIO8", "GPIO9"],
}
FREE["esp8266"] = ["GPIO13", "GPIO4", "GPIO5", "GPIO2", "GPIO0", "GPIO16", "GPIO15"]
ANALOG = {chip: ["A0", "A1", "A2", "A3"] for chip in ("uno", "nano", "mega")}
ANALOG["esp8266"] = ["A0"]
ANALOG["pico"] = ["GPIO26", "GPIO27", "GPIO28"]
BUSES = {
    "c3": {"i2c": ("GPIO6", "GPIO7"), "spi": ("GPIO6", "GPIO7", "GPIO0")},
    "s3": {"i2c": ("GPIO8", "GPIO9"), "spi": ("GPIO12", "GPIO11", "GPIO13")},
    "esp32": {"i2c": ("GPIO21", "GPIO22"), "spi": ("GPIO14", "GPIO13", "GPIO27")},
    "esp8266": {"i2c": ("GPIO4", "GPIO5"), "spi": ("GPIO14", "GPIO13", "GPIO12")},
    "pico": {"i2c": ("GPIO4", "GPIO5"), "spi": ("GPIO18", "GPIO19", "GPIO16")},
}
ROLES = {"i2c": ("sda", "scl"), "spi": ("sclk", "mosi", "miso")}
NAMES = Path(__file__).parent / "data" / "ui" / "fr.json"

# The part added: its name in the project, its type
STARTERS: dict[str, tuple[str, str] | None] = {
    "led": None,
    "thermometer": ("thermometre", "dht22"),
    "light": ("lumiere", "photoresistor"),
    "motion": ("mouvement", "pir"),
    "screen": ("ecran", "ssd1306"),
    "servo": ("servo", "servo"),
}


class FreePins:
    """The pins a new project of this chip has left, taken one after the other."""

    def __init__(self, chip: str):
        self.digital = iter(FREE[chip])
        self.analog = iter(ANALOG[chip]) if chip in ANALOG else self.digital

    def take(self, analog: bool = False) -> str:
        return next(self.analog if analog else self.digital)


def bus_pins(kind: str, chip: str) -> dict[str, str]:
    fixed = catalogue.boards()[newproject.TEMPLATES[chip].board].buses
    if kind in fixed:
        return fixed[kind]
    return dict(zip(ROLES[kind], BUSES[chip][kind], strict=True))


def wire(pid: str, kind: str, chip: str, project: dict[str, Any], free: FreePins) -> dict[str, Any]:
    """A part of this type on the next free pins, or on its bus, which project gets."""
    spec = catalogue.part_types()[kind]
    part: dict[str, Any] = {"id": pid, "type": kind}
    if spec.pin != "none":
        part["pin"] = free.take(spec.adc)
    if spec.roles:
        part["pins"] = {
            role: free.take(role in spec.adc_roles) for role in spec.roles if not role.endswith("?")
        }
    board = catalogue.boards()[newproject.TEMPLATES[chip].board]
    if "uart" in spec.params and (own := board.uarts.get(spec.params["uart"].get("default"))):
        # A Mega's serial ports have their own pins; a part that only talks takes one
        part["pins"] = {role: pin for role, pin in own.items() if role in spec.roles}
    if "uart" in spec.params and board.units:
        able = board.units["uart"][spec.params["uart"].get("default")]
        part["pins"] = {role: pins[0] for role, pins in able.items() if role in spec.roles}
    if "uart" in spec.params and not board.has_uart(spec.params["uart"].get("default", 1)):
        part["uart"] = 1
    if spec.bus:
        part["bus"] = f"{spec.bus}0"
        project["buses"] = {part["bus"]: {"type": spec.bus, **bus_pins(spec.bus, chip)}}
    if "pull" in spec.params:
        part["pull"] = "up"
    return part


def create(dest: Path, chip: str, name: str, starter: str) -> None:
    """A new C++ project, with this starter's part and its example."""
    if starter not in STARTERS:
        raise newproject.NewProjectError(f"no starter {starter!r} ({', '.join(STARTERS)})")
    newproject.create(dest, chip=chip, name=name, firmware="arduino")
    added = STARTERS[starter]
    if added is None:
        return
    file = dest / "domiot.yaml"
    text = file.read_text(encoding="utf-8")
    project = yaml12.load(text)
    part = wire(*added, chip, project, FreePins(chip))
    project["parts"].append(part)
    file.write_text(patch(text, project, header_of(text)), encoding="utf-8", newline="\n")
    sketch, ini = dest / "firmware/src/main.cpp", dest / "firmware/platformio.ini"
    names = json.loads(NAMES.read_text(encoding="utf-8"))["parts"]
    texts = (sketch.read_text(encoding="utf-8"), ini.read_text(encoding="utf-8"))
    for path, new in zip((sketch, ini), guides.insert(part, project, *texts, names), strict=True):
        path.write_text(new, encoding="utf-8", newline="\n")
