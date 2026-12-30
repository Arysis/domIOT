"""Loading and checking domIOT project and scenario files (format 1).

``domiot check`` answers one question: can this project run? Beyond the shape
of the files (JSON Schema), it checks what they mean against the board
description and the part catalogue: pins that exist and are free, flash,
console and strapping pins, wake-up and ADC pins, part parameters, buses,
power chains, and the scenario grammar (when events happen, what they do and
what the checks read).

Every problem carries the line it comes from. Errors mean the project cannot
run as written; warnings point at something that works in the simulator but
is risky on the real board.
"""

from __future__ import annotations

import difflib
import json
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from . import catalogue, controls, units, wiring, yaml12
from . import scenario as grammar
from .schema_gen import project_schema
from .timeline import Clock, zone_of
from .world import World, WorldError

PROJECT_FILE = "domiot.yaml"
SCENARIO_DIR = "scenarios"
CUSTOM_PART_DIR = "parts"
BOARD_PREFIX = "board."
ERROR = "error"
WARNING = "warning"


# The parts whose text a "display of ... shows" check reads (M10, M17)
TEXT_SCREENS = ("minitel", "nextion")
_READERS = {"contact": "an MCP23017 or a PCF8574", "analog": "an ADS1115"}


@dataclass
class Issue:
    file: Path
    where: str
    message: str
    line: int | None = None
    severity: str = ERROR

    def __str__(self) -> str:
        line = f":{self.line}" if self.line else ""
        where = f"{self.where}: " if self.where else ""
        return f"{self.file}{line}: {self.severity}: {where}{self.message}"


@dataclass
class CheckResult:
    project: dict | None = None
    scenarios: dict[str, dict] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == ERROR]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == WARNING]

    @property
    def ok(self) -> bool:
        return not self.errors


# --- Files, schemas and messages --------------------------------------------------------


@cache
def _scenario_schema() -> dict:
    """The scenario schema shipped with the package, or the one of the source tree."""
    try:
        text = (
            resources.files("domiot")
            .joinpath("schemas", "scenario.schema.json")
            .read_text(encoding="utf-8")
        )
    except (FileNotFoundError, ModuleNotFoundError):
        root = Path(__file__).resolve().parents[2]
        text = (root / "schemas" / "scenario.schema.json").read_text(encoding="utf-8")
    schema: dict = json.loads(text)
    return schema


@cache
def _project_schema() -> dict:
    return project_schema()


def _where(path: list) -> str:
    """Readable location of a value: parts[2].pin."""
    text = ""
    for key in path:
        text += f"[{key}]" if isinstance(key, int) else (f".{key}" if text else str(key))
    return text


class _File:
    """The issues of one file, each with the line of the value it is about."""

    def __init__(self, path: Path, result: CheckResult, text: str | None = None):
        self.path = path
        self.result = result
        self.text = text  # what to check instead of the file (the editor's draft)
        self.data: Any = None
        self.schema_errors: list[tuple] = []

    def broken(self, path: list) -> bool:
        """Whether the schema already reported a problem at ``path`` or inside it."""
        prefix = tuple(path)
        return any(err[: len(prefix)] == prefix for err in self.schema_errors)

    def error(self, path: list, message: str) -> None:
        self._add(path, message, ERROR)

    def warn(self, path: list, message: str) -> None:
        self._add(path, message, WARNING)

    def _add(self, path: list, message: str, severity: str) -> None:
        line = yaml12.line_of(self.data, path) if self.data is not None else None
        self.result.issues.append(Issue(self.path, _where(path), message, line, severity))

    def load(self) -> dict | None:
        try:
            text = self.text if self.text is not None else self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            self.error([], "file not found")
            return None
        try:
            data = yaml12.load(text)
        except yaml.MarkedYAMLError as exc:
            mark = exc.problem_mark or exc.context_mark
            detail = " ".join(str(p) for p in (exc.context, exc.problem) if p)
            self.result.issues.append(
                Issue(self.path, "", f"invalid YAML: {detail}", mark.line + 1 if mark else None)
            )
            return None
        except yaml.YAMLError as exc:
            self.error([], f"invalid YAML: {exc}")
            return None
        if not isinstance(data, dict):
            self.error([], "expected a mapping (key: value lines) at the top level")
            return None
        self.data = data
        return data

    def validate(self, schema: dict) -> bool:
        validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
        errors = sorted(
            validator.iter_errors(self.data),
            key=lambda e: (yaml12.line_of(self.data, list(e.absolute_path)) or 0, e.message),
        )
        # A value of the wrong type fails every rule about its content too: say it once.
        wrong_type = {tuple(e.absolute_path) for e in errors if e.validator == "type"}
        seen = set()
        for err in errors:
            path = tuple(err.absolute_path)
            message = _explain(err)
            if (path in wrong_type and err.validator != "type") or (path, message) in seen:
                continue
            seen.add((path, message))
            self.error(list(path), message)
            self.schema_errors.append(path)
        return not errors


_FRIENDLY_PATTERNS = {
    catalogue.PIN_PATTERN: "is not a pin name: write GPIO and a number, like GPIO5 (on an "
    "Arduino D5 or A0)",
    "^[a-z][a-z0-9_]*$": "is not a valid name: lowercase letters, digits and _, starting with a letter",
    "^[a-z0-9][a-z0-9-]*$": "is not a valid project name: lowercase letters, digits and dashes",
    "^[0-9]+(\\.[0-9]+)?(us|ms|s|min|h|d)$": (
        "is not a duration: write a number and a unit (us, ms, s, min, h, d), like 30s or 1.5h"
    ),
    "^[a-z][a-z0-9_]*\\.[a-z][a-z0-9_]*$": "is not an action: write part.action, like reed_trappe.open",
    "^[a-z][a-z0-9_]*(\\.[a-z0-9_]+)?$": (
        "is not a part, a port or a rail: write panneau, chargeur.bat or board.3v3"
    ),
}


