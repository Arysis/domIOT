"""What a hand does to the parts with several contacts or positions: a DIP switch, a
rotary encoder, a potentiometer, a joystick, a motion sensor that is tilted, a touch
panel. The parts with one contact on one pin are in ``timeline.PIN_ACTIONS``.

An action either moves pins (``moves``: a contact, the encoder's two outputs one after
the other) or puts the part's model in a position (``position``: a voltage on an ADC pin,
the registers of an I2C part), which the run hands to ``Model.place``.
"""

from __future__ import annotations

import re
from typing import Any

from . import catalogue
from .parts import fingerprint, keypad, ld2410, sd_card

MS = 1_000_000
# A detent of a KY-040: CLK then DT fall, CLK then DT rise (DT first the other way)
STEP_NS = 3 * MS
# The shortest time a button is held: programs often look at it every 10 to 50 ms
CLICK_NS = 100 * MS
# In % of the supply on X and Y: left and up are the high voltages, as on Wokwi's
JOYSTICK = {
    "center": (50.0, 50.0), "left": (100.0, 50.0), "right": (0.0, 50.0),
    "up": (50.0, 100.0), "down": (50.0, 0.0),
}  # fmt: skip
# How the MPU-6050 lies: the acceleration on X, Y and Z (g) and its turning (deg/s)
MOTION = {
    "level": ((0.0, 0.0, 1.0), (0.0, 0.0, 0.0)),
    "tilt_left": ((0.5, 0.0, 0.866), (0.0, 0.0, 0.0)),
    "tilt_right": ((-0.5, 0.0, 0.866), (0.0, 0.0, 0.0)),
    "tilt_forward": ((0.0, -0.5, 0.866), (0.0, 0.0, 0.0)),
    "tilt_back": ((0.0, 0.5, 0.866), (0.0, 0.0, 0.0)),
    "upside_down": ((0.0, 0.0, -1.0), (0.0, 0.0, 0.0)),
    "shake": ((1.4, -0.9, 1.6), (180.0, -140.0, 90.0)),
    "still": ((0.0, 0.0, 1.0), (0.0, 0.0, 0.0)),
}
POTENTIOMETERS = ("potentiometer", "slide_potentiometer")
TYPES = (*POTENTIOMETERS, "joystick", "dip_switch", "rotary_encoder", "mpu6050", "touch_ft6206",
         "ld2410", "fingerprint", "keypad", "sd_card")  # fmt: skip

_SET = re.compile(r"set_(\d{1,3})")
_TOUCH = re.compile(r"touch_(\d{1,4})_(\d{1,4})")
_DIP = re.compile(r"(on|off)_([1-8])")
PANEL = (240, 320)  # the touch panel's pixels


def _gpio(part: dict[str, Any], role: str) -> int | None:
    pins = part.get("pins")
    return catalogue.gpio_number(str(pins.get(role))) if isinstance(pins, dict) else None


def actions(part: dict[str, Any]) -> list[str]:
    """What can be done to the part; every set_<0 to 100> and touch_<x>_<y> goes too."""
    kind = part.get("type")
    if kind in POTENTIOMETERS:
        return ["set_0", "set_25", "set_50", "set_75", "set_100"]
    if kind == "joystick":
        return [*JOYSTICK, *(("press", "release") if _gpio(part, "sw") is not None else ())]
    if kind == "rotary_encoder":
        pushed = ("press", "release") if _gpio(part, "sw") is not None else ()
        return ["turn_right", "turn_left", *pushed]
    if kind == "dip_switch":
        wired = [n for n in range(1, 9) if _gpio(part, f"sw{n}") is not None]
        return [f"{what}_{n}" for n in wired for what in ("on", "off")]
    if kind == "mpu6050":
        return list(MOTION)
    if kind == "touch_ft6206":
        return ["touch_120_160", "release"]
    if kind == "ld2410":
        return list(ld2410.PLACES)
    if kind == "fingerprint":
        names = [*(part.get("fingers") or {}), fingerprint.UNKNOWN]
        return [*(fingerprint.PRESENT + str(name) for name in names), fingerprint.REMOVE]
    if kind == "keypad":
        return [*keypad.actions(part), keypad.RELEASE]
    if kind == "sd_card":
        return [sd_card.INSERT, sd_card.REMOVE]
    return []


