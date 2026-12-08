from pathlib import Path

import pytest

from domiot.cli import main
from domiot.project import check_project

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "boite-aux-lettres"


def test_example_is_valid():
    result = check_project(EXAMPLE)
    assert result.issues == []
    assert result.project["name"] == "boite-aux-lettres"
    assert "semaine" in result.scenarios


def test_cli_check_example(capsys):
    assert main(["check", str(EXAMPLE)]) == 0
    out = capsys.readouterr().out
    assert "semaine: 7 day(s), 3 event rules, 4 checks" in out
    assert out.endswith("OK\n")


def _write(folder: Path, project: str, scenario: str | None = None) -> Path:
    (folder / "fw").mkdir(exist_ok=True)
    (folder / "domiot.yaml").write_text(project, encoding="utf-8")
    if scenario is not None:
        (folder / "scenarios").mkdir(exist_ok=True)
        (folder / "scenarios" / "s.yaml").write_text(scenario, encoding="utf-8")
    return folder


def _messages(folder: Path, severity: str | None = None) -> list[str]:
    return [
        f"{i.where}: {i.message}"
        for i in check_project(folder).issues
        if severity is None or i.severity == severity
    ]


def _has(messages: list[str], *fragments: str) -> bool:
    return any(all(f in m for f in fragments) for m in messages)


HEAD = """format: 1
name: demo
board: esp32-c3-devkitm-1
firmware: {platformio: fw}
"""
BASE = (
    HEAD
    + """parts:
  - {id: reed, type: reed_switch, pin: GPIO3, pull: down, wake: true}
  - {id: batt, type: li_ion_18650, capacity: 3000 mAh}
"""
)


def test_minimal_project_is_clean(tmp_path):
    assert check_project(_write(tmp_path, BASE)).issues == []


# --- The case tried in the review: everything below used to pass as "OK" ---------------


def test_board_that_is_not_emulated(tmp_path):
    project = BASE.replace("esp32-c3-devkitm-1", "esp32-c6-devkitc-1")
    assert _has(_messages(_write(tmp_path, project)), "board", "cannot be simulated yet")


def test_unknown_board_suggests_a_close_one(tmp_path):
    project = BASE.replace("esp32-c3-devkitm-1", "esp32-c3-devkit")
    assert _has(_messages(_write(tmp_path, project)), "did you mean 'esp32-c3-devkitm-1'")


def test_review_case(tmp_path):
    project = (
        HEAD
        + """parts:
  - {id: reed, type: reed_switch, pin: GPIO3, pull: down}
  - {id: far, type: led, pin: GPIO99}
  - {id: batt, type: li_ion_18650, capacity_mha: 3000 mAh}
"""
    )
    scenario = """format: 1
duration: 1d
events:
  - {at: day 9 00:00, do: reed.open}
  - {every: whenever you like, do: reed.open}
  - {at: "10:00", do: reed.explode}
checks:
  - this is not a check
"""
    result = check_project(_write(tmp_path, project, scenario))
    messages = [f"{i.where}: {i.message}" for i in result.issues]
    assert not result.ok
    assert _has(messages, "parts[1].pin", "GPIO99 does not exist")
    assert _has(messages, "parts[2]", "'capacity_mha', did you mean 'capacity'")
    assert _has(messages, "events[0].at", "after the end of the scenario (1d)")
    assert _has(messages, "events[1].every", "invalid 'every' 'whenever you like'")
    assert _has(messages, "events[2].do", "cannot 'explode', it can: open, close")
    assert _has(messages, "checks[0]", "invalid check 'this is not a check'")


def test_pin_used_twice_through_pins_and_a_bus(tmp_path):
    project = (
        BASE
        + """  - {id: custom, type: my_sensor, pins: {data: GPIO3}}
  - {id: gauge, type: max17048, bus: i2c0}
  - {id: gauge2, type: max17048, bus: i2c0}
  - {id: led, type: led, pin: GPIO6}
buses:
  i2c0: {type: i2c, sda: GPIO6, scl: GPIO7}
"""
    )
    (tmp_path / "parts").mkdir()
    (tmp_path / "parts" / "my_sensor.yaml").write_text("format: 1\n", encoding="utf-8")
    messages = _messages(_write(tmp_path, project))
    assert _has(messages, "parts[2].pins.data", "GPIO3 is already used by part 'reed'")
    assert _has(messages, "parts[5].pin", "GPIO6 is already used by bus 'i2c0' (sda)")
    assert len(messages) == 2  # two parts on one bus are not a conflict