def _explain(err: ValidationError) -> str:
    """A JSON Schema error, said for someone who writes YAML."""
    schema: dict = err.schema if isinstance(err.schema, dict) else {}
    value: Any = err.validator_value
    unit = schema.get("x-unit")
    if unit and err.validator == "type" and isinstance(err.instance, (int, float)):
        return f"{err.instance!r} needs its unit: write {err.instance} {unit}"
    if unit and err.validator == "pattern":
        return (
            f"{err.instance!r} is not a value with its unit, write it like '{units.example(unit)}'"
        )
    if err.validator == "additionalProperties" and isinstance(err.instance, dict):
        allowed = sorted((schema.get("properties") or {}).keys())
        parts = []
        for key in sorted(k for k in err.instance if k not in allowed):
            close = difflib.get_close_matches(str(key), allowed, n=1)
            parts.append(f"{key!r}, did you mean {close[0]!r}?" if close else repr(key))
        known = f" (allowed: {', '.join(allowed)})" if allowed else ""
        return "unknown key " + "; unknown key ".join(parts) + known
    if err.validator == "required":
        name = err.message.split("'")[1] if "'" in err.message else err.message
        spec = (schema.get("properties") or {}).get(name) or {}
        hint = f": {spec['description']}" if spec.get("description") else ""
        return f"missing {name!r}{hint}"
    if err.validator == "type" and value == "string" and not isinstance(err.instance, (dict, list)):
        return f"{err.instance!r} is not text; if you meant text, put it in quotes"
    if err.validator == "type" and value == "object":
        return f"expected keys and values (key: value), not {err.instance!r}"
    if err.validator == "type" and value == "array":
        return f"expected a list (one '- ' line per item), not {err.instance!r}"
    if err.validator == "pattern" and value in _FRIENDLY_PATTERNS:
        return f"{err.instance!r} {_FRIENDLY_PATTERNS[value]}"
    if err.validator == "enum":
        return f"{err.instance!r} is not allowed, use one of: " + ", ".join(str(v) for v in value)
    if err.validator == "oneOf" and all(len(s.get("required", [])) == 1 for s in value):
        keys = " or ".join(repr(s["required"][0]) for s in value)
        return f"needs exactly one of {keys}"
    if err.validator == "format" and value == "date-time":
        return f"{err.instance!r} is not a date and time, write it like 2027-01-11T00:00:00+01:00"
    return str(err.message)


# --- domiot.yaml ------------------------------------------------------------------------


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


@dataclass
class _Project:
    """What a scenario needs to know about the project."""

    parts: dict[str, catalogue.PartType | None]  # None: a custom part type
    # The scenario actions of parts that make them up (a microphone's say_<sound>,
    # an RC522's present_<card>, a remote receiver's receive_<code>)
    actions: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # The parts moved by hand (domiot.controls): some of their actions carry a value
    moved: dict[str, dict] = field(default_factory=dict)


def _pin_list(board: catalogue.Board, numbers: list[int]) -> str:
    """GPIO0 to GPIO5, GPIO8 for [0, 1, 2, 3, 4, 5, 8]."""
    name = board.pin_name
    runs: list[list[int]] = []
    for n in sorted(numbers):
        if runs and n == runs[-1][-1] + 1:
            runs[-1].append(n)
        else:
            runs.append([n])
    return ", ".join(
        f"{name(r[0])} to {name(r[-1])}" if len(r) > 2 else ", ".join(map(name, r)) for r in runs
    )


def _pins_where(board: catalogue.Board, **wanted: bool) -> str:
    numbers = [
        catalogue.gpio_number(pin)
        for pin, info in board.pins.items()
        if all(bool(info.get(k)) == v for k, v in wanted.items())
    ]
    return _pin_list(board, [n for n in numbers if n is not None])


def _pins_where_adc(board: catalogue.Board, avoid_unit: int) -> str:
    numbers = [
        catalogue.gpio_number(pin)
        for pin, info in board.pins.items()
        if info.get("adc") and info.get("adc") != avoid_unit
    ]
    return _pin_list(board, [n for n in numbers if n is not None]) or "none"


def _free_pins(board: catalogue.Board, used: dict[str, str], wake: bool, adc: bool) -> str:
    """Pins with no special role that are still free, for a suggestion."""
    numbers = []
    for pin, info in board.pins.items():
        if pin in used or any(k in info for k in ("reserved", "console", "strapping", "board")):
            continue
        if (wake and not info.get("wake")) or (adc and info.get("adc") != 1):
            continue
        numbers.append(catalogue.gpio_number(pin))
    return _pin_list(board, [n for n in numbers if n is not None]) or "none left"


