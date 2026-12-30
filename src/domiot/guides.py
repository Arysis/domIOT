"""What each part is for, and its C++ example (data/guides/, in French like the studio).

``insert`` puts a part's example in a project's own program: its includes at the top, its
variables before setup(), its lines at the end of setup() and loop(), with the pins, the
address and the settings of the drawing, and its libraries in platformio.ini. The studio's
button and CI (tools/run_guides.py) go through it, so what a person inserts is what was
compiled and run."""

from __future__ import annotations

import re
from collections.abc import Iterator
from functools import cache
from importlib import resources
from typing import Any

from . import avr, catalogue, esp8266, rp2040, units, yaml12
from .timeline import active_high

SKETCH = re.compile(r"\.(cpp|ino)$")
_FIELD = re.compile(r"\$\{(\w+)(?:\*([\d.e]+))?(?:\|([^}]*))?\}|\$(\w+)")
_BEGIN_BUS = "$begin_bus"
# Part names that already mean something in C++ or Arduino: the variable gets a _
_TAKEN = frozenset(re.findall(r"\w+", """
    auto bool break byte case char class const continue default delay delete do double else
    enum extern false float for goto if init inline int long loop map max min new operator
    private protected public random register return setup short signed static struct switch
    template this throw tone true try typedef union unsigned using virtual void while word
    yield abs round time y0 y1 yn j0 j1 jn index
"""))  # fmt: skip
_ROLES = {"i2c": ("sda", "scl"), "spi": ("sclk", "miso", "mosi")}


class GuideError(ValueError):
    """The example cannot go in this program; the text is for the person."""


class _Unwired(Exception):
    """A line about an optional pin that is not wired."""


@cache
def guides() -> dict[str, dict[str, Any]]:
    folder = resources.files("domiot").joinpath("data", "guides")
    found: dict[str, dict[str, Any]] = {}
    for file in sorted(folder.iterdir(), key=lambda f: f.name):
        if file.name.endswith(".yaml"):
            found.update(yaml12.load(file.read_text(encoding="utf-8")))
    return found


def _suits(variant: dict[str, Any], chip: str) -> bool:
    """Whether this chip has what the example needs."""
    return chip in variant.get("chips", [chip]) and chip not in (variant.get("not_on") or [])


def example(part: dict[str, Any], chip: str) -> dict[str, Any] | None:
    """The example for this part's settings on this chip, or None when it has none."""
    guide = guides().get(str(part.get("type"))) or {}
    code = guide.get("code")
    params = catalogue.part_types()[str(part["type"])].params if code else {}
    for variant in code if isinstance(code, list) else [code] if code else []:
        when = variant.get("when") or {}
        settings = all(part.get(k, params[k].get("default")) == v for k, v in when.items())
        if settings and _suits(variant, chip):
            return dict(variant)
    return None


def runs_on(name: str, chip: str) -> bool:
    """Whether the type has an example for this chip."""
    code = (guides().get(name) or {}).get("code") or []
    variants = code if isinstance(code, list) else [code]
    return any(_suits(variant, chip) for variant in variants)


# --- The part's own values ----------------------------------------------------------------


def _number(value: float) -> str:
    return str(round(value)) if abs(value - round(value)) < 1e-6 else f"{value:.6f}".rstrip("0")


def _bus(part: dict[str, Any], project: dict[str, Any]) -> tuple[str, dict[str, Any], int]:
    """(kind, the bus, its rank among the project's buses of that kind)"""
    kind = str(catalogue.part_types()[part["type"]].bus)
    buses = project.get("buses") or {}
    same = [name for name, b in buses.items() if isinstance(b, dict) and b.get("type") == kind]
    if part.get("bus") not in same:
        raise GuideError(f"wire {part['id']} to the board first: its pins are in the code")
    return kind, buses[part["bus"]], same.index(part["bus"])


