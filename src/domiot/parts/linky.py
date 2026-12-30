"""The customer output (TIC) of a Linky, the French electricity meter, through its optocoupler.

It sends the meter's values on and on: ``historic``, 1200 baud, with the power in VA in
PAPP and the index in Wh in BASE; or ``standard``, 9600 baud, with SINSTS and EAST. The
house draws the world's power at 230 V; the index counts it from ``index``."""

from __future__ import annotations

from typing import Any

from . import Env, UartPart

VOLTS = 230
BAUDS = {"historic": 1200, "standard": 9600}
METER = "021976543210"


def _line(label: str, value: str, separator: str) -> str:
    """A group of the frame, with its checksum; the standard one also counts the tab
    before it."""
    body = f"{label}{separator}{value}"
    summed = body + separator if separator == "\t" else body
    check = chr((sum(map(ord, summed)) & 0x3F) + 0x20)
    return f"\n{body}{separator}{check}\r"


class Model(UartPart):
    SLICE_NS = 1_000_000_000

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.mode = str(part.get("mode", "historic"))
        self.baud = BAUDS[self.mode]
        self.amps = int(part.get("subscribed", 30))
        self.wh = self.param("index", "Wh", "12345 kWh")
        self.t_ns = 0

    def power(self, t_ns: int) -> float:
        return max(0.0, float(self.env.world.at("power", t_ns)))

    def frame_text(self, t_ns: int) -> str:
        if t_ns > self.t_ns:  # the mean power over the step
            mean = (self.power(self.t_ns) + self.power(t_ns)) / 2
            self.wh += mean * (t_ns - self.t_ns) / 3.6e12
            self.t_ns = t_ns
        watts = round(self.power(t_ns))
        amps = round(watts / VOLTS)
        if self.mode == "standard":
            groups = [
                ("ADSC", METER), ("VTIC", "02"), ("NGTF", "BASE".center(16)),
                ("EAST", f"{int(self.wh):09d}"), ("IRMS1", f"{amps:03d}"),
                ("URMS1", f"{VOLTS:03d}"), ("PREF", f"{self.amps // 5:02d}"),
                ("SINSTS", f"{watts:05d}"),
            ]  # fmt: skip
            lines = [_line(name, value, "\t") for name, value in groups]
        else:
            groups = [
                ("ADCO", METER), ("OPTARIF", "BASE"), ("ISOUSC", f"{self.amps:02d}"),
                ("BASE", f"{int(self.wh):09d}"), ("PTEC", "TH.."), ("IINST", f"{amps:03d}"),
                # The apparent power goes by steps of 10 VA
                ("IMAX", "090"), ("PAPP", f"{round(watts / 10) * 10:05d}"), ("HHPHC", "A"),
                ("MOTDETAT", "000000"),
            ]  # fmt: skip
            lines = [_line(name, value, " ") for name, value in groups]
        return "\x02" + "".join(lines) + "\x03"

    def device(self, t_ns: int) -> dict[str, Any]:
        # A frame starts when the one before is over
        return {"stream": self.frame_text(t_ns).encode().hex(), "period_ms": 2000}

    def state(self) -> dict[str, Any]:
        return {"power_w": round(self.power(self.t_ns)), "energy_wh": int(self.wh)}
