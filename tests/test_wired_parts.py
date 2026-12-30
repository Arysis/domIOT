"""ADR 0029: what stands between a pin and a part (resistors, transistors, shift registers,
expanders), and the parts that came with them."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from domiot import catalogue, energy, guides, wiring
from domiot.outputs import Outputs
from domiot.parts import Env, model
from domiot.project import check_project
from domiot.sensors import Sensors
from domiot.world import World

MS, S = 10**6, 10**9
HEAD = "format: 1\nname: x\nboard: {board}\nfirmware: {{platformio: fw}}\nbuses:\n  i2c0: {{type: i2c, sda: {sda}, scl: {scl}}}\n"


def _outputs(*parts: dict[str, Any], board: str = "esp32-c3-devkitm-1") -> Outputs:
    return Outputs({"board": board, "parts": list(parts)}, Env(World(None)))


def _part(name: str, world: dict | None = None, **fields: Any) -> Any:
    kind = catalogue.part_types()[name].model
    assert kind is not None
    return model(kind)({"id": "p", "type": name, **fields}, Env(World(world)))


def _errors(tmp_path: Path, parts: str, board: str = "esp32-c3-devkitm-1") -> list[str]:
    sda, scl = ("A4", "A5") if board.startswith("arduino") else ("GPIO6", "GPIO7")
    text = HEAD.format(board=board, sda=sda, scl=scl) + f"parts:\n{parts}"
    (tmp_path / "fw").mkdir(exist_ok=True)
    (tmp_path / "fw/platformio.ini").write_text("[env:x]\n")
    (tmp_path / "domiot.yaml").write_text(text, encoding="utf-8")
    return [i.message for i in check_project(tmp_path).issues]


def _shift(outputs: Outputs, value: int, data: int = 4, clock: int = 5, latch: int = 6) -> None:
    """shiftOut(..., MSBFIRST, value), the latch low meanwhile."""
    outputs.pin(0, latch, False)
    for bit in range(7, -1, -1):
        outputs.pin(0, data, bool(value >> bit & 1))
        outputs.pin(0, clock, True)
        outputs.pin(0, clock, False)
    outputs.pin(0, latch, True)


REGISTER = {
    "id": "reg",
    "type": "shift_register",
    "pins": {"data": "GPIO4", "clock": "GPIO5", "latch": "GPIO6"},
}


def test_a_shift_register_gives_its_levels_to_what_is_behind() -> None:
    outputs = _outputs(
        REGISTER,
        {"id": "vert", "type": "led", "through": "reg.q3"},
        {"id": "bas", "type": "led", "active": "low", "through": "reg.q4"},
    )
    shows = lambda: {p.id: p.text() for p in outputs.parts}
    _shift(outputs, 0b1000)
    assert shows() == {"reg": "q3 on", "vert": "on", "bas": "on"}  # a level, as a GPIO's
    _shift(outputs, 0b10000)
    assert shows() == {"reg": "q4 on", "vert": "off", "bas": "off"}


def test_two_shift_registers_in_a_chain() -> None:
    second = {
        "id": "suite",
        "type": "shift_register",
        "pins": {"clock": "GPIO5", "latch": "GPIO6"},
        "through": {"data": "reg.q7s"},
    }
    outputs = _outputs(REGISTER, second)
    outputs.pin(0, 6, False)
    for bit in range(15, -1, -1):
        outputs.pin(0, 4, bool(0x8001 >> bit & 1))
        outputs.pin(0, 5, True)
        outputs.pin(0, 5, False)
    outputs.pin(0, 6, True)
    assert [p.text() for p in outputs.parts] == ["q0 on", "q7 on"]


def test_a_resistor_passes_the_level_on_and_sets_the_leds_current() -> None:
    outputs = _outputs(
        {"id": "r", "type": "resistor", "pin": "GPIO4", "value": "1 kohm"},
        {"id": "led", "type": "led", "color": "red", "active": "low", "through": "r"},
    )
    led = outputs.parts[1]
    outputs.pin(0, 4, True)
    assert led.text() == "off"
    outputs.pin(0, 4, False)
    assert led.text() == "on" and led.current() == pytest.approx((3.3 - 2.0) / 1000, rel=0.2)


@pytest.mark.parametrize(("kind", "level"), [("npn", True), ("nmos", True), ("pnp", False)])
def test_a_transistor_feeds_its_load(kind: str, level: bool) -> None:
    outputs = _outputs(
        {"id": "t", "type": "transistor", "pin": "GPIO4", "kind": kind},
        {"id": "pompe", "type": "water_pump", "through": "t"},
    )
    outputs.pin(0, 4, not level)
    assert outputs.parts[1].text().startswith("off")
    outputs.pin(S, 4, level)
    assert outputs.parts[1].text() == "on"


def test_a_display_of_several_digits_is_read_as_the_eye_does() -> None:
    segments = {role: f"GPIO{n}" for n, role in enumerate("abcdefg")}
    pins = {**segments, "d1": "GPIO7", "d2": "GPIO10"}
    outputs = _outputs({"id": "heure", "type": "seven_segment", "pins": pins})
    shapes, digits, t = (0x5B, 0x07), (7, 10), 0  # "27"
    for turn in range(40):
        t += 4 * MS
        other, now = digits[1 - turn % 2], digits[turn % 2]
        outputs.pin(t, other, True)
        for n in range(7):
            outputs.pin(t, n, bool(shapes[turn % 2] >> n & 1))
        outputs.pin(t, now, False)
    outputs.tick(t + MS)
    assert outputs.parts[0].text() == "27"
    outputs.pin(t + 2 * MS, 7, True)
    outputs.pin(t + 2 * MS, 10, True)
    outputs.tick(t + S)
    assert outputs.parts[0].text() == "off"


def test_a_clock_or_a_multiplexed_digit_is_no_pwm() -> None:
    digits = {"id": "h", "type": "seven_segment", "pins": {"a": "D2"}, "through": {"d1": "t"}}
    project = {
        "board": "arduino-uno",
        "parts": [
            {**REGISTER, "pins": {"data": "D3", "clock": "D5", "latch": "D6", "oe": "D9"}},
            digits,
            {"id": "t", "type": "transistor", "pin": "D4"},
            {"id": "led", "type": "led", "pin": "D10"},
        ],
    }
    assert wiring.wiring(project)["pulse_pins"] == [9, 10]


def test_an_arduino_uno_does_not_hear_a_part_that_talks_too_fast(tmp_path: Path) -> None:
    radar = "  - {id: r, type: ld2410, pins: {rx: D2, tx: D3}}\n"
    assert any("talks too fast" in m for m in _errors(tmp_path, radar, "arduino-uno"))
    part = {"id": "r", "type": "ld2410", "pins": {"rx": "D2", "tx": "D3"}}
    assert _outputs(part, board="arduino-uno").terminals() == []
    assert len(_outputs(part).terminals()) == 1


# --- The expanders ------------------------------------------------------------------------


def _sensors(*parts: dict[str, Any]) -> Sensors:
    buses = {"i2c0": {"type": "i2c", "sda": "GPIO6", "scl": "GPIO7"}}
    project = {"board": "esp32-c3-devkitm-1", "buses": buses, "parts": list(parts)}
    return Sensors(project, World(None))


def test_an_mcp23017_drives_and_reads() -> None:
    mcp = {"id": "ext", "type": "mcp23017", "bus": "i2c0"}
    button = {"id": "b", "type": "push_button", "pull": "up", "through": "ext.b0"}
    sensors = _sensors(mcp, button)
    part: Any = sensors.parts[0]
    part.write(0, bytes([0x00, 0xFE]))  # IODIRA: A0 is an output
    part.write(0, bytes([0x14, 0x01]))  # OLATA
    assert part.feeds() == {"a0": 100}
    before = part.device(0)
    sensors.place("ext", ("b0", False))  # pressed
    assert part.device(0) != before


def test_a_pca9685_moves_a_servo() -> None:
    pca = _part("pca9685", bus="i2c0")
    pca.write(0, bytes([0xFE, 121]))  # 50 Hz
    pca.write(0, bytes([0x00, 0x20]))  # awake, registers one after the other
    pca.write(0, bytes([0x06, 0, 0, *(307).to_bytes(2, "little")]))  # 1.5 ms
    outputs = _outputs({"id": "bras", "type": "servo", "through": "pca.ch0"},
                       {"id": "pca", "type": "pca9685", "bus": "i2c0"})  # fmt: skip
    outputs.drive(0, "pca", pca.feeds(), pca.feed_hz)
    assert outputs.parts[0].text() == "90 deg"


def test_the_check_says_what_an_expander_cannot_do(tmp_path: Path) -> None:
    ext = "  - {id: ext, type: mcp23017, bus: i2c0}\n"
    good = ext + "  - {id: b, type: push_button, pull: up, through: ext.a0}\n"
    assert _errors(tmp_path, good) == []
    for line, message in (
        ("{id: p, type: potentiometer, through: ext.a0}", "cannot read it: use an ADS1115"),
        ("{id: b, type: push_button, pull: up, through: ext.z9}", "has no input 'z9'"),
        ("{id: b, type: push_button, pull: down, through: ext.a0}", "no pull-down resistor"),
        ("{id: b, type: push_button, pull: up, wake: true, through: ext.a0}", "cannot wake"),
        ("{id: b, type: push_button, pull: up}", "nothing reads it"),
        ("{id: r, type: resistor, through: r}", "feeds itself"),
        ("{id: f, type: fingerprint, pins: {rx: GPIO4, tx: GPIO5}, fingers: {a: 400}}",
         "its number in the reader"),
    ):  # fmt: skip
        assert any(message in m for m in _errors(tmp_path, f"{ext}  - {line}\n")), message
    twice = good + "  - {id: led, type: led, through: ext.a0}\n"
    assert any("ext.a0 already reads 'b'" in m for m in _errors(tmp_path, twice))


# --- The guides ------------------------------------------------------------------------------


def test_the_example_follows_what_is_in_between() -> None:
    project: dict[str, Any] = {
        "board": "esp32-c3-devkitm-1",
        "parts": [
            {"id": "r", "type": "resistor", "pin": "GPIO4"},
            {"id": "t", "type": "transistor", "kind": "pnp", "through": "r"},
            {"id": "k", "type": "relay", "through": "t"},
            {"id": "pompe", "type": "water_pump", "through": "k.nc"},
            {"id": "led", "type": "led", "active": "low", "through": "r"},
            REGISTER,
            {"id": "loin", "type": "led", "through": "reg.q0"},
        ],
    }
    on = lambda name: guides.values(next(p for p in project["parts"] if p["id"] == name), project)
    assert (on("k")["pin"], on("k")["on"]) == ("4", "LOW")
    assert on("pompe")["on"] == "HIGH"  # the relay at rest feeds it
    assert on("led")["on"] == "LOW"
    with pytest.raises(guides.GuideError, match="is in the example of reg"):
        on("loin")


# --- The other new parts -----------------------------------------------------------------------


def test_the_radar_tells_moving_from_still() -> None:
    radar = _part("ld2410", pins={"rx": "GPIO4", "tx": "GPIO5"}, distance="1.5 m")
    assert radar.report()[8] == 0 and radar.text() == "nobody"
    radar.place(2)
    frame = radar.report()
    assert frame.startswith(bytes.fromhex("f4f3f2f1")) and frame.endswith(bytes.fromhex("f8f7f6f5"))
    assert radar.text() == "still, 150 cm"


def test_the_linky_counts_and_its_lines_are_right() -> None:
    meter = _part("linky", {"power": "1500 W"}, pins={"rx": "GPIO4"})
    text = meter.frame_text(0)
    assert "PAPP 01500 " in text and "BASE 012345000 " in text
    for line in text.strip("\x02\x03\n\r").split("\r\n"):
        body, check = line[:-2], line[-1]
        assert ord(check) == (sum(map(ord, body)) & 0x3F) + 0x20, line
    assert "BASE 012346500 " in meter.frame_text(3600 * S)
    fast = _part("linky", {"power": "1500 W"}, pins={"rx": "GPIO4"}, mode="standard")
    assert fast.baud == 9600 and "SINSTS\t01500\t" in fast.frame_text(0)


def test_a_converter_draws_the_power_it_gives() -> None:
    found = {}
    for kind, output in (("lm2596", "3.3 V"), ("mt3608", "5 V")):
        project = {
            "board": "esp32-c3-devkitm-1",
            "parts": [
                {"id": "bat", "type": "li_ion_18650", "capacity": "3000 mAh"},
                {"id": "conv", "type": kind, "output": output},
            ],
            "power": [
                {"from": "bat", "to": "conv"},
                {"from": "conv", "to": "board.3v3" if kind == "lm2596" else "board.5v"},
            ],
        }
        built = energy.build(project, {}, None, None)
        assert built is not None and built.converter is not None
        found[kind] = built.battery_current()
    assert found["mt3608"] > found["lm2596"] > 0
