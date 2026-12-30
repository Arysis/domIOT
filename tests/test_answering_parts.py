"""ADR 0030: the parts that the emulators play by themselves (a distance sensor, a scale, a
keypad, a TM1637, a flow meter, a current clamp) and the microSD card."""

from __future__ import annotations

import re
import shutil
import struct
import subprocess
from pathlib import Path
from typing import Any

import pytest

from domiot import catalogue, controls, fat, units
from domiot.outputs import Outputs
from domiot.parts import Env, model
from domiot.project import check_project
from domiot.sensors import Sensors
from domiot.world import World

S = 10**9
C3 = "esp32-c3-devkitm-1"
KEYPAD = {"id": "p", "type": "keypad", "pins": {"r1": "GPIO0", "r2": "GPIO1", "r3": "GPIO4",
          "r4": "GPIO5", "c1": "GPIO6", "c2": "GPIO7", "c3": "GPIO18", "c4": "GPIO19"}}  # fmt: skip


def _part(name: str, world: dict | None = None, **fields: Any) -> Any:
    kind = catalogue.part_types()[name].model
    assert kind is not None
    return model(kind)({"id": "p", "type": name, **fields}, Env(World(world)))


class Machine:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    def logic_dev(self, **fields: Any) -> None:
        self.sent.append(fields)

    spi_dev = logic_dev


def test_the_echo_follows_the_distance_and_the_air() -> None:
    pins = {"trig": "GPIO4", "echo": "GPIO5"}
    cold = _part("hcsr04", {"distance": "1 m", "temperature": "0 °C"}, pins=pins).logic(0)
    warm = _part("hcsr04", {"distance": "1 m", "temperature": "20 °C"}, pins=pins).logic(0)
    assert cold == {"type": "hcsr04", "trig": 4, "echo": 5, "echo_ns": round(2e9 / 331.3)}
    assert warm["echo_ns"] == pytest.approx(5_823_000, abs=2000)
    assert _part("hcsr04", {"distance": "5 m"}, pins=pins).logic(0)["echo_ns"] == 0


def test_the_scale_counts_the_weight() -> None:
    pins = {"sck": "GPIO4", "dout": "GPIO5"}
    scale = _part("hx711", {"weight": "1.5 kg"}, pins=pins, scale=400, zero=-1000)
    assert scale.logic(0)["value"] == 1500 * 400 - 1000
    assert scale.readings(0) == {"weight": 1500}
    heavy = _part("hx711", {"weight": "900 kg"}, pins=pins, scale=1e6)
    assert heavy.logic(0)["value"] == (1 << 23) - 1


def test_a_key_joins_its_row_and_its_column() -> None:
    pad = _part("keypad", pins=KEYPAD["pins"])
    assert pad.logic(0) == {"type": "keypad", "rows": "00010405", "cols": "06071213", "pressed": ""}
    pad.place(controls.position(KEYPAD, "press_hash"))
    assert pad.logic(0)["pressed"] == "32"
    pad.place(controls.position(KEYPAD, "release"))
    assert pad.logic(0)["pressed"] == ""


def test_the_keys_of_a_keypad_with_three_columns() -> None:
    narrow = {**KEYPAD, "pins": {k: v for k, v in KEYPAD["pins"].items() if k != "c4"}}  # type: ignore[attr-defined]
    names = controls.actions(narrow)
    assert "press_star" in names and "press_a" not in names and len(names) == 13
    assert controls.position(narrow, "press_a") is None
    assert "press_a" in controls.actions(KEYPAD)
    assert controls.undo("press_5") == "release" and controls.springs_back("press_5")


def test_a_tm1637_shows_what_the_emulator_tells() -> None:
    part = {"id": "p", "type": "tm1637", "pins": {"clk": "GPIO4", "dio": "GPIO5"}}
    outputs = Outputs({"board": C3, "parts": [part]}, Env(World(None)))
    machine = Machine()
    outputs.feed(machine, 0)
    outputs.feed(machine, S)
    assert machine.sent == [{"type": "tm1637", "clk": 4, "dio": 5}]
    msg = {"msg": "logic", "type": "tm1637", "clk": 4, "dio": 5, "digits": "06db4f660000"}
    (shown,) = outputs.told({**msg, "control": 15})
    assert shown.text() == "12:34"
    assert shown.state()["colon"] and shown.state()["digits"] == [0x06, 0x5B, 0x4F, 0x66]
    assert 0.01 < shown.current() < 0.05
    assert outputs.told({**msg, "control": 7})[0].text() == "off"
    assert outputs.told({**msg, "clk": 9, "control": 15}) == []


def test_the_flow_meters_wheel() -> None:
    assert _part("yf_s201", {"flow": "10 L/min"}, pin="GPIO4").logic(0)["mhz"] == 75_000
    assert _part("yf_s201", {"flow": "0.5 L/min"}, pin="GPIO4").logic(0)["mhz"] == 0
    assert units.parse("500 mL/min").to("L/min") == units.parse("0.5 L/min").to("L/min")


@pytest.mark.parametrize("chip", ["esp32c3", "esp32", "esp32s3", "atmega328p", "rp2040"])
def test_the_clamps_wave_is_centred_on_every_chip(chip: str) -> None:
    pin = {"atmega328p": "A0", "esp32": "GPIO32", "rp2040": "GPIO26"}.get(chip, "GPIO4")
    supply = 5.0 if chip == "atmega328p" else 3.3
    part = {"id": "p", "type": "sct013", "pin": pin}
    env = Env(World({"power": "2300 W"}), chip=chip, supply=supply)
    wave = model("sct013")(part, env).logic(0)  # type: ignore[attr-defined]
    counts = 4095 / supply * 0.4714  # 10 A of 30 A for 1 V, its peak
    assert wave["swing"] / 1000 == pytest.approx(counts, rel=0.25)
    assert 1600_000 < wave["middle"] < 2500_000 and wave["mhz"] == 50_000


