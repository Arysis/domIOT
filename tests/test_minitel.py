"""M10: the Minitel on a raw UART, the classic ESP32, and the screen checks."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from domiot import catalogue, emulator, emulator_release, runchecks, services
from domiot import scenario as grammar
from domiot.outputs import Outputs
from domiot.parts import Env, minitel
from domiot.world import World

ROOT = Path(__file__).resolve().parent.parent
FAKE_QEMU = ROOT / "tests" / "fake_qemu.py"
ENV = Env(World(None, None, None))
PART = {"id": "minitel", "type": "minitel", "uart": 2, "pins": {"rx": "GPIO16", "tx": "GPIO17"}}


def _minitel() -> minitel.Model:
    part_type = catalogue.part_types()["minitel"]
    assert part_type.model == "minitel"
    model = minitel.Model(dict(PART), ENV)
    return model


def test_the_page_is_drawn() -> None:
    m = _minitel()
    page = (
        b"\x0c"  # FF: clear
        b"\x1f\x41\x41\x1b\x4eMaison\x1b\x4c"  # row 1, double width
        b"\x1f\x43\x41Salon : allum\x19\x42ee"  # row 3, é by SS2
        b"\x1f\x44\x41\x0e\x7f\x12\x45\x0f"  # row 4: a full mosaic, repeated 5 more times
        b"\x1f\x45\x41\x1b\x5dFin"  # row 5, inverse
    )
    assert m.receive(0, page)
    lines = m.lines()
    # lines() starts at row 1; the wide title reads as written
    assert lines[0] == "Maison"
    assert lines[2] == "Salon : allumée"
    assert lines[3] == "██████"
    assert lines[4] == "Fin"
    frame = m.frame()
    assert frame["format"] == "videotex"
    assert frame["inverse"][5][0] == "1"
    assert frame["chars"][1].startswith("M a i s o n") and len(frame["chars"][1]) == 40
    assert "allumée" in m.screen() and len(m.screen().splitlines()) == 24
    assert not m.receive(1, b"")  # nothing new


def test_cursor_moves_and_line_clears() -> None:
    m = _minitel()
    m.receive(0, b"\x0cabc\x08\x08X")  # BS twice, then X over b
    assert m.lines()[0] == "aXc"
    m.receive(0, b"\x1f\x41\x41\x18")  # back to the row start, CAN clears the rest
    assert m.lines()[0] == ""
    m.receive(0, b"\x1b\x39\x7b")  # PRO1: skipped, prints nothing
    assert m.lines()[0] == ""


def test_keys_and_typed_text() -> None:
    assert minitel.Model.key("envoi") == b"\x13A"
    assert minitel.Model.key("sommaire") == b"\x13F"
    assert minitel.Model.key("key_1") == b"1"
    assert minitel.Model.key("key_hash") == b"#"
    assert minitel.Model.key("nope") is None
    assert minitel.Model.typed("é1") == b"\x19Be1"
    assert minitel.Model.typed("ça") == b"\x19Kca"


def test_mosaic_sextants() -> None:
    assert minitel.mosaic(0x20) == " "
    assert minitel.mosaic(0x7F) == "█"
    assert minitel.mosaic(0x35) == "▌"  # b0, b2, b4: the left column
    assert minitel.mosaic(0x21) == "\U0001fb00"  # the top left block


def test_outputs_route_the_uart() -> None:
    outs = Outputs({"parts": [dict(PART)]}, ENV)
    assert outs.raw_uarts() == [2]
    assert outs.uart(0, 1, b"\x0cHello") == []  # another UART
    assert [p.id for p in outs.uart(0, 2, b"\x0cHello")] == ["minitel"]
    assert outs.displays()["minitel"]["format"] == "videotex"


def test_the_scenario_presses_keys_on_the_uart() -> None:
    from domiot.run import plan
    from domiot.timeline import Action

    project = {"board": "esp32-devkitc-v4", "parts": [dict(PART)]}
    acts, later = plan(project, [Action(5, 0, "minitel", "key_1", -1),
                                 Action(6, 0, "minitel", "envoi", -1)])  # fmt: skip
    assert later == []
    assert [(a.uart, a.data) for a in acts] == [(2, b"1"), (2, b"\x13A")]


def test_the_shows_check() -> None:
    check = grammar.parse_check(
        'display of minitel shows "Lampe : allumée" within 30s after minitel.envoi'
    )
    assert isinstance(check, grammar.ShowsCheck)
    assert (check.part, check.text, check.within_ns) == ("minitel", "Lampe : allumée", 30 * 10**9)
    at_end = grammar.parse_check('display of minitel shows "Soleil" at end')
    assert isinstance(at_end, grammar.ShowsCheck) and at_end.within_ns is None
    s = 10**9
    screens = {"minitel": [(1 * s, "Lampe : éteinte"), (12 * s, "Lampe : allumée Soleil")]}
    results = runchecks.evaluate(
        ['display of minitel shows "Lampe : allumée" within 30s after minitel.envoi',
         'display of minitel shows "Soleil" at end',
         'display of minitel shows "Nuit" at end'],
        [(10 * s, "minitel.envoi")], [], 100 * s, False, str, screens=screens,
    )  # fmt: skip
    assert [r.status for r in results] == ["ok", "ok", "failed"]


def test_the_classic_esp32_command_line(tmp_path: Path) -> None:
    chip = emulator.CHIPS["esp32"]
    assert (chip.qemu, chip.machine, chip.target) == (
        "qemu-system-xtensa",
        "esp32-picsimlab",
        "xtensa",
    )
    assert emulator.chip_of({"board": "esp32-devkitc-v4"}) is chip
    assert emulator.chip_of({"board": "esp32-c3-supermini"}) is emulator.C3


def test_find_qemu_looks_next_to_the_other_chip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DOMIOT_QEMU", raising=False)
    monkeypatch.setenv("DOMIOT_HOME", str(tmp_path / "home"))
    exe = ".exe" if sys.platform == "win32" else ""
    riscv = tmp_path / "build" / f"qemu-system-riscv32{exe}"
    riscv.parent.mkdir()
    riscv.write_text("")
    with pytest.raises(emulator.SetupError, match="emulates another chip"):
        emulator.find_qemu(str(riscv), emulator.CHIPS["esp32"])
    xtensa = tmp_path / "build-xtensa" / f"qemu-system-xtensa{exe}"
    xtensa.parent.mkdir()
    xtensa.write_text("")
    assert emulator.find_qemu(str(riscv), emulator.CHIPS["esp32"]) == xtensa
    # Any other program (a stand-in) is taken as it is
    assert emulator.find_qemu(str(FAKE_QEMU), emulator.CHIPS["esp32"]) == FAKE_QEMU


def test_the_xtensa_archives_are_pinned(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pin = {"tag": "v9.2.2-domiot.9", "assets": {"linux-x86_64": {"name": "a", "sha256": "1"}},
           "assets_xtensa": {"linux-x86_64": {"name": "b", "sha256": "2"}}}  # fmt: skip
    monkeypatch.setattr(emulator_release, "pin", lambda: pin)
    monkeypatch.setenv("DOMIOT_HOME", str(tmp_path))
    assert emulator_release.assets("xtensa")["linux-x86_64"]["name"] == "b"
    assert emulator_release.assets("riscv32")["linux-x86_64"]["name"] == "a"
    assert emulator_release.install_dir(target="xtensa").name == "v9.2.2-domiot.9-xtensa"
    assert emulator_release.binary_in(tmp_path, "xtensa").stem == "qemu-system-xtensa"


def test_the_pin_tool_keeps_the_xtensa_archives() -> None:
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import pin_emulator
    finally:
        sys.path.pop(0)
    release = {"assets": [
        {"name": "DomIOT-qemu-riscv32-softmmu-v1-x86_64-linux-gnu.tar.xz", "digest": "sha256:" + "a" * 64},
        {"name": "DomIOT-qemu-xtensa-softmmu-v1-x86_64-linux-gnu.tar.xz", "digest": "sha256:" + "b" * 64},
    ]}  # fmt: skip
    riscv = pin_emulator._archives(release, "riscv32")
    xtensa = pin_emulator._archives(release, "xtensa")
    assert [a["name"] for a in riscv.values()] == [release["assets"][0]["name"]]
    assert [a["name"] for a in xtensa.values()] == [release["assets"][1]["name"]]


# --- A run with the stand-in emulator ----------------------------------------------------


def test_a_run_shows_the_page_and_switches_the_lamp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from domiot.run import Options, run

    monkeypatch.setattr(services, "docker", lambda: None)
    project = tmp_path / "minitel"
    (project / "firmware").mkdir(parents=True)
    (project / "scenarios").mkdir()
    (project / "domiot.yaml").write_text(
        "format: 1\nname: minitel\nboard: esp32-devkitc-v4\n"
        "firmware:\n  platformio: firmware\n"
        "parts:\n  - id: minitel\n    type: minitel\n    uart: 2\n"
        "    pins: {rx: GPIO16, tx: GPIO17}\n",
        encoding="utf-8",
    )
    (project / "scenarios" / "soiree.yaml").write_text(
        "format: 1\nduration: 30min\nstart: '2027-01-11T18:00:00+01:00'\n"
        "timezone: Europe/Paris\nevents:\n"
        "  - {at: 'day 1 18:10', do: minitel.key_1}\n"
        "  - {at: 'day 1 18:10:01', do: minitel.envoi}\n"
        "checks:\n"
        "  - 'display of minitel shows \"Lampe du salon : allumée\" within 30s after minitel.envoi'\n"
        "  - 'display of minitel shows \"DOMOTIQUE\" at end'\n",
        encoding="utf-8",
    )
    flash = tmp_path / "flash.bin"
    flash.write_bytes(b"\xff" * 4 * 1024 * 1024)
    out = io.StringIO()
    code = run(
        Options(project=project, qemu=str(FAKE_QEMU), flash=flash, out=tmp_path / "log",
                broker="none", home_assistant="none"),
        out=out,
    )  # fmt: skip
    text = out.getvalue()
    assert code == 0, text
    screen = (tmp_path / "log" / "display-minitel.txt").read_text(encoding="utf-8")
    assert "Lampe du salon : allumée" in screen
    events = [
        json.loads(line)
        for line in (tmp_path / "log" / "events.jsonl").read_text("utf-8").splitlines()
    ]
    keys = [(e["action"], e["data"]) for e in events if e["kind"] == "scenario"]
    assert keys == [("minitel.key_1", "31"), ("minitel.envoi", "1341")]
    assert [e["status"] for e in events if e["kind"] == "check"] == ["ok", "ok"]
    assert not (
        tmp_path / "log" / "esp32c3.efuse"
    ).exists()  # the ESP32's MAC is in its eFuse defaults


def test_a_board_without_uart2_says_so(tmp_path: Path) -> None:
    from domiot import starters
    from domiot.project import check_project

    (tmp_path / "firmware").mkdir()
    (tmp_path / "firmware" / "platformio.ini").write_text("", encoding="utf-8")
    text = (
        "format: 1\nname: minitel\nboard: esp32-c3-devkitm-1\n"
        "firmware: {platformio: firmware}\n"
        "parts:\n  - id: minitel\n    type: minitel\n    pins: {rx: GPIO4, tx: GPIO5}\n"
    )
    assert "has no UART2: write uart: 1" in str(check_project(tmp_path, text).errors)
    assert check_project(tmp_path, text + "    uart: 1\n").errors == []
    classic = text.replace("esp32-c3-devkitm-1", "esp32-devkitc-v4").replace("GPIO5", "GPIO13")
    assert check_project(tmp_path, classic).errors == []
    made = {chip: starters.wire("m", "minitel", chip, {}, starters.FreePins(chip)).get("uart")
            for chip in ("c3", "s3", "esp32")}  # fmt: skip
    assert made == {"c3": 1, "s3": None, "esp32": None}