def springs_back(action: str) -> bool:
    """A push on something that springs back when the hand lets go, or the letting go."""
    if action in ("press", "touch", "release", *JOYSTICK):
        return True
    return action.startswith(keypad.PRESS) or bool(_TOUCH.fullmatch(action))


def undo(action: str) -> str | None:
    """What the end of an event's ``for`` does, for these parts' own actions."""
    if m := _DIP.fullmatch(action):
        return f"{'off' if m[1] == 'on' else 'on'}_{m[2]}"
    if _TOUCH.fullmatch(action) or action.startswith(keypad.PRESS):
        return "release"
    if action in ("left", "right", "up", "down"):
        return "center"
    if action in ("move", "stay"):
        return "leave"
    if action.startswith(fingerprint.PRESENT):
        return fingerprint.REMOVE
    if action == "upside_down" or action.startswith("tilt_"):
        return "level"
    return None


def position(part: dict[str, Any], action: str) -> Any | None:
    """The position an action puts the part's model in; None when it moves none."""
    kind = part.get("type")
    if kind in POTENTIOMETERS and (m := _SET.fullmatch(action)) and int(m[1]) <= 100:
        return float(m[1])
    if kind == "joystick":
        return JOYSTICK.get(action)
    if kind == "mpu6050":
        return MOTION.get(action)
    if kind == "ld2410":
        return ld2410.PLACES.get(action)
    if kind == "fingerprint":
        return fingerprint.held(part, action)
    if kind == "keypad":
        return () if action == keypad.RELEASE else keypad.held(part, action)
    if kind == "sd_card":
        return {sd_card.INSERT: True, sd_card.REMOVE: False}.get(action)
    if kind == "touch_ft6206":
        if action == "release":
            return ()
        m = _TOUCH.fullmatch(action)
        if m and int(m[1]) < PANEL[0] and int(m[2]) < PANEL[1]:
            return int(m[1]), int(m[2])
    return None


def _idle_high(part: dict[str, Any]) -> bool:
    """A DIP switch's pins while it is open; the encoder and the joystick have their own
    pull-ups."""
    return part.get("type") != "dip_switch" or part.get("pull", "up") == "up"


def rest(part: dict[str, Any]) -> dict[int, bool]:
    """The level of each pin the part holds before anyone touches it."""
    roles = {
        "dip_switch": [f"sw{n}" for n in range(1, 9)],
        "rotary_encoder": ["clk", "dt", "sw"],
        "joystick": ["sw"],
    }.get(str(part.get("type")), [])
    gpios = [_gpio(part, role) for role in roles]
    return {gpio: _idle_high(part) for gpio in gpios if gpio is not None}


def moves(part: dict[str, Any], action: str) -> list[tuple[int, int, bool]]:
    """(ns after the action, GPIO, level) of each pin it moves."""
    kind = part.get("type")
    if kind == "dip_switch" and (m := _DIP.fullmatch(action)):
        gpio = _gpio(part, f"sw{m[2]}")
        return [] if gpio is None else [(0, gpio, _idle_high(part) == (m[1] == "off"))]
    if kind in ("joystick", "rotary_encoder") and action in ("press", "release"):
        gpio = _gpio(part, "sw")
        return [] if gpio is None else [(0, gpio, action == "release")]
    if kind == "rotary_encoder" and action in ("turn_right", "turn_left"):
        clk, dt = _gpio(part, "clk"), _gpio(part, "dt")
        if clk is None or dt is None:
            return []
        first, second = (clk, dt) if action == "turn_right" else (dt, clk)
        steps = [(first, False), (second, False), (first, True), (second, True)]
        return [(i * STEP_NS, gpio, level) for i, (gpio, level) in enumerate(steps)]
    return []


def fits(part: dict[str, Any], action: str) -> bool:
    return position(part, action) is not None or bool(moves(part, action))


def closed(part: dict[str, Any], levels: dict[int, bool]) -> list[int]:
    """The switches of a DIP switch that are on."""
    idle = _idle_high(part)
    gpios = {n: _gpio(part, f"sw{n}") for n in range(1, 9)}
    return [n for n, gpio in gpios.items() if gpio is not None and levels.get(gpio, idle) != idle]
