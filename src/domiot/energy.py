"""The energy model of a run (milestone M3b): where the current goes, and the battery.

The bridge reports the chip's power states (CPU running or asleep, radio on or off,
ADR 0011); the scenario moves the pins and the weather; this module turns them into
currents and integrates them over simulated time:

- the board draws the current of its power state, from the ``power:`` section of its
  board file (ESP32-C3 datasheet values); a board whose own consumption was not
  measured on the bench is "not calibrated" (ADR 0003, docs/bench.md);
- a regulator (LDO) adds its quiescent current and passes the load current on; its
  output falls below 3.3 V when the cell is too low for its dropout;
- a switching converter (LM2596, MT3608) draws the power it gives, divided by its
  efficiency, and its quiescent current; a step-down one needs 1.2 V above its output;
- a voltage divider draws V / (r_top + r_bottom) for ever, and puts V * r_bottom /
  (r_top + r_bottom) on its pin, which the firmware reads through the bridge's ADC;
- a pull resistor draws current while its switch holds the pin against it;
- a solar panel gives its peak power times the irradiance on its plane (PVGIS hourly
  data, kept in the project, times the scenario's weather), through the charger;
- the Li-ion cell follows its charge (coulomb counting): open-circuit voltage from a
  typical 18650 curve, minus the internal resistance times the current.

Times are virtual nanoseconds from the scenario's start, like the run's log.
"""

from __future__ import annotations

import bisect
import csv
import math
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import adc, catalogue, units

S = 10**9
HOUR = 3600 * S

# Open-circuit voltage of a typical Li-ion 18650 cell against its state of charge (%),
# at rest and 25 °C (manufacturers' discharge curves at 0.2 C, rounded)
OCV = [
    (0, 3.00), (5, 3.30), (10, 3.45), (20, 3.55), (30, 3.62), (40, 3.68),
    (50, 3.74), (60, 3.81), (70, 3.89), (80, 3.97), (90, 4.07), (100, 4.20),
]  # fmt: skip

# The weather actions of a scenario, as a factor on the irradiance of the data
WEATHER = {"sunny": 1.0, "cloudy": 0.5, "overcast": 0.15}

# Regulators: quiescent current (A) and dropout (V), from their datasheets
REGULATORS = {
    "ldo_ht7333": (4e-6, 0.09),  # Holtek HT73xx, 4 uA, 90 mV at 40 mA
    "ldo_me6211": (40e-6, 0.10),  # Microne ME6211, 40 uA, 100 mV at 100 mA
    "ldo_ams1117": (5e-3, 1.10),  # AMS1117, 5 mA, 1.1 V
}
# Switching converters: quiescent current (A), efficiency, and how far above its output a
# step-down one needs its input (V; None for a step-up one)
CONVERTERS: dict[str, tuple[float, float, float | None]] = {
    "lm2596": (5e-3, 0.80, 1.2),  # 5 mA, 80 % at 3.3 V, 1.2 V of dropout
    "mt3608": (1.6e-3, 0.90, None),  # 1.6 mA at 1.2 MHz, about 90 %
}
# Chargers: efficiency from the panel to the cell
CHARGERS = {"cn3791": 0.85, "tp4056": 0.75}  # MPPT; linear (no MPPT)
# The 5 V rail of a battery board: a boost converter from the cell
BOOST_V, BOOST_EFF = 5.0, 0.9
RAIL_V = 3.3


class EnergyError(Exception):
    """The project's power layout cannot be modelled (yet)."""


def _interp(table: Sequence[tuple[float, float]], x: float) -> float:
    xs = [a for a, _ in table]
    i = bisect.bisect_right(xs, x)
    if i <= 0:
        return table[0][1]
    if i >= len(table):
        return table[-1][1]
    (x0, y0), (x1, y1) = table[i - 1], table[i]
    return y0 + (y1 - y0) * (x - x0) / (x1 - x0)


def _value(part: dict, name: str, unit: str) -> float | None:
    """A part's parameter in unit, its catalogue default when it is not given."""
    text = part.get(name)
    if text is None:
        spec = catalogue.part_types()[part["type"]].params.get(name, {})
        text = spec.get("default")
    return None if text is None else float(units.parse(str(text)).to(unit))


