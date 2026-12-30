"""PCA9685 PWM driver (NXP), 0x40 to 0x7F: sixteen PWM outputs of 12 bits at one frequency,
for servos (50 Hz) or to dim LEDs.

Each output has the step where it goes on and the step where it goes off, out of 4096, and
a bit for always on and always off. The frequency is 25 MHz / 4096 / (prescale + 1). While
the chip sleeps, its outputs are off."""

from __future__ import annotations

from typing import Any

from . import I2cPart

MODE1, MODE2, LED0, ALL_LED, PRESCALE = 0x00, 0x01, 0x06, 0xFA, 0xFE
RESTART, SLEEP, INVERT, FULL = 0x80, 0x10, 0x10, 0x10
CLOCK_HZ = 25e6


class Model(I2cPart):
    ADDRESSES = tuple(range(0x40, 0x80))

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.regs = bytearray(256)
        self.regs[MODE1], self.regs[MODE2], self.regs[PRESCALE] = 0x11, 0x04, 0x1E
        for n in range(16):
            self.regs[LED0 + 4 * n + 3] = FULL  # off

    def write(self, t_ns: int, data: bytes) -> None:
        for i, byte in enumerate(data[1:]):
            at = (data[0] + i) & 0xFF
            if at == PRESCALE and not self.regs[MODE1] & SLEEP:
                continue  # it only takes one while it sleeps
            self.regs[at] = byte & ~RESTART if at == MODE1 else byte
            if ALL_LED <= at < ALL_LED + 4:
                for n in range(16):
                    self.regs[LED0 + 4 * n + at - ALL_LED] = byte

    def device(self, t_ns: int) -> dict[str, Any]:
        return {"regs": bytes(self.regs).hex()}

    @property
    def feed_hz(self) -> float:  # type: ignore[override]
        return CLOCK_HZ / 4096 / (max(3, self.regs[PRESCALE]) + 1)

    def _duty(self, n: int) -> float:
        on_l, on_h, off_l, off_h = self.regs[LED0 + 4 * n : LED0 + 4 * n + 4]
        if off_h & FULL:
            return 0.0
        if on_h & FULL:
            return 100.0
        on, off = on_l | (on_h & 0x0F) << 8, off_l | (off_h & 0x0F) << 8
        return (off - on) % 4096 / 40.96

    def feeds(self) -> dict[str, float]:
        if self.regs[MODE1] & SLEEP:
            return {f"ch{n}": 0.0 for n in range(16)}
        inverted = self.regs[MODE2] & INVERT
        duties = {f"ch{n}": self._duty(n) for n in range(16)}
        return {ch: 100.0 - d for ch, d in duties.items()} if inverted else duties
