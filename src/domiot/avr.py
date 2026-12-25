"""An Arduino board (ATmega328P or ATmega2560) in the emulator domiot-avr (ADR 0025).

An ESP32 has peripherals that say what they do: the LEDC gives a duty, the RMT a train of
pulses. On an Arduino, a library times each edge itself (Servo, NeoPixel, IRremote,
SoftwareSerial), so the emulator is told what is wired to each pin, to give the run the
same messages as an ESP32: ``wiring`` is that part of the bridge's ``setup``.

``sketch`` turns the C++ of an example, written for an ESP32, into this chip's.
"""

from __future__ import annotations

import re
from typing import Any

from . import catalogue
from .parts import OutputPart, UartPart, model

# How a train of pulses ends, by part: a silence longer than its longest space
_WS2812 = {"gap_us": 50}
_REMOTE = {"gap_us": 15_000, "tick_ns": 1000}
_INFRARED = {**_REMOTE, "carrier_us": 30}  # the marks are bursts at 38 kHz
_TRAINS = {"ws2812": _WS2812, "rf_transmitter": _REMOTE, "ir_transmitter": _INFRARED}
BAUD = 9600  # of the UART parts


def wiring(project: dict[str, Any]) -> dict[str, Any]:
    board = catalogue.board_of(project)
    types = catalogue.part_types()
    pulse_pins: set[int] = set()
    timing_pins: list[dict[str, int]] = []
    soft_uarts: list[dict[str, int]] = []
    for part in project.get("parts") or []:
        spec = types.get(str(part.get("type")))
        if spec is None or spec.model is None or spec.bus or spec.wire or spec.adc:
            continue
        kind: Any = model(spec.model)
        if spec.name in _TRAINS and "pin" in part:
            timing_pins.append({"gpio": catalogue.pin_number(part["pin"]), **_TRAINS[spec.name]})
        elif issubclass(kind, UartPart):
            pins, uart = part.get("pins") or {}, int(part.get("uart", kind.UART))
            if uart and uart not in board.uarts:  # a SoftwareSerial, on any two pins
                soft_uarts.append({
                    "uart": uart, "baud": BAUD,
                    "tx": catalogue.pin_number(pins["tx"]), "rx": catalogue.pin_number(pins["rx"]),
                })  # fmt: skip
        elif issubclass(kind, OutputPart) and kind.pwm is not OutputPart.pwm:
            pins = part.get("pins") or {}
            pulse_pins |= {catalogue.pin_number(p) for p in [part.get("pin"), *pins.values()] if p}
    found: dict[str, Any] = {
        "pulse_pins": sorted(pulse_pins), "timing_pins": timing_pins, "soft_uarts": soft_uarts,
    }  # fmt: skip
    if any(isinstance(b, dict) and b.get("type") == "spi" for b in _buses(project)):
        # shiftOut() on the bus's pins says the same as the chip's SPI
        spi = board.buses["spi"]
        found["soft_spi"] = {
            "sck": catalogue.pin_number(spi["sclk"]), "mosi": catalogue.pin_number(spi["mosi"]),
        }  # fmt: skip
    return found


def _buses(project: dict[str, Any]) -> list[Any]:
    return list((project.get("buses") or {}).values())


# --- The examples (domiot.guides) ------------------------------------------------------------

LIBRARIES = {"madhephaestus/ESP32Servo@^3.0.6": "arduino-libraries/Servo@^1.2.2"}
HEADERS = {"ESP32Servo.h": "Servo.h", "HardwareSerial.h": "SoftwareSerial.h"}
_PRINTF = re.compile(r"""(?P<out>\w+)\.printf\((?P<format>"(?:\\.|[^"\\])*")""")
_FIELD = re.compile(r"%(?:%|0(?P<width>\d)(?P<padded>[dX])|(?:\.(?P<digits>\d))?(?:lu|[dufsX]))")