# --- Weather -----------------------------------------------------------------------

_PVGIS_ROW = re.compile(r"^(\d{8}):(\d{2})(\d{2}),")


@dataclass
class Weather:
    """Hourly irradiance on the panel's plane (W/m²), by (month, day, hour) in UTC."""

    irradiance: dict[tuple[int, int, int], float]
    source: str
    slope_deg: float | None = None
    azimuth_deg: float | None = None  # PVGIS: 0 = south

    def at(self, when: datetime) -> float:
        when = when.astimezone(UTC)
        key = (when.month, when.day, when.hour)
        if key not in self.irradiance and (when.month, when.day) == (2, 29):
            key = (2, 28, when.hour)
        return self.irradiance.get(key, 0.0)


def read_pvgis(path: Path) -> Weather:
    """PVGIS 'hourly data' CSV (seriescalc, outputformat=csv): G(i) by hour."""
    irradiance: dict[tuple[int, int, int], float] = {}
    slope = azimuth = None
    column = None
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            text = line.strip()
            if m := re.match(r"^Slope:\s*(-?[\d.]+)", text):
                slope = float(m.group(1))
            elif m := re.match(r"^Azimuth:\s*(-?[\d.]+)", text):
                azimuth = float(m.group(1))
            elif text.startswith("time,"):
                header = next(csv.reader([text]))
                column = header.index("G(i)") if "G(i)" in header else None
            elif column is not None and (m := _PVGIS_ROW.match(text)):
                row = next(csv.reader([text]))
                date = m.group(1)
                key = (int(date[4:6]), int(date[6:8]), int(m.group(2)))
                irradiance[key] = float(row[column])
    if not irradiance:
        raise EnergyError(f"{path}: no hourly G(i) data (a PVGIS seriescalc CSV is expected)")
    return Weather(irradiance, str(path), slope, azimuth)


# --- The model -------------------------------------------------------------------


@dataclass
class Sample:
    t_ns: int
    soc: float  # %
    voltage: float  # V, under the current of the step that ends here
    load_ma: float  # what the cell gives
    charge_ma: float  # what the charger puts in
    irradiance: float  # W/m² on the panel


@dataclass
class WakeEnergy:
    start_ns: int
    end_ns: int
    charge_mas: float  # at the board's 3.3 V rail, from wake-up to sleep
    phases: dict[str, float] = field(default_factory=dict)  # phase -> mA·s