class _ProjectChecker:
    def __init__(self, file: _File, folder: Path):
        self.file = file
        self.folder = folder
        self.data: dict = file.data
        self.board: catalogue.Board | None = None
        self.used: dict[str, str] = {}  # pin -> what uses it
        self.shared: dict[str, str] = {}  # pin -> the bus its parts share (1-Wire)

    def run(self) -> _Project:
        self.board = self._board()
        buses = self._buses()
        parts = self._parts(buses)
        self._feeds(parts)
        self._power(parts)
        self._services()
        self._firmware()
        self._wifi()
        if self.board is not None and not self.board.networked:
            self._no_network(self.board)
        if self.board is not None and (self.board.arduino or self.board.real_only):
            self._arduino(self.board)
        if self.board is not None and self.board.units:
            self._units(self.board)
        actions, moved = {}, {}
        for part in _list(self.data.get("parts")):
            if isinstance(part, dict) and part.get("type") == "microphone":
                sounds = part.get("sounds")
                names = sounds if isinstance(sounds, dict) else {}
                actions[str(part.get("id"))] = tuple(f"say_{k}" for k in names)
            if isinstance(part, dict) and part.get("type") in ("ir_receiver", "rf_receiver"):
                codes = part.get("codes")
                names = codes if isinstance(codes, dict) else {}
                actions[str(part.get("id"))] = tuple(f"receive_{k}" for k in names)
            if isinstance(part, dict) and part.get("type") == "rc522":
                cards = part.get("cards")
                names = cards if isinstance(cards, dict) else {}
                actions[str(part.get("id"))] = (*(f"present_{k}" for k in names), "remove")
            if isinstance(part, dict) and part.get("type") in controls.TYPES:
                actions[str(part.get("id"))] = tuple(controls.actions(part))
                moved[str(part.get("id"))] = part
        return _Project(parts, actions, moved)

    def _board(self) -> catalogue.Board | None:
        boards = catalogue.boards()
        board_id = self.data.get("board")
        if not isinstance(board_id, str) or self.file.broken(["board"]):
            return None
        board = boards.get(board_id)
        if board is None:
            close = difflib.get_close_matches(board_id, boards, n=1)
            hint = f", did you mean {close[0]!r}?" if close else ""
            self.file.error(
                ["board"], f"unknown board {board_id!r}{hint} (known: {', '.join(sorted(boards))})"
            )
            return None
        if board.real_only:
            self.file.warn(
                ["board"],
                f"{board.name} is not simulated: build the program and send it to the real board",
            )
        elif not board.emulated:
            emulated = ", ".join(sorted(b.id for b in boards.values() if b.emulated))
            self.file.error(
                ["board"],
                f"{board.name} is known but cannot be simulated yet: QEMU has no {board.chip} "
                f"machine. Boards that can: {emulated}",
            )
            return None
        return board

    def _use_pin(self, path: list, pin: str, user: str, shared: str | None = None) -> dict | None:
        """Record that ``user`` takes ``pin``; return what the board says about the pin.
        ``shared``: a bus that parts of that kind share (several DS18B20 on one pin)."""
        if pin in self.used and not (shared and self.shared.get(pin) == shared):
            self.file.error(path, f"{pin} is already used by {self.used[pin]}")
        elif pin not in self.used:
            self.used[pin] = user
            if shared:
                self.shared[pin] = shared
        board = self.board
        if board is None:
            return None
        info = board.pins.get(pin)
        if info is None:
            self.file.error(path, f"{pin} does not exist on {board.name} ({_pins_where(board)})")
            return None
        if "reserved" in info:
            self.file.error(path, f"{pin} is reserved on {board.name}: {info['reserved']}")
            return None
        if "console" in info:
            self.file.warn(path, f"{pin} is {info['console']}: domIOT reads the firmware log there")
        if "board" in info:
            self.file.warn(path, f"on {board.name}, {pin} {info['board']}")
        return info

    def _buses(self) -> dict[str, Any]:
        buses = self.data.get("buses")
        if not isinstance(buses, dict):
            return {}
        for name, bus in buses.items():
            if not isinstance(bus, dict):
                continue
            for role in ("sda", "scl", "mosi", "miso", "sclk"):
                if not isinstance(bus.get(role), str) or self.file.broken(["buses", name, role]):
                    continue
                info = self._use_pin(["buses", name, role], bus[role], f"bus {name!r} ({role})")
                if info and "strapping" in info:
                    self.file.warn(
                        ["buses", name, role],
                        f"{bus[role]} is a strapping pin: {info['strapping']}",
                    )
        return buses

    def _parts(self, buses: dict[str, Any]) -> dict[str, catalogue.PartType | None]:
        types = catalogue.part_types()
        world = catalogue.world_actions()
        parts: dict[str, catalogue.PartType | None] = {}
        taken: dict[tuple[str, int], object] = {}  # (bus, I2C address) -> part id
        for index, part in enumerate(_list(self.data.get("parts"))):
            where = ["parts", index]
            if not isinstance(part, dict):
                continue
            pid, type_name = part.get("id"), part.get("type")
            if not isinstance(pid, str) or not isinstance(type_name, str):
                continue
            if pid in parts:
                self.file.error(where + ["id"], f"duplicate part id {pid!r}")
            if pid in world:
                self.file.error(where + ["id"], f"{pid!r} is reserved for scenario actions")
            part_type = types.get(type_name)
            if (
                part_type is None
                and not (self.folder / CUSTOM_PART_DIR / f"{type_name}.yaml").exists()
            ):
                close = difflib.get_close_matches(type_name, types, n=1)
                hint = f", did you mean {close[0]!r}?" if close else ""
                self.file.error(
                    where + ["type"],
                    f"unknown part type {type_name!r}{hint} (a custom part is described in "
                    f"{CUSTOM_PART_DIR}/{type_name}.yaml)",
                )
            parts[pid] = part_type
            if part_type is not None:
                self._params(where, part, part_type)
                self._uart(where, part, part_type)
            if type_name == "microphone":
                self._sounds(where, part)
            if type_name == "fingerprint":
                self._fingers(where, part)
            if type_name == "sd_card":
                self._card(where, part)
            if type_name in ("ir_receiver", "rf_receiver", "rc522"):
                self._codes(where, part, str(type_name))
            if isinstance(part.get("pin"), str) and not self.file.broken(where + ["pin"]):
                shared = "1-Wire" if type_name == "ds18b20" else None
                info = self._use_pin(where + ["pin"], part["pin"], f"part {pid!r}", shared)
                if info is not None:
                    self._part_pin(where, part, part_type, info)
            pins = part.get("pins")
            for role, pin in pins.items() if isinstance(pins, dict) else ():
                if isinstance(pin, str) and not self.file.broken(where + ["pins", role]):
                    # An I2S bus's clocks go to its microphone and its speaker alike, and
                    # shift registers in a chain have the same clock and latch
                    shared = None
                    if type_name in ("microphone", "speaker") and role in ("ws", "sck"):
                        shared = f"I2S {role}"
                    elif type_name == "shift_register" and role != "data":
                        shared = f"shift register {role}"
                    info = self._use_pin(
                        where + ["pins", role], pin, f"part {pid!r} ({role})", shared
                    )
                    if info is not None and part_type and role in part_type.adc_roles:
                        self._adc_pin(where + ["pins", role], pin, part_type, info)
            if part_type and part_type.bus and not self.file.broken(where + ["bus"]):
                bus = buses.get(str(part.get("bus")))
                if bus is None:
                    declared = ", ".join(buses) or "none"
                    self.file.error(
                        where + ["bus"],
                        f"unknown bus {part.get('bus')!r}: declare it under buses "
                        f"(declared: {declared})",
                    )
                elif not isinstance(bus, dict):
                    pass  # already said, at the bus
                elif bus.get("type") != part_type.bus:
                    self.file.error(
                        where + ["bus"], f"{part_type.name} needs an {part_type.bus} bus"
                    )
                elif part_type.bus == "i2c":
                    self._address(where, part, part_type, taken)
        return parts

    def _sounds(self, where: list, part: dict) -> None:
        """A microphone's sounds (M11): 16-bit WAV files of the project."""
        from .parts.microphone import SoundError, read_wav

        sounds = part.get("sounds")
        for name, rel in sounds.items() if isinstance(sounds, dict) else ():
            path = where + ["sounds", name]
            if not isinstance(rel, str) or self.file.broken(path):
                continue
            if not (self.folder / rel).is_file():
                self.file.error(path, f"no file {rel!r} in the project")
                continue
            try:
                read_wav(self.folder / rel)
            except SoundError as exc:
                self.file.error(path, str(exc))

    def _card(self, where: list, part: dict) -> None:
        """A microSD card's files: a folder of the project."""
        rel = part.get("files")
        if not isinstance(rel, str) or self.file.broken(where + ["files"]):
            return
        folder = (self.folder / rel).resolve()
        if not folder.is_relative_to(self.folder.resolve()):
            self.file.error(where + ["files"], f"{rel!r} is outside the project")
        elif not folder.is_dir():
            self.file.error(where + ["files"], f"no folder {rel!r} in the project")

    def _codes(self, where: list, part: dict, type_name: str) -> None:
        """A remote receiver's codes, an RC522's cards (M17)."""
        from .parts.rc522 import uid_hex
        from .parts.remote import parse_code

        key = "cards" if type_name == "rc522" else "codes"
        codes = part.get(key)
        for name, code in codes.items() if isinstance(codes, dict) else ():
            path = where + [key, name]
            if self.file.broken(path):
                continue
            try:
                uid_hex(code) if type_name == "rc522" else parse_code(type_name, code)
            except ValueError as exc:
                self.file.error(path, str(exc))

    def _fingers(self, where: list, part: dict) -> None:
        """The fingers a fingerprint reader knows."""
        from .parts.fingerprint import fingers

        if isinstance(part.get("fingers"), dict) and not self.file.broken(where + ["fingers"]):
            try:
                fingers(part)
            except ValueError as exc:
                self.file.error(where + ["fingers"], str(exc))

    def _address(self, where: list, part: dict, part_type: catalogue.PartType, taken: dict) -> None:
        """An I2C part's address: one the chip can take, free on its bus."""
        address = part.get("address", part_type.addresses[0] if part_type.addresses else None)
        if not isinstance(address, int) or self.file.broken(where + ["address"]):
            return
        if part_type.addresses and address not in part_type.addresses:
            choices = ", ".join(f"0x{a:02x}" for a in part_type.addresses)
            self.file.warn(
                where + ["address"],
                f"a {part_type.name} answers at {choices}, not 0x{address:02x}",
            )
        key = (str(part.get("bus")), address)
        if key in taken:
            self.file.error(
                where + ["address"],
                f"0x{address:02x} on bus {key[0]!r} is already {taken[key]!r}'s",
            )
        taken[key] = part.get("id")

    def _quantity(self, path: list, value: Any, spec: dict) -> units.Quantity | None:
        """A value with a unit, checked against its catalogue spec (unit and range)."""
        if not isinstance(value, str) or self.file.broken(path):
            return None
        unit = spec["unit"]
        try:
            quantity = units.parse(value)
            number = quantity.to(unit)
        except units.UnitError as exc:
            self.file.error(path, f"{exc}; write it in {unit}, like '{units.example(unit)}'")
            return None
        for key, word, bad in (
            ("minimum", "at least", number < spec.get("minimum", number)),
            ("maximum", "at most", number > spec.get("maximum", number)),
        ):
            if key in spec and bad:
                self.file.error(path, f"{value!r} is out of range: {word} {spec[key]} {unit}")
        return quantity

    def _params(self, where: list, part: dict, part_type: catalogue.PartType) -> None:
        values = {}
        for name, spec in part_type.params.items():
            if "unit" in spec and name in part:
                values[name] = self._quantity(where + [name], part[name], spec)
        top, bottom = values.get("r_top"), values.get("r_bottom")
        if top and bottom and "capacitor" not in part:
            total = top.to("ohm") + bottom.to("ohm")
            if total > 200_000:
                self.file.warn(
                    where,
                    f"{units.Quantity(total / 1000, 'kohm')} in total: the ADC reads such a "
                    "divider wrong without a capacitor from the pin to ground (add "
                    "capacitor: 100 nF)",
                )

    def _part_pin(
        self, where: list, part: dict, part_type: catalogue.PartType | None, info: dict
    ) -> None:
        board = self.board
        assert board is not None  # the pin was found on the board
        pin = part["pin"]
        path = where + ["pin"]
        wake = bool(part.get("wake"))
        adc = bool(part_type and part_type.adc)
        if info.get("boot_level") == "high" and part.get("pull") == "down":
            self.file.error(
                path,
                f"{pin} is a strapping pin that {info['strapping']}: a pull-down holds it low "
                f"and the chip will not start from flash. Free pins that fit: "
                f"{_free_pins(board, self.used, wake, adc)}",
            )
        elif "strapping" in info:
            self.file.warn(
                path,
                f"{pin} is a strapping pin ({info['strapping']}): make sure the part does not "
                "change its level while the chip resets",
            )
        if wake and not info.get("wake"):
            self.file.error(
                where + ["wake"],
                f"{pin} cannot wake the chip from deep sleep; wake-up pins on {board.name}: "
                f"{_pins_where(board, wake=True)}",
            )
        if adc and part_type is not None:
            self._adc_pin(path, pin, part_type, info)

    def _adc_pin(self, path: list, pin: str, part_type: catalogue.PartType, info: dict) -> None:
        board = self.board
        assert board is not None
        unit = info.get("adc")
        if not unit:
            self.file.error(
                path,
                f"{part_type.name} needs an analog input and {pin} has none; ADC pins: "
                f"{_pins_where(board, adc=True)}",
            )
        elif unit in board.adc_units:
            others = _pins_where_adc(board, unit)
            self.file.warn(
                path,
                f"{pin} is on ADC{unit}: {board.adc_units[unit]}. Other ADC pins: {others}",
            )

    def _feeds(self, parts: dict[str, catalogue.PartType | None]) -> None:
        """The loads: on a GPIO, or behind a switch of the project (ADR 0023). The contacts
        and the analog parts: on a GPIO, or on a channel of an expander (ADR 0029)."""
        readers: dict[tuple[str, str], str] = {}  # an expander's channel -> what it reads
        for index, part in enumerate(_list(self.data.get("parts"))):
            part_type = parts.get(str(part.get("id"))) if isinstance(part, dict) else None
            if part_type is None or not part_type.fed_roles:
                continue
            where = ["parts", index]
            if self.file.broken(where + ["through"]):
                continue
            feeds = catalogue.feeds(part)
            pins = part.get("pins")
            wired = {"pin": part.get("pin")} if part_type.pin != "none" else pins or {}
            optional = {r.rstrip("?") for r in part_type.roles if r.endswith("?")}
            for role in part_type.fed_roles:
                on_pin = isinstance(wired, dict) and bool(wired.get(role))
                if on_pin and role in feeds:
                    self.file.error(where + ["through"], f"{role!r} has a GPIO and a switch: "
                                    "keep one of them")  # fmt: skip
                elif not on_pin and role not in feeds and role not in optional:
                    self.file.error(where, "nothing reads it: give it a GPIO, or through: "
                                    f"{_READERS[part_type.signal]}" if part_type.signal else
                                    f"nothing drives its {role!r}: give it a GPIO, or "
                                    "through: a relay or a MOSFET")  # fmt: skip
            for role, (name, output) in feeds.items():
                path = where + ["through"] + ([role] if part_type.roles else [])
                if name not in parts:
                    self.file.error(path, f"unknown part {name!r}")
                elif part_type.signal:
                    self._read(where, path, part, part_type, (name, parts[name], output), readers)
                else:
                    self._fed(path, name, parts[name], output)
        self._loops(parts)
        for index, part in enumerate(_list(self.data.get("parts"))):
            for role, (name, output) in (
                catalogue.feeds(part).items() if isinstance(part, dict) else ()
            ):
                kind = parts.get(name)
                own = parts.get(str(part.get("id")))
                if kind is None or own is None or own.signal or not kind.channels:
                    continue
                reader = readers.get((name, output or (kind.outputs or ("",))[0]))
                if reader:
                    path = ["parts", index, "through"] + ([role] if own.roles else [])
                    self.file.error(path, f"{name}.{output} already reads {reader!r}")

    def _fed(self, path: list, name: str, switch: catalogue.PartType | None, output: str) -> None:
        if switch is None or not switch.outputs:
            kind = switch.name if switch else "custom part"
            self.file.error(path, f"{name!r} ({kind}) is not a switch: use a relay, a "
                            "MOSFET or a solid state relay")  # fmt: skip
        elif output and output not in switch.outputs:
            self.file.error(path, f"a {switch.name} has no output {output!r}, it has: "
                            f"{', '.join(switch.outputs)}")  # fmt: skip
        else:
            self._relay_wired(path, name, output)

    def _read(
        self, where: list, path: list, part: dict, part_type: catalogue.PartType,
        on: tuple[str, catalogue.PartType | None, str], readers: dict[tuple[str, str], str],
    ) -> None:  # fmt: skip
        """A contact or an analog part on an expander's channel."""
        name, expander, channel = on
        if expander is None or expander.reads != part_type.signal:
            kind = expander.name if expander else "custom part"
            self.file.error(path, f"{name!r} ({kind}) cannot read it: use "
                            f"{_READERS[str(part_type.signal)]}")  # fmt: skip
            return
        if channel and channel not in expander.channels:
            self.file.error(path, f"a {expander.name} has no input {channel!r}, it has: "
                            f"{', '.join(expander.channels)}")  # fmt: skip
            return
        channel = channel or expander.channels[0]
        if (name, channel) in readers:
            self.file.error(path, f"{name}.{channel} already reads {readers[name, channel]!r}")
        readers.setdefault((name, channel), str(part.get("id")))
        if part.get("wake"):
            self.file.error(
                where + ["wake"], f"{name!r} cannot wake the chip: put the part on a GPIO"
            )
        if part.get("pull") == "down" and "pull_resistor" not in part:
            self.file.error(where + ["pull"], f"a {expander.name} has no pull-down resistor "
                            "inside: use pull: up, or add your own with pull_resistor")  # fmt: skip

    def _loops(self, parts: dict[str, catalogue.PartType | None]) -> None:
        """A part that feeds itself, through others or not."""
        ahead = {
            str(part.get("id")): {name for name, _ in catalogue.feeds(part).values()}
            for part in _list(self.data.get("parts"))
            if isinstance(part, dict)
        }
        for index, part in enumerate(_list(self.data.get("parts"))):
            pid = str(part.get("id")) if isinstance(part, dict) else ""
            seen: set[str] = set()
            todo = set(ahead.get(pid, ()))
            while todo:
                name = todo.pop()
                seen.add(name)
                todo |= ahead.get(name, set()) - seen
            if pid in seen:
                self.file.error(["parts", index, "through"], f"{pid!r} feeds itself")

    def _relay_wired(self, path: list, name: str, output: str) -> None:
        """A relay board's relay needs its own pin."""
        for part in _list(self.data.get("parts")):
            if isinstance(part, dict) and part.get("id") == name and output.startswith("k"):
                pins = part.get("pins")
                role = f"in{output[1:]}"
                if isinstance(pins, dict) and role not in pins:
                    self.file.error(path, f"{name}.{output}: nothing drives {role!r} of {name!r}")

    def _power(self, parts: dict) -> None:
        linked = set()
        for index, link in enumerate(_list(self.data.get("power"))):
            where = ["power", index]
            if not isinstance(link, dict) or self.file.broken(where):
                continue
            for key, direction in (("from", "out"), ("to", "in")):
                if isinstance(link.get(key), str):
                    linked.add(link[key].split(".")[0])
                    self._endpoint(where + [key], link[key], parts, direction)
            if "limit" in link:
                self._quantity(where + ["limit"], link["limit"], {"unit": "mA", "minimum": 0})
        if not linked:  # no power section: the project does not describe power yet
            return
        for index, part in enumerate(_list(self.data.get("parts"))):
            pid = part.get("id") if isinstance(part, dict) else None
            part_type = parts.get(pid)
            if part_type is not None and part_type.ports and pid not in linked:
                self.file.warn(
                    ["parts", index],
                    f"{pid!r} is not in any power link: add it under power, like "
                    f"{{from: {pid}, to: ...}}",
                )

    def _endpoint(self, path: list, text: str, parts: dict, want: str) -> None:
        """One end of a power link: a part, a part's port, or a rail of the board."""
        role = "source" if want == "out" else "destination"
        name, _, port = text.partition(".")
        if name + "." == BOARD_PREFIX:
            if self.board and port not in self.board.rails:
                rails = ", ".join(self.board.rails)
                self.file.error(path, f"{self.board.name} has no rail {port!r} (rails: {rails})")
            return
        if name not in parts:
            close = difflib.get_close_matches(name, parts, n=1)
            hint = f", did you mean {close[0]!r}?" if close else ""
            self.file.error(path, f"unknown part {name!r}{hint}")
            return
        part_type = parts[name]
        if part_type is None:  # a custom part: its ports are not known here
            return
        ports = part_type.ports
        if not ports:
            self.file.error(path, f"{name!r} ({part_type.name}) has no power connection")
            return
        fit = [p for p, d in ports.items() if d in (want, "both")]
        exact = [p for p in fit if ports[p] == want]
        if not port and len(exact) == 1:
            return
        if port:
            if port not in ports:
                self.file.error(
                    path, f"a {part_type.name} has no port {port!r}, it has: {', '.join(ports)}"
                )
            elif port not in fit:
                self.file.error(path, f"{text} is an {ports[port]}put, not a {role}")
        elif not fit:
            self.file.error(path, f"{name!r} ({part_type.name}) cannot be a {role}")
        elif len(fit) > 1:
            choices = " or ".join(f"{name}.{p}" for p in fit)
            self.file.error(path, f"{name!r} has several {want}puts: write {choices}")

    def _services(self) -> None:
        services = self.data.get("services")
        ha = services.get("home_assistant") if isinstance(services, dict) else None
        config = ha.get("config") if isinstance(ha, dict) else None
        path = ["services", "home_assistant", "config"]
        if (
            isinstance(config, str)
            and not self.file.broken(path)
            and not (self.folder / config / "configuration.yaml").is_file()
        ):
            self.file.error(path, f"{config}/configuration.yaml does not exist")

    def _uart(self, where: list, part: dict, part_type: catalogue.PartType) -> None:
        if self.board is None or "uart" not in part_type.params:
            return
        uart = part.get("uart", part_type.params["uart"].get("default"))
        if isinstance(uart, int) and not self.board.has_uart(uart):
            self.file.error(
                where + (["uart"] if "uart" in part else []),
                f"{self.board.name} has no UART{uart}: write uart: 1",
            )
        elif isinstance(uart, int) and not wiring.heard(part, self.board):
            self.file.warn(
                where,
                f"it talks too fast for a serial port on any two pins of {self.board.name}: "
                "the program does not hear it",
            )

    def _no_network(self, board: catalogue.Board) -> None:
        """What only an ESP32 has (ADR 0025, 0027 and 0028)."""
        lacks = f"{board.name} has no network"
        if board.real_only:
            lacks = f"{board.name} is not simulated, so it has no simulated network: remove this"
        firmware = self.data.get("firmware")
        for kind, name in {"esphome": "ESPHome", "idf": "ESP-IDF"}.items():
            if isinstance(firmware, dict) and kind in firmware:
                said = f"{name} does not run on {board.name}"
                if board.real_only:
                    said = f"domIOT does not build {name} for {board.name} yet: use C++"
                self.file.error(["firmware", kind], said)
        services = self.data.get("services")
        for name in services if isinstance(services, dict) else ():
            self.file.error(["services", name], lacks)
        if "wifi" in self.data:
            self.file.error(["wifi"], lacks)
        for index, part in enumerate(_list(self.data.get("parts"))):
            unplayed = part.get("type") if isinstance(part, dict) else None
            if unplayed in ("microphone", "speaker", "minitel"):
                self.file.error(["parts", index], f"{unplayed} is not played on {board.name}")

    def _units(self, board: catalogue.Board) -> None:
        """The pins of a Pico's buses and serial ports (ADR 0027): each of the chip's has its
        own list."""
        users: dict[tuple[str, int], str] = {}
        buses = self.data.get("buses")
        for name, bus in buses.items() if isinstance(buses, dict) else ():
            kind = bus.get("type") if isinstance(bus, dict) else None
            if kind in board.units:
                unit = self._unit(board, ["buses", name], str(kind), bus)
                if (
                    unit is not None
                    and (other := users.setdefault((str(kind), unit), name)) != name
                ):
                    self.file.error(
                        ["buses", name],
                        f"its pins belong to the same {str(kind).upper()} of "
                        f"{board.name} as {other!r}: take pins of the other one",
                    )
        for index, part in enumerate(_list(self.data.get("parts"))):
            spec = (
                catalogue.part_types().get(str(part.get("type")))
                if isinstance(part, dict)
                else None
            )
            if spec is None or "uart" not in spec.params or not isinstance(part.get("pins"), dict):
                continue
            uart = part.get("uart", spec.params["uart"].get("default"))
            for role, pins in board.units["uart"].get(uart, {}).items():
                if role in part["pins"] and part["pins"][role] not in pins:
                    self.file.error(
                        ["parts", index, "pins", role],
                        f"on {board.name}, {role.upper()} of UART{uart} is one of {', '.join(pins)}",
                    )

    def _unit(self, board: catalogue.Board, where: list, kind: str, pins: dict) -> int | None:
        for role in next(iter(board.units[kind].values())):
            able = [p for unit in board.units[kind].values() for p in unit[role]]
            if role in pins and pins[role] in board.pins and pins[role] not in able:
                self.file.error(
                    [*where, role],
                    f"on {board.name}, {role.upper()} is one of {', '.join(able)}",
                )
                return None
        unit = board.unit_of(kind, pins)
        if unit is None:
            self.file.error(
                where, f"these pins belong to two different {kind.upper()}s of {board.name}"
            )
        return unit

    def _arduino(self, board: catalogue.Board) -> None:
        """What an Arduino with an AVR chip, or an ESP8266, asks of the pins (ADR 0025)."""
        buses = self.data.get("buses")
        for name, bus in buses.items() if isinstance(buses, dict) else ():
            fixed = board.buses.get(str(bus.get("type"))) if isinstance(bus, dict) else None
            for role, pin in (fixed or {}).items():
                if role in bus and bus[role] != pin:
                    self.file.error(
                        ["buses", name, role], f"on {board.name}, {role.upper()} is always {pin}"
                    )
        for index, part in enumerate(_list(self.data.get("parts"))):
            if isinstance(part, dict):
                self._arduino_part(board, ["parts", index], part)

    def _arduino_part(self, board: catalogue.Board, where: list, part: dict) -> None:
        part_type = catalogue.part_types().get(str(part.get("type")))
        if part_type is None:
            return
        if part.get("pull") == "down" and "pull_resistor" not in part:
            self.file.error(
                where + ["pull"],
                f"{board.name} has no pull-down resistor inside: use pull: up, or add your own "
                "with pull_resistor",
            )
        pins = part.get("pins")
        pins = pins if isinstance(pins, dict) else {}
        used: dict[tuple[str, ...], Any] = {("pin",): part.get("pin")}
        used |= {("pins", role): pin for role, pin in pins.items()}
        for path, pin in used.items():
            analog = part_type.adc or path[-1] in part_type.adc_roles
            if board.pins.get(str(pin), {}).get("analog_only") and not analog:
                self.file.error(where + [*path], f"{pin} of {board.name} only reads analog levels")
        ports = board.uarts.get(part.get("uart", 1), {}) if "uart" in part_type.params else {}
        for role in ("rx", "tx"):
            if ports and role in pins and pins[role] != ports[role]:
                self.file.error(
                    where + ["pins", role],
                    f"on {board.name}, {role.upper()} of UART{part.get('uart', 1)} is "
                    f"always {ports[role]}",
                )

    def _wifi(self) -> None:
        """The network the simulated firmware joins (phase 1 review, finding 24)."""
        wifi = self.data.get("wifi")
        if not isinstance(wifi, dict) or self.file.broken(["wifi"]):
            return
        ssid = wifi.get("ssid")
        if isinstance(ssid, str) and len(ssid.encode("utf-8")) > 32:
            self.file.error(
                ["wifi", "ssid"], f"{ssid!r} is longer than 32 bytes, the most an SSID holds"
            )
        if wifi.get("security") == "wpa2":
            self.file.error(
                ["wifi", "security"],
                "WPA2 is not emulated yet: the emulator's access point is open. Build the "
                "firmware for the simulator with an empty password, like the esp32-c3 "
                "environment of examples/boite-aux-lettres, and remove this line",
            )

    def _firmware(self) -> None:
        firmware = self.data.get("firmware")
        for kind, rel in firmware.items() if isinstance(firmware, dict) else ():
            if isinstance(rel, str) and not (self.folder / rel).exists():
                self.file.error(["firmware", kind], f"{rel!r} does not exist")
            elif kind == "esphome" and isinstance(rel, str):
                self._esphome(rel)
            elif kind == "idf" and not (self.folder / str(rel) / "CMakeLists.txt").is_file():
                self.file.error(
                    ["firmware", kind], f"{rel!r} is not an ESP-IDF project: no CMakeLists.txt"
                )
            elif kind == "binary" and not (self.folder / str(rel)).is_file():
                self.file.error(["firmware", kind], f"{rel!r} is not a file")
            elif kind == "arduino":
                self.file.error(
                    ["firmware", kind],
                    "an Arduino sketch is not built by domiot yet: put it in a PlatformIO "
                    "project (firmware: {platformio: ...}), like examples/boite-aux-lettres",
                )

    def _esphome(self, rel: str) -> None:
        """An ESPHome configuration the run can connect to its Home Assistant (M7)."""
        from . import esphome, services

        path = ["firmware", "esphome"]
        try:
            config = esphome.read(self.folder / rel)
        except esphome.EsphomeError as exc:
            self.file.error(path, str(exc))
            return
        services_ = self.data.get("services")
        if isinstance(services_, dict) and services_.get("home_assistant"):
            for problem in esphome.problems(config, services.HOST_ADDRESS):
                self.file.warn(path, f"{rel}: {problem}")


