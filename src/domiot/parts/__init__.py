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
from ..world import World


@dataclass
class Env:
    world: World
    # The energy model's battery voltage and current at the last pause, or None
    electric: Callable[[], tuple[float, float]] | None = None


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

    def readings(self, t_ns: int) -> dict[str, float]:
        """What the part measures at t, in base units, for the UI and the log."""
        return {}

    def frame(self) -> dict[str, Any] | None:
        """A display's picture: {"width", "height", "bits": hex, row by row}."""
        return None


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
