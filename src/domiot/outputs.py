"""The run's output parts (M9): what the firmware drives on its pins.

The bridge tells each GPIO level the firmware sets (``pin``), each change of a
LEDC channel (``pwm``: duty %, frequency, the GPIOs it is routed to) and each RMT
transmission (``rmt``: the channel's RAM words). This module hands them to the
parts on those GPIOs, keeps what each one draws from its rail for the energy
model and says when one changes in a way a person sees or hears.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import catalogue, wiring
from .parts import Env, OutputPart, UartPart, model


class OutputError(Exception):
    """A part the run cannot model."""


def rmt_symbols(words: bytes) -> list[tuple[int, int, int, int]]:
    """(level0, ticks0, level1, ticks1) per 32-bit RMT RAM word, little-endian."""
    symbols = []
    for i in range(0, len(words) - 3, 4):
        w = int.from_bytes(words[i : i + 4], "little")
        symbols.append(((w >> 15) & 1, w & 0x7FFF, (w >> 31) & 1, (w >> 16) & 0x7FFF))
    return symbols


def _gpios(mask: int) -> list[int]:
    return [g for g in range(mask.bit_length()) if mask >> g & 1]


class Outputs:
    def __init__(self, project: dict, env: Env):
        types = catalogue.part_types()
        by_id = {str(p.get("id")): p for p in project.get("parts") or []}
        self.board = catalogue.board_of(project)
        self.parts: list[OutputPart] = []
        for part in project.get("parts") or []:
            part_type = types.get(str(part.get("type")))
            if (
                part_type is None
                or part_type.model is None
                or part_type.bus
                or part_type.wire
                or part_type.adc
            ):
                continue
            if catalogue.feeds(part):
                part = self._behind(part, by_id)
            try:
                self.parts.append(model(part_type.model)(part, env))  # type: ignore[arg-type]
            except (ValueError, ImportError) as exc:
                raise OutputError(f"part {part.get('id')!r}: {exc}") from None
        self.by_gpio: dict[int, list[tuple[OutputPart, str]]] = {}
        for p in self.parts:
            for gpio, role in p.pins().items():
                self.by_gpio.setdefault(gpio, []).append((p, role))
        # (a switch's id, its output) -> the loads on it (ADR 0023)
        self.loads: dict[tuple[str, str], list[tuple[OutputPart, str]]] = {}
        for p in self.parts:
            for role, (name, output) in catalogue.feeds(p.part).items():
                switch = types.get(str(by_id.get(name, {}).get("type")))
                if switch is not None and switch.outputs:
                    output = output or switch.outputs[0]
                    self.loads.setdefault((name, output), []).append((p, role))
        self.given: dict[tuple[str, str], tuple[float, float]] = {}  # what each last gave
        self._feed_loads(0, self.parts)  # what a relay at rest feeds (nc)
        self.shown = {p.id: p.text() for p in self.parts}
        # The UART parts that the board cannot talk to, too fast for its SoftwareSerial
        self.deaf = {
            p.id
            for p in self.parts
            if isinstance(p, UartPart) and not wiring.heard(p.part, self.board)
        }
        self.sent: dict[str, dict[str, Any]] = {}  # UART device -> the tables last sent

    def __bool__(self) -> bool:
        return bool(self.parts)

    @staticmethod
    def _behind(part: dict, by_id: dict[str, dict]) -> dict:
        """The part as its feeder makes it: a relay or a transistor gives it its supply or
        not, so no level is turned around; a shift register gives it a level, as a GPIO
        would (ADR 0029). A resistor in front of a LED is its series resistor."""
        types = catalogue.part_types()
        part = dict(part)
        name = next(iter(catalogue.feeds(part).values()))[0]
        seen = set()
        while name in by_id and name not in seen:
            seen.add(name)
            feeder = by_id[name]
            kind = types.get(str(feeder.get("type")))
            if kind is None:
                break
            if kind.name != "resistor":
                if not kind.logic:
                    part["active"] = "high"
                break
            if "resistor" in types[str(part["type"])].params and "value" in feeder:
                part.setdefault("resistor", feeder["value"])
            behind = catalogue.feeds(feeder)
            name = behind["pin"][0] if "pin" in behind else ""
        return part

    def text(self) -> str:
        name = self.board.pin_name

        def where(p: OutputPart) -> str:
            pins = p.pins()
            if len(pins) == 1:
                return name(next(iter(pins)))
            through = catalogue.feeds(p.part)
            texts = [f"{role} {name(g)}" for g, role in pins.items()]
            texts += [
                f"{'' if role == 'pin' else role + ' '}through {switch}{output and '.' + output}"
                for role, (switch, output) in through.items()
            ]
            return ", ".join(texts)

        return ", ".join(f"{p.id} ({p.type} {where(p)})" for p in self.parts)

    def _changed(self, parts: list[OutputPart]) -> list[OutputPart]:
        changed = []
        for p in dict.fromkeys(parts):
            text = p.text()
            if text != self.shown.get(p.id):
                self.shown[p.id] = text
                changed.append(p)
        return changed

    def _feed_loads(self, t_ns: int, switches: list[OutputPart]) -> list[OutputPart]:
        """The loads behind these switches get what they give now, and what those loads
        feed in their turn; those loads."""
        fed: list[OutputPart] = []
        ahead = list(dict.fromkeys(switches)) if self.loads else []
        while ahead and len(fed) < 1000:  # domiot check refuses a loop
            switch = ahead.pop(0)
            hit = self._give(t_ns, switch.id, switch.feeds(), switch.feed_hz)
            fed += hit
            ahead += dict.fromkeys(hit)
        return fed

    def _give(self, t_ns: int, switch: str, feeds: dict[str, float], hz: float) -> list[OutputPart]:
        """The loads of a switch whose output changed."""
        fed = []
        for output, duty in feeds.items():
            key = (switch, output)
            if key not in self.loads or self.given.get(key) == (duty, hz):
                continue
            self.given[key] = (duty, hz)
            for p, role in self.loads[key]:
                if 0 < duty < 100:
                    p.pwm(t_ns, role, duty, hz)
                else:
                    p.level(t_ns, role, duty >= 100)
                fed.append(p)
        return fed

    def drive(self, t_ns: int, switch: str, feeds: dict[str, float], hz: float) -> list[OutputPart]:
        """What an I2C expander gives its outputs now (ADR 0029)."""
        hit = self._give(t_ns, switch, feeds, hz)
        return self._changed(hit + self._feed_loads(t_ns, hit))

    def pin(self, t_ns: int, gpio: int, high: bool) -> list[OutputPart]:
        """A GPIO level; the parts whose state a person would see change."""
        hit = []
        for p, role in self.by_gpio.get(gpio, ()):
            p.level(t_ns, role, high)
            hit.append(p)
        return self._changed(hit + self._feed_loads(t_ns, hit))

    def pwm(self, t_ns: int, mask: int, duty: float, freq: float) -> list[OutputPart]:
        # Fully on, Arduino's analogWrite(pin, 255) sets one step past the timer's maximum
        duty = min(duty, 100.0)
        hit = []
        for gpio in _gpios(mask):
            for p, role in self.by_gpio.get(gpio, ()):
                p.pwm(t_ns, role, duty, freq)
                hit.append(p)
        return self._changed(hit + self._feed_loads(t_ns, hit))

    def rmt(self, t_ns: int, mask: int, words: bytes, tick_ns: float) -> list[OutputPart]:
        symbols = rmt_symbols(words)
        hit = []
        for gpio in _gpios(mask):
            for p, role in self.by_gpio.get(gpio, ()):
                p.rmt(t_ns, role, symbols, tick_ns)
                hit.append(p)
        return self._changed(hit)

    def place(self, part_id: str, position: Any) -> None:
        """A hand, or a person in front of it, changed what a part sees (domiot.controls)."""
        for p in self.parts:
            if p.id == part_id:
                p.place(position)  # type: ignore[attr-defined]

    @property
    def slice_ns(self) -> int | None:
        """How often a part that moves by itself wants a pause; None: no such part."""
        return min((p.SLICE_NS for p in self.parts if p.SLICE_NS), default=None)

    def tick(self, t_ns: int) -> list[OutputPart]:
        """A pause: the parts that moved since, when a person would see it."""
        moving = [p for p in self.parts if p.SLICE_NS]
        for p in moving:
            p.tick(t_ns)
        return self._changed(moving)

    def inputs(self, t_ns: int) -> dict[int, bool]:
        """The levels the parts put on input pins, for the time the firmware reads them."""
        return {gpio: level for p in self.parts for gpio, level in p.inputs(t_ns).items()}

    def told(self, msg: dict[str, Any]) -> list[OutputPart]:
        """What the emulator says of a part that it plays: the one on these pins."""
        hit = [
            p for p in self.parts
            if hasattr(p, "told") and all(msg.get(k) == v for k, v in p.logic(0).items())  # type: ignore[attr-defined]
        ]  # fmt: skip
        for p in hit:
            p.told(msg)
        return self._changed(hit)

    def uart(self, t_ns: int, uart: int, data: bytes) -> list[OutputPart]:
        """Bytes the firmware sent on a raw UART (M10): the terminals on it (a Minitel)."""
        hit = [p for p in self.terminals() if p.uart == uart and p.receive(t_ns, data)]
        return self._changed(hit)

    def i2s(
        self, t_ns: int, port: int, rate: int, bits: int, channels: int, data: bytes
    ) -> list[OutputPart]:
        """Audio the firmware played on an I2S port (M11): the speakers on it."""
        hit = [
            p for p in self.speakers() if p.port == port and p.i2s(t_ns, rate, bits, channels, data)
        ]
        return self._changed(hit)

    def speakers(self) -> list[Any]:
        return [p for p in self.parts if hasattr(p, "i2s") and hasattr(p, "save")]

    def save_sounds(self, folder: Path) -> list[Path]:
        saved = [p.save(folder) for p in self.speakers()]
        return [path for path in saved if path is not None]

    def terminals(self) -> list[Any]:
        """The parts on a UART, which take bytes and send keys (the Minitel)."""
        spoken = [p for p in self.parts if hasattr(p, "receive") and hasattr(p, "uart")]
        return [p for p in spoken if p.id not in self.deaf]

    def raw_uarts(self) -> list[int]:
        return sorted({p.uart for p in self.terminals()})

    def displays(self) -> dict[str, dict[str, Any]]:
        frames = {p.id: p.frame() for p in self.terminals()}
        return {pid: frame for pid, frame in frames.items() if frame is not None}

    def feed(self, machine: Any, t_ns: int) -> None:
        """The UART devices' tables for the time the firmware talks to them (M17),
        when they changed, and the displays the emulator listens for."""
        for shown in self.parts:
            logic = getattr(shown, "logic", None)
            if logic is not None and shown.id not in self.sent:
                self.sent[shown.id] = logic(t_ns)
                machine.logic_dev(**self.sent[shown.id])
        for p in self.terminals():
            device = getattr(p, "device", None)
            fields = device(t_ns) if device else None
            if fields is None or self.sent.get(p.id) == fields:
                continue
            machine.uart_dev(uart=p.uart, **fields)
            self.sent[p.id] = fields

    def save_displays(self, folder: Path) -> list[Path]:
        saved = []
        for p in self.terminals():
            path = folder / f"display-{p.id}.txt"
            path.write_text(p.screen(), encoding="utf-8")
            saved.append(path)
        return saved

    def currents(self) -> tuple[float, float]:
        """What the parts draw now from the 3.3 V and the 5 V rails (A)."""
        rails = {"3v3": 0.0, "5v": 0.0}
        for p in self.parts:
            rails[p.rail if p.rail in rails else "3v3"] += p.current()
        return rails["3v3"], rails["5v"]

    def states(self) -> dict[str, dict[str, Any]]:
        return {
            p.id: {"type": p.type, "shows": p.text(), **p.state(),
                   "current_a": round(p.current(), 6)}
            for p in self.parts
        }  # fmt: skip
