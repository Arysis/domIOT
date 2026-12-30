"""ADS1115 analog-to-digital converter (Texas Instruments), 0x48 to 0x4B: four analog inputs
of 16 bits, AIN0 to AIN3, one at a time or the difference of two.

Four 16-bit registers: the last conversion, the configuration and two thresholds. The
firmware writes which input and which range it wants, then reads the conversion: the
emulator has the answer to each configuration at once ("replies" of a register device), so
a conversion takes no time. The analog parts are wired ``through`` its inputs."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from . import I2cPart, clamp

# What each input selection measures, + then - (4: ground)
MUX = ((0, 1), (0, 3), (1, 3), (2, 3), (0, 4), (1, 4), (2, 4), (3, 4))
RANGES = (6.144, 4.096, 2.048, 1.024, 0.512, 0.256, 0.256, 0.256)  # V
RESET = 0x8583
READY = 0x8000


class Model(I2cPart):
    ADDRESSES = tuple(range(0x48, 0x4C))
    SLICE_NS = 1_000_000_000

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.config = RESET
        self.thresholds = bytearray.fromhex("80007fff")
        self.inputs: dict[int, Callable[[int], float]] = {}  # input -> its volts at a time

    def read(self, channel: str, source: Any) -> None:
        self.inputs[int(channel[1:])] = source

    def write(self, t_ns: int, data: bytes) -> None:
        if len(data) < 3:
            return
        if data[0] == 1:
            self.config = data[1] << 8 | data[2]
        elif data[0] in (2, 3):
            self.thresholds[2 * data[0] - 4 : 2 * data[0] - 2] = data[1:3]

    def _volts(self, t_ns: int) -> list[float]:
        """Of its four inputs, then of the ground; one with nothing on it reads 0 V."""
        # An input takes no more than its supply
        volts = [self.inputs[n](t_ns) if n in self.inputs else 0.0 for n in range(4)]
        return [max(0.0, min(self.env.supply, v)) for v in volts] + [0.0]

    def convert(self, volts: list[float], config: int) -> int:
        plus, minus = MUX[config >> 12 & 7]
        full = RANGES[config >> 9 & 7]
        return clamp((volts[plus] - volts[minus]) / full * 32768, -32768, 32767) & 0xFFFF

    def device(self, t_ns: int) -> dict[str, Any]:
        volts = self._volts(t_ns)
        replies = {}
        for start in range(0x80, 0x100):  # a conversion asked: input, range, one or on and on
            result = self.convert(volts, start << 8)
            for rate in range(8):
                for alert in (0x00, 0x03):  # the libraries' two ways to leave ALERT alone
                    config = start << 8 | rate << 5 | alert
                    if start >> 1 & 7 < 6:
                        replies[f"01{config:04x}"] = f"00{result:04x}{config:04x}"
        now = self.convert(volts, self.config)
        regs = now.to_bytes(2, "big") + (self.config | READY).to_bytes(2, "big") + self.thresholds
        return {"regs": regs.hex(), "stride": 2, "replies": replies}

    def readings(self, t_ns: int) -> dict[str, float]:
        volts = self._volts(t_ns)
        return {f"a{n}": round(volts[n], 4) for n in sorted(self.inputs)}
