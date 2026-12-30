import gzip
import json
import re
from pathlib import Path

import pytest

from domiot import editor, world, wsock, yaml12
from domiot.editor import Project, Server
from domiot.project import check_project
from domiot.yamltext import header_of, patch, plain, to_yaml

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
        # The code editor's styles: this page's number, another one each time
        nonce = re.search(rb'nonce="([^"{]+)"', page[2])
        assert nonce and f"'nonce-{nonce[1].decode()}'" in page[1]["Content-Security-Policy"]
        again = server._page("GET", "/", {"host": f"127.0.0.1:{server.port}"})
        assert again is not None and nonce[1] not in again[2]
        led = server._page("GET", "/art/led-red.svg", {"host": f"127.0.0.1:{server.port}"})
        assert led is not None and led[0] == "200 OK" and b"<svg" in led[2]
        assert "default-src 'none'" in led[1]["Content-Security-Policy"]
        lost = server._page("GET", "/art/../edit.html", {"host": f"127.0.0.1:{server.port}"})
        assert lost is None or lost[0] != "200 OK"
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


# --- The studio's look: a drawing, French words and every connector for every part ------


def test_every_part_and_board_has_its_drawing_and_its_pins() -> None:
    data = editor.catalogue_data()
    for name, t in data["parts"].items():
        file = "led-red" if name == "led" else name
        assert f"/art/{file}.svg" in editor.ART, name
        got = {to for _label, to, _x, _y in data["art"][name]["pins"]}
        want = {f"role:{r.rstrip('?')}" for r in t["roles"]} | {f"port:{p}" for p in t["ports"]}
        if t["pin"] != "none":
            want.add("pin")
        want |= {f"out:{o}" for o in t["outputs"] + t["channels"]}
        if t["bus"] == "i2c":
            want |= {"bus:sda", "bus:scl"}
        if t["bus"] == "spi":
            want |= {"bus:mosi", "bus:sclk"}
        assert want <= got, f"{name}: no connector for {want - got}"
    for name, b in data["boards"].items():
        assert f"/art/{name}.svg" in editor.ART, name
        got = {to for _label, to, _x, _y in data["art"][name]["pins"]}
        assert set(b["rails"]) <= got, name
        lost = {pin for pin in b["pins"] if "reserved" not in b["pins"][pin]} - got
        assert not lost, f"{name}: {lost}"


def test_every_word_of_the_catalogue_is_in_french() -> None:
    data = editor.catalogue_data()
    words = data["words"]
    for name, t in data["parts"].items():
        assert words["parts"][name]["group"] in words["groups"], name
        assert set(t["params"]) <= set(words["params"]), name
        assert set(t["actions"]) <= set(words["actions"]), name
        for spec in t["params"].values():
            texts = {v for v in spec.get("enum", []) if isinstance(v, str) and v.isalpha()}
            assert texts <= set(words["values"]), name
    assert set(words["parts"]) == set(data["parts"])
    assert set(words["world"]) == set(words["defaults"]) == set(world.QUANTITIES)
    assert words["defaults"] == world.DEFAULTS


def test_saving_only_the_places_keeps_the_files_comments(tmp_path: Path) -> None:
    text = (ROOT / "examples" / "boite-aux-lettres-esphome" / "domiot.yaml").read_text(
        encoding="utf-8"
    )
    (tmp_path / "domiot.yaml").write_text(text, encoding="utf-8")
    project = editor.Project(tmp_path)
    now = project.load()
    project.save(now["project"], {"v": 2, "nodes": {"board": {"x": 8, "y": 0}}}, now["header"])
    assert (tmp_path / "domiot.yaml").read_text(encoding="utf-8") == text
    assert project.load()["layout"]["nodes"]["board"]["x"] == 8
    now["project"]["parts"].pop()
    project.save(now["project"], {}, now["header"])
    assert "id: regulateur" not in (tmp_path / "domiot.yaml").read_text(encoding="utf-8")