def _driven(
    part: dict[str, Any], role: str, project: dict[str, Any], on: bool = True
) -> tuple[Any, bool]:
    """The GPIO that drives this pin of the part, and the level there that turns it on (or
    off): through the switches, transistors and resistors in between (ADR 0023, 0029)."""
    feed = catalogue.feeds(part).get(role)
    if feed is None:
        pin = part.get("pin") if role == "pin" else (part.get("pins") or {}).get(role)
        return pin, on == active_high(part)
    name, output = feed
    switch = next((p for p in project.get("parts") or [] if p.get("id") == name), None)
    if switch is None:
        return None, True
    spec = catalogue.part_types()[switch["type"]]
    if spec.bus or spec.roles and spec.logic:
        raise GuideError(f"{part['id']} is behind {name}: its code is in the example of {name}")
    if spec.logic:  # a resistor passes the level on; the others give the supply or not
        on = on == active_high(part)
    if (output or spec.outputs[0]) == "nc":
        on = not on
    return _driven(switch, f"in{output[1:]}" if spec.roles else "pin", project, on)


def _spare(part: dict[str, Any], project: dict[str, Any], board: catalogue.Board) -> str:
    """A free pin for the TX of a serial port that only listens; an ESP32 needs none."""
    if board.networked:
        return "-1"
    used = {part.get("pin") for part in project.get("parts") or []}
    for owner in (*(project.get("parts") or []), *(project.get("buses") or {}).values()):
        used |= set((owner.get("pins") or owner).values() if isinstance(owner, dict) else ())
    able = list(board.pins)
    if board.units:
        ports = board.units["uart"].values()
        able = next((p["tx"] for p in ports if (part.get("pins") or {}).get("rx") in p["rx"]), able)
    free = [p for p in able if p not in used and "reserved" not in board.pins[p]]
    return catalogue.in_code(next((p for p in free if "note" not in board.pins[p]), free[0]))


def values(part: dict[str, Any], project: dict[str, Any]) -> dict[str, Any]:
    """What the example's $fields stand for; None for an optional pin that is not wired."""
    spec = catalogue.part_types()[part["type"]]
    name = part["id"] + ("_" if part["id"] in _TAKEN else "")
    out: dict[str, Any] = {"id": name, "ID": part["id"].upper()}
    for name, param in spec.params.items():
        value = part.get(name, param.get("default"))
        if value is None:
            continue
        if "unit" in param:
            quantity = units.parse(str(value))
            value = float(quantity.to(units.split_unit(param["unit"])[1]))
        elif name == "address" and isinstance(value, int):
            value = f"0x{value:02X}"
        out[name] = value
    wanted = {"pin": part.get("pin")} if spec.pin != "none" else {}
    pins = dict(part.get("pins") or {})
    high = active_high(part)
    for role, (reader, _) in catalogue.feeds(part).items():
        if spec.signal:
            raise GuideError(
                f"{part['id']} is behind {reader}: its code is in the example of {reader}"
            )
        pin, high = _driven(part, role, project)
        if role == "pin":
            wanted["pin"] = pin
        else:
            pins[role] = pin
    for role in spec.roles:
        name = role.removesuffix("?")
        wanted[f"pin_{name}"] = pins.get(name)
        if role.endswith("?") and not pins.get(name):
            out[f"pin_{name}"] = None
            del wanted[f"pin_{name}"]
    if not all(wanted.values()):
        raise GuideError(f"wire {part['id']} to the board first: its pins are in the code")
    out.update({name: catalogue.in_code(pin) for name, pin in wanted.items()})
    if spec.bus:
        kind, bus, rank = _bus(part, project)
        out.update(
            {role: catalogue.in_code(bus[role]) if bus.get(role) else "-1" for role in _ROLES[kind]}
        )
        if catalogue.board_of(project).units:  # the pins say which one it is
            rank = catalogue.board_of(project).unit_of(kind, bus) or 0
        out["wire"], out["spi"] = (x if rank == 0 else f"{x}{rank}" for x in ("Wire", "SPI"))
    if "width" in out and "height" in out:  # a screen: 1 when it is wider than tall
        out["rotation"] = 1 if out["width"] > out["height"] else 0
        out["narrow"], out["wide"] = sorted((out["width"], out["height"]))
    out["on"], out["off"] = ("HIGH", "LOW") if high else ("LOW", "HIGH")
    board = catalogue.board_of(project)
    out["supply"], out["supply_text"] = board.supply, f"{board.supply:g} V".replace(".", ",")
    if "uart" in spec.params and "tx" not in spec.roles:
        out["spare"] = _spare(part, project, board)
    # The highest voltage it reads well (mV): an ESP32's ADC is not straight above
    out["adc_max"] = 2450 if board.networked else round(board.supply * 1000)
    pull = None if part.get("pull_resistor") else part.get("pull")
    out["mode"] = {"up": "INPUT_PULLUP", "down": "INPUT_PULLDOWN"}.get(str(pull), "INPUT")
    return out


