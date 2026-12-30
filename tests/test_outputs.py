"""M9: the output parts' models and the manager that hands them the bridge's news."""

from __future__ import annotations

from pathlib import Path

import pytest

from domiot import catalogue, energy
from domiot.outputs import Outputs, rmt_symbols
from domiot.parts import Env, model
from domiot.project import check_project
from domiot.world import World

ENV = Env(World(None, None, None))


def _part(type_name: str, **fields: object):
    part_type = catalogue.part_types()[type_name]
    assert part_type.model is not None
    return model(part_type.model)({"id": "p", "type": type_name, **fields}, ENV)


def ws2812(colors: list[tuple[int, int, int]]) -> bytes:
    words = []
    for r, g, b in colors:
        for bit in f"{(g << 16) | (r << 8) | b:024b}":
            d0, d1 = (16, 9) if bit == "1" else (8, 17)
            words.append((1 << 15) | d0 | (d1 << 16))
    words.append(0)
    return b"".join(w.to_bytes(4, "little") for w in words)


def test_a_led_on_a_pin_and_on_pwm() -> None:
    led = _part("led", pin="GPIO10", color="red", resistor="330 ohm")
    assert led.pins() == {10: "pin"} and led.rail == "3v3"
    led.level(0, "pin", True)
    assert led.text() == "on"
    assert led.current() == pytest.approx((3.3 - 2.0) / 330)
    led.pwm(0, "pin", 25.0, 5000)
    assert led.text() == "25 %" and led.current() == pytest.approx(1.3 / 330 / 4)
    low = _part("led", pin="GPIO10", active="low")
    low.level(0, "pin", False)
    assert low.text() == "on"


def test_a_rgb_led_on_three_pins() -> None:
    rgb = _part("rgb_led", pins={"red": "GPIO1", "green": "GPIO2", "blue": "GPIO3"})
    assert rgb.pins() == {1: "red", 2: "green", 3: "blue"}
    rgb.level(0, "red", True)
    rgb.pwm(0, "blue", 50.0, 1000)
    assert rgb.text() == "#ff0080"
    anode = _part("rgb_led", pins={"red": "GPIO1", "green": "GPIO2", "blue": "GPIO3"},
                  common="anode")  # fmt: skip
    anode.level(0, "green", False)
    assert anode.state()["rgb"] == "#00ff00"


def test_a_ws2812_strip_decodes_the_rmt() -> None:
    strip = _part("ws2812", pin="GPIO0", count=4)
    assert strip.rail == "5v"
    strip.rmt(0, "pin", rmt_symbols(ws2812([(255, 0, 0), (0, 0, 255), (1, 2, 3)])), 50)
    assert strip.state()["leds"] == ["#ff0000", "#0000ff", "#010203", "#000000"]
    assert strip.text() == "3 of 4 lit, #ff0000 and others"
    assert strip.current() == pytest.approx(4 * 0.001 + 0.020 * (1 + 1 + 6 / 255))
    strip.rmt(0, "pin", rmt_symbols(ws2812([(0, 0, 0)] * 4)), 50)
    assert strip.text() == "off"


def test_a_relay_its_coil_and_its_clicks() -> None:
    relay = _part("relay", pin="GPIO4", active="low")
    relay.level(0, "pin", False)
    relay.level(1, "pin", False)
    assert relay.text() == "on" and relay.state()["clicks"] == 1
    assert relay.current() == pytest.approx(0.07) and relay.rail == "5v"
    relay.level(2, "pin", True)
    assert relay.text() == "off" and relay.current() == 0


def test_a_servo_reads_the_pulse_width() -> None:
    servo = _part("servo", pin="GPIO4")
    assert servo.text() is None
    servo.pwm(0, "pin", 7.5, 50)  # 1.5 ms
    assert servo.text() == "90 deg"
    servo.pwm(0, "pin", 2.5, 50)  # 0.5 ms
    assert servo.state()["angle"] == 0


