"""DS1307 real-time clock (Maxim), 0x68, with its coin cell: it keeps the scenario's date
and time from the start, until the firmware sets another one. Seven BCD registers, a
control register and 56 bytes of memory. The run refreshes them every second while the
chip is awake (SLICE_NS). It knows nothing of daylight saving time, as the real one."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from . import I2cPart


def _bcd(n: int) -> int:
    return n // 10 << 4 | n % 10


def _int(b: int) -> int:
    return (b >> 4) * 10 + (b & 0x0F)


class Model(I2cPart):
    ADDRESSES = (0x68,)
    SIZE = 64  # registers
    STOPS = True  # the bit 7 of the seconds stops it
    SLICE_NS = 1_000_000_000

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        start = env.world.start or datetime(2027, 1, 1)
        self.zero = start.replace(tzinfo=None)  # the date it shows at the run's start
        self.halted_at: datetime | None = None
        self.memory = bytearray(self.SIZE)  # 0x07 its control register, then the user's bytes

    def now(self, t_ns: int) -> datetime:
        return self.halted_at or self.zero + timedelta(microseconds=t_ns // 1000)

    def _clock(self, t_ns: int) -> bytearray:
        now = self.now(t_ns)
        fields = (now.second, now.minute, now.hour, now.isoweekday() % 7 + 1, now.day,
                  now.month, now.year % 100)  # fmt: skip
        regs = bytearray(_bcd(f) for f in fields)
        if self.halted_at is not None:
            regs[0] |= 0x80
        return regs

    def write(self, t_ns: int, data: bytes) -> None:
        if len(data) < 2:
            return
        clock = self._clock(t_ns)
        for i, byte in enumerate(data[1:]):
            at = (data[0] + i) % self.SIZE
            if at < 7:
                clock[at] = byte
            else:
                self.memory[at] = byte
        if data[0] >= 7:
            return
        hour = clock[2]
        if hour & 0x40:  # 12 hours, with its PM bit
            hours = _int(hour & 0x1F) % 12 + (12 if hour & 0x20 else 0)
        else:
            hours = _int(hour & 0x3F)
        try:
            shown = datetime(2000 + _int(clock[6]), _int(clock[5] & 0x1F), _int(clock[4]), hours,
                             _int(clock[1]), _int(clock[0] & 0x7F))  # fmt: skip
        except ValueError:
            return  # no such date: the clock goes on
        self.halted_at = shown if self.STOPS and clock[0] & 0x80 else None
        self.zero = shown - timedelta(microseconds=t_ns // 1000)

    def device(self, t_ns: int) -> dict[str, Any]:
        return {"regs": bytes(self._clock(t_ns) + self.memory[7:]).hex()}

    def text(self, t_ns: int) -> str:
        return self.now(t_ns).strftime("%Y-%m-%d %H:%M:%S")