def test_unknown_bus(tmp_path):
    project = BASE + "  - {id: gauge, type: max17048, bus: i2c9}\n"
    assert _has(_messages(_write(tmp_path, project)), "parts[2].bus", "unknown bus 'i2c9'")


# --- Board pins ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "part,severity,fragment",
    [
        (
            "{id: x, type: reed_switch, pin: GPIO2, pull: down}",
            "error",
            "will not start from flash",
        ),
        (
            "{id: x, type: push_button, pin: GPIO9, pull: down}",
            "error",
            "will not start from flash",
        ),
        ("{id: x, type: push_button, pin: GPIO9, pull: up}", "warning", "strapping pin"),
        ("{id: x, type: led, pin: GPIO8}", "warning", "drives the addressable RGB LED"),
        ("{id: x, type: led, pin: GPIO12}", "error", "is reserved"),
        ("{id: x, type: led, pin: GPIO21}", "warning", "serial console"),
        ("{id: x, type: reed_switch, pin: GPIO6, pull: down, wake: true}", "error", "cannot wake"),
        (
            "{id: x, type: voltage_divider, pin: GPIO6, r_top: 10 kohm, r_bottom: 10 kohm}",
            "error",
            "needs an analog input",
        ),
        (
            "{id: x, type: voltage_divider, pin: GPIO5, r_top: 10 kohm, r_bottom: 10 kohm}",
            "warning",
            "ADC2",
        ),
    ],
)
def test_board_pin_rules(tmp_path, part, severity, fragment):
    messages = _messages(_write(tmp_path, BASE + f"  - {part}\n"), severity)
    assert _has(messages, fragment), messages


def test_strapping_error_suggests_free_wake_pins(tmp_path):
    project = BASE + "  - {id: x, type: reed_switch, pin: GPIO2, pull: down, wake: true}\n"
    assert _has(
        _messages(_write(tmp_path, project)), "Free pins that fit: GPIO0, GPIO1, GPIO4, GPIO5"
    )


def test_parameters_are_checked_per_type(tmp_path):
    project = (
        HEAD
        + """parts:
  - {id: reed, type: reed_switch, pin: GPIO3}
  - {id: led, type: led, pin: GPIO4, colour: red}
  - {id: x, type: reed_swich, pin: GPIO5, pull: down}
"""
    )
    messages = _messages(_write(tmp_path, project))
    assert _has(messages, "parts[0]", "missing 'pull'", "Resistor that holds the pin")
    assert _has(messages, "parts[1]", "'colour', did you mean 'color'")
    assert _has(messages, "parts[2].type", "did you mean 'reed_switch'")


def test_power_links(tmp_path):
    project = BASE + "power:\n  - {from: panneau, to: batt}\n  - {from: batt, to: board.12v}\n"
    messages = _messages(_write(tmp_path, project))
    assert _has(messages, "power[0]", "unknown part 'panneau'")
    assert _has(messages, "power[1]", "has no rail '12v'")


def test_missing_firmware_folder(tmp_path):
    project = BASE.replace("platformio: fw", "platformio: nowhere")
    assert _has(_messages(_write(tmp_path, project)), "firmware.platformio", "does not exist")


# --- YAML -----------------------------------------------------------------------------------


def test_yaml_1_1_traps_are_gone(tmp_path):
    scenario = """format: 1
duration: 7d
start: 2027-01-11T00:00:00+01:00
events:
  - {every: day at 10:12, do: reed.open, for: 3s}
  - {at: 10:12, do: reed.close}
"""
    result = check_project(_write(tmp_path, BASE, scenario))
    assert result.issues == []
    assert result.scenarios["s"]["start"] == "2027-01-11T00:00:00+01:00"
    assert result.scenarios["s"]["events"][1]["at"] == "10:12"


def test_a_number_where_text_is_expected(tmp_path):
    project = BASE.replace("name: demo", "name: 2024")
    assert _has(_messages(_write(tmp_path, project)), "name", "put it in quotes")