def test_buzzers_active_and_passive() -> None:
    active = _part("buzzer", pin="GPIO4")
    active.level(0, "pin", True)
    assert active.text() == "2300 Hz"
    passive = _part("buzzer", pin="GPIO4", kind="passive")
    passive.level(0, "pin", True)
    assert passive.text() == "silent"
    passive.pwm(0, "pin", 50.0, 440)
    assert passive.text() == "440 Hz"


def lcd(text_rows: list[str]) -> bytes:
    out = []

    def nibble(n: int, rs: int = 0) -> None:
        out.extend([(n << 4) | rs | 0x0C, (n << 4) | rs | 0x08])

    def byte(b: int, rs: int = 0) -> None:
        nibble(b >> 4, rs)
        nibble(b & 15, rs)

    for n in (3, 3, 3, 2):
        nibble(n)
    for cmd in (0x28, 0x0C, 0x01, 0x06):
        byte(cmd)
    for row, text in enumerate(text_rows):
        byte(0x80 | (0x40 * row))
        for c in text.encode("latin-1"):
            byte(c, 1)
    return bytes(out)


def test_an_lcd1602_behind_its_backpack() -> None:
    screen = _part("lcd1602", bus="i2c0")
    assert screen.address == 0x27
    screen.write(0, lcd(["Bonjour", "21.5 C"]))
    assert screen.lines() == ["Bonjour".ljust(16), "21.5 C".ljust(16)]
    assert screen.text() == "Bonjour | 21.5 C"
    assert screen.frame()["backlight"] and screen.changes == 1
    screen.write(0, bytes([0x08]))  # the same text: no new picture
    assert screen.changes == 1
    big = _part("lcd1602", bus="i2c0", columns=20, rows=4)
    big.write(0, lcd(["a"]) + bytes([0x0C | 0x10 * 0x9, 0x08 | 0x10 * 0x9, 0x0C | 0x10 * 0x4,
                                     0x08 | 0x10 * 0x4]))  # DDRAM 0x94: row 3  # fmt: skip
    big.write(0, bytes([0x0D | 0x40, 0x09 | 0x40, 0x0D | 0x20, 0x09 | 0x20]))  # "B"
    assert big.lines()[2].startswith("B")


def test_the_manager_routes_by_gpio_and_sums_the_rails() -> None:
    project = {"parts": [
        {"id": "voyant", "type": "led", "pin": "GPIO10"},
        {"id": "ruban", "type": "ws2812", "pin": "GPIO0", "count": 2},
        {"id": "relais", "type": "relay", "pin": "GPIO4"},
        {"id": "porte", "type": "reed_switch", "pin": "GPIO5", "pull": "up"},
    ]}  # fmt: skip
    outs = Outputs(project, ENV)
    assert [p.id for p in outs.parts] == ["voyant", "ruban", "relais"]
    assert [p.id for p in outs.pin(0, 10, True)] == ["voyant"]
    assert outs.pin(0, 10, True) == []  # no change, nothing to show
    assert outs.pin(0, 5, True) == []  # an input
    assert [p.id for p in outs.rmt(0, 1 << 0, ws2812([(0, 255, 0)]), 50)] == ["ruban"]
    outs.pin(0, 4, True)
    rail_3v3, rail_5v = outs.currents()
    assert rail_3v3 == pytest.approx(1.3 / 330)
    assert rail_5v == pytest.approx(0.002 + 0.020 + 0.070)
    assert outs.states()["ruban"]["shows"] == "1 of 2 lit, #00ff00"


def test_the_5v_rail_drains_the_battery_through_the_boost() -> None:
    model = energy.Model.__new__(energy.Model)
    # Only what battery_current reads
    model.board_power = {"deep_sleep": 0.0, "wifi_rx": 0.0, "cpu_160mhz": 0.0,
                         "board_overhead": 0.0}  # fmt: skip
    model.pulls, model.pins, model.cpu, model.radio = {}, {}, "sleep", "off"
    model.regulator, model.dividers = None, []
    model.charge_mas = model.capacity_mas = 3000 * 3600.0
    model.loads = lambda: (0.010, 0.090)
    v = model.ocv()
    assert model.battery_current() == pytest.approx(0.010 + 0.090 * 5 / (v * 0.9))


