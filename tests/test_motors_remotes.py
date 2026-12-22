"""M17: stepper and DC motors, infrared and 433 MHz transmitters on the RMT."""

from __future__ import annotations

from domiot import catalogue
from domiot.parts import Env, model
from domiot.parts.remote import nec, pulses, rc_switch
from domiot.world import World

ENV = Env(World(None))
TICK_NS = 1000.0  # 1 us a tick, as ESPHome's remote_transmitter sets it


def _part(type_name: str, **fields: object):
    part_type = catalogue.part_types()[type_name]
    assert part_type.model is not None
    return model(part_type.model)({"id": "p", "type": type_name, **fields}, ENV)


def _symbols(runs: list[tuple[int, int]]) -> list[tuple[int, int, int, int]]:
    """RMT words from (level, us) runs, two a word, a zero at the end."""
    runs = runs + [(0, 0)] if len(runs) % 2 else runs
    return [(*runs[i], *runs[i + 1]) for i in range(0, len(runs), 2)] + [(0, 0, 0, 0)]


def nec_runs(address: int, command: int) -> list[tuple[int, int]]:
    bits = address | command << 16 | (~command & 0xFF) << 24
    runs = [(1, 9000), (0, 4500)]
    for b in range(32):
        runs += [(1, 560), (0, 1690 if bits >> b & 1 else 560)]
    return runs + [(1, 560)]


def rc_runs(code: str, t: int = 350) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    for _ in range(3):  # three repeats, each with its sync after
        for bit in code:
            runs += [(1, 3 * t), (0, t)] if bit == "1" else [(1, t), (0, 3 * t)]
        runs += [(1, t), (0, 31 * t)]
    return runs


def test_nec_decodes_address_and_command() -> None:
    runs = pulses(_symbols(nec_runs(0x00FF, 0x45)), TICK_NS)
    assert nec(runs) == (0x00FF, 0x45)


def test_rc_switch_decodes_a_24_bit_code() -> None:
    code = "000101010001010101010100"
    assert rc_switch(pulses(_symbols(rc_runs(code)), TICK_NS)) == (int(code, 2), 24)


def test_the_transmitters_count_what_they_send() -> None:
    ir = _part("ir_transmitter", pin="GPIO6")
    assert ir.text() == "nothing sent"
    ir.rmt(0, "pin", _symbols(nec_runs(0x00FF, 0x45)), TICK_NS)
    ir.rmt(1, "pin", _symbols(nec_runs(0x00FF, 0x45)), TICK_NS)
    assert ir.text() == "NEC address 0x00FF command 0x45 (#2)"
    rf = _part("rf_transmitter", pin="GPIO7")
    rf.rmt(0, "pin", _symbols(rc_runs("101010101010101010101010")), TICK_NS)
    assert rf.text() == "RC switch 101010101010101010101010 (#1)"
    assert rf.state()["protocol"] == "rc_switch"
    ir.rmt(2, "pin", _symbols([(1, 100), (0, 100)]), TICK_NS)
    assert ir.text() == "2 pulses (#3)"


def test_a_step_dir_stepper_counts_its_steps() -> None:
    stepper = _part("stepper_a4988", pins={"step": "GPIO10", "dir": "GPIO3"})
    assert stepper.pins() == {10: "step", 3: "dir"}
    stepper.level(0, "dir", True)
    for i in range(100):
        stepper.level(i, "step", True)
        stepper.level(i, "step", False)
    assert stepper.text() == "0.5 turns"
    stepper.level(0, "dir", False)
    for i in range(40):
        stepper.level(i, "step", True)
        stepper.level(i, "step", False)
    assert stepper.state() == {"steps": 60, "turns": 0.3}


def test_a_uln2003_stepper_follows_its_coils() -> None:
    stepper = _part("stepper_uln2003", pins={f"in{i}": f"GPIO{i}" for i in range(1, 5)})
    full = [0b1100, 0b0110, 0b0011, 0b1001]
    levels = [False] * 4

    def show(pattern: int) -> None:
        for i in range(4):  # one pin at a time, in1 first, as ESPHome writes them
            high = bool(pattern >> (3 - i) & 1)
            if levels[i] != high:
                levels[i] = high
                stepper.level(0, f"in{i + 1}", high)

    for k in range(1, 2049):  # 2048 full steps forward: a turn of 4096 half steps
        show(full[k % 4])
    assert 4094 <= stepper.state()["steps"] <= 4096  # from the coils off, the start
    assert stepper.text() == "1.0 turns"
    for k in range(2048, 0, -1):
        show(full[(k - 1) % 4])
    assert abs(stepper.state()["steps"]) <= 2


def test_a_dc_motor_on_a_l298n() -> None:
    motor = _part("dc_motor", pins={"ena": "GPIO0", "in1": "GPIO18", "in2": "GPIO19"})
    assert motor.text() == "stopped"
    motor.level(0, "in1", True)
    motor.pwm(0, "ena", 61.0, 1000.0)
    assert motor.text() == "forward 60 %"
    motor.level(0, "in1", False)
    motor.level(0, "in2", True)
    assert motor.text() == "reverse 60 %"
    motor.level(0, "in1", True)
    assert motor.text() == "stopped"  # both high: it brakes
