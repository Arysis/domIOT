"""The program for a real board: its network, and what is written on it (ADR 0028)."""

import base64
import json
import stat
import sys
from pathlib import Path
from typing import Any

import pytest

from domiot import catalogue, esp8266, sending, yaml12
from domiot.newproject import create
from domiot.project import check_project

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _project(folder: Path) -> dict[str, Any]:
    loaded = yaml12.load((folder / "domiot.yaml").read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _hex(*records: str) -> str:
    lines = [bytes.fromhex(r) for r in records]
    return "\n".join(":" + (r + bytes([-sum(r) & 0xFF])).hex() for r in lines)


def test_an_arduino_program_is_read_from_its_hex_file() -> None:
    text = _hex("02000000aabb", "02000400ccdd", "020000021000", "0100000011", "00000001")
    image = sending.intel_hex(text)
    assert image[:6] == b"\xaa\xbb\xff\xff\xcc\xdd"
    assert len(image) == 0x10001 and image[-1] == 0x11
    for bad in (":00", ":zz", _hex("02000000aabb")[:-1] + "0"):
        with pytest.raises(sending.SendError, match="damaged"):
            sending.intel_hex(bad)


def test_a_pico_file_is_made_of_numbered_blocks() -> None:
    blocks = sending.uf2(bytes(range(256)) + b"end")
    assert len(blocks) == 1024
    second = [int.from_bytes(blocks[512 + i : 516 + i], "little") for i in range(0, 32, 4)]
    assert second == [0x0A324655, 0x9E5D5157, 0x2000, 0x10000100, 256, 1, 2, 0xE48BFF56]
    assert blocks[544:548] == b"end\0" and blocks[-4:] == bytes.fromhex("306fb10a")


SIMULATED = """\
esphome:
  name: lampe
# le réseau
wifi:
  ssid: Espressif
  password: ""

api:
  encryption:
    key: abc
  outgoing_connection:
    host: 192.168.4.2
    port: 6055
  reboot_timeout: 0s
logger:
"""


def test_esphome_gets_the_real_wifi() -> None:
    text = sending.real_esphome(SIMULATED, "Chez moi", 'a"b\\c: é #')
    config = yaml12.load(text)
    assert config == {
        "esphome": {"name": "lampe"},
        "wifi": {"ssid": "Chez moi", "password": 'a"b\\c: é #'},
        "api": {"encryption": {"key": "abc"}, "reboot_timeout": "0s"},
        "logger": None,
    }


def test_the_simulated_cable_becomes_wifi_too() -> None:
    text = "ethernet:\n  type: OPENETH\nopeneth_s3:\n  id: x\nlogger:\n"
    assert yaml12.load(sending.real_esphome(text, "a", "b")) == {
        "wifi": {"ssid": "a", "password": "b"},
        "logger": None,
    }
    own = "wifi:\n  ssid: !secret wifi\n  password: x\n"
    assert sending.real_esphome(own, "a", "b") == own  # the person's own network


@pytest.mark.parametrize("chip", ["c3", "s3"])
def test_a_new_esphome_project_asks_for_the_wifi(tmp_path: Path, chip: str) -> None:
    folder = tmp_path / "salon"
    create(folder, chip=chip)
    project = _project(folder)
    before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    assert sending.network(folder, project)["fields"] == ["wifi_ssid", "wifi_password"]
    with pytest.raises(sending.SendError, match="Wi-Fi's name"):
        sending.real(folder, project, {})
    copy, extra = sending.real(folder, project, {"wifi_ssid": "Box", "wifi_password": "p w"})
    assert (copy, extra) == (folder / ".domiot" / "board", [])
    text = (copy / str(project["firmware"]["esphome"])).read_text(encoding="utf-8")
    assert "Espressif" not in text and "OPENETH" not in text and "192.168.4.2" not in text
    assert 'ssid: "Box"' in text and 'password: "p w"' in text
    assert {p: p.read_bytes() for p in before} == before
    if sys.platform != "win32":
        assert stat.S_IMODE(copy.stat().st_mode) == 0o700


def test_the_copy_follows_the_project(tmp_path: Path) -> None:
    folder = tmp_path / "salon"
    create(folder)
    project, given = _project(folder), {"wifi_ssid": "Box", "wifi_password": "x"}
    (folder / "old.h").write_text("1", encoding="utf-8")
    copy, _ = sending.real(folder, project, given)
    (copy / ".esphome").mkdir()
    (copy / ".esphome" / "built").write_text("kept", encoding="utf-8")
    same = (copy / "domiot.yaml").stat().st_mtime_ns
    (folder / "old.h").rename(folder / "new.h")
    sending.real(folder, project, given)
    assert (copy / "new.h").is_file() and not (copy / "old.h").exists()
    assert (copy / ".esphome" / "built").is_file()
    assert (copy / "domiot.yaml").stat().st_mtime_ns == same


@pytest.mark.parametrize("name", ["boite-aux-lettres", "minitel"])
def test_the_examples_have_a_real_environment(name: str) -> None:
    folder = EXAMPLES / name
    asked = sending.network(folder, _project(folder))
    assert {"wifi_ssid", "wifi_password", "mqtt_host"} <= set(asked["fields"])


def test_a_program_that_names_the_simulated_network_is_told(tmp_path: Path) -> None:
    folder = tmp_path / "lampe"
    create(folder, firmware="arduino")
    project = _project(folder)
    assert sending.network(folder, project) == {"fields": [], "in_code": False}
    assert sending.real(folder, project, {}) == (folder, [])
    main = folder / "firmware/src/main.cpp"
    main.write_text('#include <WiFi.h>\nWiFi.begin("Espressif", "");\n', encoding="utf-8")
    assert sending.network(folder, project) == {"fields": [], "in_code": True}


def _built(folder: Path, env: str, parts: dict[int, bytes], suffix: str = ".bin") -> None:
    cache = folder / ".domiot" / "build" / env
    cache.mkdir(parents=True)
    listed = []
    for at, data in parts.items():
        (cache / f"{at}{suffix}").write_bytes(data)
        listed.append([at, str(cache / f"{at}{suffix}")])
    (cache / "build.json").write_text(json.dumps({"parts": listed}), encoding="utf-8")


def _app(chip_id: int, entry: int = 0x40380000) -> bytes:
    head = b"\xe9\x01\x02\x20" + entry.to_bytes(4, "little") + bytes(4)
    return head + chip_id.to_bytes(2, "little") + bytes(50)


def test_an_example_takes_what_the_libraries_have_on_an_esp8266() -> None:
    board = catalogue.boards()["nodemcu-v2"]
    text = esp8266.sketch("Adafruit_ILI9341 tft(&SPI, 5, 4, -1);\n", board)  # DC, CS
    assert text == "Adafruit_ILI9341 tft(4, 5, -1);\n"


def test_what_is_written_and_where(tmp_path: Path) -> None:
    create(tmp_path / "c3", firmware="arduino")
    project = _project(tmp_path / "c3")
    with pytest.raises(sending.SendError, match="build the program first"):
        sending.image(tmp_path / "c3", project)
    _built(tmp_path / "c3", "esp32-c3", {0: b"boot", 0x8000: b"parts", 0x10000: _app(5)})
    image = sending.image(tmp_path / "c3", project)
    assert (image["tool"], image["chip"], image["speed"]) == ("esp", "esp32c3", 115200)
    assert [p["address"] for p in image["parts"]] == [0, 0x8000, 0x10000]
    assert base64.b64decode(image["parts"][2]["data"]) == _app(5)
    project["board"] = "esp32-s3-devkitc-1"  # changed on the plan only
    with pytest.raises(sending.SendError, match="built for esp32c3"):
        sending.image(tmp_path / "c3", project)


def test_an_esp8266_takes_its_own_programs_only(tmp_path: Path) -> None:
    folder = tmp_path / "e"
    create(folder, chip="esp8266", firmware="arduino")
    _built(folder, "nodemcuv2", {0: _app(0, entry=0x4010F480)})
    assert sending.image(folder, _project(folder))["tool"] == "esp"
    (folder / ".domiot/build/nodemcuv2/0.bin").write_bytes(_app(0, entry=0x40080000))
    with pytest.raises(sending.SendError, match="built for esp32,"):
        sending.image(folder, _project(folder))


@pytest.mark.parametrize(
    ("chip", "tool"), [("uno", "stk500v1"), ("nano", "stk500v1"), ("mega", "stk500v2")]
)
def test_an_arduino_takes_bytes(tmp_path: Path, chip: str, tool: str) -> None:
    folder = tmp_path / "a"
    create(folder, chip=chip, firmware="arduino")
    env = {"nano": "nanoatmega328", "mega": "megaatmega2560"}.get(chip, chip)
    _built(folder, env, {0: _hex("02000000aabb", "00000001").encode()}, ".hex")
    image = sending.image(folder, _project(folder))
    assert image["tool"] == tool
    assert base64.b64decode(image["parts"][0]["data"]) == b"\xaa\xbb"


def test_a_merged_image_is_sent_without_its_empty_end(tmp_path: Path) -> None:
    image = tmp_path / "flash.bin"
    image.write_bytes(b"\xe9" + bytes(5000) + b"\xff" * 100_000)
    assert len(sending._merged(image)) == 0x2000


def test_the_board_says_what_it_cannot_do(tmp_path: Path) -> None:
    folder = tmp_path / "e"
    create(folder, chip="esp8266", firmware="arduino")
    path = folder / "domiot.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "services: {mqtt: {}}\n", encoding="utf-8")
    errors = [i.message for i in check_project(folder).issues if i.severity == "error"]
    assert any("no simulated network" in m for m in errors), errors
    assert not catalogue.boards()["wemos-d1-mini"].emulated


def test_the_flashing_tool_comes_with_its_licenses() -> None:
    ui = Path(sending.__file__).parent / "data" / "ui"
    text = (ui / "LICENSE.esptool").read_text(encoding="utf-8")
    for name in ("esptool-js", "esp-flasher-stub", "pako", "atob-lite"):
        assert f"{name} " in text
    assert "Apache License" in text