def test_a_pir_is_driven_by_the_scenario() -> None:
    from domiot.run import plan, rest_levels
    from domiot.timeline import Action

    project = {"parts": [{"id": "pir", "type": "pir", "pin": "GPIO3", "wake": True}]}
    [on_pin], later = plan(project, [Action(5, 0, "pir", "motion", -1)])
    assert (on_pin.pin, on_pin.level, later) == (3, True, [])
    assert rest_levels(project) == {3: False}


def test_a_rgb_led_needs_its_three_pins(tmp_path: Path) -> None:
    schema = catalogue.part_schema(catalogue.part_types()["rgb_led"])
    assert "pin" not in schema["properties"]
    assert set(schema["properties"]["pins"]["properties"]) == {"red", "green", "blue"}
    file = tmp_path / "domiot.yaml"
    file.write_text(
        "format: 1\nname: x\nboard: esp32-c3-devkitm-1\n"
        "parts:\n  - {id: rvb, type: rgb_led, pins: {red: GPIO4, green: GPIO5}}\n"
    )
    errors = [i.message for i in check_project(tmp_path).issues]
    assert [m for m in errors if "nothing drives its 'blue'" in m]


def test_the_output_check() -> None:
    from domiot import runchecks
    from domiot import scenario as grammar

    check = grammar.parse_check("output of ruban within 2s after pir.motion")
    assert (check.event, check.of, check.within_ns) == ("output", "ruban", 2 * 10**9)
    assert grammar.parse_check("output within 1s after pir.motion").of is None
    s = 10**9
    applied = [(10 * s, "pir.motion"), (100 * s, "pir.motion")]
    results = runchecks.evaluate(
        ["output of ruban within 2s after pir.motion", "output within 2s after pir.motion"],
        applied, [], 200 * s, False, str,
        output_times={"ruban": [int(10.5 * s)], "relais": [101 * s]},
    )  # fmt: skip
    assert [(r.status, r.detail) for r in results] == [
        ("failed", "1 of 2, the first miss at 100000000000"),
        ("ok", "2 of 2"),
    ]
    [none] = runchecks.evaluate(["output within 2s after pir.motion"], applied, [], 200 * s,
                                False, str)  # fmt: skip
    assert none.status == "none"


def test_a_solenoid_valve_opens_with_its_pin() -> None:
    valve = _part("solenoid_valve", pin="GPIO6")
    assert valve.text() == "closed" and valve.current() == 0
    valve.level(1, "pin", True)
    assert valve.text() == "open" and valve.state() == {"open": True, "changes": 1}


@pytest.mark.parametrize(
    "part, action, level, rest",
    [
        ({"type": "vibration_sensor"}, "shake", True, False),
        ({"type": "touch_sensor", "active": "low"}, "touch", False, True),
        ({"type": "flame_sensor"}, "flame", False, True),
        ({"type": "flame_sensor", "active": "high"}, "flame", True, False),
        ({"type": "tilt_switch", "pull": "up"}, "tilt", False, True),
        ({"type": "sound_sensor"}, "noise", True, False),
    ],
)
def test_digital_modules_are_driven_by_the_scenario(part, action, level, rest) -> None:
    from domiot.run import plan, rest_levels
    from domiot.timeline import Action

    project = {"parts": [{"id": "s", "pin": "GPIO5", **part}]}
    [on_pin], later = plan(project, [Action(5, 0, "s", action, -1)])
    assert (on_pin.pin, on_pin.level, later) == (5, level, [])
    assert rest_levels(project) == {5: rest}


def test_analog_write_255_is_fully_on() -> None:
    """The core sets the duty to 256 of 255 then: a colour stays a byte."""
    part = {
        "id": "lampe",
        "type": "rgb_led",
        "pins": {"red": "GPIO4", "green": "GPIO5", "blue": "GPIO1"},
    }
    parts = Outputs({"parts": [part]}, ENV)
    parts.pwm(0, 1 << 4, 256 / 255 * 100, 1000)
    assert parts.states()["lampe"]["rgb"] == "#ff0000"
