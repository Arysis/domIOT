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


def test_an_arduino_diagram() -> None:
    parts = {"led1": {"type": "wokwi-led"}, "pot": {"type": "wokwi-potentiometer"},
             "lcd": {"type": "wokwi-lcd1602", "attrs": {"pins": "i2c"}}}  # fmt: skip
    wires = "esp:13 led1:A, esp:A0 pot:SIG, esp:A4.2 lcd:SDA, esp:A5.2 lcd:SCL"
    project = _wokwi("wokwi-arduino-uno", parts, wires).project
    assert project["board"] == "arduino-uno"
    assert {p["id"]: p.get("pin") for p in project["parts"]} == {
        "led1": "D13", "pot": "A0", "lcd": None,
    }  # fmt: skip
    assert project["buses"]["i2c0"] == {"type": "i2c", "sda": "A4", "scl": "A5"}


def test_a_board_domiot_does_not_emulate_is_refused() -> None:
    diagram = {"parts": [{"type": "wokwi-attiny85", "id": "puce"}], "connections": []}
    with pytest.raises(wokwi.WokwiError, match="no ESP32, Arduino or Pico"):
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


def _wokwi(board: str, parts: dict[str, dict], wires: str) -> wokwi.Imported:
    """``wires``: 'esp:4 pot1:SIG, ...'."""
    listed = [{"id": k, **v} for k, v in parts.items()] + [{"type": board, "id": "esp"}]
    connections = [[*w.split(), "", []] for w in wires.split(",")]
    return wokwi.convert({"parts": listed, "connections": connections}, "essai")


def test_the_analog_parts_and_the_controls() -> None:
    result = _wokwi(
        "board-esp32-c3-devkitm-1",
        {
            "pot1": {"type": "wokwi-potentiometer"},
            "sw1": {"type": "wokwi-slide-switch"},
            "joy1": {"type": "wokwi-analog-joystick"},
            "enc1": {"type": "wokwi-ky-040"},
            "dip1": {"type": "wokwi-dip-switch-8"},
            "bar1": {"type": "wokwi-led-bar-graph"},
            "ldr1": {"type": "wokwi-photoresistor-sensor"},
        },
        "esp:4 pot1:SIG, esp:5 sw1:2, sw1:3 esp:3V3.1, esp:0 joy1:HORZ, esp:1 joy1:VERT,"
        "esp:6 enc1:CLK, esp:7 enc1:DT, esp:10 dip1:3a, dip1:3b esp:GND.1, esp:8 bar1:C2,"
        "bar1:A2 esp:3V3.2",
    )
    parts = {x["id"]: x for x in result.project["parts"]}
    assert parts["pot1"]["pin"] == "GPIO4"
    assert parts["sw1"] == {"id": "sw1", "type": "slide_switch", "pin": "GPIO5", "pull": "down"}
    assert parts["joy1"]["pins"] == {"x": "GPIO0", "y": "GPIO1"}
    assert parts["enc1"]["pins"] == {"clk": "GPIO6", "dt": "GPIO7"}
    assert parts["dip1"]["pins"] == {"sw3": "GPIO10"} and parts["dip1"]["pull"] == "up"
    assert parts["bar1"]["pins"] == {"led2": "GPIO8"} and parts["bar1"]["active"] == "low"
    assert "ldr1" not in parts and any("ldr1" in n for n in result.notes)


def test_a_screen_with_its_touch_panel_and_a_second_part_on_i2c() -> None:
    result = _wokwi(
        "board-esp32-devkit-c-v4",
        {
            "lcd1": {"type": "board-ili9341-cap-touch"},
            "imu1": {"type": "wokwi-mpu6050"},
            "mat1": {"type": "wokwi-max7219-matrix", "attrs": {"chain": "4"}},
        },
        "esp:23 lcd1:MOSI, esp:18 lcd1:SCK, esp:19 lcd1:MISO, esp:15 lcd1:CS, esp:2 lcd1:D/C,"
        "esp:21 lcd1:SDA, esp:22 lcd1:SCL, imu1:SDA lcd1:SDA, imu1:SCL lcd1:SCL,"
        "imu1:AD0 esp:3V3, mat1:DIN esp:23, mat1:CLK esp:18, mat1:CS esp:5",
    )
    assert result.notes == []
    assert result.project["buses"] == {
        "i2c0": {"type": "i2c", "sda": "GPIO21", "scl": "GPIO22"},
        "spi0": {"type": "spi", "mosi": "GPIO23", "sclk": "GPIO18", "miso": "GPIO19"},
    }
    parts = {x["id"]: x for x in result.project["parts"]}
    assert parts["lcd1"]["pins"] == {"cs": "GPIO15", "dc": "GPIO2"}
    assert parts["lcd1_touch"]["type"] == "touch_ft6206"
    assert parts["imu1"]["address"] == 0x69
    assert parts["mat1"]["modules"] == 4


@pytest.mark.parametrize(
    ("board", "pin", "gpio"),
    [
        ("wokwi-esp32-devkit-v1", "D4", "GPIO4"),
        ("wokwi-esp32-devkit-v1", "TX2", "GPIO17"),
        ("board-xiao-esp32-c3", "D2", "GPIO4"),
        ("board-xiao-esp32-s3", "D10", "GPIO9"),
        ("board-arduino-nano-esp32", "D2", "GPIO5"),
        ("board-arduino-nano-esp32", "A6", "GPIO13"),
        ("board-m5stack-core-s3", "G9.2", "GPIO9"),
        ("board-esp32-2432s028r", "IO27", "GPIO27"),
        ("board-esp32-c3-rust-1", "7", "GPIO7"),
        ("board-pi-pico-w", "GP15", "GPIO15"),
    ],
)
def test_the_names_on_the_boards(board: str, pin: str, gpio: str) -> None:
    result = _wokwi(board, {"led1": {"type": "wokwi-led"}}, f"esp:{pin} led1:A")
    assert result.project["parts"][0]["pin"] == gpio
    assert result.project["board"] == wokwi._board_id(board)


def test_the_drawings_and_the_import_agree_on_the_pins() -> None:
    """What a drawing prints by a pin is what a Wokwi diagram calls it."""
    from domiot import catalogue, editor

    art = editor.catalogue_data()["art"]
    for board, spec in catalogue.boards().items():
        for name, to, _x, _y in art[board]["pins"]:
            if to in spec.pins and "reserved" not in spec.pins[to]:
                assert wokwi._board_pin(board, name) == to, (board, name)