# --- Scenarios --------------------------------------------------------------------------


class _ScenarioChecker:
    def __init__(self, file: _File, project: _Project | None):
        self.file = file
        self.data: dict = file.data
        self.project = project
        self.duration = 0
        self.start: datetime | None = None
        self.clock = Clock()

    def run(self) -> None:
        self._header()
        for index, event in enumerate(_list(self.data.get("events"))):
            if isinstance(event, dict):
                self._event(["events", index], event)
        for index, text in enumerate(_list(self.data.get("checks"))):
            if isinstance(text, str) and not self.file.broken(["checks", index]):
                self._check(["checks", index], text)

    def _usable(self, path: list, value: Any) -> bool:
        return isinstance(value, str) and not self.file.broken(path)

    def _header(self) -> None:
        if self._usable(["duration"], self.data.get("duration")):
            try:
                self.duration = grammar.parse_duration(self.data["duration"])
            except grammar.GrammarError as exc:
                self.file.error(["duration"], str(exc))
            else:
                if self.duration <= 0:
                    self.file.error(["duration"], "the scenario must last longer than zero")
        zone = None
        if self._usable(["timezone"], self.data.get("timezone")):
            try:
                zone = zone_of(self.data["timezone"])
            except ValueError as exc:
                self.file.error(["timezone"], str(exc))
            else:
                if "start" not in self.data:
                    self.file.error(
                        ["timezone"],
                        "timezone needs 'start': the date tells which offset applies",
                    )
        if self._usable(["start"], self.data.get("start")):
            text = self.data["start"]
            try:
                start = datetime.fromisoformat(text)
            except (TypeError, ValueError):
                self.file.error(
                    ["start"],
                    f"{text!r} is not a date and time, write it like 2027-01-11T00:00:00+01:00",
                )
            else:
                if start.tzinfo is None and zone is None:
                    self.file.error(
                        ["start"],
                        f"{text!r} needs a time zone, like +01:00 at the end (or Z for UTC), "
                        "or a timezone line such as timezone: Europe/Paris",
                    )
                elif (
                    start.tzinfo is not None
                    and zone is not None
                    and (start.utcoffset() != start.astimezone(zone).utcoffset())
                ):
                    there = start.astimezone(zone).strftime("%z")
                    self.file.error(
                        ["start"],
                        f"{text!r} does not match {self.data['timezone']}, which is at "
                        f"{there[:3]}:{there[3:]} on that date: fix the offset or leave it out",
                    )
                else:
                    self.start = start
                    self.clock = Clock(start, zone)
        if self.data.get("weather") == "pvgis" and "location" not in self.data:
            self.file.error(["weather"], "pvgis needs the location (lat and lon) of the panel")
        if isinstance(self.data.get("world"), dict) and not self.file.broken(["world"]):
            try:
                World(self.data["world"], self.start)
            except WorldError as exc:
                self.file.error(["world"], str(exc))

    def _moment(self, path: list, at: grammar.At, text: str) -> None:
        offset = self.clock.moment(at)
        if offset < 0:
            self.file.error(path, f"{text!r} is before the start of the scenario")
        elif self.duration and offset >= self.duration:
            length = grammar.format_duration(self.duration)
            self.file.error(path, f"{text!r} is after the end of the scenario ({length})")

    def _event(self, where: list, event: dict) -> None:
        every = None
        if self._usable(where + ["at"], event.get("at")):
            try:
                self._moment(where + ["at"], grammar.parse_at(event["at"]), event["at"])
            except grammar.GrammarError as exc:
                self.file.error(where + ["at"], str(exc))
        if self._usable(where + ["every"], event.get("every")):
            try:
                every = grammar.parse_every(event["every"])
            except grammar.GrammarError as exc:
                self.file.error(where + ["every"], str(exc))
            else:
                if every.weekday and self.start is None and "start" not in self.data:
                    self.file.error(
                        where + ["every"],
                        f"{event['every']!r} needs 'start' to know which weekday the scenario "
                        "begins on",
                    )
        if self._usable(where + ["for"], event.get("for")):
            try:
                length = grammar.parse_duration(event["for"])
            except grammar.GrammarError as exc:
                self.file.error(where + ["for"], str(exc))
            else:
                if length <= 0:
                    self.file.error(where + ["for"], "'for' must be longer than zero")
                elif every and length >= every.period_ns:
                    period = grammar.format_duration(every.period_ns)
                    self.file.error(
                        where + ["for"],
                        f"'for' ({event['for']}) must be shorter than the repetition ({period})",
                    )
        if self._usable(where + ["do"], event.get("do")):
            self._action(where + ["do"], event["do"])

    def _part(self, path: list, name: str) -> tuple[bool, catalogue.PartType | None]:
        """Whether ``name`` is a part, and its type (None for custom parts)."""
        if self.project is None:
            return False, None
        if name not in self.project.parts:
            known = list(self.project.parts) + list(catalogue.world_actions())
            close = difflib.get_close_matches(name, known, n=1)
            hint = f", did you mean {close[0]!r}?" if close else ""
            self.file.error(path, f"unknown target {name!r}{hint}")
            return False, None
        return True, self.project.parts[name]

    def _action(self, path: list, ref: str) -> None:
        target, action = ref.split(".", 1)
        world = catalogue.world_actions()
        if target in world:
            allowed, what = world[target], target
        else:
            found, part_type = self._part(path, target)
            if not found or part_type is None:
                return
            allowed, what = part_type.actions, f"a {part_type.name}"
            if self.project is not None and target in self.project.actions:
                allowed = self.project.actions[target]
                part = self.project.moved.get(target)
                if part is not None and controls.fits(part, action):
                    return
        if action not in allowed:
            if allowed:
                self.file.error(
                    path, f"{ref}: {what} cannot {action!r}, it can: {', '.join(allowed)}"
                )
            else:
                self.file.error(path, f"{ref}: {what} has no scenario action")

    def _check(self, path: list, text: Any) -> None:
        try:
            check = grammar.parse_check(text)
        except grammar.GrammarError as exc:
            self.file.error(path, str(exc))
            return
        if isinstance(check, grammar.EventCheck):
            if "/" not in check.after_part:  # another device's: the system checks it
                self._action(path, f"{check.after_part}.{check.after_action}")
            if check.of is not None:
                found, part_type = self._part(path, check.of)
                if found and part_type is not None and (part_type.model is None or part_type.bus):
                    self.file.error(path, f"{check.of} is a {part_type.name}: the firmware "
                                    "does not drive it, it has no output")  # fmt: skip
            return
        if isinstance(check, grammar.ShowsCheck):
            if check.after_part is not None:
                self._action(path, f"{check.after_part}.{check.after_action}")
            found, part_type = self._part(path, check.part)
            if found and part_type is not None and part_type.name not in TEXT_SCREENS:
                self.file.error(path, f"{check.part} is a {part_type.name}: 'shows' reads "
                                "the screen of a Minitel or a Nextion")  # fmt: skip
            return
        if isinstance(check, grammar.FollowCheck):
            quantities = catalogue.world_quantities()
            unit = quantities.get(check.quantity)
            if unit is None:
                self.file.error(
                    path,
                    f"world.{check.quantity}: the world has {', '.join(quantities)}",
                )
                return
            try:
                same = units.same_dimension(check.unit, unit)
            except units.UnitError as exc:
                self.file.error(path, f"world.{check.quantity}: {exc}")
            else:
                if not same:
                    shown = unit.replace("degC", "°C")
                    self.file.error(path, f"world.{check.quantity} is in {shown}, not {check.unit}")
            return
        if check.at is not None:
            self._moment(path, check.at, text)
        found, part_type = self._part(path, check.part)
        if not found or part_type is None:
            return
        ref = f"{check.part}.{check.quantity}"
        if check.quantity not in part_type.quantities:
            has = ", ".join(part_type.quantities) or "nothing"
            self.file.error(
                path, f"{ref}: a {part_type.name} has no {check.quantity!r}, it has: {has}"
            )
            return
        unit = part_type.quantities[check.quantity]
        if unit is None and check.unit is not None:
            self.file.error(path, f"{ref} has no unit, remove {check.unit!r}")
        elif unit is not None and check.unit is None:
            self.file.error(path, f"{ref} needs its unit after the value, in {unit}")
        elif unit is not None and check.unit is not None:
            try:
                same = units.same_dimension(check.unit, unit)
            except units.UnitError as exc:
                self.file.error(path, f"{ref}: {exc}")
            else:
                if not same:
                    self.file.error(path, f"{ref} is in {unit}, not {check.unit}")


# --- Entry point ------------------------------------------------------------------------


def check_project(folder: str | Path, text: str | None = None) -> CheckResult:
    """Check a project folder: domiot.yaml and every file in scenarios/. With text,
    that text stands for domiot.yaml (the editor's draft, M14)."""
    folder = Path(folder)
    result = CheckResult()
    project_file = _File(folder / PROJECT_FILE, result, text)
    project = None
    if project_file.load() is not None:
        if project_file.validate(_project_schema()):
            result.project = project_file.data
        project = _ProjectChecker(project_file, folder).run()
    _sort_by_line(result, 0)
    for path in sorted((folder / SCENARIO_DIR).glob("*.y*ml")):
        first = len(result.issues)
        scenario_file = _File(path, result)
        if scenario_file.load() is not None:
            if scenario_file.validate(_scenario_schema()):
                result.scenarios[path.stem] = scenario_file.data
            _ScenarioChecker(scenario_file, project).run()
        _sort_by_line(result, first)
    return result


def _sort_by_line(result: CheckResult, first: int) -> None:
    """Order the issues of one file by line (the sort is stable within a line)."""
    result.issues[first:] = sorted(result.issues[first:], key=lambda i: i.line or 0)
