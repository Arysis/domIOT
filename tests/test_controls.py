"""The parts of lot 1: what a hand moves (controls), the analog modules, the I2C and SPI
parts added with them."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from domiot import catalogue, controls
from domiot.parts import (
    Env,
    bmp180,
    ds1307,
    joystick,
    led_bar,
    max7219,
    mpu6050,
    nokia5110,
    ntc_thermistor,
    photoresistor,
    potentiometer,
    sh1107,
    touch_ft6206,
)
from domiot.project import check_project
from domiot.world import World

ENCODER = {"type": "rotary_encoder", "pins": {"clk": "GPIO4", "dt": "GPIO5", "sw": "GPIO6"}}


def env(spec: dict | None = None, **kw: Any) -> Env:
    return Env(World(spec, kw.pop("start", None)), **kw)


# --- Hands ------------------------------------------------------------------------------


def test_the_encoder_gives_its_four_edges_in_the_order_of_the_turn() -> None:
    right = controls.moves(ENCODER, "turn_right")
    assert [(gpio, level) for _t, gpio, level in right] == [
        (4, False), (5, False), (4, True), (5, True),
    ]  # fmt: skip
    assert [gpio for _t, gpio, _level in controls.moves(ENCODER, "turn_left")] == [5, 4, 5, 4]
    assert controls.rest(ENCODER) == {4: True, 5: True, 6: True}
    assert controls.moves(ENCODER, "press") == [(0, 6, False)]


def test_a_dip_switch_moves_the_wired_switches_only() -> None:
    part = {"type": "dip_switch", "pull": "down", "pins": {"sw1": "GPIO4", "sw3": "GPIO5"}}
    assert controls.actions(part) == ["on_1", "off_1", "on_3", "off_3"]
    assert controls.moves(part, "on_3") == [(0, 5, True)]
    assert not controls.fits(part, "on_2")
    assert controls.closed(part, {4: False, 5: True}) == [3]
    assert controls.undo("on_3") == "off_3"


def test_the_positions_out_of_range_are_refused() -> None:
    assert controls.position({"type": "potentiometer"}, "set_40") == 40
    assert controls.position({"type": "potentiometer"}, "set_101") is None
    assert controls.position({"type": "touch_ft6206"}, "touch_239_319") == (239, 319)
    assert controls.position({"type": "touch_ft6206"}, "touch_240_10") is None


def test_every_action_of_the_catalogue_fits_a_part() -> None:
    for kind in controls.TYPES:
        spec = catalogue.part_types()[kind]
        pins = {role.rstrip("?"): f"GPIO{i}" for i, role in enumerate(spec.roles)}
        part = {"type": kind, "pins": pins}
        said = controls.actions(part)
        assert said and all(controls.fits(part, action) for action in said), kind


# --- Analog -----------------------------------------------------------------------------


def test_the_analog_parts_follow_the_world_and_the_hand() -> None:
    knob = potentiometer.Model({"type": "potentiometer", "id": "p", "pin": "GPIO4"}, env())
    assert knob.volts(0) == pytest.approx(1.65)
    knob.place(100.0)
    assert knob.volts(0) == pytest.approx(3.3)
    dark = photoresistor.Model(
        {"type": "photoresistor", "id": "l", "pin": "GPIO4"}, env({"light": "1 lx"})
    )
    bright = photoresistor.Model(
        {"type": "photoresistor", "id": "l", "pin": "GPIO4"}, env({"light": "1000 lx"})
    )
    assert dark.volts(0) > 2.8
    assert bright.volts(0) < 0.5
    at_25 = ntc_thermistor.Model(
        {"type": "ntc_thermistor", "id": "t", "pin": "GPIO4"}, env({"temperature": "25 °C"})
    )
    assert at_25.volts(0) == pytest.approx(1.65)


def test_the_joystick_is_on_two_adc_pins() -> None:
    stick = joystick.Model(
        {"type": "joystick", "id": "j", "pins": {"x": "GPIO0", "y": "GPIO1"}}, env()
    )
    rest = stick.device(0)
    assert set(rest) == {0, 1} and rest[0] == rest[1]
    stick.place(controls.JOYSTICK["up"])
    assert stick.device(0)[1] > rest[1] and stick.device(0)[0] == rest[0]


# --- I2C --------------------------------------------------------------------------------


def test_the_bmp180_gives_the_world_back_through_the_datasheet() -> None:
    part = bmp180.Model(
        {"type": "bmp180", "id": "b"}, env({"temperature": "21.5 °C", "pressure": "1002 hPa"})
    )
    replies = part.device(0)["replies"]
    raw = bytes.fromhex(replies["f42e"])
    ut = raw[3] << 8 | raw[4]
    assert bmp180.temperature(ut) == pytest.approx(21.5, abs=0.1)
    for oss, command in enumerate((0x34, 0x74, 0xB4, 0xF4)):
        raw = bytes.fromhex(replies[f"f4{command:02x}"])
        up = int.from_bytes(raw[3:6], "big") >> (8 - oss)
        assert bmp180.pressure(up, oss, bmp180.b5(ut)) == pytest.approx(100200, abs=6)


def test_the_datasheets_own_example_of_the_bmp180() -> None:
    assert bmp180.temperature(27898) == 15.0
    assert bmp180.pressure(23843, 0, bmp180.b5(27898)) == 69964


def test_the_mpu6050_answers_on_the_scale_it_was_given() -> None:
    part = mpu6050.Model({"type": "mpu6050", "id": "m"}, env())
    regs = bytes.fromhex(part.device(0)["regs"])
    assert regs[0x75] == 0x68 and regs[0x6B] == 0x40  # asleep at power-on
    assert int.from_bytes(regs[0x3F:0x41], "big") == 16384  # 1 g on Z, 2 g full scale
    part.write(0, bytes([0x1C, 0x10]))  # 8 g
    part.place(controls.MOTION["upside_down"])
    regs = bytes.fromhex(part.device(0)["regs"])
    assert int.from_bytes(regs[0x3F:0x41], "big", signed=True) == -4096


def test_the_ds1307_keeps_the_scenarios_date() -> None:
    start = datetime(2027, 3, 1, 23, 59, 58, tzinfo=UTC)
    clock = ds1307.Model({"type": "ds1307", "id": "c"}, env(start=start))
    regs = bytes.fromhex(clock.device(3_000_000_000)["regs"])
    assert regs[:7].hex() == "01000003020327"  # 2027-03-02, a Tuesday, 00:00:01
    clock.write(0, bytes.fromhex("0000301203040528"))
    assert clock.text(60_000_000_000) == "2028-05-04 12:31:00"


def test_the_touch_panel_says_where_the_finger_is() -> None:
    panel = touch_ft6206.Model({"type": "touch_ft6206", "id": "t"}, env())
    assert bytes.fromhex(panel.device(0)["regs"])[2] == 0
    panel.place((200, 300))
    regs = bytes.fromhex(panel.device(0)["regs"])
    assert regs[2] == 1
    assert ((regs[3] & 0x0F) << 8 | regs[4], (regs[5] & 0x0F) << 8 | regs[6]) == (200, 300)


def test_the_sh1107_is_written_page_by_page() -> None:
    oled = sh1107.Model({"type": "sh1107", "id": "o"}, env())
    oled.write(0, bytes([0x00, 0xAF, 0xB1, 0x02, 0x10]))
    oled.write(0, bytes([0x40, 0x01]))
    frame = oled.frame()
    assert (frame["width"], frame["height"], frame["on"]) == (128, 128, True)
    bits = bytes.fromhex(frame["bits"])
    assert bits[8 * 16] == 0x20 and sum(bits) == 0x20  # row 8, column 2


# --- SPI and outputs --------------------------------------------------------------------


def test_the_nokia_screen_draws_its_bytes_downwards() -> None:
    lcd = nokia5110.Model({"type": "nokia5110", "id": "n"}, env())
    lcd.write(0, bytes([0x21, 0xB1, 0x20, 0x0C, 0x80 | 3, 0x40 | 1]), dc=False)
    lcd.write(0, bytes([0x81]), dc=True)
    bits = bytes.fromhex(lcd.frame()["bits"])
    assert bits[8 * 11] == bits[15 * 11] == 0x10 and sum(b.bit_count() for b in bits) == 2


def test_a_chain_of_max7219_takes_the_farthest_first() -> None:
    chain = max7219.Model({"type": "max7219", "id": "m", "modules": 2}, env())
    chain.write(0, bytes([0x0C, 1, 0x0C, 1]), dc=False)
    chain.write(0, bytes([0x01, 0xAA, 0x01, 0x55]), dc=False)
    frame = chain.frame()
    assert frame["on"] and frame["width"] == 16
    assert frame["bits"][:4] == "55aa"


def test_the_led_bar_adds_its_leds() -> None:
    bar = led_bar.Model(
        {"type": "led_bar", "id": "b", "pins": {"led1": "GPIO4", "led10": "GPIO5"}}, env()
    )
    assert bar.pins() == {4: "led1", 5: "led10"}
    bar.level(0, "led10", True)
    assert bar.state()["bar"][9] == 100 and bar.text() == "1 of 2 lit"
    assert bar.current() == pytest.approx(1.2 / 330)


# --- Boards on a base -------------------------------------------------------------------


def test_a_board_keeps_the_chips_facts_and_its_own_pins() -> None:
    boards = catalogue.boards()
    xiao = boards["xiao-esp32-c3"]
    assert "GPIO0" not in xiao.pins and xiao.pins["GPIO2"]["adc"] == 1
    assert "board" not in xiao.pins["GPIO8"]  # the DevKitM-1's LED is not on it
    assert xiao.power == boards["esp32-c3-devkitm-1"].power
    core = boards["m5stack-core-s3"].pins["GPIO36"]
    assert "reserved" not in core and "screen" in core["board"]


@pytest.mark.parametrize("board", sorted(b.id for b in catalogue.boards().values() if b.emulated))
def test_a_project_checks_on_every_board(board: str, tmp_path: Path) -> None:
    pins = catalogue.boards()[board].pins
    pin = next(p for p, i in pins.items() if not {"reserved", "strapping", "console"} & set(i))
    (tmp_path / "firmware.bin").write_bytes(b"\xff" * 1024)
    (tmp_path / "domiot.yaml").write_text(
        f"format: 1\nname: essai\nboard: {board}\nfirmware: {{binary: firmware.bin}}\n"
        f"parts:\n  - {{id: led1, type: led, pin: {pin}}}\n"
    )
    result = check_project(tmp_path)
    assert [i.message for i in result.issues if not i.message.startswith("on ")] == []