def test_duplicate_key_is_an_error_with_its_line(tmp_path):
    project = BASE + "name: other\n"
    [issue] = check_project(_write(tmp_path, project)).issues
    assert "duplicate key 'name' (first on line 2)" in issue.message
    assert issue.line == 8


def test_every_issue_has_its_line(tmp_path):
    project = BASE + "  - {id: far, type: led, pin: GPIO99}\n"
    [issue] = check_project(_write(tmp_path, project)).issues
    assert issue.line == 8
    assert str(issue).startswith(f"{tmp_path / 'domiot.yaml'}:8: error: parts[2].pin: ")


# --- Scenarios ------------------------------------------------------------------------------


def _scenario(tmp_path, body: str) -> list[str]:
    return _messages(_write(tmp_path, BASE, "format: 1\nduration: 2d\n" + body))


def test_start_needs_a_time_zone(tmp_path):
    messages = _scenario(tmp_path, 'start: "2027-01-11T08:00:00"\n')
    assert _has(messages, "start", "needs a time zone")


def test_clock_times_count_from_the_start(tmp_path):
    body = """start: "2027-01-11T08:00:00+01:00"
events:
  - {at: "06:00", do: reed.open}
  - {at: "day 3 07:59", do: reed.open}
  - {at: "day 3 08:00", do: reed.open}
"""
    messages = _scenario(tmp_path, body)
    assert _has(messages, "events[0].at", "before the start")
    assert not _has(messages, "events[1]")
    assert _has(messages, "events[2].at", "after the end")


def test_weekday_needs_start(tmp_path):
    messages = _scenario(tmp_path, "events:\n  - {every: monday at 08:00, do: weather.cloudy}\n")
    assert _has(messages, "events[0].every", "needs 'start'")


def test_for_must_be_shorter_than_the_period(tmp_path):
    messages = _scenario(tmp_path, "events:\n  - {every: 1h, do: reed.open, for: 2h}\n")
    assert _has(messages, "events[0].for", "shorter than the repetition (1h)")


def test_event_needs_at_or_every_and_a_known_target(tmp_path):
    body = (
        "events:\n  - {do: reed.open}\n  - {at: 1h, do: trappe.open}\n  - {at: 1h, do: batt.open}\n"
    )
    messages = _scenario(tmp_path, body)
    assert _has(messages, "events[0]", "needs exactly one of 'at' or 'every'")
    assert _has(messages, "events[1].do", "unknown target 'trappe'")
    assert _has(messages, "events[2].do", "a li_ion_18650 has no scenario action")


def test_weather_is_a_world_target(tmp_path):
    assert (
        _scenario(tmp_path, "events:\n  - {at: day 2 00:00, do: weather.overcast, for: 1h}\n") == []
    )


@pytest.mark.parametrize(
    "check,fragment",
    [
        ("batt.voltage > 3.3 always", "needs its unit after the value, in V"),
        ("batt.voltage > 3 mA always", "is in V, not mA"),
        ("batt.temperature < 40 C always", "has no 'temperature', it has: voltage, soc, current"),
        ("reed.state == 1 V always", "has no unit"),
        ("batt.soc >= 20 % at day 5 00:00", "after the end"),
        ("ha_notification within 30s after reed.explode", "cannot 'explode'"),
        ("ha_notification within soon after reed.open", "invalid duration 'soon'"),
        ("nobody.voltage > 3 V always", "unknown target 'nobody'"),
    ],
)
def test_check_errors(tmp_path, check, fragment):
    messages = _scenario(tmp_path, f"checks:\n  - {check}\n")
    assert _has(messages, "checks[0]", fragment), messages


@pytest.mark.parametrize(
    "check",
    [
        "batt.voltage > 3.3 V always",
        "batt.voltage > 3300 mV always",
        "batt.soc >= 20 % at end",
        "batt.soc >= 20 % at day 2 12:00",
        "mqtt_message within 5s after reed.open",
    ],
)
def test_valid_checks(tmp_path, check):
    assert _scenario(tmp_path, f"checks:\n  - {check}\n") == []


