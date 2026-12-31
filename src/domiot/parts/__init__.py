"""Part models, contract v1 (ADR 0016): a part type is a description in
``data/parts.yaml`` and, when it does more than sit on a pin, a Python module here.

An I2C part's module defines a subclass of :class:`I2cPart`; ``parts.yaml`` names
the module in ``model:``. The run builds one object per part of the project and:

- sends ``device(t)`` to the emulator (an ``i2c_dev`` message of the bridge, ADR
  0011) at the start and at each pause, with ``t`` the time the firmware will read
  it: the wake-up when the chip sleeps, else now. The emulator answers the
  firmware from it, so no transaction waits for domIOT;
- hands it every write of the firmware (``write(t, data)``), before the pause
  that follows it;
- asks ``readings(t)`` for what the part shows in the web UI and the log, and
  ``frame()`` for a display's picture.

A model reads the world (:mod:`domiot.world`) and the energy model through its
:class:`Env`; it must be deterministic: the same times give the same bytes.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .. import units
from ..adc import mv_to_raw
from ..catalogue import pin_number
from ..world import World

SWITCHED_HZ = 1000.0  # most loads only look at the duty


@dataclass
class Env:
    world: World
    # The energy model's battery voltage and current at the last pause, or None
    electric: Callable[[], tuple[float, float]] | None = None
    soc: Callable[[], float] | None = None  # and its charge, in %
    chip: str = "esp32c3"  # its analog inputs differ (domiot.adc)
    supply: float = 3.3  # V, of the board's pins and of the parts between them and ground


class I2cPart:
    """A part the firmware reaches over I2C. Subclasses set ADDRESSES (the first is
    the default) and override device(); write() and readings() as needed."""

    ADDRESSES: tuple[int, ...] = ()

    def __init__(self, part: dict, env: Env):
        self.id = str(part["id"])
        self.type = str(part["type"])
        self.part = part
        self.env = env
        address = part.get("address", self.ADDRESSES[0] if self.ADDRESSES else None)
        if isinstance(address, str):
            address = int(address, 0)
        if not isinstance(address, int) or not 0 <= address <= 127:
            raise ValueError(f"{self.id}: an I2C address 0 to 127")
        self.address = address
        self.bus = 0

    def param(self, name: str, unit: str, default: str) -> float:
        return float(units.parse(str(self.part.get(name, default))).to(unit))

    def device(self, t_ns: int) -> dict[str, Any]:
        """The fields of the bridge's i2c_dev message for time t."""
        raise NotImplementedError

    def write(self, t_ns: int, data: bytes) -> None:
        """A write of the firmware (the bytes after the address)."""

    feed_hz = SWITCHED_HZ

    def feeds(self) -> dict[str, float]:
        """An expander: what its outputs give, in %; an input gives nothing (ADR 0029)."""
        return {}

    def read(self, channel: str, source: Any) -> None:
        """An expander: the level (a contact) or the volts at a time (an analog part) on
        one of its channels."""

    def readings(self, t_ns: int) -> dict[str, float]:
        """What the part measures at t, in base units, for the UI and the log."""
        return {}

    def frame(self) -> dict[str, Any] | None:
        """A display's picture: {"width", "height", "bits": hex, row by row}."""
        return None


class WirePart:
    """A part on one GPIO that the firmware bit-bangs (M9): 1-Wire, DHT. The emulator
    plays it from the virtual clock (the bridge's ``wire_dev``); ``device()`` gives
    that message's fields for the time the firmware reads it."""

    def __init__(self, part: dict, env: Env):
        self.id = str(part["id"])
        self.type = str(part["type"])
        self.part = part
        self.env = env
        self.gpio = pin_number(part["pin"])

    def param(self, name: str, unit: str, default: str) -> float:
        return float(units.parse(str(self.part.get(name, default))).to(unit))

    def device(self, t_ns: int) -> dict[str, Any]:
        raise NotImplementedError

    def readings(self, t_ns: int) -> dict[str, float]:
        return {}

    def frame(self) -> dict[str, Any] | None:
        return None


class LogicPart:
    """A part that answers the firmware's pins at once (a distance sensor's echo, a scale's
    clock): the emulator plays it, from the ``logic_dev`` message whose fields ``logic(t)``
    gives. ``ROLES`` are its pins; one that has none is on ``pin``."""

    ROLES: tuple[str, ...] = ()

    def __init__(self, part: dict, env: Env):
        self.id = str(part["id"])
        self.type = str(part["type"])
        self.part = part
        self.env = env
        named = (part.get("pins") or {}) if self.ROLES else {"pin": part["pin"]}
        self.pins = {role: pin_number(pin) for role, pin in named.items()}

    def param(self, name: str, unit: str, default: str) -> float:
        return float(units.parse(str(self.part.get(name, default))).to(unit))

    def logic(self, t_ns: int) -> dict[str, Any]:
        raise NotImplementedError

    def readings(self, t_ns: int) -> dict[str, float]:
        return {}

    def frame(self) -> dict[str, Any] | None:
        return None


class AnalogPart:
    """A sensor with an analog output on an ADC pin (M16): soil moisture, rain, gas.
    ``volts(t)`` is its output at t; the run sets the pin's ADC reading from it at
    each pause, as for the battery's divider."""

    def __init__(self, part: dict, env: Env):
        self.id = str(part["id"])
        self.type = str(part["type"])
        self.part = part
        self.env = env
        # -1: on a channel of an ADS1115, which asks for its volts() (ADR 0029)
        self.gpio = pin_number(part["pin"]) if "pin" in part else -1

    def param(self, name: str, unit: str, default: str) -> float:
        return float(units.parse(str(self.part.get(name, default))).to(unit))

    def volts(self, t_ns: int) -> float:
        raise NotImplementedError

    def device(self, t_ns: int) -> dict[int, int]:
        """The raw reading of each ADC pin the part drives (one, but for a joystick)."""
        raw = mv_to_raw(max(0.0, self.volts(t_ns)) * 1000, self.env.chip, self.gpio)
        return {self.gpio: raw}

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"voltage": round(self.volts(t_ns), 4)}

    def frame(self) -> dict[str, Any] | None:
        return None


