import importlib.util
from pathlib import Path
from typing import Any

import pytest

from domiot import catalogue, guides
from domiot.newproject import TEMPLATES, create
from domiot.project import check_project

ROOT = Path(__file__).resolve().parents[1]
WITH_CODE = [n for n, g in guides.guides().items() if "code" in g]
SKETCH = """\
#include <Arduino.h>

// Au démarrage
void setup() {
  Serial.begin(115200);
  Serial.println("void loop() { }");  // }
}

void loop() {
}
"""
INI = "[env:esp32-c3]\nboard = esp32-c3-devkitm-1\nlib_deps =\n"
BUS = {"buses": {"i2c0": {"type": "i2c", "sda": "GPIO6", "scl": "GPIO7"}}}


def _tool() -> Any:
    spec = importlib.util.spec_from_file_location("run_guides", ROOT / "tools" / "run_guides.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _insert(part: dict, sketch: str = SKETCH, ini: str = INI, project: dict = BUS) -> Any:
    return guides.insert(part, project, sketch, ini, {})


def test_every_part_is_explained() -> None:
    assert set(guides.guides()) == set(catalogue.part_types())
    for name, guide in guides.guides().items():
        assert guide["use"] and guide["wiring"], name
        assert ("code" in guide) == ("test" in guide), name


@pytest.mark.parametrize("chip", ["c3", "s3", "esp32", "uno", "mega", "pico", "esp8266"])
@pytest.mark.parametrize("name", WITH_CODE)
def test_each_example_makes_a_project_the_check_takes(tmp_path: Path, name: str, chip: str) -> None:
    if not guides.runs_on(name, catalogue.boards()[TEMPLATES[chip].board].chip):
        pytest.skip(f"no example of {name} for this chip")
    tool = _tool()
    try:
        where = tool.write(tmp_path, name, chip)
    except tool.NoRoom:
        assert chip == "esp8266"
        pytest.skip(f"not enough pins for {name}")
    result = check_project(str(where))
    assert not [i for i in result.issues if i.severity == "error"]
    sketch = (where / "firmware/src/main.cpp").read_text(encoding="utf-8")
    assert "$" not in sketch and sketch.count("{") == sketch.count("}")
    # The shared loop: only the 28BYJ-48's steps wait, a millisecond each
    assert sketch.count("delay(") == (2 if name == "stepper_uln2003" else 1)


def test_the_example_goes_in_the_right_places() -> None:
    sketch, ini = _insert({"id": "lum", "type": "bh1750", "bus": "i2c0", "address": 0x5C})
    assert sketch.startswith("#include <Arduino.h>\n#include <Wire.h>\n#include <BH1750.h>\n\n")
    # The comment of setup() stays on it, and the braces of a string are no braces
    assert "unsigned long lecture_lum = 0;\n\n// Au démarrage\nvoid setup() {" in sketch
    assert '}");  // }\n\n  // lum : bh1750\n  Wire.begin(6, 7);' in sketch
    assert "BH1750 lum(0x5C);" in sketch
    assert "void loop() {\n  // lum : bh1750\n  if (millis()" in sketch and sketch.endswith(
        "  }\n}\n"
    )
    assert ini == INI + "  claws/BH1750@^1.3.0\n"


def test_a_second_part_shares_the_bus_and_the_library() -> None:
    first = _insert({"id": "a", "type": "aht20", "bus": "i2c0"})
    sketch, ini = _insert({"id": "b", "type": "bme280", "bus": "i2c0"}, *first)
    assert sketch.count("Wire.begin(") == 1 and sketch.count("#include <Wire.h>") == 1
    again, same = _insert(
        {"id": "c", "type": "bme280", "bus": "i2c0", "address": 0x77}, sketch, ini
    )
    assert same == ini and "c.begin(0x77" in again


def test_a_part_already_in_the_program_is_refused(tmp_path: Path) -> None:
    create(tmp_path / "p", "c3", None, "arduino")
    sketch = (tmp_path / "p/firmware/src/main.cpp").read_text(encoding="utf-8")
    for part in ({"id": "bouton", "type": "push_button", "pin": "GPIO3", "pull": "up"},
                 {"id": "voyant", "type": "led", "pin": "GPIO10"}):  # fmt: skip
        with pytest.raises(guides.GuideError, match="already"):
            _insert(part, sketch)
    once = _insert({"id": "salon", "type": "dht22", "pin": "GPIO4"}, sketch)
    with pytest.raises(guides.GuideError, match="already"):
        _insert({"id": "salon", "type": "dht22", "pin": "GPIO4"}, *once)
    # DHT22 is the library's constant, not the part named dht22
    _insert({"id": "dht22", "type": "dht22", "pin": "GPIO5"}, *once)


def test_levels_modes_and_optional_pins_follow_the_drawing() -> None:
    reed = {"id": "porte", "type": "reed_switch", "pin": "GPIO5", "pull": "down"}
    assert "pinMode(BROCHE_PORTE, INPUT_PULLDOWN);" in _insert(reed)[0]
    assert "pinMode(BROCHE_PORTE, INPUT);" in _insert({**reed, "pull_resistor": "100 kohm"})[0]
    assert "== HIGH;" in _insert(reed)[0]
    assert "== LOW;" in _insert({**reed, "pull": "up"})[0]
    assert (
        "marche_r ? LOW : HIGH"
        in _insert({"id": "r", "type": "relay", "pin": "GPIO5", "active": "low"})[0]
    )
    motor: dict = {"id": "m", "type": "dc_motor", "pins": {"in1": "GPIO4", "in2": "GPIO5"}}
    assert "analogWrite" not in _insert(motor)[0]
    motor["pins"]["ena"] = "GPIO1"
    assert "analogWrite(1," in _insert(motor)[0]
    assert "tone(" in _insert({"id": "b", "type": "buzzer", "pin": "GPIO4", "kind": "passive"})[0]
    assert "Servo switch_;" in _insert({"id": "switch", "type": "servo", "pin": "GPIO4"})[0]


def test_what_cannot_be_inserted_says_why() -> None:
    with pytest.raises(guides.GuideError, match="to the board first"):
        _insert({"id": "x", "type": "dht22"})
    with pytest.raises(guides.GuideError, match="to the board first"):
        _insert({"id": "x", "type": "bme280"})
    with pytest.raises(guides.GuideError, match="no example yet"):
        _insert({"id": "x", "type": "tp4056"})
    with pytest.raises(guides.GuideError, match="does not work on"):
        _insert(
            {"id": "x", "type": "speaker", "pins": {"ws": "GPIO4", "sck": "GPIO5", "din": "GPIO6"}}
        )
    with pytest.raises(guides.GuideError, match=r"void loop\(\)"):
        _insert({"id": "x", "type": "led", "pin": "GPIO4"}, "void setup() {}\n")


def test_libraries_in_the_ways_platformio_takes_them() -> None:
    add = guides.add_libraries
    assert add("[env:a]\nlib_deps = x/One@1, y/Two\n", ["z/Three@2"]) == (
        "[env:a]\nlib_deps =\n  x/One@1\n  y/Two\n  z/Three@2\n"
    )
    assert add("[env:a]\nboard = b\n\n[env:c]\n", ["z/Three"]) == (
        "[env:a]\nboard = b\nlib_deps =\n  z/Three\n\n[env:c]\n"
    )
    ini = "[env:a]\nlib_deps =\n  ; une\n  z/three@1\nboard = b\n"
    assert add(ini, ["other/Three@2"]) == ini
    assert "  z/three@1\n  y/Two\nboard = b" in add(ini, ["y/Two"])


def test_windows_line_ends_stay() -> None:
    sketch, _ = _insert({"id": "x", "type": "led", "pin": "GPIO4"}, SKETCH.replace("\n", "\r\n"))
    assert sketch.count("\n") == sketch.count("\r\n")
