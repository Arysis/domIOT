import json
from pathlib import Path

import pytest

from domiot import editor, wsock, yaml12
from domiot.editor import Project, Server, to_yaml

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = sorted(p.parent for p in (ROOT / "examples").glob("*/domiot.yaml"))


@pytest.mark.parametrize("folder", EXAMPLES, ids=[p.name for p in EXAMPLES])
def test_every_example_comes_back_the_same_from_the_editor(folder: Path) -> None:
    loaded = Project(folder).load()
    text = to_yaml(loaded["project"], loaded["header"])
    assert yaml12.load(text) == yaml12.load((folder / "domiot.yaml").read_text(encoding="utf-8"))
    assert text.startswith(loaded["header"])


def test_the_yaml_reads_as_a_person_writes_it() -> None:
    project = {
        "parts": [{"id": "bme", "type": "bme280", "bus": "i2c0", "address": 0x76}],
        "board": "esp32-c3-devkitm-1",
        "name": "essai",
        "format": 1,
        "buses": {"i2c0": {"type": "i2c", "sda": "GPIO6", "scl": "GPIO7"}},
        "power": [{"from": "batterie", "to": "board.3v3"}],
        "services": {"mosquitto": {}, "home_assistant": {"config": "home-assistant"}},
        "wifi": {"ssid": "yes"},
    }
    assert to_yaml(project) == (
        "format: 1\n"
        "name: essai\n"
        "board: esp32-c3-devkitm-1\n"
        "buses:\n"
        "  i2c0: {type: i2c, sda: GPIO6, scl: GPIO7}\n"
        "parts:\n"
        "  - id: bme\n"
        "    type: bme280\n"
        "    bus: i2c0\n"
        "    address: 0x76\n"
        "power:\n"
        "  - {from: batterie, to: board.3v3}\n"
        "wifi:\n"
        '  ssid: "yes"\n'
        "services:\n"
        "  mosquitto: {}\n"
        "  home_assistant: {config: home-assistant}\n"
    )


def test_a_new_folder_starts_empty_and_saves(tmp_path: Path) -> None:
    project = Project(tmp_path / "Mon Salon", board="esp32-s3-devkitc-1")
    loaded = project.load()
    assert loaded["exists"] is False
    assert loaded["project"] == {
        "format": 1, "name": "mon-salon", "board": "esp32-s3-devkitc-1", "parts": []
    }  # fmt: skip
    draft = dict(loaded["project"], parts=[{"id": "b", "type": "push_button", "pin": "GPIO2"}])
    issues = project.check(draft)
    assert any(i["where"] == "parts[0].pull" or "pull" in i["message"] for i in issues), issues
    draft["parts"][0]["pull"] = "up"
    saved = project.save(draft, {"parts": {"b": {"x": 10, "y": 20}}})
    assert saved == ["domiot.yaml", "editor.json"]
    again = project.load()
    assert again["project"]["parts"][0]["pull"] == "up"
    assert again["layout"] == {"parts": {"b": {"x": 10, "y": 20}}}


def test_the_draft_is_checked_by_domiot_checks_rules(tmp_path: Path) -> None:
    issues = Project(tmp_path).check(
        {"format": 1, "name": "x", "board": "esp32-c3-devkitm-1", "firmware": {"binary": "x.bin"},
         "parts": [{"id": "a", "type": "led", "pin": "GPIO10"},
                   {"id": "b", "type": "led", "pin": "GPIO10"}]}
    )  # fmt: skip
    errors = [i["where"] for i in issues if i["severity"] == "error"]
    assert "parts[1].pin" in errors and "parts[0].pin" not in errors


def test_the_catalogue_has_the_boards_and_the_parts() -> None:
    data = editor.catalogue_data()
    assert data["parts"]["tft"]["bus"] == "spi"
    assert "cs" in data["parts"]["tft"]["roles"]
    assert data["boards"]["esp32-c3-devkitm-1"]["pins"]["GPIO9"]["boot_level"] == "high"
    json.dumps(data)


