from pathlib import Path

import pytest

from domiot.cli import main
from domiot.project import check_project, parse_duration

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "boite-aux-lettres"


def test_example_is_valid():
    result = check_project(EXAMPLE)
    assert result.ok, [str(i) for i in result.issues]
    assert result.project["name"] == "boite-aux-lettres"
    assert "semaine" in result.scenarios


def test_cli_check_example(capsys):
    assert main(["check", str(EXAMPLE)]) == 0
    assert "OK" in capsys.readouterr().out


@pytest.mark.parametrize("text,seconds", [("7d", 604800), ("250ms", 0.25), ("1.5h", 5400)])
def test_parse_duration(text, seconds):
    assert parse_duration(text) == pytest.approx(seconds)


def test_parse_duration_rejects_garbage():
    with pytest.raises(ValueError):
        parse_duration("seven days")


def _write(folder: Path, project: str, scenario: str | None = None) -> Path:
    (folder / "fw").mkdir()
    (folder / "domiot.yaml").write_text(project, encoding="utf-8")
    if scenario is not None:
        (folder / "scenarios").mkdir()
        (folder / "scenarios" / "s.yaml").write_text(scenario, encoding="utf-8")
    return folder


BASE = """format: 1
name: demo
board: esp32-c3-devkitm-1
firmware: {platformio: fw}
parts:
  - {id: reed, type: reed_switch, pin: GPIO2}
"""


def test_duplicate_pin_and_unknown_power_node(tmp_path):
    project = BASE + "  - {id: led, type: led, pin: GPIO2}\npower:\n  - panneau -> board.3v3\n"
    messages = [i.message for i in check_project(_write(tmp_path, project)).issues]
    assert any("GPIO2 already used" in m for m in messages)
    assert any("unknown part 'panneau'" in m for m in messages)


def test_unknown_event_target(tmp_path):
    scenario = "format: 1\nduration: 1d\nevents:\n  - {every: 1h, do: trappe.open}\n"
    messages = [i.message for i in check_project(_write(tmp_path, BASE, scenario)).issues]
    assert messages == ["unknown target 'trappe'"]


def test_schema_error_is_reported(tmp_path):
    messages = [i.message for i in check_project(_write(tmp_path, "format: 2\nname: x\n")).issues]
    assert messages