@dataclass
class Model:
    capacity_mas: float
    charge_mas: float
    r_int: float
    board_power: dict[str, float]  # A, by state
    calibrated: bool
    regulator: tuple[float, float] | None  # (quiescent A, dropout V)
    dividers: list[tuple[str, int, float, float]]  # (id, gpio, r_top, r_bottom)
    pulls: dict[int, tuple[bool, float]]  # gpio -> (pulled high, ohm)
    panel_w: float
    charger_eff: float
    charge_limit_a: float
    weather: Weather | None
    start: datetime | None
    battery_id: str
    chip: str  # its analog inputs differ (domiot.adc)
    # A switching converter: (quiescent A, efficiency, dropout V or None, output V)
    converter: tuple[float, float, float | None, float] | None = None
    t_ns: int = 0
    cpu: str = "run"
    radio: str = "off"
    pins: dict[int, bool] = field(default_factory=dict)
    sky: float = 1.0  # the scenario's weather
    sky_changes: list[tuple[int, float]] = field(default_factory=list)  # (t, factor), sorted
    samples: list[Sample] = field(default_factory=list)
    wakes: list[WakeEnergy] = field(default_factory=list)
    _wake: WakeEnergy | None = None
    # What the parts the firmware drives draw now (M9): (3.3 V rail A, 5 V rail A)
    loads: Callable[[], tuple[float, float]] | None = None
    min_voltage: float = math.inf
    min_voltage_ns: int = 0

    # --- State --------------------------------------------------------------------
    def soc(self) -> float:
        return 100.0 * self.charge_mas / self.capacity_mas

    def ocv(self) -> float:
        return _interp(OCV, self.soc())

    def board_current(self) -> float:
        """What the board draws from its 3.3 V rail now (A)."""
        p = self.board_power
        if self.cpu == "sleep":
            chip = p["deep_sleep"]
        elif self.radio == "on":
            chip = p["wifi_rx"]
        else:
            chip = p["cpu_160mhz"]
        pulls = 0.0
        for gpio, (high, ohm) in self.pulls.items():
            level = self.pins.get(gpio, high)
            if level != high:  # the switch holds the pin against its pull
                pulls += RAIL_V / ohm
        rail_3v3 = self.loads()[0] if self.loads is not None else 0.0
        return chip + p["board_overhead"] + pulls + rail_3v3

    def battery_current(self) -> float:
        """What the cell gives (A): the regulator's input and the dividers."""
        load = self.board_current()
        if self.regulator is not None:
            load += self.regulator[0]
        v = self.ocv()
        if self.converter is not None:
            quiescent, efficiency, _, output = self.converter
            load = load * output / (max(v, 1.0) * efficiency) + quiescent
        load += sum(v / (top + bottom) for _, _, top, bottom in self.dividers)
        if self.loads is not None and (rail_5v := self.loads()[1]):
            load += rail_5v * BOOST_V / (v * BOOST_EFF)  # the 5 V boost from the cell
        return load

    def charge_current(self, irradiance: float) -> float:
        """What the charger puts into the cell (A)."""
        if self.panel_w <= 0 or self.soc() >= 100.0:
            return 0.0
        power = self.panel_w * irradiance / 1000.0 * self.sky * self.charger_eff
        return min(self.charge_limit_a, power / max(self.ocv(), 3.0))

    def irradiance(self, t_ns: int) -> float:
        if self.weather is None or self.start is None:
            return 0.0
        return self.weather.at(self.start + timedelta(microseconds=t_ns // 1000))

    def rail_voltage(self) -> float:
        dropout = self.regulator[1] if self.regulator is not None else 0.0
        if self.converter is not None:
            if self.converter[2] is None:
                return RAIL_V  # it steps up: the board's own regulator has enough
            dropout = self.converter[2]
        return min(RAIL_V, self.voltage() - dropout)

    def voltage(self, current: float | None = None) -> float:
        i = self.battery_current() if current is None else current
        return self.ocv() - i * self.r_int

    # --- Time ----------------------------------------------------------------------
    def advance(self, t_ns: int) -> None:
        """Integrate up to t_ns with the present state, hour by hour (the weather)."""
        if not self.samples:  # the start of the curve
            sun = self.irradiance(self.t_ns)
            load, charge = self.battery_current(), self.charge_current(sun)
            sample = Sample(self.t_ns, self.soc(), self.voltage(load - charge), load * 1e3,
                            charge * 1e3, sun * self.sky)  # fmt: skip
            self.samples.append(sample)
        while self.t_ns < t_ns:
            while self.sky_changes and self.sky_changes[0][0] <= self.t_ns:
                self.sky = self.sky_changes.pop(0)[1]
            hour_end = (self.t_ns // HOUR + 1) * HOUR
            end = min(t_ns, hour_end)
            if self.sky_changes:
                end = min(end, self.sky_changes[0][0])
            dt = (end - self.t_ns) / S
            sun = self.irradiance(self.t_ns)
            load = self.battery_current()
            charge = self.charge_current(sun)
            board = self.board_current()
            if self._wake is not None:
                self._wake.charge_mas += board * 1e3 * dt
                phase = "wake-up" if self.radio == "off" else "Wi-Fi and MQTT"
                self._wake.phases[phase] = self._wake.phases.get(phase, 0.0) + board * 1e3 * dt
            v = self.voltage(load - charge)
            if v < self.min_voltage:
                self.min_voltage, self.min_voltage_ns = v, self.t_ns
            self.charge_mas = max(
                0.0, min(self.capacity_mas, self.charge_mas + (charge - load) * 1e3 * dt)
            )
            self.t_ns = end
            if end == hour_end:
                self.samples.append(
                    Sample(end, self.soc(), v, load * 1e3, charge * 1e3, sun * self.sky)
                )

    def power(self, t_ns: int, cpu: str, radio: str) -> None:
        self.advance(t_ns)
        if cpu == "run" and self.cpu == "sleep":
            self._wake = WakeEnergy(t_ns, t_ns, 0.0)
        elif cpu == "sleep" and self._wake is not None:
            self._wake.end_ns = t_ns
            self.wakes.append(self._wake)
            self._wake = None
        self.cpu, self.radio = cpu, radio

    def pin(self, t_ns: int, gpio: int, level: bool) -> None:
        self.advance(t_ns)
        self.pins[gpio] = level

    def schedule_weather(self, actions: Iterable[tuple[int, str, int | None]]) -> None:
        """The scenario's weather: (time, sunny|cloudy|overcast, length or None); after
        its length the sky goes back to the data's own weather."""
        changes = []
        for t, action, length in actions:
            changes.append((t, WEATHER.get(action, 1.0)))
            if length:
                changes.append((t + length, 1.0))
        self.sky_changes = sorted(self.sky_changes + changes)

    def adc_inputs(self) -> list[tuple[int, int]]:
        """(GPIO, raw) of each divider now."""
        v = self.ocv()
        return [
            (gpio, adc.mv_to_raw(v * bottom / (top + bottom) * 1000, self.chip, gpio))
            for _, gpio, top, bottom in self.dividers
        ]

    def finish(self, t_ns: int) -> None:
        self.advance(t_ns)
        if not self.samples or self.samples[-1].t_ns != t_ns:
            sun = self.irradiance(t_ns)
            load, charge = self.battery_current(), self.charge_current(sun)
            sample = Sample(t_ns, self.soc(), self.voltage(load - charge), load * 1e3,
                            charge * 1e3, sun * self.sky)  # fmt: skip
            self.samples.append(sample)

    # --- Results ----------------------------------------------------------------------
    def quantity(self, part: str, name: str) -> list[tuple[int, float]] | None:
        """The (time, value) series of a part's quantity, None when the model has none."""
        if part != self.battery_id:
            return None
        if name == "voltage":  # the hourly curve, and its lowest point under load
            points = [(s.t_ns, s.voltage) for s in self.samples]
            if self.min_voltage < math.inf:
                points.append((self.min_voltage_ns, self.min_voltage))
            return sorted(points)
        if name == "soc":
            return [(s.t_ns, s.soc) for s in self.samples]
        if name == "current":
            return [(s.t_ns, s.load_ma - s.charge_ma) for s in self.samples]
        return None

    def write_csv(self, path: Path, label: Any) -> None:
        with path.open("w", encoding="utf-8", newline="") as f:
            out = csv.writer(f)
            out.writerow(["t_ns", "time", "soc_pct", "voltage_v", "load_ma", "charge_ma",
                          "irradiance_wm2"])  # fmt: skip
            for s in self.samples:
                out.writerow([s.t_ns, label(s.t_ns), f"{s.soc:.3f}", f"{s.voltage:.4f}",
                              f"{s.load_ma:.4f}", f"{s.charge_ma:.4f}",
                              f"{s.irradiance:.1f}"])  # fmt: skip


def _ports(project: dict) -> list[tuple[str, str]]:
    """The power links as (from part, to part or board.rail)."""
    return [(str(link["from"]), str(link["to"])) for link in project.get("power") or []]


def build(
    project: dict,
    folder: Path,
    scenario: dict,
    start: datetime | None,
) -> Model | None:
    """The energy model of the project, None when it has no battery to follow.
    Raise EnergyError for a power layout it does not model yet."""
    parts = {p["id"]: p for p in project.get("parts") or []}
    types = {pid: p.get("type") for pid, p in parts.items()}
    cells = [pid for pid, t in types.items() if t == "li_ion_18650"]
    if not cells:
        return None
    if len(cells) > 1:
        raise EnergyError("one Li-ion cell per project for now")
    cell = parts[cells[0]]
    board = catalogue.boards().get(str(project.get("board")))
    if board is None:
        raise EnergyError(f"no board file for {project.get('board')}")
    power = {}
    calibrated = True
    for state in ("deep_sleep", "cpu_160mhz", "wifi_rx", "board_overhead"):
        text = board.power.get(state)
        if text is None:
            power[state] = 0.0
            calibrated = False
        else:
            power[state] = float(units.parse(str(text)).to("A"))
    if not board.power.get("measured"):
        calibrated = False  # datasheet values: not measured on the bench
    links = _ports(project)
    regulator = converter = None
    dividers = []
    panel_w, charger_eff, limit = 0.0, 0.0, 0.0
    for src, dst in links:
        if src == cell["id"] and types.get(dst) in REGULATORS:
            regulator = REGULATORS[str(types[dst])]
        if src == cell["id"] and types.get(dst) in CONVERTERS:
            output = _value(parts[dst], "output", "V") or RAIL_V
            converter = (*CONVERTERS[str(types[dst])], output)
        if src == cell["id"] and types.get(dst) == "voltage_divider":
            d = parts[dst]
            dividers.append((dst, catalogue.pin_number(d["pin"]),
                             float(units.parse(d["r_top"]).to("ohm")),
                             float(units.parse(d["r_bottom"]).to("ohm"))))  # fmt: skip
        if dst == cell["id"] and types.get(src) in CHARGERS:
            charger_eff = CHARGERS[str(types[src])]
            limit = _value(parts[src], "charge_current", "A") or 0.0
            for psrc, pdst in links:
                if pdst == src and types.get(psrc) == "solar_panel":
                    panel_w += _value(parts[psrc], "power", "W") or 0.0
    pulls = {}
    for p in parts.values():
        if p.get("type") == "reed_switch" and p.get("pull_resistor"):
            gpio = catalogue.pin_number(p["pin"])
            pulls[gpio] = (p.get("pull") == "up", float(units.parse(p["pull_resistor"]).to("ohm")))
    weather = None
    if panel_w > 0 and scenario.get("weather") == "pvgis":
        path = weather_file(folder)
        if path is not None:
            weather = read_pvgis(path)
    capacity = (_value(cell, "capacity", "Ah") or 0.0) * 3600 * 1000
    soc = _value(cell, "soc_start", "%") or 100.0
    return Model(
        capacity_mas=capacity,
        charge_mas=capacity * soc / 100.0,
        r_int=_value(cell, "internal_resistance", "ohm") or 0.0,
        board_power=power,
        calibrated=calibrated,
        regulator=regulator,
        dividers=dividers,
        pulls=pulls,
        panel_w=panel_w,
        charger_eff=charger_eff,
        charge_limit_a=limit,
        weather=weather,
        start=start,
        battery_id=str(cell["id"]),
        converter=converter,
        chip=adc.chip_name(project),
    )


def weather_file(folder: Path) -> Path | None:
    """The project's PVGIS hourly data: weather/pvgis*.csv (tools/fetch_pvgis.py)."""
    found = sorted((folder / "weather").glob("pvgis*.csv"))
    return found[0] if found else None


def summary_lines(model: Model, label: Any) -> Iterable[str]:
    first, last = model.samples[0], model.samples[-1]
    yield (
        f"battery            {model.battery_id}: {first.soc:.1f} % -> {last.soc:.1f} %, "
        f"lowest {model.min_voltage:.3f} V at {label(model.min_voltage_ns)}"
    )
    if model.wakes:
        mean = sum(w.charge_mas for w in model.wakes) / len(model.wakes)
        phases: dict[str, float] = {}
        for w in model.wakes:
            for name, mas in w.phases.items():
                phases[name] = phases.get(name, 0.0) + mas / len(model.wakes)
        text = ", ".join(f"{name} {mas:.1f}" for name, mas in phases.items())
        yield f"energy per wake-up {mean:.1f} mA·s at 3.3 V ({text})"
    if not model.calibrated:
        yield (
            "                   not calibrated: datasheet currents, the board was not "
            "measured on the bench (docs/bench.md)"
        )
    if model.weather is None and model.panel_w > 0:
        yield "                   no weather data: the panel gives nothing (tools/fetch_pvgis.py)"