class SpiPart:
    """A part on a SPI bus (M9). The emulator sends each transaction's bytes; the
    run hands them to the part whose chip select is low, with the level of its
    data/command pin then."""

    def __init__(self, part: dict, env: Env):
        self.id = str(part["id"])
        self.type = str(part["type"])
        self.part = part
        self.env = env
        pins = part.get("pins") or {}
        self.pins = {role: pin_number(pin) for role, pin in pins.items()}

    def write(self, t_ns: int, data: bytes, dc: bool) -> None:
        """Bytes the firmware sent while the part was selected; dc: the D/C pin high."""

    def readings(self, t_ns: int) -> dict[str, float]:
        return {}

    def frame(self) -> dict[str, Any] | None:
        return None


def crc8_maxim(data: bytes) -> int:
    """Dallas/Maxim's 1-Wire CRC-8 (polynomial 0x31, reflected)."""
    crc = 0
    for byte in data:
        for _ in range(8):
            mix = (crc ^ byte) & 1
            crc >>= 1
            if mix:
                crc ^= 0x8C
            byte >>= 1
    return crc


def model(name: str) -> type[I2cPart]:
    module = importlib.import_module(f"{__name__}.{name}")
    return module.Model  # type: ignore[no-any-return]


def crc8(data: bytes, init: int = 0xFF) -> int:
    """Sensirion's and Aosong's CRC-8 (polynomial 0x31)."""
    crc = init
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x31) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def clamp(value: float, low: int, high: int) -> int:
    return max(low, min(high, round(value)))


class OutputPart:
    """A part the firmware drives on its pins (M9): a GPIO level, a PWM channel of
    the LEDC or a transmission of the RMT. ``pins()`` names the GPIOs it watches;
    the run hands it each change. ``current()`` is what it draws now (A) from its
    rail, ``rail`` 3v3 or 5v; ``state()`` is what the web UI shows; a change of
    ``text()`` goes in the run's timeline.

    A part that goes on moving by itself sets ``SLICE_NS``: while the chip is awake the
    run pauses that often and calls ``tick(t)``, then ``inputs(t)`` for the levels of the
    pins the part drives (a motor's limit switches)."""

    RAIL = "3v3"
    SLICE_NS: int | None = None
    hz = SWITCHED_HZ  # of the PWM it passes on
    # The roles it follows edge by edge: fast ones are a clock or digits lit in turn, not a PWM
    EDGES: tuple[str, ...] = ()

    def __init__(self, part: dict, env: Env):
        self.id = str(part["id"])
        self.type = str(part["type"])
        self.part = part
        self.env = env
        self.rail = str(part.get("rail", self.RAIL))

    def param(self, name: str, unit: str, default: str) -> float:
        return float(units.parse(str(self.part.get(name, default))).to(unit))

    def pins(self) -> dict[int, str]:
        """GPIO -> its role ("pin" for a part with one)."""
        pin = self.part.get("pin")
        return {pin_number(pin): "pin"} if pin else {}

    def level(self, t_ns: int, role: str, high: bool) -> None:
        """A GPIO the part watches went high or low."""

    def pwm(self, t_ns: int, role: str, duty: float, freq: float) -> None:
        """A PWM channel on the part's pin: duty in %, frequency in Hz."""

    def rmt(
        self, t_ns: int, role: str, symbols: list[tuple[int, int, int, int]], tick_ns: float
    ) -> None:
        """An RMT transmission: (level0, ticks0, level1, ticks1) per symbol."""

    def tick(self, t_ns: int) -> None:
        """A pause of the run at t."""

    def inputs(self, t_ns: int) -> dict[int, bool]:
        """GPIO -> the level the part puts on it at t."""
        return {}

    def feeds(self) -> dict[str, float]:
        """A switch: what each of its outputs gives its load, in % (ADR 0023)."""
        return {}

    @property
    def feed_hz(self) -> float:
        """The frequency of what it gives between 0 and 100 %."""
        return self.hz

    def current(self) -> float:
        return 0.0

    def state(self) -> dict[str, Any]:
        return {}

    def text(self) -> str | None:
        return None


class UartPart(OutputPart):
    """A part on a UART of the board (M17): a Modbus meter, a GPS, a MP3 player, a
    screen. ``receive()`` gets the bytes the firmware sends; ``device(t)`` is what
    the emulator answers by itself, without waiting for the run: {"replies": {hex of
    a request: hex}, "stream": hex, "period_ms": n}, or None."""

    RAIL = "none"  # its own supply, or too little to count
    UART = 1
    BAUD = 9600

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.uart = int(part.get("uart", self.UART))
        self.baud = self.BAUD
        self.received = 0

    def pins(self) -> dict[int, str]:
        return {}  # it listens to its UART, not to GPIO levels

    def receive(self, t_ns: int, data: bytes) -> bool:
        """Bytes from the firmware; True if what a person sees changed."""
        self.received += len(data)
        return False

    def device(self, t_ns: int) -> dict[str, Any] | None:
        return None

    def frame(self) -> dict[str, Any] | None:
        return None

    def screen(self) -> str:
        return self.text() or ""


def crc16_modbus(data: bytes) -> bytes:
    """Modbus RTU's CRC, low byte first."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc.to_bytes(2, "little")