def test_grammar_errors_are_found_even_when_the_project_is_broken(tmp_path):
    scenario = "format: 1\nduration: 1d\ncheckss: []\nevents:\n  - {every: often, do: x.y}\n"
    messages = _messages(_write(tmp_path, "format: 1\n", scenario))
    assert _has(messages, "missing 'board'")
    assert _has(messages, "unknown key 'checkss', did you mean 'checks'")
    assert _has(messages, "events[0].every", "invalid 'every'")


# --- The command ----------------------------------------------------------------------------


def test_cli_reports_errors_with_exit_code_1(tmp_path, capsys):
    folder = _write(tmp_path, BASE + "  - {id: far, type: led, pin: GPIO99}\n")
    assert main(["check", str(folder)]) == 1
    err = capsys.readouterr().err
    assert "domiot.yaml:8: error: parts[2].pin: GPIO99 does not exist" in err
    assert err.endswith("1 error, 0 warnings.\n")


def test_cli_warnings_pass_unless_strict(tmp_path, capsys):
    folder = _write(tmp_path, BASE + "  - {id: led, type: led, pin: GPIO8}\n")
    assert main(["check", str(folder)]) == 0
    assert capsys.readouterr().out.endswith("OK, 2 warnings\n")
    assert main(["check", "--strict", str(folder)]) == 1


@pytest.mark.parametrize(
    "project,scenario",
    [
        ("format: 1\nparts: text\npower: 3\nbuses: [1]\nfirmware: x\n", "format: 1\nevents: 2\n"),
        (
            "format: 1\nboard: 7\nparts: [1, x, {id: 3}, {id: a, type: led, pin: 5}]\n",
            "format: 1\nduration: 7\nstart: 3\nevents: [1, {at: 5, do: 6}]\nchecks: [1, '']\n",
        ),
        ("- a list\n", "just text\n"),
        ("a: [unclosed\n", "{\n"),
    ],
)
def test_broken_files_never_crash_the_checker(tmp_path, project, scenario):
    result = check_project(_write(tmp_path, project, scenario))
    assert not result.ok
    assert all(issue.line for issue in result.issues if issue.where)


# --- Values with their unit (ADR 0006) ---------------------------------------------------


@pytest.mark.parametrize(
    "value,fragment",
    [
        ("3000", "3000 needs its unit: write 3000 mAh"),
        ("3000 V", "is a voltage, it cannot be written in mAh"),
        ("50 mAh", "out of range: at least 100 mAh"),
        ("three", "is not a value with its unit, write it like"),
        ("3000 bananas", "unknown unit 'bananas'"),
    ],
)
def test_parameter_units(tmp_path, value, fragment):
    project = BASE.replace("capacity: 3000 mAh", f"capacity: {value}")
    assert _has(_messages(_write(tmp_path, project)), "parts[1].capacity", fragment)


def test_parameter_in_another_prefix(tmp_path):
    project = BASE.replace("capacity: 3000 mAh", "capacity: 3 Ah")
    assert check_project(_write(tmp_path, project)).issues == []


def test_high_divider_needs_a_capacitor(tmp_path):
    part = "  - {id: div, type: voltage_divider, pin: GPIO4, r_top: 1 Mohm, r_bottom: 1 Mohm"
    messages = _messages(_write(tmp_path, BASE + part + "}\n"), "warning")
    assert _has(messages, "parts[2]", "2000 kohm in total", "capacitor: 100 nF")
    with_cap = BASE + part + ", capacitor: 100 nF}\n"
    assert _messages(_write(tmp_path, with_cap)) == []


# --- Power links ---------------------------------------------------------------------------

POWER_PARTS = (
    BASE
    + """  - {id: sun, type: solar_panel, power: 1 W}
  - {id: charger, type: tp4056}
  - {id: ldo, type: ldo_ht7333}
  - {id: guard, type: dw01}
"""
)


def test_power_links_of_the_example_kind(tmp_path):
    project = POWER_PARTS + (
        "power:\n"
        "  - {from: sun, to: charger}\n"
        "  - {from: charger.bat, to: batt}\n"
        "  - {from: batt, to: ldo, limit: 500 mA}\n"
        "  - {from: ldo, to: board.3v3}\n"
        "  - {from: batt, to: guard.cell}\n"
    )
    assert _messages(_write(tmp_path, project)) == []


