"""What one pin switches or dims, on its own supply: a pump, a fan, a heater, a LED
strip, a siren, a lock, or the MOSFET or solid state relay in front of any of them.

The pin is a GPIO level or a PWM channel (its duty is the power). ``effect`` is what
the load does to the simulated world (domiot.world, ADR 0022): the sensors of the same
project feel it, so that a program that waters until the soil is wet can be tried whole."""

from __future__ import annotations

from typing import Any

from . import Env, OutputPart

# type -> (quantity, sign, seconds for the world to come back; None: at once)
EFFECTS: dict[str, tuple[str, int, float | None]] = {
    "water_pump": ("soil_moisture", 1, 12 * 3600),
    "solenoid_valve": ("soil_moisture", 1, 12 * 3600),
    "heater": ("temperature", 1, 1800),
    "fan": ("temperature", -1, 1800),
    "peltier": ("temperature", -1, 1800),
    "humidifier": ("humidity", 1, 1800),
    "led_strip": ("light", 1, None),
}
# What a person sees, powered then not, where it is not on and off
WORDS = {
    "electric_strike": ("unlocked", "locked"),
    "magnetic_lock": ("locked", "unlocked"),
}


def influence(part: OutputPart) -> Any | None:
    """The part's grip on the world, or None when it has none."""
    if part.type not in EFFECTS or part.env.world is None:
        return None
    quantity, sign, back_s = EFFECTS[part.type]
    unit = {"temperature": "degC", "light": "lx"}.get(quantity, "%")
    amount = part.param("effect", unit, DEFAULTS.get(part.type, f"0 {unit}"))
    if amount <= 0:
        return None
    return part.env.world.influence(quantity, sign * amount, back_s)


# As in data/parts.yaml
DEFAULTS = {
    "water_pump": "20 %",
    "heater": "1 °C",
    "fan": "0.3 °C",
    "peltier": "0.5 °C",
    "humidifier": "2 %",
}


class Model(OutputPart):
    RAIL = "none"  # its own supply: 5 V, 12 V or the mains

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.active_low = part.get("active", "high") == "low"
        self.duty = 0.0  # %
        self.on, self.off = WORDS.get(self.type, ("on", "off"))
        self.per_minute = (
            self.param("per_minute", "L", "40 mL") if self.type == "peristaltic_pump" else 0.0
        )
        self.volume, self.since = 0.0, 0  # L pumped until then
        self.influence = influence(self)

    def _drive(self, t_ns: int, duty: float) -> None:
        self.volume += self.per_minute * self.duty / 100 * (t_ns - self.since) / 60e9
        self.since = t_ns
        self.duty = duty
        if self.influence is not None:
            self.influence.drive(t_ns, duty / 100)

    def level(self, t_ns: int, role: str, high: bool) -> None:
        self._drive(t_ns, 100.0 if high != self.active_low else 0.0)

    def pwm(self, t_ns: int, role: str, duty: float, freq: float) -> None:
        self.hz = freq
        self._drive(t_ns, 100.0 - duty if self.active_low else duty)

    def feeds(self) -> dict[str, float]:
        return {"out": self.duty}  # a MOSFET, a solid state relay

    def state(self) -> dict[str, Any]:
        state: dict[str, Any] = {"level": round(self.duty, 1)}
        if self.per_minute:
            state["volume_ml"] = round(self.volume * 1000, 2)
        return state

    def text(self) -> str:
        shown = round(self.duty / 5) * 5  # to 5 %: what a person tells apart
        if self.duty > 0 and shown == 0:
            shown = 5
        if shown >= 100:
            return self.on
        if shown:
            return f"{shown} %"
        # A dose reads best once it is given
        return f"off, {self.volume * 1000:.1f} mL given" if self.volume else self.off
