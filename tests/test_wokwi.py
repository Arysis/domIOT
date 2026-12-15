"""Import a Wokwi circuit (M12): diagram.json to domiot.yaml."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from domiot import wokwi
from domiot.cli import main

DIAGRAM = {
    "version": 1,
    "parts": [
        {"type": "board-esp32-c3-devkitm-1", "id": "esp"},
        {"type": "wokwi-led", "id": "led1", "attrs": {"color": "green"}},
        {"type": "wokwi-resistor", "id": "r1", "attrs": {"value": "220"}},
        {"type": "wokwi-pushbutton", "id": "btn1", "attrs": {"color": "red"}},
        {"type": "wokwi-pir-motion-sensor", "id": "pir1"},
        {"type": "wokwi-led-ring", "id": "ring1", "attrs": {"pixels": "12"}},
        {"type": "board-ssd1306", "id": "oled1"},
        {"type": "wokwi-dht22", "id": "dht1"},
        {"type": "wokwi-hc-sr04", "id": "ultrasonic1"},
    ],
    "connections": [
        ["esp:TX", "$serialMonitor:RX", "", []],
        ["esp:10", "r1:1", "green", []],
        ["r1:2", "led1:A", "green", []],
        ["led1:C", "esp:GND.1", "black", []],
        ["btn1:1.l", "esp:4", "blue", []],
        ["btn1:2.r", "esp:GND.2", "black", []],
        ["pir1:OUT", "esp:3", "yellow", []],
        ["ring1:DIN", "esp:0", "", []],
        ["oled1:SDA", "esp:8", "", []],
        ["oled1:SCL", "esp:9", "", []],
        ["dht1:SDA", "esp:5", "", []],
    ],
}


def test_the_wires_give_the_pins() -> None:
    result = wokwi.convert(DIAGRAM, "essai")
    p = result.project
    assert p["board"] == "esp32-c3-devkitm-1"
    assert p["buses"] == {"i2c0": {"type": "i2c", "sda": "GPIO8", "scl": "GPIO9"}}
    parts = {x["id"]: x for x in p["parts"]}
    assert parts["led1"] == {
        "id": "led1",
        "type": "led",
        "pin": "GPIO10",
        "color": "green",
        "resistor": "220 ohm",
    }
    assert parts["btn1"] == {"id": "btn1", "type": "push_button", "pin": "GPIO4", "pull": "up"}
    assert parts["pir1"]["pin"] == "GPIO3"
    assert parts["ring1"] == {"id": "ring1", "type": "ws2812", "pin": "GPIO0", "count": 12}
    assert parts["oled1"] == {"id": "oled1", "bus": "i2c0", "type": "ssd1306"}
    assert parts["dht1"] == {"id": "dht1", "type": "dht22", "pin": "GPIO5"}
    assert any("ultrasonic1" in n for n in result.notes)


def test_a_board_domiot_does_not_emulate_is_refused() -> None:
    diagram = {"parts": [{"type": "wokwi-arduino-uno", "id": "uno"}], "connections": []}
    with pytest.raises(wokwi.WokwiError, match="no ESP32"):
        wokwi.convert(diagram, "x")


def test_import_wokwi_writes_a_project_that_checks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = tmp_path / "wokwi"
    src.mkdir()
    (src / "diagram.json").write_text(json.dumps(DIAGRAM))
    (src / "sketch.ino").write_text("void setup() {}\nvoid loop() {}\n")
    (src / "firmware.bin").write_bytes(b"\xff" * 1024)
    out = tmp_path / "projet"
    assert main(["import-wokwi", str(src / "diagram.json"), str(out)]) == 0
    said = capsys.readouterr().out
    assert "6 part(s)" in said and "ultrasonic1" in said and ".ino" in said
    project = yaml.safe_load((out / "domiot.yaml").read_text())
    assert project["firmware"] == {"binary": "../wokwi/firmware.bin"}
    assert main(["check", str(out)]) == 0
    assert main(["import-wokwi", str(src / "diagram.json"), str(out)]) == 1