# The Pico's core is told a bus's pins one by one
_PICO_BUSES = {
    "i2c": ("wire", {"SDA": "sda", "SCL": "scl"}),
    "spi": ("spi", {"SCK": "sclk", "RX": "miso", "TX": "mosi"}),
}


def _begin_bus(part: dict[str, Any], v: dict[str, Any], board: catalogue.Board) -> str:
    if str(catalogue.part_types()[part["type"]].bus) in board.buses:  # on its own pins
        port = v["wire"] if catalogue.part_types()[part["type"]].bus == "i2c" else "SPI"
        return f"{port}.begin();"
    if board.units:
        name, roles = _PICO_BUSES[str(catalogue.part_types()[part["type"]].bus)]
        lines = [f"{v[name]}.set{to}({v[role]});" for to, role in roles.items() if v[role] != "-1"]
        return "\n".join([*lines, f"{v[name]}.begin();"])
    if catalogue.part_types()[part["type"]].bus == "i2c":
        return f"{v['wire']}.begin({v['sda']}, {v['scl']});  // SDA, SCL"
    return f"SPI.begin({v['sclk']}, {v['miso']}, {v['mosi']});  // SCK, MISO, MOSI"


def _fill(text: str, v: dict[str, Any]) -> list[str]:
    def field(m: re.Match[str]) -> str:
        name, factor, default = m[1] or m[4], m[2], m[3]
        value = v[name]
        if value is None:
            if default is None:
                raise _Unwired
            return default
        if isinstance(value, float) or factor:
            return _number(float(value) * float(factor or 1))
        return str(value)

    lines = []
    for line in text.splitlines():
        try:
            lines.append(_FIELD.sub(field, line))
        except _Unwired:
            continue
    return lines


# --- The program ----------------------------------------------------------------------------


def _code_only(text: str) -> str:
    """The text with its comments and strings blanked, every character in its place."""
    pattern = r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\''
    return re.sub(pattern, lambda m: re.sub(r"[^\n]", " ", m[0]), text, flags=re.DOTALL)


def _body(bare: str, name: str) -> tuple[int, int]:
    """Where void <name>() starts, and where the brace that closes it is."""
    start = re.search(rf"^[ \t]*void\s+{name}\s*\(\s*(void)?\s*\)\s*\{{", bare, re.MULTILINE)
    if start is None:
        raise GuideError(f"the program has no void {name}()")
    depth = 1
    for i in range(start.end(), len(bare)):
        depth += {"{": 1, "}": -1}.get(bare[i], 0)
        if not depth:
            return start.start(), i
    raise GuideError(f"a brace is missing at the end of {name}()")


def _append(text: str, name: str, lines: list[str], title: str) -> str:
    """The lines at the end of a function, indented as its body is."""
    if not lines:
        return text
    start, close = _body(_code_only(text), name)
    head = text[:close].rstrip(" \t")
    first = next((x for x in text[start:close].splitlines()[1:] if x.strip()), "")
    indent = re.match(r"\s*", first)[0] if first else "  "  # type: ignore[index]
    block = [f"// {title}", *lines]
    added = "".join(f"{indent}{line}\n" if line else "\n" for line in block)
    gap = "" if head.endswith("\n") else "\n"
    blank = "\n" if first else ""
    return f"{head}{gap}{blank}{added}{text[close:]}"


