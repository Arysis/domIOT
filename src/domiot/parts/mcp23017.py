"""MCP23017 I/O expander (Microchip), 0x20 to 0x27: sixteen more pins, GPA0 to GPB7.

A register device, with its registers in pairs (IOCON.BANK = 0, as at power-on): the
directions, the pull-ups, the inputs and the output latches. What is on its pins reaches
it ``through`` them (ADR 0028). Its interrupt pins are not played: read it in loop()."""

from __future__ import annotations

from typing import Any

from . import I2cPart

IODIR, IPOL, GPPU, GPIO, OLAT = 0x00, 0x02, 0x0C, 0x12, 0x14


class Model(I2cPart):
    ADDRESSES = tuple(range(0x20, 0x28))

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.regs = bytearray(22)
        self.regs[0:2] = b"\xff\xff"  # all inputs
        self.wired: dict[int, bool] = {}  # pin 0 to 15 -> the level put on it

    @staticmethod
    def number(channel: str) -> int:
        return int(channel[1:]) + (8 if channel[0] == "b" else 0)

    def _word(self, at: int) -> int:
        return self.regs[at] | self.regs[at + 1] << 8

    def write(self, t_ns: int, data: bytes) -> None:
        for i, byte in enumerate(data[1:]):
            at = (data[0] + i) % len(self.regs)
            if at // 2 * 2 == GPIO:
                at += OLAT - GPIO  # a write to the port goes to its latch
            self.regs[at] = byte

    def read(self, channel: str, source: Any) -> None:
        self.wired[self.number(channel)] = bool(source)

    def _inputs(self) -> int:
        """The levels on its pins: a pin with nothing on it follows its pull-up."""
        levels = self._word(GPPU)
        for n, high in self.wired.items():
            levels = levels | 1 << n if high else levels & ~(1 << n)
        return levels

    def place(self, moved: tuple[str, bool]) -> None:
        self.read(*moved)

    def device(self, t_ns: int) -> dict[str, Any]:
        inputs = self._word(IODIR)
        port = (self._inputs() ^ self._word(IPOL)) & inputs | self._word(OLAT) & ~inputs
        self.regs[GPIO : GPIO + 2] = port.to_bytes(2, "little")
        return {"regs": bytes(self.regs).hex()}

    def feeds(self) -> dict[str, float]:
        inputs, latch = self._word(IODIR), self._word(OLAT)
        return {
            f"{'ab'[n // 8]}{n % 8}": 100.0 if latch >> n & 1 else 0.0
            for n in range(16)
            if not inputs >> n & 1
        }
