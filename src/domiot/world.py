"""The simulated world the sensors read (M8): temperature, humidity, pressure, light.

A scenario describes each quantity under ``world:``, in one of three ways::

    world:
      temperature: {mean: 12 °C, swing: 4 °C, peak: "15:00"}   # a daily wave
      humidity: 65 %                                           # constant
      light: {points: {"06:00": 0 lx, "day 1 12:00": 20000 lx, "20:00": 0 lx}}

- a constant, a number with its unit;
- a daily wave: ``mean`` plus ``swing`` times a cosine whose top is at ``peak``
  (a time of day), so the value goes from mean - swing to mean + swing;
- points, joined by straight lines and held flat before the first and after the
  last; a point's time is a scenario time (``day 2 06:00``, ``06:00``, ``2h``).

Also (M16): soil_moisture (%), rain (% of the rain plate wet), co2 and gas (ppm).

Left out: 20 °C, 50 %, 1013.25 hPa, soil 40 %, no rain, 420 ppm of CO2, no gas, 1 m, nothing on
the scale, no water; the light follows the sun of the scenario's
weather file when there is one (irradiance x 110 lx per W/m², the daylight
efficacy), else 0 lx.

What the project itself changes (ADR 0022) comes on top: a pump wets the soil, a heater
warms the air (:class:`Influence`).

Values are in the base units: °C, %, Pa, lx, ppm, W, m, g, L/min.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from . import scenario as grammar
from . import units

QUANTITIES = {
    "temperature": "degC",
    "humidity": "%",
    "pressure": "Pa",
    "light": "lx",
    # M16: the soil's water (0 % dry, 100 % in water), the rain on a rain plate (0 %
    # dry, 100 % streaming), the air's CO2 and a combustible gas (smoke, LPG)
    "soil_moisture": "%",
    "rain": "%",
    "co2": "ppm",
    "gas": "ppm",
    # M17: the power a mains load draws (a PZEM meter reads it)
    "power": "W",
    # What a distance sensor looks at: the level in a tank, a car in a garage
    "distance": "m",
    # What is on a scale, and the water that runs in a pipe
    "weight": "g",
    "flow": "L/min",
}
DEFAULTS = {
    "temperature": 20.0,
    "humidity": 50.0,
    "pressure": 101325.0,
    "light": 0.0,
    "soil_moisture": 40.0,
    "rain": 0.0,
    "co2": 420.0,
    "gas": 0.0,
    "power": 0.0,
    "distance": 1.0,
    "weight": 0.0,
    "flow": 0.0,
}
# What set() takes, where it is not just 0 or more
LIMITS = {
    "temperature": (-273.15, 1000.0),
    "humidity": (0.0, 100.0),
    "soil_moisture": (0.0, 100.0),
    "rain": (0.0, 100.0),
}
LUX_PER_W_M2 = 110.0  # daylight's luminous efficacy, about 100 to 120 lm/W


class WorldError(ValueError):
    """A world description that does not follow the grammar."""


@dataclass(frozen=True)
class _Wave:
    mean: float
    swing: float
    peak_tod_ns: int

    def at(self, tod_ns: int) -> float:
        phase = 2 * math.pi * (tod_ns - self.peak_tod_ns) / grammar.DAY
        return self.mean + self.swing * math.cos(phase)


@dataclass(frozen=True)
class _Points:
    times: tuple[int, ...]
    values: tuple[float, ...]

    def at(self, t_ns: int) -> float:
        i = bisect.bisect_right(self.times, t_ns)
        if i == 0:
            return self.values[0]
        if i == len(self.times):
            return self.values[-1]
        t0, t1 = self.times[i - 1], self.times[i]
        v0, v1 = self.values[i - 1], self.values[i]
        return v0 + (v1 - v0) * (t_ns - t0) / (t1 - t0)


def _value(name: str, text: object, where: str) -> float:
    unit = QUANTITIES[name]
    try:
        quantity = units.parse(str(text))
        return float(quantity.to(unit))
    except units.UnitError as exc:
        example = units.example(unit).replace("degC", "°C")
        raise WorldError(f"{where}: {exc} (for example {example})") from None


def _tod(text: object, where: str) -> int:
    try:
        at = grammar.parse_at(str(text)) if text is not None else None
    except grammar.GrammarError:
        at = None
    if at is None or not at.clock or at.offset_ns >= grammar.DAY:
        raise WorldError(f'{where}: a time of day like "15:00", not {text!r}')
    return at.offset_ns


class Influence:
    """What a part does to a quantity while it runs: ``per_minute`` at full power, and
    the world comes back to the scenario's value with the time constant ``back_s``. With
    ``back_s`` None the effect is there at once and only while it runs (a light)."""

    def __init__(self, world: World, name: str, per_minute: float, back_s: float | None):
        self.world, self.name = world, name
        self.per_minute, self.back_s = per_minute, back_s
        # From when, what it had changed by then, and the power (0 to 1) since
        self.steps: list[tuple[int, float, float]] = [(0, 0.0, 0.0)]

    def at(self, t_ns: int) -> float:
        i = max(0, bisect.bisect_right(self.steps, t_ns, key=lambda s: s[0]) - 1)
        since, before, power = self.steps[i]
        if self.back_s is None:
            return self.per_minute * power
        end = self.per_minute / 60 * power * self.back_s
        gone = math.exp(-max(0, t_ns - since) / 1e9 / self.back_s)
        return end + (before - end) * gone

    def drive(self, t_ns: int, power: float) -> None:
        """The power changed at t."""
        # A soil under water does not get wetter: what is beyond the limit is lost
        low, high = LIMITS.get(self.name, (0.0, math.inf))
        base = self.world.without_parts(self.name, t_ns)
        self.steps.append((t_ns, max(low - base, min(high - base, self.at(t_ns))), power))

    def forget(self, t_ns: int) -> None:
        self.steps.append((t_ns, 0.0, self.steps[-1][2]))


class World:
    """The world's quantities over the scenario's time (ns from its start)."""

    def __init__(
        self,
        spec: dict | None,
        start: datetime | None = None,
        sun: Callable[[int], float] | None = None,
    ):
        self.start_tod_ns = 0
        self.start = start
        if start is not None:
            self.start_tod_ns = ((start.hour * 60 + start.minute) * 60 + start.second) * grammar.S
        self.sun = sun
        self.given: dict[str, object] = {}
        # What a person set during the run: (from when, the value; None: the scenario's)
        self.by_hand: dict[str, list[tuple[int, float | None]]] = {}
        self.influences: list[Influence] = []
        spec = spec or {}
        if not isinstance(spec, dict):
            raise WorldError("world: a mapping of quantities, like temperature: 20 °C")
        for name, value in spec.items():
            if name not in QUANTITIES:
                raise WorldError(
                    f"world: unknown quantity {name!r} (known: {', '.join(QUANTITIES)})"
                )
            self.given[name] = self._read(name, value)

    def _read(self, name: str, value: object) -> object:
        where = f"world.{name}"
        if isinstance(value, dict) and "points" in value:
            points = value["points"]
            if not isinstance(points, dict) or not points:
                raise WorldError(f"{where}.points: a mapping of times to values")
            pairs = []
            for when, v in points.items():
                try:
                    at = grammar.parse_at(str(when))
                except grammar.GrammarError as exc:
                    raise WorldError(f"{where}.points: {exc}") from None
                pairs.append((at.from_start(self.start_tod_ns), _value(name, v, where)))
            pairs.sort()
            return _Points(tuple(t for t, _ in pairs), tuple(v for _, v in pairs))
        if isinstance(value, dict):
            unknown = set(value) - {"mean", "swing", "peak"}
            if unknown or "mean" not in value:
                raise WorldError(f"{where}: a value, {{mean, swing, peak}} or {{points: ...}}")
            swing = _value(name, value.get("swing", f"0 {QUANTITIES[name]}"), where)
            return _Wave(
                _value(name, value["mean"], where),
                swing,
                _tod(value.get("peak", "15:00"), f"{where}.peak"),
            )
        return _value(name, value, where)

    def influence(self, name: str, per_minute: float, back_s: float | None) -> Influence:
        """A part of the project that will change the quantity."""
        self.influences.append(Influence(self, name, per_minute, back_s))
        return self.influences[-1]

    def at(self, name: str, t_ns: int) -> float:
        """A quantity at a time of the scenario, in its base unit, with what the project's
        parts did to it."""
        value = self.without_parts(name, t_ns)
        own = [i for i in self.influences if i.name == name]
        if not own:
            return value
        low, high = LIMITS.get(name, (0.0, math.inf))
        return max(low, min(high, value + sum(i.at(t_ns) for i in own)))

    def without_parts(self, name: str, t_ns: int) -> float:
        """The scenario's value, or a person's."""
        for since, value in reversed(self.by_hand.get(name, [])):
            if since <= t_ns:
                if value is not None:
                    return value
                break
        given = self.given.get(name)
        if given is None:
            if name == "light" and self.sun is not None:
                return max(0.0, self.sun(t_ns)) * LUX_PER_W_M2
            return DEFAULTS[name]
        if isinstance(given, _Wave):
            return given.at((t_ns + self.start_tod_ns) % grammar.DAY)
        if isinstance(given, _Points):
            return given.at(t_ns)
        return float(given)  # type: ignore[arg-type]

    def set(self, name: str, value: float | None, t_ns: int) -> None:
        """From t_ns on, the quantity stays at this value (in its base unit) whatever the
        scenario says; None gives it back to the scenario."""
        if name not in QUANTITIES:
            raise WorldError(f"unknown quantity {name!r} (known: {', '.join(QUANTITIES)})")
        if value is not None:
            low, high = LIMITS.get(name, (0.0, math.inf))
            if not math.isfinite(value) or not low <= value <= high:
                raise WorldError(f"{name}: {value:g} {QUANTITIES[name]} is out of range")
        self.by_hand.setdefault(name, []).append((t_ns, value))
        for influence in self.influences:
            if influence.name == name and influence.back_s is not None:
                influence.forget(t_ns)  # it is this value now, whatever was done before

    def is_set(self, name: str) -> bool:
        """A person's value holds now, not the scenario's."""
        values = self.by_hand.get(name)
        return values is not None and values[-1][1] is not None

    def all_at(self, t_ns: int) -> dict[str, float]:
        return {name: self.at(name, t_ns) for name in QUANTITIES}
