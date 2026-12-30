"""The part catalogue and the board descriptions shipped with domIOT."""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from typing import Any

from . import units, yaml12

# GPIO5 on an ESP32 or a Pico; D5 and A0 on an Arduino, as printed on it
PIN_PATTERN = "^(GPIO|D|A)[0-9]{1,2}$"
_PIN = re.compile(r"^(GPIO|D|A)([0-9]{1,2})$")
ANALOG = 100  # the number of A0, for the bridge and in the run: D0 is 0


@dataclass(frozen=True)
class PartType:
    name: str
    description: str
    pin: str  # "required", "optional" or "none"
    bus: str | None
    adc: bool
    params: dict
    actions: tuple[str, ...]
    quantities: dict[str, str | None]  # quantity -> unit (None: no unit)
    ports: dict[str, str] = field(default_factory=dict)  # power port -> in, out or both
    model: str | None = None  # its module in domiot.parts (contract v1, ADR 0016)
    addresses: tuple[int, ...] = ()  # I2C addresses the chip can take, the default first
    roles: tuple[str, ...] = ()  # a part on several pins: their names under `pins`
    adc_roles: tuple[str, ...] = ()  # those of its pins that are ADC inputs
    outputs: tuple[str, ...] = ()  # a switch: what it feeds, its default first (ADR 0023)
    # A switch can feed these of its roles ("pin" for a part with one), instead of a GPIO
    loads: tuple[str, ...] = ()
    logic: bool = False  # its outputs are logic levels, like a GPIO's, not a supply
    # An expander (ADR 0029): what it reads ("contact" or "analog"), and on which channels
    reads: str | None = None
    channels: tuple[str, ...] = ()
    signal: str | None = None  # "contact" or "analog": such an expander can read it
    wire: bool = False  # bit-banged on its pin, played from the virtual clock (M9)

    @property
    def load(self) -> bool:
        return bool(self.loads)

    @property
    def fed_roles(self) -> tuple[str, ...]:
        """The roles that `through` can name."""
        return ("pin",) if self.signal else self.loads


@dataclass(frozen=True)
class Board:
    id: str
    name: str
    chip: str
    emulated: bool
    rails: tuple[str, ...]
    pins: dict[str, dict] = field(default_factory=dict)
    power: dict = field(default_factory=dict)
    adc_units: dict[int, str] = field(default_factory=dict)
    supply: float = 3.3  # V, of its pins and of the parts on them
    # The buses and serial ports that only go on these pins: {"i2c": {"sda": "A4", ...}},
    # {1: {"tx": "D18", "rx": "D19"}}; an ESP32 puts them on any pin
    buses: dict[str, dict[str, str]] = field(default_factory=dict)
    uarts: dict[int, dict[str, str]] = field(default_factory=dict)
    # A Pico's: the pins each of its I2Cs, SPIs and UARTs can take, {"i2c": {0: {"sda": [...]}}}
    units: dict[str, dict[int, dict[str, list[str]]]] = field(default_factory=dict)

    @property
    def arduino(self) -> bool:
        """One of Arduino's AVR boards: D13, A0, 5 V, no Wi-Fi."""
        return self.chip.startswith("atmega")

    @property
    def real_only(self) -> bool:
        """No emulator plays it: its program is built and sent to the real board (ADR 0028)."""
        return self.chip == "esp8266"

    @property
    def pull_down(self) -> bool:
        """Its chip has pull-down resistors that any pin can take."""
        return not self.arduino and not self.real_only

    @property
    def networked(self) -> bool:
        """An ESP32: domIOT gives it a network, ESPHome and ESP-IDF."""
        return self.chip.startswith("esp32")

    def unit_of(self, kind: str, pins: dict[str, Any]) -> int | None:
        """Which of its I2Cs, SPIs or UARTs takes these pins, by role; None: no one."""
        for number, roles in self.units[kind].items():
            if all(pins[role] in taken for role, taken in roles.items() if pins.get(role)):
                return number
        return None

    def has_uart(self, number: int) -> bool:
        """The ESP32-C3 and C6 have two serial ports, UART0 and UART1."""
        return number < 2 or not self.chip.startswith("esp32c")

    def pin_name(self, number: int) -> str:
        """What the board calls a pin: 5 is GPIO5 or D5, 100 is A0."""
        if number >= ANALOG:
            return f"A{number - ANALOG}"
        return f"D{number}" if self.arduino else f"GPIO{number}"


def _read(*parts: str) -> str:
    return resources.files("domiot").joinpath("data", *parts).read_text(encoding="utf-8")


