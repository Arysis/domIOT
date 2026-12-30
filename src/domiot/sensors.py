"""The run's I2C parts and the world they read (M8, ADR 0016).

The emulator answers the firmware from tables (the bridge's ``i2c_dev``, ADR 0011):
this module builds the parts' models, sends their tables at each pause for the time
the firmware will read them, and hands them the firmware's writes.
"""

from __future__ import annotations

import base64
import struct
import zlib
from pathlib import Path
from typing import Any

from . import adc, catalogue
from .parts import AnalogPart, Env, I2cPart, LogicPart, SpiPart, WirePart, model
from .timeline import active_high
from .world import World

# While the chip is awake, the run pauses this often to bring the tables up to date
SLICE_NS = 10 * 1_000_000_000


class SensorError(Exception):
    """A part or a world description the run cannot use."""


class Sensors:
    def __init__(self, project: dict, world: World, energy: Any = None):
        self.world = world
        electric = None
        if energy is not None:
            electric = lambda: (energy.voltage(), energy.battery_current())
        self.board = catalogue.board_of(project)
        env = Env(
            world, electric, energy.soc if energy is not None else None,
            adc.chip_name(project), self.board.supply,
        )  # fmt: skip
        types = catalogue.part_types()
        self.parts: list[I2cPart | WirePart | SpiPart | AnalogPart | LogicPart] = []
        for part in project.get("parts") or []:
            part_type = types.get(str(part.get("type")))
            if part_type is None or part_type.model is None:
                continue
            if not part_type.bus and not part_type.wire and not part_type.adc:
                continue
            try:
                self.parts.append(model(part_type.model)(part, env))
            except (ValueError, ImportError) as exc:
                raise SensorError(f"part {part.get('id')!r}: {exc}") from None
        self._wire(project)
        self.by_address = {(p.bus, p.address): p for p in self.parts if isinstance(p, I2cPart)}
        self.spi_parts = [p for p in self.parts if isinstance(p, SpiPart)]
        self.sent: dict[str, dict] = {}  # part id -> the fields last sent
        self.frames: dict[str, int] = {}  # display id -> its change count last shown

    def _wire(self, project: dict) -> None:
        """What is on the channels of the expanders (ADR 0029): a contact's level at rest, an
        analog part's voltage."""
        types = catalogue.part_types()
        by_id = {p.id: p for p in self.parts}
        for part in project.get("parts") or []:
            part_type = types.get(str(part.get("type")))
            name, channel = catalogue.feeds(part).get("pin", ("", ""))
            expander = by_id.get(name)
            if part_type is None or part_type.signal is None or not isinstance(expander, I2cPart):
                continue
            channel = channel or types[expander.type].channels[0]
            if part_type.signal == "analog":
                expander.read(channel, by_id[str(part["id"])].volts)  # type: ignore[union-attr]
            else:
                expander.read(channel, not active_high(part))

    def expanders(self) -> list[I2cPart]:
        """The I2C parts that feed others."""
        return [p for p in self.parts if isinstance(p, I2cPart) and p.feeds()]

    def __bool__(self) -> bool:
        return bool(self.parts)

    def text(self) -> str:
        name = self.board.pin_name

        def where(p: I2cPart | WirePart | SpiPart | AnalogPart | LogicPart) -> str:
            if isinstance(p, AnalogPart):
                if p.gpio < 0:
                    return "through {}.{}".format(*catalogue.feeds(p.part)["pin"]).rstrip(".")
                return f"ADC {name(p.gpio)}"
            if isinstance(p, WirePart):
                return name(p.gpio)
            if isinstance(p, LogicPart):
                return " ".join(name(gpio) for gpio in p.pins.values())
            if isinstance(p, SpiPart):
                return f"SPI, CS {name(p.pins['cs'])}"
            return f"0x{p.address:02x}"

        return ", ".join(f"{p.id} ({p.type} {where(p)})" for p in self.parts)

    def feed(self, machine: Any, t_ns: int) -> None:
        """Each part's table for the time the firmware reads it, when it changed."""
        for part in self.parts:
            logic = getattr(part, "logic", None)
            if logic is not None:  # the emulator plays it
                fields = logic(t_ns)
                if self.sent.get(part.id) != fields:
                    machine.logic_dev(**fields)
                    self.sent[part.id] = fields
                continue
            device = getattr(part, "device", None)
            if device is None:
                continue  # a SPI part that only listens
            if isinstance(part, AnalogPart) and part.gpio < 0:
                continue  # its ADS1115 reads it
            fields = device(t_ns)
            if self.sent.get(part.id) == fields:
                continue
            if isinstance(part, SpiPart):
                machine.spi_dev(**fields)
            elif isinstance(part, AnalogPart):
                for gpio, raw in fields.items():
                    machine.set_adc(gpio, raw)
            elif isinstance(part, WirePart):
                machine.wire_dev(gpio=part.gpio, **fields)
            elif isinstance(part, I2cPart):
                machine.i2c_dev(bus=part.bus, addr=part.address, report=True, **fields)
            self.sent[part.id] = fields

    @property
    def slice_ns(self) -> int:
        """How often the tables follow the world while the chip is awake: a clock wants
        every second."""
        return min(getattr(p, "SLICE_NS", SLICE_NS) for p in self.parts)

    def place(self, part_id: str, position: Any) -> None:
        """A hand moved a part (domiot.controls)."""
        for part in self.parts:
            if part.id == part_id:
                part.place(position)  # type: ignore[union-attr]

    def hold_card(self, part_id: str, uid: str) -> None:
        """A card on an RC522 reader (its UID in hex), or none ("")."""
        for part in self.spi_parts:
            if part.id == part_id:
                part.uid = uid  # type: ignore[attr-defined]

    def write(self, t_ns: int, bus: int, addr: int, data: bytes) -> I2cPart | None:
        """A write of the firmware; the part, when it is a display whose picture changed."""
        part = self.by_address.get((bus, addr))
        if part is None:
            return None
        part.write(t_ns, data)
        changes = getattr(part, "changes", None)
        if changes is not None and self.frames.get(part.id) != changes:
            self.frames[part.id] = changes
            return part
        return None

    def spi(self, t_ns: int, data: bytes, levels: dict[int, bool]) -> SpiPart | None:
        """A SPI transaction, for the part whose chip select is low; that part, when
        it is a display whose picture changed. levels: the output pins now."""
        for part in self.spi_parts:
            cs = part.pins.get("cs")
            if cs is not None and levels.get(cs, True):
                continue  # not selected
            part.write(t_ns, data, levels.get(part.pins.get("dc", -1), True))
            changes = getattr(part, "changes", None)
            if changes is not None and self.frames.get(part.id) != changes:
                self.frames[part.id] = changes
                return part
        return None

    def cards(self) -> list[Any]:
        """The readers whose memory card is a file of the run."""
        return [p for p in self.spi_parts if hasattr(p, "prepare")]

    def displays(self) -> dict[str, dict[str, Any]]:
        return {p.id: frame for p in self.parts if (frame := p.frame()) is not None}

    def readings(self, t_ns: int) -> dict[str, dict[str, float]]:
        return {p.id: values for p in self.parts if (values := p.readings(t_ns))}

    def save_displays(self, folder: Path) -> list[Path]:
        saved = []
        for name, frame in self.displays().items():
            if frame.get("format") == "text":  # a character LCD: its lines
                path = folder / f"display-{name}.txt"
                path.write_text("\n".join(frame["lines"]) + "\n", encoding="utf-8")
            elif frame.get("format") == "png":  # a colour screen: its picture as it is
                path = folder / f"display-{name}.png"
                path.write_bytes(base64.b64decode(frame["png"]))
            else:
                path = folder / f"display-{name}.png"
                path.write_bytes(png(frame))
            saved.append(path)
        return saved


def png(frame: dict[str, Any], scale: int = 4) -> bytes:
    """A display's picture as a PNG, light blue on black (an e-paper's: black on
    white), each pixel scale x scale."""
    width, height = frame["width"], frame["height"]
    bits = bytes.fromhex(frame["bits"])
    stride = (width + 7) // 8
    lit, dark = b"\x7f\xd4\xff", b"\x00\x00\x00"
    if frame.get("ink"):
        lit, dark = b"\x1a\x1a\x1a", b"\xf2\xf0\xe8"
    raw = bytearray()
    for y in range(height):
        row = bytearray(b"\x00")  # no filter
        for x in range(width):
            on = bits[y * stride + x // 8] >> (7 - x % 8) & 1
            row += (lit if on else dark) * scale
        raw += bytes(row) * scale

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width * scale, height * scale, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )
