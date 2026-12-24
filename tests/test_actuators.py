"""The parts that act, and what they do to the world (ADR 0022)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from domiot import catalogue, guides
from domiot.outputs import OutputError, Outputs
from domiot.parts import Env, model
from domiot.project import check_project
from domiot.world import World

S = 1_000_000_000
MIN = 60 * S


def _part(type_name: str, world: World | None = None, **fields: object) -> Any:
    part_type = catalogue.part_types()[type_name]
    assert part_type.model is not None
    part = {"id": "p", "type": type_name, "pin": "GPIO4", **fields}
    return model(part_type.model)(part, Env(world or World(None)))


def _pulse(part: Any, t_ns: int, us: float) -> None:
    part.pwm(t_ns, "pin", us / 20_000 * 100, 50)


def test_a_pump_wets_the_soil_and_it_dries_again() -> None:
    world = World({"soil_moisture": "30 %"})
    pump = _part("water_pump", world, effect="20 %")
    pump.level(0, "pin", True)
    assert world.at("soil_moisture", MIN) == pytest.approx(50, abs=0.1)
    pump.level(MIN, "pin", False)
    assert world.at("soil_moisture", MIN) == pytest.approx(50, abs=0.1)
    assert world.at("soil_moisture", (12 * 60 + 1) * MIN) == pytest.approx(30 + 20 * 0.368, abs=0.1)
    assert world.at("temperature", MIN) == 20


def test_what_the_soil_cannot_hold_is_lost() -> None:
    world = World({"soil_moisture": "90 %"})
    pump = _part("water_pump", world, effect="100 %")
    pump.level(0, "pin", True)
    pump.level(10 * MIN, "pin", False)
    assert world.at("soil_moisture", 10 * MIN) == 100
    # Dries from 100 %, not from the 1000 % poured
    assert world.at("soil_moisture", (12 * 60 + 10) * MIN) == pytest.approx(90 + 3.68, abs=0.1)


def test_pwm_halves_the_effect_and_active_low_turns_it_around() -> None:
    world = World({"temperature": "20 °C"})
    fan = _part("fan", world, effect="1 °C", active="low")
    fan.pwm(0, "pin", 50, 1000)
    assert world.at("temperature", MIN) == pytest.approx(19.5, abs=0.02)
    assert fan.text() == "50 %"
    fan.level(MIN, "pin", True)
    assert fan.text() == "off"


def test_a_value_set_by_hand_wins() -> None:
    world = World({"temperature": "20 °C"})
    heater = _part("heater", world)
    heater.level(0, "pin", True)
    world.set("temperature", 5.0, 10 * MIN)
    assert world.at("temperature", 10 * MIN) == 5
    assert world.at("temperature", 11 * MIN) == pytest.approx(6, abs=0.05)  # it still heats
    assert world.at("temperature", 9 * MIN) > 25  # the past stays


def test_a_light_is_there_at_once_and_a_zero_effect_is_none() -> None:
    world = World({"light": "10 lx"})
    strip = _part("led_strip", world, effect="200 lx")
    strip.pwm(S, "pin", 25, 1000)
    assert (world.at("light", 0), world.at("light", S)) == (10, 60)
    world = World(None)
    _part("water_pump", world, effect="0 %")
    _part("solenoid_valve", world)
    _part("led_strip", world)
    assert world.influences == []
    valve = _part("solenoid_valve", world, effect="10 %")
    valve.level(0, "pin", True)
    assert world.at("soil_moisture", MIN) == pytest.approx(50, abs=0.1)


def test_every_default_effect_is_the_catalogues() -> None:
    from domiot.parts import load

    for name in load.EFFECTS:
        said = catalogue.part_types()[name].params["effect"]["default"]
        assert load.DEFAULTS.get(name, "0").split()[0] == said.split()[0], name


def test_a_peristaltic_pump_counts_its_doses() -> None:
    pump = _part("peristaltic_pump", per_minute="60 mL")
    pump.level(0, "pin", True)
    assert pump.text() == "on"
    pump.level(10 * S, "pin", False)
    assert pump.text() == "off, 10.0 mL given"
    pump.pwm(20 * S, "pin", 50, 1000)
    pump.level(30 * S, "pin", False)
    assert pump.state()["volume_ml"] == 15


def test_locks_say_what_the_door_does() -> None:
    strike, magnet = _part("electric_strike"), _part("magnetic_lock")
    assert (strike.text(), magnet.text()) == ("locked", "unlocked")
    strike.level(0, "pin", True)
    magnet.level(0, "pin", True)
    assert (strike.text(), magnet.text()) == ("unlocked", "locked")


def test_a_relay_board_is_active_low_and_adds_its_coils() -> None:
    board = _part("relay_board", pins={"in1": "GPIO4", "in2": "GPIO5", "in3": "GPIO6"})
    for role in ("in1", "in2", "in3"):
        board.level(0, role, True)
    assert (board.text(), board.current()) == ("off", 0)
    board.level(1, "in1", False)
    board.level(1, "in3", False)
    assert board.text() == "1, 3 on" and board.current() == pytest.approx(0.14)


SHUTTER = {"id": "volet", "type": "cover_motor", "travel_time": "10 s",
           "pins": {"up": "GPIO4", "down": "GPIO5", "top": "GPIO6", "bottom": "GPIO7"}}  # fmt: skip


def test_a_shutter_travels_and_presses_its_limit_switches() -> None:
    outputs = Outputs({"parts": [SHUTTER]}, Env(World(None)))
    shutter: Any = outputs.parts[0]
    assert outputs.slice_ns == S // 10
    assert outputs.inputs(0) == {6: True, 7: False}  # closed: the bottom one is pressed
    outputs.pin(0, 4, True)
    assert outputs.inputs(5 * S) == {6: True, 7: True}
    outputs.tick(5 * S)
    outputs.pin(5 * S, 4, False)
    assert shutter.text() == "stopped at 50 %"
    assert outputs.inputs(20 * S)[6] is True  # it stays there
    outputs.pin(20 * S, 4, True)
    assert [p.text() for p in outputs.tick(25 * S)] == ["open"]
    assert outputs.inputs(25 * S) == {6: False, 7: True}
    outputs.pin(26 * S, 5, True)
    assert shutter.text() == "driven both ways"


def test_parts_that_do_not_move_ask_for_no_pause() -> None:
    relay = {"id": "r", "type": "relay", "pin": "GPIO4"}
    assert Outputs({"parts": [relay]}, Env(World(None))).slice_ns is None


def test_a_latching_valve_needs_a_long_enough_pulse() -> None:
    valve = _part("latching_valve", pins={"open": "GPIO4", "close": "GPIO5"})
    ms = 1_000_000
    valve.level(0, "open", True)
    valve.level(10 * ms, "open", False)
    assert valve.text() == "closed"
    valve.level(20 * ms, "open", True)
    valve.level(70 * ms, "open", False)
    assert valve.text() == "open"
    valve.level(100 * ms, "close", True)
    valve.level(150 * ms, "close", False)
    assert valve.text() == "closed" and valve.state()["moves"] == 2


def test_an_esc_must_be_armed() -> None:
    esc = _part("brushless_esc")
    assert esc.text() == "no signal"
    _pulse(esc, 0, 1400)
    esc.tick(5 * S)
    assert esc.text() == "not armed"
    _pulse(esc, 5 * S, 1000)
    esc.tick(6 * S)
    assert esc.text() == "armed"
    _pulse(esc, 7 * S, 1400)
    assert esc.text() == "40 %"
    esc.pwm(8 * S, "pin", 0, 50)
    _pulse(esc, 9 * S, 1400)
    assert esc.text() == "not armed"  # the signal was lost
    with pytest.raises(OutputError, match="full_pulse"):
        bad = {"id": "m", "type": "brushless_esc", "pin": "GPIO4", "full_pulse": "900 us"}
        Outputs({"parts": [bad]}, Env(World(None)))


def test_a_continuous_servo_and_two_motors() -> None:
    servo = _part("servo_continuous")
    for us, text in ((1500, "stopped"), (1750, "forward 50 %"), (1000, "reverse 100 %")):
        _pulse(servo, 0, us)
        assert servo.text() == text
    pins = {"ain1": "GPIO4", "ain2": "GPIO5", "bin1": "GPIO6", "bin2": "GPIO7"}
    robot = _part("drv8833", pins=pins)
    robot.pwm(0, "ain1", 60, 1000)
    robot.pwm(0, "bin2", 100, 1000)
    assert robot.text() == "A forward 60 %, B reverse 100 %"


# --- Behind a switch (ADR 0023) -----------------------------------------------------------


def _circuit(*parts: dict, world: World | None = None) -> tuple[Outputs, dict[str, Any]]:
    outputs = Outputs({"parts": list(parts)}, Env(world or World(None)))
    return outputs, {p.id: p for p in outputs.parts}


def test_a_relay_feeds_its_pump_and_the_soil_gets_wet() -> None:
    world = World({"soil_moisture": "30 %"})
    outputs, p = _circuit(
        {"id": "pompe", "type": "water_pump", "through": "relais", "active": "low"},
        {"id": "relais", "type": "relay", "pin": "GPIO4", "active": "low"},
        world=world,
    )
    outputs.pin(0, 4, True)
    assert p["pompe"].text() == "off"
    assert [x.id for x in outputs.pin(S, 4, False)] == ["relais", "pompe"]
    assert p["pompe"].text() == "on"
    assert world.at("soil_moisture", MIN + S) == pytest.approx(50, abs=0.1)
    assert "pompe (water_pump through relais)" in outputs.text()


def test_the_nc_contact_feeds_at_rest() -> None:
    outputs, p = _circuit(
        {"id": "relais", "type": "relay", "pin": "GPIO4"},
        {"id": "lampe", "type": "warning_light", "through": "relais.nc"},
        {"id": "sirene", "type": "siren", "through": "relais.no"},
    )
    assert (p["lampe"].text(), p["sirene"].text()) == ("on", "off")
    outputs.pin(0, 4, True)
    assert (p["lampe"].text(), p["sirene"].text()) == ("off", "on")


def test_a_mosfet_passes_the_pwm() -> None:
    outputs, p = _circuit(
        {"id": "mos", "type": "mosfet", "pin": "GPIO4"},
        {"id": "vent", "type": "fan", "through": "mos.out"},
    )
    outputs.pwm(0, 1 << 4, 40, 1000)
    assert p["vent"].text() == "40 %"
    outputs.pin(S, 4, False)
    assert p["vent"].text() == "off"


def test_two_relays_of_a_board_drive_a_shutter() -> None:
    outputs, p = _circuit(
        {"id": "carte", "type": "relay_board", "pins": {"in1": "GPIO4", "in2": "GPIO5"}},
        {"id": "volet", "type": "cover_motor", "travel_time": "10 s",
         "through": {"up": "carte.k1", "down": "carte.k2"}, "pins": {"top": "GPIO6"}},
    )  # fmt: skip
    outputs.pin(0, 4, True)
    outputs.pin(0, 5, True)
    outputs.pin(S, 4, False)
    assert p["volet"].text() == "opening"
    outputs.tick(12 * S)
    assert p["volet"].text() == "open" and outputs.inputs(12 * S) == {6: False}


PROJECT = """\
format: 1
name: essai
board: esp32-c3-devkitm-1
firmware: {binary: fw.bin}
parts:
  - {id: relais, type: relay, pin: GPIO4}
  - {id: carte, type: relay_board, pins: {in1: GPIO5}}
"""


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("{id: p, type: water_pump, through: relais.nc}", None),
        ("{id: p, type: water_pump, pin: GPIO6}", None),
        ("{id: v, type: cover_motor, through: {up: carte.k1}, pins: {down: GPIO6}}", None),
        ("{id: p, type: water_pump}", "nothing drives its 'pin'"),
        ("{id: p, type: water_pump, pin: GPIO6, through: relais}", "keep one of them"),
        ("{id: p, type: water_pump, through: relai}", "unknown part 'relai'"),
        ("{id: p, type: water_pump, through: p}", "is not a switch"),
        ("{id: p, type: water_pump, through: relais.k1}", "has no output 'k1', it has: no, nc"),
        ("{id: p, type: water_pump, through: carte.k2}", "nothing drives 'in2' of 'carte'"),
        ("{id: v, type: cover_motor, through: {up: carte.k1}}", "nothing drives its 'down'"),
        ("{id: d, type: dht22, through: relais}", "unknown key 'through'"),
    ],
)
def test_the_check_of_a_load(tmp_path: Path, line: str, message: str | None) -> None:
    (tmp_path / "fw.bin").write_bytes(b"x")
    (tmp_path / "domiot.yaml").write_text(PROJECT + f"  - {line}\n", encoding="utf-8")
    errors = [i.message for i in check_project(tmp_path).issues if i.severity == "error"]
    if message is None:
        assert errors == []
    else:
        assert any(message in e for e in errors), errors


def test_the_example_of_a_load_drives_its_switch() -> None:
    pump = {"id": "pompe", "type": "water_pump", "through": "relais.nc"}
    relay = {"id": "relais", "type": "relay", "pin": "GPIO4"}
    values = guides.values(pump, {"parts": [relay, pump]})
    assert (values["pin"], values["on"]) == ("4", "LOW")  # nc: fed while the relay is off
    board = {"id": "carte", "type": "relay_board", "pins": {"in1": "GPIO5", "in2": "GPIO6"}}
    cover = {"id": "v", "type": "cover_motor", "through": {"up": "carte.k1", "down": "carte.k2"}}
    values = guides.values(cover, {"parts": [board, cover]})
    assert (values["pin_up"], values["pin_down"], values["on"]) == ("5", "6", "LOW")