@pytest.mark.parametrize(
    "link,fragment",
    [
        ("{from: guard, to: ldo}", "'guard' has several outputs: write guard.cell or guard.out"),
        ("{from: ldo.in, to: batt}", "ldo.in is an input, not a source"),
        ("{from: sun.plus, to: charger}", "a solar_panel has no port 'plus', it has: out"),
        ("{from: reed, to: batt}", "'reed' (reed_switch) has no power connection"),
        ("{from: sun, to: charger, limit: 1 V}", "is a voltage, it cannot be written in mA"),
        ("{from: sun, to: chargeur}", "unknown part 'chargeur', did you mean 'charger'?"),
        ("sun -> charger", "expected keys and values"),
    ],
)
def test_power_link_errors(tmp_path, link, fragment):
    project = POWER_PARTS + f"power:\n  - {link}\n"
    assert _has(_messages(_write(tmp_path, project)), "power[0]", fragment)


def test_part_left_out_of_the_power_links(tmp_path):
    project = POWER_PARTS + "power:\n  - {from: sun, to: charger}\n"
    messages = _messages(_write(tmp_path, project), "warning")
    assert _has(messages, "parts[1]", "'batt' is not in any power link")


def test_home_assistant_config_folder(tmp_path):
    project = BASE + "services:\n  home_assistant: {config: ha}\n"
    folder = _write(tmp_path, project)
    assert _has(
        _messages(folder), "services.home_assistant.config", "ha/configuration.yaml does not exist"
    )
    (folder / "ha").mkdir()
    (folder / "ha" / "configuration.yaml").write_text("default_config:\n", encoding="utf-8")
    assert _messages(folder) == []


def test_board_files_use_units():
    from domiot import catalogue, units

    for board in catalogue.boards().values():
        for name, value in board.power.items():
            if value is not None:
                assert units.parse(value).base_unit == "A", (board.id, name)


# --- Time zone and Wi-Fi (phase 1 review, findings 22 and 24) --------------------------------


def test_a_named_time_zone(tmp_path):
    body = 'start: "2027-03-27T08:00:00"\ntimezone: Europe/Paris\n'
    assert _scenario(tmp_path, body) == []  # no offset needed with the zone
    body = 'start: "2027-03-27T08:00:00+01:00"\ntimezone: Europe/Paris\n'
    assert _scenario(tmp_path, body) == []
    body = 'start: "2027-03-29T08:00:00+01:00"\ntimezone: Europe/Paris\n'  # summer time
    assert _has(_scenario(tmp_path, body), "start", "does not match Europe/Paris", "+02:00")
    assert _has(_scenario(tmp_path, "timezone: Europe/Pariss\n"), "timezone", "unknown time zone")
    assert _has(_scenario(tmp_path, "timezone: Europe/Paris\n"), "timezone", "needs 'start'")


def test_the_end_follows_daylight_saving_time(tmp_path):
    # 2027-03-28 lasts 23 hours in Paris: day 3 08:59 is 46 h 59 min after the start
    body = """start: "2027-03-27T09:00:00+01:00"
timezone: Europe/Paris
duration: 47h
events:
  - {at: "day 3 08:59", do: reed.open}
  - {at: "day 3 09:00", do: reed.open}
"""
    messages = _messages(_write(tmp_path, BASE, "format: 1\n" + body))
    assert not _has(messages, "events[0]")
    assert _has(messages, "events[1].at", "after the end")
    # With the offset alone, days last 24 hours: day 3 08:59 is after the end
    fixed = body.replace("timezone: Europe/Paris\n", "")
    assert _has(_messages(_write(tmp_path, BASE, "format: 1\n" + fixed)), "events[0].at")


def test_wifi_section(tmp_path):
    assert check_project(_write(tmp_path, BASE + "wifi: {ssid: MaBox, channel: 6}\n")).issues == []
    messages = _messages(_write(tmp_path, BASE + "wifi: {ssid: MaBox, security: wpa2}\n"))
    assert _has(messages, "wifi.security", "WPA2 is not emulated yet")
    messages = _messages(_write(tmp_path, BASE + f"wifi: {{ssid: {'é' * 17}}}\n"))  # 34 bytes
    assert _has(messages, "wifi.ssid", "longer than 32 bytes")
    messages = _messages(_write(tmp_path, BASE + "wifi: {ssid: MaBox, channel: 14}\n"))
    assert _has(messages, "wifi.channel")
