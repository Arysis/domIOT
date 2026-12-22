"""M17: remote control receivers on the RMT, and the codes the scenario sends."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from domiot.parts import receiver
from domiot.parts.remote import nec, parse_code, rc_switch
from domiot.project import check_project
from domiot.run import plan
from domiot.timeline import Action

NS = 10**9
EXAMPLE = Path(__file__).parent.parent / "examples" / "telecommande"


def runs(pulses: list[int]) -> list[tuple[int, float]]:
    return [(1 if p > 0 else 0, abs(p) / 1000) for p in pulses]


def test_what_a_receiver_hears_decodes_as_sent() -> None:
    assert nec(runs(parse_code("ir_receiver", "NEC 0x00FF 0x45"))) == (0x00FF, 0x45)
    code = "000101010001010101010100"
    assert rc_switch(runs(parse_code("rf_receiver", code))) == (int(code, 2), 24)


def test_an_infrared_receiver_pulls_low_for_a_mark() -> None:
    part = {"id": "ir", "type": "ir_receiver", "pin": "GPIO4", "codes": {"power": "NEC 1 2"}}
    pulses = receiver.pulses(part, "receive_power")
    assert pulses is not None and pulses[0] == -9_000_000 and pulses[-1] < 0
    rf = {"id": "rf", "type": "rf_receiver", "pin": "GPIO5", "codes": {"b": "10101010"}}
    assert receiver.pulses(rf, "receive_b")[0] > 0  # type: ignore[index]
    assert receiver.pulses(part, "receive_other") is None


@pytest.mark.parametrize(
    ("type_name", "code", "message"),
    [
        ("ir_receiver", "SONY 1 2", "NEC <address> <command>"),
        ("ir_receiver", "NEC 0x1FFFF 2", "16-bit"),
        ("rf_receiver", "0102", "8 to 64 bits"),
    ],
)
def test_bad_codes(type_name: str, code: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_code(type_name, code)


def test_the_example_checks_and_its_codes_are_planned() -> None:
    result = check_project(EXAMPLE)
    assert not result.errors, result.errors
    on_pins, later = plan(result.project, [Action(5 * NS, 0, "ir", "receive_power", 0),
                                           Action(6 * NS, 0, "rf", "receive_bouton", 0)])  # fmt: skip
    assert not later
    assert [p.pulses[0] for p in on_pins] == [4, 5]  # type: ignore[index]


def test_a_bad_code_or_card_is_refused(tmp_path: Path) -> None:
    folder = tmp_path / "p"
    shutil.copytree(EXAMPLE, folder, ignore=shutil.ignore_patterns(".esphome", ".domiot"))
    project = folder / "domiot.yaml"
    project.write_text(project.read_text().replace("NEC 0x00FF 0x46", "RC5 1 2"))
    errors = [str(e) for e in check_project(folder).errors]
    assert any("NEC <address> <command>" in e for e in errors), errors


@pytest.mark.parametrize("name", ["ir_receiver", "rf_receiver"])
def test_the_receivers_are_in_the_palette(name: str) -> None:
    from domiot import editor

    assert name in editor.catalogue_data()["parts"]
