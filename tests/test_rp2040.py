"""The Raspberry Pi Pico (ADR 0027): what domiot tells its emulator, what it refuses, and
the C++ of the examples for its core."""

from __future__ import annotations

from pathlib import Path

import pytest

from domiot import adc, catalogue, guides, rp2040, wiring, yaml12
from domiot.emulator import CHIPS, SetupError, qemu_command, ready_flash
from domiot.newproject import create
from domiot.project import check_project
from domiot.yamltext import to_yaml

PICO = catalogue.boards()["raspberry-pi-pico"]
I2C0 = {"type": "i2c", "sda": "GPIO4", "scl": "GPIO5"}
I2C1 = {"type": "i2c", "sda": "GPIO26", "scl": "GPIO27"}


def _issues(folder: Path, change: dict) -> list[str]:
    create(folder, "pico", None, "arduino")
    file = folder / "domiot.yaml"
    project = {**yaml12.load(file.read_text(encoding="utf-8")), **change}
    file.write_text(to_yaml(project), encoding="utf-8")
    return [str(i) for i in check_project(folder).issues]


def test_a_serial_port_gets_its_pins_before_it_starts() -> None:
    text = "HardwareSerial gps(1);\n  gps.begin(9600, SERIAL_8N1, RX_GPS, TX_GPS);\n"
    assert rp2040.sketch(text, PICO).splitlines() == [
        "SerialUART& gps = Serial1;",
        "  gps.setRX(RX_GPS);",
        "  gps.setTX(TX_GPS);",
        "  gps.begin(9600);",
    ]


def test_what_the_esp32_alone_has_is_said_another_way() -> None:
    assert rp2040.sketch("int mv = analogReadMilliVolts(A);", PICO) == (
        "int mv = analogRead(A) * 3300L / 1023;"
    )
    assert rp2040.sketch("x.setPeriodHertz(50);\nx.attach(3);\n", PICO) == "x.attach(3);\n"
    assert rp2040.sketch("void IRAM_ATTR f() {}", PICO) == "void f() {}"


def test_the_pins_say_which_bus_it_is() -> None:
    assert PICO.unit_of("i2c", I2C0) == 0
    assert PICO.unit_of("i2c", I2C1) == 1
    assert PICO.unit_of("i2c", {"sda": "GPIO4", "scl": "GPIO27"}) is None
    part = {"id": "x", "type": "bme280", "bus": "b"}
    project = {"board": PICO.id, "parts": [part], "buses": {"b": I2C1}}
    v = guides.values(part, project)
    assert guides._begin_bus(part, v, PICO).splitlines() == [
        "Wire1.setSDA(26);", "Wire1.setSCL(27);", "Wire1.begin();",
    ]  # fmt: skip


def test_a_board_only_offers_the_pins_it_has() -> None:
    xiao = catalogue.boards()["xiao-rp2040"]
    assert xiao.chip == "rp2040"
    assert xiao.units["i2c"][1] == {"sda": ["GPIO2", "GPIO6", "GPIO26"],
                                    "scl": ["GPIO3", "GPIO7", "GPIO27"]}  # fmt: skip
    assert xiao.pins["GPIO29"]["adc"] == 1 and adc.channel("rp2040", 29) == 3
    assert "GPIO25" not in catalogue.boards()["raspberry-pi-pico-w"].pins


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"services": {"mqtt": {}}}, "has no network"),
        ({"firmware": {"esphome": "x.yaml"}}, "ESPHome does not run on"),
        ({"buses": {"b": {**I2C0, "sda": "GPIO5", "scl": "GPIO4"}}}, "SDA is one of GPIO0, GPIO4"),
        ({"buses": {"b": {**I2C0, "scl": "GPIO27"}}}, "belong to two different I2Cs"),
        (
            {"buses": {"a": I2C0, "b": {"type": "i2c", "sda": "GPIO8", "scl": "GPIO9"}}},
            "belong to the same I2C",
        ),
        (
            {"parts": [{"id": "g", "type": "gps", "pins": {"tx": "GPIO2", "rx": "GPIO1"}}]},
            "TX of UART1 is one of GPIO0",
        ),
    ],
)
def test_what_a_pico_refuses(tmp_path: Path, change: dict, said: str) -> None:
    issues = _issues(tmp_path / "p", change)
    assert any(said in i for i in issues), issues


def test_two_i2c_buses_on_their_own_pins(tmp_path: Path) -> None:
    issues = _issues(tmp_path / "p", {"buses": {"a": I2C0, "b": I2C1}})
    assert not [i for i in issues if "error" in i], issues


def test_a_state_machine_plays_what_is_timed() -> None:
    project = {
        "board": PICO.id,
        "parts": [
            {"id": "s", "type": "servo", "pin": "GPIO6"},
            {"id": "r", "type": "ws2812", "pin": "GPIO7"},
            {"id": "g", "type": "gps", "pins": {"tx": "GPIO0", "rx": "GPIO1"}},
        ],
    }
    told = wiring.wiring(project)
    assert told["pulse_pins"] == [6]
    assert told["timing_pins"] == [{"gpio": 7, "gap_us": 50}]
    assert told["soft_uarts"] == []  # the chip's own


def test_its_emulator_takes_the_program_as_it_is(tmp_path: Path) -> None:
    program = tmp_path / "firmware.bin"
    program.write_bytes(b"\0" * 300)
    chip = CHIPS["rp2040"]
    assert ready_flash(program, tmp_path, chip) == program
    with pytest.raises(SetupError, match=r"give its \.bin file"):
        ready_flash(Path(__file__), tmp_path, chip)
    command = qemu_command(Path("domiot-rp2040"), program, tmp_path, 5, link="bridge", chip=chip)
    assert command == ["domiot-rp2040", "--port", "5", str(program)]