def _before_setup(text: str, lines: list[str], title: str) -> str:
    if not lines:
        return text
    bare = _code_only(text)
    at = min(_body(bare, "setup")[0], _body(bare, "loop")[0])
    before = text[:at].splitlines(keepends=True)
    keep = len(before)  # the comment of setup() stays on it
    while keep and before[keep - 1].lstrip().startswith("//"):
        keep -= 1
    head, own = "".join(before[:keep]), "".join(before[keep:])
    if not head.strip():  # the file's own header is no comment of setup()
        head, own = "".join(before), ""
    gap = "" if not head or head.endswith("\n\n") else "\n"
    return f"{head}{gap}// {title}\n" + "\n".join(lines) + f"\n\n{own}{text[at:]}"


def _include(text: str, headers: list[str]) -> str:
    bare = re.sub(r"//[^\n]*", "", text)
    have = set(re.findall(r'^[ \t]*#[ \t]*include[ \t]*[<"]([^>"]+)[>"]', bare, re.MULTILINE))
    missing = "".join(f"#include <{h}>\n" for h in headers if h not in have)
    if not missing:
        return text
    last = None
    for last in re.finditer(r"^[ \t]*#[ \t]*include\b[^\n]*(\n|$)", text, re.MULTILINE):
        pass
    if last is not None:
        gap = "" if last[0].endswith("\n") else "\n"
        return text[: last.end()] + gap + missing + text[last.end() :]
    header = re.match(r"(//[^\n]*\n)*", text)
    at = header.end() if header else 0
    return f"{text[:at]}{missing}\n{text[at:].lstrip(chr(10))}"


def inserted(part_id: str, text: str) -> bool:
    """Whether the program already deals with the part: by the title of an inserted
    example, or a constant named after it (BOUTON, BROCHE_BOUTON)."""
    if re.search(rf"^[ \t]*// {re.escape(part_id)} : ", text, re.MULTILINE):
        return True
    name = rf"(?:[A-Z]+_)?{re.escape(part_id.upper())}"
    constant = rf"\bconst\s[^;(]*\b{name}\s*(?:\[\w*\]\s*)?=|^[ \t]*#[ \t]*define[ \t]+{name}\b"
    return bool(re.search(constant, _code_only(text), re.MULTILINE))


def _title(part: dict[str, Any], names: dict[str, Any]) -> str:
    return f"{part['id']} : {names.get(part['type'], {}).get('name', part['type'])}"


def _library(line: str) -> str:
    """'adafruit/DHT sensor library@^1.4.6' -> 'dht sensor library'"""
    if "://" in line:  # an archive of GitHub: https://github.com/owner/name/archive/...
        steps = line.split("/")
        return steps[min(4, len(steps) - 1)].strip().lower().removesuffix(".git")
    return line.split("@")[0].split("/")[-1].strip().lower()


def add_libraries(ini: str, libraries: list[str]) -> str:
    """platformio.ini with these in lib_deps, unless they are already there."""
    lines = ini.splitlines()

    def entries(at: int) -> Iterator[tuple[int, str]]:
        for i in range(at + 1, len(lines)):
            if lines[i].strip() and not lines[i][0].isspace():
                return
            if lines[i].strip() and lines[i].strip()[0] not in ";#":
                yield i, lines[i].strip()

    at = next((i for i, x in enumerate(lines) if re.match(r"lib_deps\s*=", x)), None)
    if at is None:
        env = next((i for i, x in enumerate(lines) if re.match(r"\[env\b", x)), None)
        if env is None:
            raise GuideError("platformio.ini n'a pas de section [env:…].")
        end = next((i for i in range(env + 1, len(lines)) if lines[i].startswith("[")), len(lines))
        while not lines[end - 1].strip():
            end -= 1
        lines.insert(end, "lib_deps =")
        at = end
    own = lines[at].split("=", 1)[1].split(" ;")[0].strip()
    if own:  # lib_deps = a, b: one a line, to add to it
        items = [x.strip() for x in own.split(", ") if x.strip()]
        lines[at : at + 1] = ["lib_deps =", *(f"  {x}" for x in items)]
    listed = list(entries(at))
    have = {_library(x) for _, x in listed}
    missing = [x for x in libraries if _library(x) not in have]
    if not missing:
        return ini
    after = listed[-1][0] if listed else at
    lines[after + 1 : after + 1] = [f"  {x}" for x in missing]
    return "\n".join(lines) + "\n"


