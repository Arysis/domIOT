"""A two-axis joystick module (KY-023): two potentiometers, at half their travel when it is
let go. Left and up are the high voltages. Its button is on a pin (domiot.controls)."""

from __future__ import annotations

from ..adc import mv_to_raw
from . import AnalogPart, Env


class Model(AnalogPart):
    def __init__(self, part: dict, env: Env):
        pins = part["pins"]
        super().__init__({**part, "pin": pins["x"]}, env)
        self.y_gpio = int(str(pins["y"]).removeprefix("GPIO"))
        self.x, self.y = 50.0, 50.0

    def place(self, position: tuple[float, float]) -> None:
        self.x, self.y = position

    def volts(self, t_ns: int) -> float:
        return 3.3 * self.x / 100

    def device(self, t_ns: int) -> dict[int, int]:
        y = mv_to_raw(33 * self.y, self.env.chip, self.y_gpio)
        return {**super().device(t_ns), self.y_gpio: y}

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"x": self.x, "y": self.y}