def _loads(spec: dict) -> tuple[str, ...]:
    """``load: true`` is each pin the part cannot go without; else its roles."""
    load = spec.get("load", False)
    if isinstance(load, list):
        return tuple(load)
    if not load:
        return ()
    return tuple(r for r in spec.get("pins") or ("pin",) if not r.endswith("?"))


@cache
def part_types() -> dict[str, PartType]:
    data = yaml12.load(_read("parts.yaml"))
    types = {}
    for name, spec in data["parts"].items():
        types[name] = PartType(
            name=name,
            description=spec.get("description", ""),
            pin=spec.get("pin", "none") if not isinstance(spec.get("pins"), list) else "none",
            bus=spec.get("bus"),
            adc=bool(spec.get("adc", False)),
            adc_roles=tuple(spec["adc"]) if isinstance(spec.get("adc"), list) else (),
            params=dict(spec.get("params") or {}),
            actions=tuple(spec.get("actions") or ()),
            quantities=dict(spec.get("quantities") or {}),
            ports=dict(spec.get("ports") or {}),
            model=spec.get("model"),
            addresses=tuple(spec.get("addresses") or ()),
            roles=tuple(spec.get("pins") or ()),
            outputs=tuple(spec.get("outputs") or ()),
            loads=_loads(spec),
            logic=bool(spec.get("logic", False)),
            reads=spec.get("reads"),
            channels=tuple(spec.get("channels") or ()),
            signal=spec.get("signal"),
            wire=bool(spec.get("wire", False)),
        )
    return types


@cache
def world_actions() -> dict[str, tuple[str, ...]]:
    data = yaml12.load(_read("parts.yaml"))
    return {name: tuple(spec.get("actions") or ()) for name, spec in data["world"].items()}


@cache
def world_quantities() -> dict[str, str]:
    """The world's quantities a sensor reads (M8), with their unit."""
    data = yaml12.load(_read("parts.yaml"))
    return {name: spec["unit"] for name, spec in data["world"].items() if "unit" in spec}


def _on_base(data: dict, base: dict) -> dict:
    pins = {}
    for pin, own in data["pins"].items():
        # The base board's own LED or button is not on this one
        chip = {k: v for k, v in (base["pins"].get(pin) or {}).items() if k != "board"}
        pins[pin] = {k: v for k, v in (chip | (own or {})).items() if v is not None}
    return base | data | {"pins": pins}


def _units_on(pins: dict, units: dict) -> dict:
    """The chip's I2Cs, SPIs and UARTs, with the pins that this board has."""
    return {
        kind: {
            number: {role: [p for p in names if p in pins] for role, names in roles.items()}
            for number, roles in numbered.items()
        }
        for kind, numbered in units.items()
    }


@cache
def boards() -> dict[str, Board]:
    """The boards by id. A board with a ``base`` lists its own pins only: what the chip
    does with them, its currents and its ADC units come from the base."""
    folder = resources.files("domiot").joinpath("data", "boards")
    files = [e for e in folder.iterdir() if e.name.endswith(".yaml")]
    texts = [yaml12.load(e.read_text(encoding="utf-8")) for e in files]
    by_id = {data["id"]: data for data in texts}
    result = {}
    for bid in sorted(by_id):
        data = by_id[bid]
        if "base" in data:
            data = _on_base(data, by_id[data["base"]])
        result[data["id"]] = Board(
            id=data["id"],
            name=data["name"],
            chip=data["chip"],
            emulated=bool(data["emulated"]),
            rails=tuple(data.get("rails") or ()),
            pins={k: dict(v or {}) for k, v in (data.get("pins") or {}).items()},
            power=dict(data.get("power") or {}),
            adc_units=dict(data.get("adc_units") or {}),
            supply=float(units.parse(str(data.get("supply", "3.3 V"))).to("V")),
            buses=dict(data.get("buses") or {}),
            uarts=dict(data.get("uarts") or {}),
            units=_units_on(data["pins"], data.get("units") or {}),
        )
    return result


DEFAULT_BOARD = "esp32-c3-devkitm-1"


def board_of(project: dict) -> Board:
    """The project's board (the ESP32-C3-DevKitM-1 when it names none that exists)."""
    known = boards()
    return known.get(str(project.get("board") or "")) or known[DEFAULT_BOARD]


def gpio_number(pin: str) -> int | None:
    match = _PIN.match(pin)
    if match is None:
        return None
    return int(match[2]) + (ANALOG if match[1] == "A" else 0)


def pin_number(pin: object) -> int:
    """The number of a pin that domiot check accepted."""
    number = gpio_number(str(pin))
    if number is None:
        raise ValueError(f"{pin!r} is not a pin name")
    return number


def in_code(pin: object) -> str:
    """What a C++ program calls a pin: 5 for GPIO5 and D5, A0 for A0."""
    return re.sub(r"^(GPIO|D)", "", str(pin))