def _arguments(text: str, at: int) -> tuple[list[str], int]:
    """The arguments of a call from ``at``, and where its closing parenthesis is."""
    found, start, depth, quoted = [], at, 0, ""
    for i in range(at, len(text)):
        c = text[i]
        if quoted:
            quoted = "" if c == quoted and text[i - 1] != "\\" else quoted
        elif c in "\"'":
            quoted = c
        elif c in "([{":
            depth += 1
        elif c in ")]}" and depth:
            depth -= 1
        elif c == ")" or (c == "," and not depth):
            if text[start:i].strip():
                found.append(" ".join(text[start:i].split()))
            start = i + 1
            if c == ")":
                return found, i
    raise ValueError("a parenthesis is missing")


def _prints(out: str, form: str, arguments: list[str]) -> list[str]:
    """The print() calls that write what printf(form, ...) does: this core has no printf."""
    lines: list[str] = []
    values = iter(arguments)
    text, at = "", 0

    def say(what: str) -> None:
        if what:
            lines.append(f'{out}.print(F("{what}"));')

    for field in _FIELD.finditer(form):
        text += form[at : field.start()]
        at = field.end()
        if field[0] == "%%":
            text += "%"
            continue
        say(text)
        text, value = "", next(values)
        if field["width"]:
            base = 16 if field["padded"] == "X" else 10
            for power in range(int(field["width"]) - 1, 0, -1):
                lines.append(f"if ({value} < {base**power}) {out}.print('0');")
            lines.append(f"{out}.print({value}{', HEX' if base == 16 else ''});")
        elif field["digits"]:
            lines.append(f"{out}.print({value}, {field['digits']});")
        else:
            lines.append(f"{out}.print({value});")
    text += form[at:]
    if not text.endswith("\\n"):
        say(text)
    elif text != "\\n":
        lines.append(f'{out}.println(F("{text[:-2]}"));')
    elif lines[-1].startswith("if"):
        lines.append(f"{out}.println();")
    else:
        lines[-1] = lines[-1].replace(".print(", ".println(", 1)
    return lines


def _serial_ports(text: str, board: catalogue.Board) -> str:
    """The ESP32's UARTs go to any pins. Here, the chip's own are Serial1 and on, on their
    pins, and SoftwareSerial plays the others, on two pins that the program names."""

    def port(m: re.Match[str]) -> str:
        name, uart = m["name"], int(m["uart"])
        if uart in board.uarts:
            return f"HardwareSerial& {name} = Serial{uart};"
        suffix = name.removeprefix("serie_").upper()
        return f"SoftwareSerial {name}(RX_{suffix}, TX_{suffix});"

    text = re.sub(r"HardwareSerial (?P<name>\w+)\((?P<uart>\d)\);", port, text)
    return re.sub(r"\.begin\((\d+), SERIAL_8N1, \w+, \w+\);", r".begin(\1);", text)


def sketch(text: str, board: catalogue.Board) -> str:
    """The example's lines for this chip: no printf, no reading in millivolts, and a memory
    of 2 KB, which F() keeps the texts out of."""
    text = re.sub(
        r"^.*(\.setPeriodHertz|\banalogWriteFrequency)\(.*\n?", "", text, flags=re.MULTILINE
    )
    text = _serial_ports(text.replace("IRAM_ATTR ", ""), board)
    text = re.sub(r"analogReadMilliVolts\((\w+)\)", r"analogRead(\1) * 5000L / 1023", text)
    text = re.sub(r'Serial\.println\(("(?:\\.|[^"\\])*")\)', r"Serial.println(F(\1))", text)
    while call := _PRINTF.search(text):
        arguments, close = _arguments(text, call.end() + (text[call.end()] == ","))
        lines = _prints(call["out"], call["format"][1:-1], arguments)
        start = text.rfind("\n", 0, call.start()) + 1
        before = text[start : call.start()]
        if before.strip():  # after an if or a for: one statement
            new = "{ " + " ".join(lines) + " }"
        else:
            new = f"\n{before}".join(lines)
        text = text[: call.start()] + new + text[close + 1 :].removeprefix(";")
    return text