def _check_interrupts(part: dict[str, Any], board: catalogue.Board, lines: list[str]) -> None:
    """An ESP32 is interrupted by any pin; an Arduino by a few."""
    text = "\n".join(lines)
    good = [pin for pin, info in board.pins.items() if info.get("interrupt")]
    for name in re.findall(r"digitalPinToInterrupt\((\w+)\)", text):
        pin = re.search(rf"\b{name} = (\w+)", text)
        if pin and pin[1] not in map(catalogue.in_code, good):
            raise GuideError(
                f"the example of {part['id']} needs a pin with an interrupt for "
                f"{name.split('_')[0]}: {', '.join(good)}"
            )


def insert(
    part: dict[str, Any], project: dict[str, Any], sketch: str, ini: str, names: dict[str, Any]
) -> tuple[str, str]:
    """(the program, platformio.ini) with the part's example. names: the studio's French
    names of the types."""
    board = catalogue.board_of(project)
    if "code" not in (guides().get(str(part.get("type"))) or {}):
        raise GuideError("this part has no example yet")
    code = example(part, board.chip)
    if code is None:
        raise GuideError(f"the example of {part['id']} does not work on {board.name}")
    if inserted(str(part["id"]), sketch):
        raise GuideError(f"the program already deals with {part['id']}")
    missing = set(code.get("wired") or []) - set(part.get("pins") or {})
    if missing:
        raise GuideError(f"the example needs {part['id']}'s pin {missing.pop()!r}: wire it first")
    v = values(part, project)
    code["globals"] = (code.get("globals") or "") + (code.get("functions") or "")
    everything = "".join(str(code.get(k) or "") for k in ("globals", "setup", "loop"))
    second = v.get("wire", "Wire") != "Wire"
    if second and ("$wire" not in everything or board.real_only):  # an ESP8266 has one
        raise GuideError(f"the library of {part['id']} only knows the first I2C bus")
    if v.get("spi", "SPI") != "SPI":
        raise GuideError(f"the library of {part['id']} only knows the first SPI bus")
    crlf = "\r\n" in sketch
    text = sketch.replace("\r\n", "\n")
    title = _title(part, names)
    setup = str(code.get("setup") or "")
    bus = catalogue.part_types()[part["type"]].bus
    if _BEGIN_BUS in setup:
        port = v["wire"] if bus == "i2c" else "SPI"
        started = re.search(rf"\b{port}\s*\.\s*begin\s*\(", _code_only(text))
        setup = setup.replace(
            f"{_BEGIN_BUS}\n", "" if started else _begin_bus(part, v, board) + "\n"
        )
    setup_lines = _fill(setup, v)
    if not re.search(r"\bSerial\s*\.\s*begin\s*\(", _code_only(text)) and "Serial." in everything:
        setup_lines.insert(0, "Serial.begin(115200);")
    before_setup = _fill(str(code.get("globals") or ""), v)
    loop_lines = _fill(str(code.get("loop") or ""), v)
    headers, libraries = list(code.get("includes") or []), list(code.get("libraries") or [])
    if board.arduino or board.real_only:
        _check_interrupts(part, board, [*before_setup, *setup_lines])
    if not board.networked:  # the examples are written for an ESP32
        dialect = avr if board.arduino else esp8266 if board.real_only else rp2040
        before_setup, setup_lines, loop_lines = (
            dialect.sketch("\n".join(x), board).splitlines()
            for x in (before_setup, setup_lines, loop_lines)
        )
        headers = [y for x in headers if (y := dialect.HEADERS.get(x, x))]
        libraries = [y for x in libraries if (y := dialect.LIBRARIES.get(x, x))]
    text = _append(text, "loop", loop_lines, title)
    text = _append(text, "setup", setup_lines, title)
    text = _before_setup(text, before_setup, title)
    text = _include(text, headers)
    return text.replace("\n", "\r\n") if crlf else text, add_libraries(ini, libraries)
