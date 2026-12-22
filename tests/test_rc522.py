"""M17: the RC522 RFID reader on SPI, its cards and the scenario's present/remove."""

from __future__ import annotations

from pathlib import Path

import pytest

from domiot.parts import Env
from domiot.parts.rc522 import Model, uid_hex
from domiot.project import check_project
from domiot.run import plan
from domiot.sensors import Sensors
from domiot.timeline import Action
from domiot.world import World

NS = 10**9
EXAMPLE = Path(__file__).parent.parent / "examples" / "badge"
READER = {"id": "lecteur", "type": "rc522", "bus": "spi0", "pins": {"cs": "GPIO7"},
          "cards": {"alice": "de:ad:be:ef", "bob": "01020304"}}  # fmt: skip


def test_uids_in_any_spelling() -> None:
    assert uid_hex("DE-AD-BE-EF") == uid_hex("de:ad:be:ef") == "DEADBEEF"
    with pytest.raises(ValueError, match="4 bytes"):
        uid_hex("DE-AD-BE")


def test_the_actions_put_and_take_the_cards() -> None:
    assert Model.card(READER, "present_alice") == "DEADBEEF"
    assert Model.card(READER, "remove") == ""
    assert Model.card(READER, "present_carol") is None
    reader = Model(READER, Env(World(None)))
    assert reader.text() == "no card"
    reader.uid = "01020304"
    assert reader.text() == "card bob (01020304)"


def test_the_reader_is_sent_when_its_card_changes() -> None:
    project = {"buses": {"spi0": {"type": "spi"}}, "parts": [READER]}
    sensors = Sensors(project, World(None))
    sent = []

    class Machine:
        def spi_dev(self, **fields: object) -> None:
            sent.append(fields)

    sensors.feed(Machine(), 0)
    sensors.feed(Machine(), NS)
    assert sent == [{"type": "rc522", "cs": 7, "uid": ""}]
    sensors.hold_card("lecteur", "DEADBEEF")
    sensors.feed(Machine(), 2 * NS)
    assert sent[-1]["uid"] == "DEADBEEF" and len(sent) == 2


def test_the_example_checks_and_its_cards_are_planned() -> None:
    result = check_project(EXAMPLE)
    assert not result.errors, result.errors
    actions = [Action(5 * NS, 0, "lecteur", "present_alice", 0),
               Action(6 * NS, 0, "lecteur", "remove", 0)]  # fmt: skip
    on_pins, later = plan(result.project, actions)
    assert not later
    assert [p.card for p in on_pins] == [("lecteur", "DEADBEEF"), ("lecteur", "")]


def test_a_card_the_reader_does_not_know_is_refused(tmp_path: Path) -> None:
    import shutil

    folder = tmp_path / "p"
    shutil.copytree(EXAMPLE, folder, ignore=shutil.ignore_patterns(".esphome", ".domiot"))
    matin = folder / "scenarios" / "matin.yaml"
    matin.write_text(matin.read_text().replace("present_alice", "present_carol"))
    errors = [str(e) for e in check_project(folder).errors]
    assert any("cannot 'present_carol'" in e for e in errors), errors


def test_the_reader_is_in_the_palette() -> None:
    from domiot import editor

    assert "rc522" in editor.catalogue_data()["parts"]
