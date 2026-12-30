"""What domIOT's own emulators, domiot-avr and domiot-rp2040, are told of the parts.

An ESP32 has peripherals that say what they do: the LEDC gives a duty, the RMT a train of
pulses. On an Arduino, a library times each edge itself (Servo, NeoPixel, IRremote,
SoftwareSerial), and on a Pico, a state machine does. So the emulator is told what is wired
to each pin, to give the run the same messages as an ESP32: ``wiring`` is that part of the
bridge's ``setup``.
"""

from __future__ import annotations

from typing import Any

from . import catalogue
from .parts import Env, OutputPart, UartPart, model

# How a train of pulses ends, by part: a silence longer than its longest space
_WS2812 = {"gap_us": 50}
_REMOTE = {"gap_us": 15_000, "tick_ns": 1000}
_INFRARED = {**_REMOTE, "carrier_us": 30}  # the marks are bursts at 38 kHz
_TRAINS = {"ws2812": _WS2812, "rf_transmitter": _REMOTE, "ir_transmitter": _INFRARED}
SOFT_BAUD = 115200  # past it, SoftwareSerial cannot follow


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
            if uart and uart not in (
                board.uarts or board.units.get("uart", {})
            ):  # a SoftwareSerial, on any two pins
                if not heard(part, board):
                    continue
                baud = kind(part, Env(world=None)).baud  # type: ignore[arg-type]
                # A part that only talks (a Linky): the pin the library never drives
                tx = catalogue.pin_number(pins["tx"]) if "tx" in pins else _spare(board, project)
                rx = catalogue.pin_number(pins["rx"])
                soft_uarts.append({"uart": uart, "baud": baud, "tx": tx, "rx": rx})
        elif issubclass(kind, OutputPart) and kind.pwm is not OutputPart.pwm:
            pins = part.get("pins") or {}
            wired = {"pin": part.get("pin"), **pins}
            pulse_pins |= {
                catalogue.pin_number(pin)
                for role, pin in wired.items()
                if pin and not _edges(project, str(part["id"]), kind.EDGES, role)
            }
    found: dict[str, Any] = {
        "pulse_pins": sorted(pulse_pins), "timing_pins": timing_pins, "soft_uarts": soft_uarts,
    }  # fmt: skip
    if board.arduino and any(
        isinstance(b, dict) and b.get("type") == "spi" for b in _buses(project)
    ):
        # shiftOut() on the bus's pins says the same as the chip's SPI
        spi = board.buses["spi"]
        found["soft_spi"] = {
            "sck": catalogue.pin_number(spi["sclk"]), "mosi": catalogue.pin_number(spi["mosi"]),
        }  # fmt: skip
    return found


def heard(part: dict[str, Any], board: catalogue.Board) -> bool:
    """Whether the firmware can talk to this part on a UART: a SoftwareSerial is too slow
    for some."""
    uart = int(part.get("uart", catalogue.part_types()[part["type"]].params["uart"]["default"]))
    if board.networked or not uart or uart in (board.uarts or board.units.get("uart", {})):
        return True
    kind: Any = model(str(catalogue.part_types()[part["type"]].model))
    return bool(kind(part, Env(world=None)).baud <= SOFT_BAUD)  # type: ignore[arg-type]


def _edges(project: dict[str, Any], name: str, own: tuple[str, ...], role: str) -> bool:
    """Whether this pin drives, through resistors or transistors or not, a part that
    follows each of its edges."""
    if own:
        return role in own
    types = catalogue.part_types()
    for part in project.get("parts") or []:
        spec = types.get(str(part.get("type")))
        for behind, (feeder, _) in catalogue.feeds(part).items():
            if feeder == name and spec is not None and spec.model is not None and not spec.signal:
                edges = getattr(model(spec.model), "EDGES", ())
                if _edges(project, str(part["id"]), edges, behind):
                    return True
    return False


def _spare(board: catalogue.Board, project: dict[str, Any]) -> int:
    """A pin of the board that nothing is wired to."""
    taken = {str(p.get("pin")) for p in project.get("parts") or []}
    for wired in [*_buses(project), *((p.get("pins") or {}) for p in project.get("parts") or [])]:
        taken |= {str(pin) for pin in wired.values()}
    free = [pin for pin, info in board.pins.items() if pin not in taken and "reserved" not in info]
    return catalogue.pin_number(free[-1])


def _buses(project: dict[str, Any]) -> list[Any]:
    return list((project.get("buses") or {}).values())