def test_the_palette_has_the_parts_of_batch_a() -> None:
    parts = editor.catalogue_data()["parts"]
    batch_a = ["vibration_sensor", "touch_sensor", "flame_sensor", "tilt_switch",
               "sound_sensor", "soil_moisture", "rain_sensor", "mq2", "mq135", "scd40",
               "solenoid_valve"]  # fmt: skip
    assert all(name in parts for name in batch_a)
    assert parts["scd40"]["bus"] == "i2c"


def test_the_server_wants_its_token_and_its_host(tmp_path: Path) -> None:
    server = Server(Project(tmp_path))
    try:
        base = f"ws://127.0.0.1:{server.port}{editor.PATH}"
        with pytest.raises(wsock.HandshakeError):
            wsock.connect(base + "?token=wrong")
        conn = wsock.connect(f"{base}?token={server.token}")
        conn.send(json.dumps({"id": 1, "cmd": "hello"}))
        reply = json.loads(conn.receive())
        assert reply["ok"] and reply["id"] == 1 and "tft" in reply["catalogue"]["parts"]
        conn.send(json.dumps({"id": 2, "cmd": "save", "project": reply["project"]}))
        assert json.loads(conn.receive())["saved"] == ["domiot.yaml", "editor.json"]
        conn.send(json.dumps({"id": 3, "cmd": "run"}))
        assert json.loads(conn.receive())["ok"] is False
        conn.close()
        page = server._page("GET", "/", {"host": f"127.0.0.1:{server.port}"})
        assert page is not None and page[0] == "200 OK"
        assert server._page("GET", "/", {"host": "evil.example"})[0] == "403 Forbidden"
    finally:
        server.close()


def test_a_new_part_with_no_settings_yet_and_an_empty_list() -> None:
    text = to_yaml({"format": 1, "name": "vide", "board": "esp32-c3-devkitm-1", "parts": []})
    assert "parts: []\n" in text
    assert yaml12.load(text)["parts"] == []


def test_the_pins_come_right_after_the_type_and_units_are_not_quoted() -> None:
    part = {
        "id": "r",
        "type": "reed_switch",
        "pull": "down",
        "pull_resistor": "100 kohm",
        "pin": "GPIO5",
    }
    text = to_yaml({"parts": [part]})
    assert text == (
        "parts:\n"
        "  - id: r\n"
        "    type: reed_switch\n"
        "    pin: GPIO5\n"
        "    pull: down\n"
        "    pull_resistor: 100 kohm\n"
    )


def test_a_wokwi_diagram_comes_to_the_page_and_nothing_is_written(tmp_path: Path) -> None:
    from test_wokwi import DIAGRAM

    server = Server(Project(tmp_path))
    try:
        reply = server.handle({"cmd": "import_wokwi", "diagram": json.dumps(DIAGRAM)})
        assert reply["project"]["parts"] and reply["project"]["board"]
        assert isinstance(reply["notes"], list)
        assert not (tmp_path / "domiot.yaml").exists()
        with pytest.raises(editor.EditorError, match="not JSON"):
            server.handle({"cmd": "import_wokwi", "diagram": "{"})
    finally:
        server.close()


def test_a_run_needs_a_project_without_errors_and_takes_only_run_commands(tmp_path: Path) -> None:
    server = Server(Project(tmp_path))
    try:
        draft = {"format": 1, "name": "x", "board": "esp32-c3-devkitm-1", "parts": []}
        with pytest.raises(editor.EditorError, match="fix the problems first"):
            server.handle({"cmd": "run_start", "project": draft})
        with pytest.raises(editor.EditorError, match="does not take"):
            server.handle({"cmd": "run_cmd", "run": {"cmd": "stop"}})
        with pytest.raises(editor.EditorError, match="no run is going"):
            server.handle({"cmd": "run_cmd", "run": {"cmd": "state"}})
        assert server.project.load()["scenarios"] == []
    finally:
        server.close()