def test_the_compilers_errors_are_found_in_the_projects_files(tmp_path: Path) -> None:
    source = tmp_path / "firmware" / "src" / "main.cpp"
    source.parent.mkdir(parents=True)
    source.write_text("void loop() {}\n", encoding="utf-8")
    (tmp_path / "firmware" / "platformio.ini").write_text("[env:x]\n", encoding="utf-8")
    out = f"""\
Compiling .pio/build/x/src/main.cpp.o
src/main.cpp: In function 'void loop()':
src/main.cpp:25:12: error: expected ';' before '}}' token
src/main.cpp:25:12: error: expected ';' before '}}' token
src/main.cpp:9:1: warning: unused variable
{source}:3:10: fatal error: DHT.h: No such file or directory
/opt/framework/cores/esp32/Arduino.h:4:2: error: not in the project
../../outside.cpp:1:1: error: neither
*** [.pio/build/x/src/main.cpp.o] Error 1
"""
    where = "firmware/src/main.cpp"
    assert editor.build_errors(out, tmp_path) == [
        {"file": where, "line": 25, "col": 12, "message": "expected ';' before '}' token"},
        {"file": where, "line": 3, "col": 10, "message": "DHT.h: No such file or directory"},
    ]


def test_a_problem_has_its_line_in_the_file_with_its_comments(tmp_path: Path) -> None:
    text = (
        "# Top\nformat: 1\nname: essai\nboard: esp32-c3-devkitm-1\n# A comment inside\n"
        "parts:\n  - id: voyant\n    type: led\n    pin: GPIO99\n"
    )
    (tmp_path / "domiot.yaml").write_text(text, encoding="utf-8")
    project = Project(tmp_path)
    loaded = project.load()
    (issue,) = [i for i in project.check(loaded["project"], loaded["header"]) if i["where"]]
    assert text.splitlines()[issue["line"] - 1] == "    pin: GPIO99"


HAND = """\
# My house
# (kept)

format: 1   # the file's version
name: maison
board: esp32-c3-devkitm-1

# The buses
buses:
  i2c0: {type: i2c, sda: GPIO4, scl: GPIO5}  # short wires
parts:
  # The front door
  - id: porte
    type: reed_switch
    pin: GPIO3  # red wire

  # The living room
  - id: lampe
    type: led
    # moved in March
    pin: GPIO10
# the end
"""


def _hand(tmp_path: Path) -> tuple[Project, dict]:
    (tmp_path / "domiot.yaml").write_text(HAND, encoding="utf-8")
    project = Project(tmp_path)
    return project, project.load()


def test_saving_the_plan_keeps_the_comments(tmp_path: Path) -> None:
    project, loaded = _hand(tmp_path)
    plan = loaded["project"]
    plan["parts"][1]["pin"] = "GPIO6"
    plan["parts"][0]["id"] = "entree"
    plan["parts"].append({"type": "button", "id": "bouton", "pin": "GPIO9"})
    plan["buses"]["i2c0"]["scl"] = "GPIO7"
    project.save(plan, {}, loaded["header"])
    text = (tmp_path / "domiot.yaml").read_text(encoding="utf-8")
    wanted = (
        HAND.replace("GPIO10", "GPIO6").replace("id: porte", "id: entree")
        .replace("scl: GPIO5", "scl: GPIO7")
        .replace("# the end", "\n  - id: bouton\n    type: button\n    pin: GPIO9\n# the end")
    )  # fmt: skip
    assert text == wanted


def test_a_part_taken_off_the_plan_takes_its_own_comment_only(tmp_path: Path) -> None:
    project, loaded = _hand(tmp_path)
    del loaded["project"]["parts"][0]
    text = project.text(loaded["project"], loaded["header"])
    assert "front door" not in text and "red wire" not in text
    for kept in ("# My house", "# The buses", "# short wires", "# The living room", "# the end"):
        assert kept in text
    del loaded["project"]["parts"][0]
    text = project.text(loaded["project"], loaded["header"])
    assert yaml12.load(text)["parts"] == [] and "# The buses" in text


def test_yaml_that_cannot_be_changed_in_place_is_written_whole() -> None:
    text = "format: 1\nparts:\n  - {id: a, pins: &p {k1: GPIO1}}\n  - {id: b, pins: *p}\n"
    plan = plain(yaml12.load(text))
    plan["parts"][0]["pins"]["k1"] = "GPIO2"
    assert yaml12.load(patch(text, plan)) == plan


