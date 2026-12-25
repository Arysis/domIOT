"""Arduino's AVR boards (ADR 0025): what is wired, the examples' C++, the project's checks."""

from __future__ import annotations

from pathlib import Path

import pytest

from domiot import adc, avr, catalogue, wiring, yaml12
from domiot.newproject import create
from domiot.project import check_project
from domiot.yamltext import to_yaml

UNO = catalogue.boards()["arduino-uno"]


def test_printf_becomes_prints() -> None:
    text = '  Serial.printf("%d min %02d, %.1f °C\\n", a, b % 60, t);\n'
    assert avr.sketch(text, UNO).splitlines() == [
        "  Serial.print(a);",
        '  Serial.print(F(" min "));',
        "  if (b % 60 < 10) Serial.print('0');",
        "  Serial.print(b % 60);",
        '  Serial.print(F(", "));',
        "  Serial.print(t, 1);",
        '  Serial.println(F(" °C"));',
    ]


def test_a_printf_after_an_if_stays_one_statement() -> None:
    text = 'if (x) Serial.printf("%d, %s\\n", f(x, 1), s ? "a, b" : "c");'
    assert avr.sketch(text, UNO) == (
        'if (x) { Serial.print(f(x, 1)); Serial.print(F(", ")); Serial.println(s ? "a, b" : "c"); }'
    )


def test_the_esp32s_own_calls_go() -> None:
    text = (
        "void IRAM_ATTR f() {}\n  s.setPeriodHertz(50);\n  int mv = analogReadMilliVolts(BROCHE);\n"
    )
    assert avr.sketch(text, UNO) == "void f() {}\n  int mv = analogRead(BROCHE) * 5000L / 1023;\n"


def test_the_serial_ports() -> None:
    text = (
        "HardwareSerial serie_ecran(1);\n  serie_ecran.begin(9600, SERIAL_8N1, RX_ECRAN, TX_ECRAN);"
    )
    assert avr.sketch(text, UNO) == (
        "SoftwareSerial serie_ecran(RX_ECRAN, TX_ECRAN);\n  serie_ecran.begin(9600);"
    )
    mega = catalogue.boards()["arduino-mega-2560"]
    assert avr.sketch(text, mega).startswith("HardwareSerial& serie_ecran = Serial1;")


def test_what_the_emulator_is_told() -> None:
    project = {
        "board": "arduino-uno",
        "buses": {"spi0": {"type": "spi", "sclk": "D13", "mosi": "D11"}},
        "parts": [
            {"id": "a", "type": "servo", "pin": "D9"},
            {"id": "b", "type": "ws2812", "pin": "A1", "count": 8},
            {"id": "c", "type": "led", "pin": "D8"},
            {"id": "d", "type": "gps", "pins": {"tx": "D3"}, "uart": 1},
        ],
    }
    project["parts"][3]["pins"]["rx"] = "D4"
    told = wiring.wiring(project)
    assert told["pulse_pins"][-1] == 9
    assert [p["gpio"] for p in told["timing_pins"]] == [101]
    assert told["soft_uarts"] == [{"uart": 1, "baud": 9600, "tx": 3, "rx": 4}]
    assert told["soft_spi"] == {"sck": 13, "mosi": 11}


def test_the_megas_uarts_have_their_pins(tmp_path: Path) -> None:
    create(tmp_path / "p", "mega", None, "arduino")
    file = tmp_path / "p" / "domiot.yaml"
    project = yaml12.load(file.read_text(encoding="utf-8"))
    for pins, good in ({"rx": "D19", "tx": "D18"}, True), ({"rx": "D18", "tx": "D19"}, False):
        project["parts"] = [{"id": "a", "type": "gps", "uart": 1, "pins": pins}]
        file.write_text(to_yaml(project), encoding="utf-8")
        assert (not check_project(tmp_path / "p").issues) == good
        assert wiring.wiring(project)["soft_uarts"] == []


def test_the_pins_and_their_numbers() -> None:
    board = catalogue.boards()["arduino-mega-2560"]
    for pin in board.pins:
        assert board.pin_name(catalogue.pin_number(pin)) == pin
    assert catalogue.pin_number("A0") == 100
    assert adc.mv_to_raw(5000, "atmega328p", 100) == 4095


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"wifi": {"ssid": "x"}}, "no network"),
        ({"firmware": {"esphome": "x.yaml"}}, "ESPHome does not run"),
        ({"buses": {"i2c0": {"type": "i2c", "sda": "D2", "scl": "D3"}}}, "SDA is always A4"),
        ({"parts": [{"id": "a", "type": "led", "pin": "GPIO5"}]}, "GPIO5 does not exist"),
        ({"parts": [{"id": "a", "type": "potentiometer", "pin": "D5"}]}, "ADC pins: A0 to A5"),
        (
            {"parts": [{"id": "a", "type": "push_button", "pin": "D5", "pull": "down"}]},
            "no pull-down resistor",
        ),
    ],
)
def test_what_an_uno_does_not_have(tmp_path: Path, change: dict, said: str) -> None:
    create(tmp_path / "p", "uno", None, "arduino")
    file = tmp_path / "p" / "domiot.yaml"
    project = {**yaml12.load(file.read_text(encoding="utf-8")), **change}
    file.write_text(to_yaml(project), encoding="utf-8")
    issues = [str(i) for i in check_project(tmp_path / "p").issues]
    assert any(said in i for i in issues), issues