_PIN_SCHEMA = {"type": "string", "pattern": PIN_PATTERN}
_FEED_SCHEMA = {
    "type": "string",
    "pattern": "^[a-z][a-z0-9_]*(\\.[a-z0-9]+)?$",
    "description": "The switch that feeds it instead of a GPIO: relais, relais.nc, carte.k3.",
}
_READ_SCHEMA = _FEED_SCHEMA | {
    "description": "The expander that reads it instead of a GPIO: extension.a0.",
}


def feeds(part: dict) -> dict[str, tuple[str, str]]:
    """What feeds a part through a switch: its role ("pin" for a part with one) -> the
    switch's id and its output ("" for the default one)."""
    through = part.get("through")
    if isinstance(through, str):
        through = {"pin": through}
    if not isinstance(through, dict):
        return {}
    found = {}
    for role, text in through.items():
        name, _, output = str(text).partition(".")
        found[str(role)] = (name, output)
    return found


def part_schema(part_type: PartType) -> dict:
    """JSON Schema of one part entry of this type in domiot.yaml."""
    properties: dict = {
        "id": {"type": "string", "pattern": "^[a-z][a-z0-9_]*$"},
        "type": {"const": part_type.name},
    }
    required = ["id", "type"]
    if part_type.pin != "none":
        properties["pin"] = dict(_PIN_SCHEMA)
        if part_type.pin == "required" and not part_type.fed_roles:  # else domiot check says it
            required.append("pin")
    if part_type.roles:
        # A role ending in ? may be left out; domiot check says what a load misses
        needed = [r for r in part_type.roles if not r.endswith("?") and r not in part_type.loads]
        properties["pins"] = {
            "type": "object",
            "description": "One GPIO per role.",
            "required": needed,
            "properties": {r.rstrip("?"): dict(_PIN_SCHEMA) for r in part_type.roles},
            "additionalProperties": False,
        }
        if needed or not part_type.load:
            required.append("pins")
    if part_type.fed_roles:
        properties["through"] = dict(_READ_SCHEMA if part_type.signal else _FEED_SCHEMA)
        if part_type.roles:
            properties["through"] = {
                "type": "object",
                "description": "The switch that feeds a role, instead of its GPIO.",
                "properties": {r: dict(_FEED_SCHEMA) for r in part_type.loads},
                "additionalProperties": False,
            }
    if part_type.bus:
        properties["bus"] = {"type": "string", "description": f"Name of the {part_type.bus} bus."}
        required.append("bus")
    for name, spec in part_type.params.items():
        spec = copy.deepcopy(spec)
        if spec.pop("required", False):
            required.append(name)
        if "unit" in spec:
            spec = quantity_schema(spec)
        properties[name] = spec
    return {
        "type": "object",
        "description": part_type.description,
        "required": required,
        "properties": properties,
        "additionalProperties": False,
    }


def quantity_schema(spec: dict) -> dict:
    """Schema of a physical value: text with its unit. domiot check verifies the unit
    and the range, which JSON Schema cannot do on text."""
    unit = spec["unit"]
    bounds = [
        f"{word} {spec[key]} {unit}"
        for key, word in (("minimum", "at least"), ("maximum", "at most"))
        if key in spec
    ]
    text = f"In {unit} or the same unit with another prefix, like '{units.example(unit)}'"
    if bounds:
        text += " (" + ", ".join(bounds) + ")"
    description = f"{spec['description']} {text}." if spec.get("description") else f"{text}."
    schema = {
        "type": "string",
        "pattern": units.PATTERN,
        "x-unit": unit,
        "description": description,
    }
    if "default" in spec:
        schema["default"] = str(spec["default"])
    return schema


def parts_schema() -> dict:
    """Schema of a part: one sub-schema per catalogue type, chosen by `type`."""
    types = part_types()
    return {
        "type": "object",
        "required": ["id", "type"],
        "properties": {
            "id": {"type": "string", "pattern": "^[a-z][a-z0-9_]*$"},
            "type": {
                "type": "string",
                "pattern": "^[a-z][a-z0-9_]*$",
                "description": "Part type from the catalogue, or a custom part of parts/.",
            },
            "pin": dict(_PIN_SCHEMA),
            "pins": {
                "type": "object",
                "description": "Pins of a custom part with several, by role.",
                "additionalProperties": dict(_PIN_SCHEMA),
            },
        },
        "allOf": [
            {
                "if": {
                    "type": "object",
                    "properties": {"type": {"const": name}},
                    "required": ["type"],
                },
                "then": {"$ref": f"#/$defs/part_{name}"},
            }
            for name in types
        ],
    }
