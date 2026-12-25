"""MAX17048 battery fuel gauge (Maxim), 0x36: the energy model's battery.

16-bit registers, most significant byte first: the cell's voltage (78.125 uV per bit), its
charge (1/256 % per bit), the version, the configuration and the identifier. The battery
powers the chip: without one, it does not answer."""

from __future__ import annotations

from typing import Any

from . import I2cPart, clamp

VCELL, SOC, MODE, VERSION, HIBRT, CONFIG, VALRT, CRATE, VRESET, STATUS = (
    0x02, 0x04, 0x06, 0x08, 0x0A, 0x0C, 0x14, 0x16, 0x18, 0x1A,
)  # fmt: skip
RESET = {VERSION: 0x0012, HIBRT: 0x8030, CONFIG: 0x971C, VALRT: 0x00FF, VRESET: 0x960C}


class Model(I2cPart):
    ADDRESSES = (0x36,)

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.reg = dict(RESET)

    def write(self, t_ns: int, data: bytes) -> None:
        if len(data) >= 3 and data[0] in (HIBRT, CONFIG, VALRT, VRESET, STATUS):
            self.reg[data[0]] = data[1] << 8 | data[2]

    def device(self, t_ns: int) -> dict[str, Any]:
        if self.env.electric is None or self.env.soc is None:
            return {"replies": {}}
        self.reg[VCELL] = clamp(self.env.electric()[0] / 78.125e-6, 0, 0xFFFF)
        self.reg[SOC] = clamp(self.env.soc() * 256, 0, 0xFFFF)
        regs = b"".join(self.reg.get(r, 0).to_bytes(2, "big") for r in range(0, 0x20, 2))
        return {"regs": regs.hex()}

    def readings(self, t_ns: int) -> dict[str, float]:
        if self.env.electric is None or self.env.soc is None:
            return {}
        return {"voltage": self.env.electric()[0], "soc": self.env.soc()}