@pytest.mark.parametrize("folder", EXAMPLES, ids=[p.name for p in EXAMPLES])
def test_any_change_of_the_plan_is_read_back(folder: Path) -> None:
    text = (folder / "domiot.yaml").read_text(encoding="utf-8")
    start = plain(yaml12.load(text))
    for index, part in enumerate(start["parts"]):
        for change in ("remove", "rename", "add", *(k for k in part if k != "id")):
            plan = json.loads(json.dumps(start))
            if change == "remove":
                del plan["parts"][index]
            elif change == "rename":
                plan["parts"][index]["id"] = "autre"
            elif change == "add":
                plan["parts"].insert(index, {"id": "neuf", "type": "led", "pin": "GPIO2"})
            else:
                del plan["parts"][index][change]
            changed = patch(text, plan, header_of(text))
            assert yaml12.load(changed) == plan
            assert changed.startswith(header_of(text))


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("parts: [1, 2]", "line 2: parts.1: expected keys and values"),
        ("parts: {a: 1}", "line 2: parts: expected a list"),
        ("buses: {b: 3.5}", "line 2: buses.b: expected keys and values"),
        ("power: 3", "line 2: power: expected a list"),
    ],
)
def test_a_plan_of_the_wrong_shape_opens_as_text_and_is_not_erased(
    tmp_path: Path, text: str, said: str
) -> None:
    text = f"format: 1\n{text}\n"
    (tmp_path / "domiot.yaml").write_text(text, encoding="utf-8")
    server = Server(Project(tmp_path))
    try:
        hello = server.handle({"cmd": "hello"})
        assert said in hello["broken"]
        with pytest.raises(editor.EditorError, match="fix domiot.yaml in Code first"):
            server.handle({"cmd": "save", "project": hello["project"], "layout": {}})
    finally:
        server.close()
    assert (tmp_path / "domiot.yaml").read_text(encoding="utf-8") == text
    assert not check_project(tmp_path).ok


def test_a_file_changed_elsewhere_is_not_saved_over(tmp_path: Path) -> None:
    project, _ = _hand(tmp_path)
    server = Server(project)
    try:
        hello = server.handle({"cmd": "hello"})
        plan, base = hello["project"], hello["version"]
        plan["name"] = "ici"
        save = {"cmd": "save", "project": plan, "layout": {}, "header": hello["header"]}
        (tmp_path / "domiot.yaml").write_text(HAND + "# there\n", encoding="utf-8")
        with pytest.raises(editor.Conflict):
            server.handle({**save, "base": base})
        assert "# there" in (tmp_path / "domiot.yaml").read_text(encoding="utf-8")
        version = server.handle(save)["version"]  # the page chose its own
        assert server.handle({**save, "base": version})["version"] == version

        new = {"cmd": "write_file", "path": "notes.md", "base": None}
        version = server.handle({**new, "text": "a"})["version"]
        with pytest.raises(editor.Conflict):
            server.handle({**new, "text": "b"})
        server.handle({**new, "text": "b", "base": version})
    finally:
        server.close()


def test_the_pages_files_are_compressed_and_sent_once(tmp_path: Path) -> None:
    server = Server(Project(tmp_path))
    try:
        host = {"host": f"127.0.0.1:{server.port}"}
        plain = server._page("GET", "/edit.js", host)
        packed = server._page("GET", "/edit.js", {**host, "accept-encoding": "gzip, br"})
        assert plain is not None and packed is not None
        assert packed[1]["Content-Encoding"] == "gzip" and "Content-Encoding" not in plain[1]
        assert gzip.decompress(packed[2]) == plain[2] and len(packed[2]) < len(plain[2]) / 2
        same = server._page("GET", "/edit.js", {**host, "if-none-match": plain[1]["ETag"]})
        assert same is not None and same[0] == "304 Not Modified" and same[2] == b""
        # The page itself has its own number each time
        page = server._page("GET", "/", {**host, "if-none-match": "*"})
        assert page is not None and page[0] == "200 OK" and "ETag" not in page[1]
    finally:
        server.close()