def test_the_parts_are_sent_when_they_change() -> None:
    project = {"board": C3, "parts": [KEYPAD]}
    sensors, machine = Sensors(project, World(None)), Machine()
    sensors.feed(machine, 0)
    sensors.feed(machine, S)
    assert len(machine.sent) == 1
    sensors.place("p", (0, 0))
    sensors.feed(machine, 2 * S)
    assert machine.sent[-1]["pressed"] == "00"


# --- The card -------------------------------------------------------------------------------


def _tree(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes()
            for p in folder.rglob("*") if p.is_file()}  # fmt: skip


@pytest.fixture
def files(tmp_path: Path) -> Path:
    folder = tmp_path / "carte"
    (folder / "sons/très long nom de dossier").mkdir(parents=True)
    (folder / "CONFIG.TXT").write_bytes(b"heure=8\n")
    (folder / "journal de l'été.csv").write_bytes(b"a;b\n" * 5000)
    (folder / "journal de l'hiver.csv").write_bytes(b"")
    (folder / "sons/très long nom de dossier/bip.wav").write_bytes(bytes(range(256)) * 100)
    for n in range(80):
        (folder / f"sons/note {n}.txt").write_text(str(n))
    return folder


def test_a_card_gives_its_files_back(tmp_path: Path, files: Path) -> None:
    image = tmp_path / "card.img"
    fat.create(image, files)
    fat.extract(image, tmp_path / "out")
    assert _tree(tmp_path / "out") == _tree(files)
    fat.create(image, None)
    assert fat.read(image) == []


@pytest.mark.skipif(shutil.which("fsck.fat") is None, reason="dosfstools is not installed")
def test_the_card_is_a_sound_file_system(tmp_path: Path, files: Path) -> None:
    image, alone = tmp_path / "card.img", tmp_path / "partition.img"
    fat.create(image, files)
    alone.write_bytes(image.read_bytes()[fat.START * fat.SECTOR :])
    done = subprocess.run(
        ["fsck.fat", "-n", "-v", str(alone)], check=False, capture_output=True, text=True
    )
    assert done.returncode == 0, done.stdout


def test_a_card_that_the_firmware_broke(tmp_path: Path, files: Path) -> None:
    image = tmp_path / "card.img"
    fat.create(image, files)
    root = fat.ROOT * fat.SECTOR
    entry = struct.pack("<11sB14sHI", b"A\\..\\..XTXT", 0x20, b"", 3, 5)
    with image.open("r+b") as f:
        f.seek(root)
        f.write(entry + struct.pack("<11sB14sHI", b"LOOP       ", 0x10, b"", 2, 0) + bytes(32))
        f.seek(fat.DATA * fat.SECTOR)  # a folder that holds itself
        f.write(struct.pack("<11sB14sHI", b"LOOP       ", 0x10, b"", 2, 0) + bytes(32))
        f.seek((fat.START + 1) * fat.SECTOR + 4)
        f.write(struct.pack("<2H", 2, 3))  # chains that never end
    found = fat.extract(image, tmp_path / "out")
    assert found and all(p.resolve().is_relative_to(tmp_path / "out") for p in found)
    with image.open("r+b") as f:
        f.write(bytes(1 << 21))
    with pytest.raises(fat.CardError, match="no FAT16"):
        fat.read(image)


def test_too_much_for_a_card(tmp_path: Path) -> None:
    folder = tmp_path / "gros"
    folder.mkdir()
    with (folder / "film.bin").open("wb") as f:
        f.truncate(70 << 20)
    with pytest.raises(fat.CardError, match="do not fit"):
        fat.create(tmp_path / "card.img", folder)


def test_the_card_goes_in_and_out(tmp_path: Path) -> None:
    card = _part("sd_card", bus="spi0", pins={"cs": "GPIO4"})
    card.prepare(tmp_path, tmp_path)
    assert card.device(0)["path"] == str((tmp_path / "card-p.img").resolve())
    card.place(controls.position(card.part, "remove"))
    assert card.device(0)["path"] == ""
    card.place(controls.position(card.part, "insert"))
    assert card.save(tmp_path) == (tmp_path / "card-p", 0)
    assert not (tmp_path / "card-p.img").exists()


@pytest.mark.parametrize(("folder", "said"), [("rien", "no folder"), ("../..", "outside")])
def test_check_says_where_the_cards_files_are_missing(
    tmp_path: Path, folder: str, said: str
) -> None:
    (tmp_path / "fw").mkdir()
    (tmp_path / "fw/platformio.ini").write_text("[env:x]\n")
    (tmp_path / "domiot.yaml").write_text(
        f"format: 1\nname: x\nboard: {C3}\nfirmware: {{platformio: fw}}\n"
        "buses:\n  spi0: {type: spi, sclk: GPIO6, mosi: GPIO7, miso: GPIO0}\n"
        f"parts:\n  - {{id: carte, type: sd_card, bus: spi0, pins: {{cs: GPIO4}}, files: {folder}}}\n"
    )
    assert any(said in i.message for i in check_project(tmp_path).issues)


def test_the_emulators_play_the_same_parts() -> None:
    """The types that the emulators' logic.c knows are those that the models send."""
    folder = Path(__file__).parent.parent / "emulators/common"
    known = set(
        re.findall(r'^ \*   \{"type":"(\w+)"', (folder / "logic.c").read_text(), re.MULTILINE)
    )
    assert known == {"hcsr04", "hx711", "keypad", "tm1637", "pulses", "wave"}
