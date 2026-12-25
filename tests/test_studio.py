"""The studio (phase 4): the folder of projects and each project's text files."""

from __future__ import annotations

import json
import os
import shutil
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from domiot import editor, starters, studio, wsock
from domiot.editor import EditorError, Project, Server

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def server(tmp_path: Path):
    shutil.copytree(ROOT / "examples" / "maison", tmp_path / "maison")
    shutil.copytree(ROOT / "examples" / "boite-aux-lettres", tmp_path / "boite-aux-lettres")
    (tmp_path / "notes").mkdir()  # not a project: not listed
    s = Server(None, workspace=studio.Workspace(tmp_path))
    yield s
    s.close()


def test_the_studio_starts_on_the_list_of_projects(server: Server, tmp_path: Path) -> None:
    for name, at in (("maison", 1000), ("boite-aux-lettres", 2000)):  # the last saved first
        for file in (tmp_path / name).rglob("*"):
            os.utime(file, (at, at))
    hello = server.handle({"cmd": "hello"})
    assert hello["studio"] is True and hello["project"] is None
    names = [p["name"] for p in hello["projects"]]
    assert names == ["boite-aux-lettres", "maison", "maison/detecteur", "maison/eclairage"]
    boite = hello["projects"][0]
    assert boite["board"] == "esp32-c3-devkitm-1" and boite["firmware"] == "platformio"
    assert hello["projects"][1] == {"name": "maison", "changed": 1000, "kind": "system",
                                    "devices": ["detecteur", "eclairage"]}  # fmt: skip
    with pytest.raises(EditorError, match="open a project first"):
        server.handle({"cmd": "files"})


def test_a_new_project_opens_with_its_firmware(server: Server, tmp_path: Path) -> None:
    opened = server.handle({"cmd": "new_project", "name": "veilleuse", "chip": "c3"})
    assert opened["opened"] == "veilleuse" and opened["exists"] is True
    paths = [f["path"] for f in opened["files"]]
    assert "veilleuse.yaml" in paths and "scenarios/essai.yaml" in paths
    assert "domiot.yaml" in paths and "home-assistant/configuration.yaml" in paths
    assert opened["scenarios"] == ["essai"]
    with pytest.raises(studio.StudioError, match="already a folder"):
        server.handle({"cmd": "new_project", "name": "veilleuse"})
    with pytest.raises(studio.StudioError, match="lowercase"):
        server.handle({"cmd": "new_project", "name": "Ma Veilleuse"})


def test_a_new_project_in_cpp_opens_with_its_main(server: Server, tmp_path: Path) -> None:
    opened = server.handle(
        {"cmd": "new_project", "name": "lampe", "chip": "esp32", "firmware": "arduino"}
    )
    paths = [f["path"] for f in opened["files"]]
    assert "firmware/src/main.cpp" in paths and "firmware/platformio.ini" in paths
    assert opened["scenarios"] == [] and opened["project"]["board"] == "esp32-devkitc-v4"


def test_the_code_is_read_and_written_in_the_page(server: Server, tmp_path: Path) -> None:
    server.handle({"cmd": "open", "name": "maison/eclairage"})
    text = server.handle({"cmd": "read_file", "path": "eclairage.yaml"})["text"]
    assert "binary_sensor.detecteur_mouvement" in text
    reply = server.handle({"cmd": "write_file", "path": "eclairage.yaml", "text": text + "# fin\n"})
    assert reply["project"] is None
    assert (tmp_path / "maison" / "eclairage" / "eclairage.yaml").read_text().endswith("# fin\n")
    reply = server.handle({"cmd": "new_scenario", "name": "nuit"})
    assert reply["path"] == "scenarios/nuit.yaml" and reply["scenarios"] == ["nuit", "soiree"]
    # domiot.yaml as text: the drawing gets the new project
    yaml_text = server.handle({"cmd": "read_file", "path": "domiot.yaml"})["text"]
    reply = server.handle({"cmd": "write_file", "path": "domiot.yaml",
                           "text": yaml_text.replace("GPIO3", "GPIO2")})  # fmt: skip
    assert reply["project"]["parts"][0]["pin"] == "GPIO2"
    server.handle({"cmd": "delete_file", "path": "scenarios/nuit.yaml"})
    with pytest.raises(studio.StudioError, match="stays"):
        server.handle({"cmd": "delete_file", "path": "domiot.yaml"})


@pytest.mark.parametrize(
    "path",
    ["../boite-aux-lettres/domiot.yaml", "/etc/passwd", ".domiot/runs/x.txt", "editor.json",
     "firmware.bin", "a/../../x.yaml", ""],
)  # fmt: skip
def test_the_page_reaches_only_the_projects_text_files(server: Server, path: str) -> None:
    server.handle({"cmd": "open", "name": "maison/detecteur"})
    with pytest.raises(studio.StudioError):
        server.handle({"cmd": "read_file", "path": path})
    with pytest.raises(studio.StudioError):
        server.handle({"cmd": "write_file", "path": path, "text": "x"})


def test_a_link_out_of_the_project_is_not_followed(server: Server, tmp_path: Path) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_text("secret")
    link = tmp_path / "boite-aux-lettres" / "lien.txt"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pytest.skip("no symbolic links here")
    server.handle({"cmd": "open", "name": "boite-aux-lettres"})
    assert "lien.txt" not in [f["path"] for f in server.handle({"cmd": "files"})["files"]]
    with pytest.raises(studio.StudioError):
        server.handle({"cmd": "read_file", "path": "lien.txt"})


def test_only_projects_of_the_folder_open(server: Server) -> None:
    for name in ("../x", "notes", "maison", "maison/../boite-aux-lettres", "nope"):
        with pytest.raises((studio.StudioError, EditorError)):
            server.handle({"cmd": "open", "name": name})


def test_domiot_edit_has_the_code_but_not_the_list(tmp_path: Path) -> None:
    shutil.copytree(ROOT / "examples" / "veilleuse", tmp_path / "v")
    s = Server(Project(tmp_path / "v"))
    try:
        hello = s.handle({"cmd": "hello"})
        assert hello["studio"] is False and "veilleuse.yaml" in [f["path"] for f in hello["files"]]
        with pytest.raises(EditorError, match="domiot studio"):
            s.handle({"cmd": "projects"})
    finally:
        s.close()


def test_a_new_system_and_a_device_more(server: Server, tmp_path: Path) -> None:
    made = server.handle({"cmd": "new_system", "name": "garage",
                          "devices": ["porte", "lampe"], "chip": "c3"})  # fmt: skip
    assert made["errors"] == [] and made["scenarios"] == ["essai"]
    assert [d["project"] for d in made["devices"]] == ["garage/porte", "garage/lampe"]
    assert "garage/porte" in [p["name"] for p in made["projects"]]
    view = server.handle({"cmd": "add_device", "name": "garage", "device": "alarme"})
    assert [d["name"] for d in view["devices"]] == ["porte", "lampe", "alarme"]
    assert "devices: [porte, lampe, alarme]" in (tmp_path / "garage" / "system.yaml").read_text()
    with pytest.raises(studio.StudioError, match="two devices"):
        server.handle({"cmd": "new_system", "name": "seul", "devices": ["un"]})
    with pytest.raises(studio.StudioError, match="own"):
        server.handle({"cmd": "new_system", "name": "double", "devices": ["un", "un"]})
    # A device opens as a project; the system itself does not
    assert server.handle({"cmd": "open", "name": "garage/alarme"})["opened"] == "garage/alarme"
    with pytest.raises(EditorError, match="is a system"):
        server.handle({"cmd": "open", "name": "garage"})


def test_system_yaml_is_written_in_the_page(server: Server, tmp_path: Path) -> None:
    view = server.handle({"cmd": "open_system", "name": "maison"})
    assert view["running"] is False and view["scenarios"] == ["soiree"]
    text = view["text"].replace("devices: [detecteur, eclairage]", "devices: [detecteur]")
    assert server.handle({"cmd": "write_system", "name": "maison", "text": text})["errors"]
    with pytest.raises(EditorError, match="fix the system first"):
        server.handle({"cmd": "run_system", "name": "maison"})


def _duo(tmp_path: Path, days: int, got: list[dict]) -> Server:
    """A studio with a system of two devices, on the stand-in emulator; what it sends goes
    to got."""
    root = tmp_path / "ws"
    system = root / "duo"
    for name in ("gauche", "droite"):
        shutil.copytree(ROOT / "examples" / "boite-aux-lettres", system / name,
                        ignore=shutil.ignore_patterns("firmware"))  # fmt: skip
        (system / name / "firmware").mkdir()
        project = system / name / "domiot.yaml"
        text = project.read_text("utf-8").replace("name: boite-aux-lettres", f"name: {name}")
        project.write_text(text, "utf-8")
    (system / "system.yaml").write_text("format: 1\nname: duo\ndevices: [gauche, droite]\n")
    flash = tmp_path / "flash.bin"
    flash.write_bytes(b"\xff" * 4 * 1024 * 1024)
    args = ["--qemu", str(ROOT / "tests" / "fake_qemu.py"), "--flash", str(flash),
            "--days", str(days), "--broker", "builtin", "--home-assistant", "none"]  # fmt: skip
    s = Server(None, workspace=studio.Workspace(root), run_args=args)
    s.system_runner.send = got.append
    return s


def _wait_for(got: list[dict], what: Callable[[dict], bool], seconds: float = 120) -> None:
    end = time.monotonic() + seconds
    while not any(what(m) for m in list(got)):
        assert time.monotonic() < end, [m.get("line") for m in got][-20:]
        time.sleep(0.05)


def test_a_system_runs_from_the_studio(tmp_path: Path) -> None:
    got: list[dict] = []
    s = _duo(tmp_path, 1, got)
    try:
        reply = s.handle({"cmd": "run_system", "name": "duo"})
        assert "run" in reply["command"]
        _wait_for(got, lambda m: m["msg"] == "system_exit")
    finally:
        s.close()
    lines = [m["line"] for m in got if m["msg"] == "system_line"]
    assert got[-1] == {"msg": "system_exit", "system": "duo", "code": 0}, lines[-20:]
    assert "System duo: 2 devices, all their checks passed." in lines
    assert any(line.startswith("[gauche] ") for line in lines)


def test_a_system_stops_from_the_studio(tmp_path: Path) -> None:
    """The stop button, on Windows too: the run cleans up behind it, it is not killed."""
    got: list[dict] = []
    s = _duo(tmp_path, 300, got)
    try:
        s.handle({"cmd": "run_system", "name": "duo"})
        _wait_for(got, lambda m: "day 2" in m.get("line", ""))
        s.handle({"cmd": "stop_system"})
        _wait_for(got, lambda m: m["msg"] == "system_exit", 30)
        assert not s.system_runner.running
    finally:
        s.close()
    lines = [m["line"] for m in got if m["msg"] == "system_line"]
    assert got[-1]["code"] == 130 and "Interrupted." in lines, lines[-20:]


def test_on_a_server_the_studio_asks_for_its_password(tmp_path: Path) -> None:
    s = Server(None, workspace=studio.Workspace(tmp_path), public_url="https://domiot.example.org",
               password="un-long-mot-de-passe")  # fmt: skip
    url = f"ws://127.0.0.1:{s.port}{editor.PATH}"

    def ask(conn: wsock.Connection, **message: object) -> dict:
        conn.send(json.dumps({"id": 1, **message}))
        return json.loads(conn.receive())

    try:
        # Through the proxy: its Host and Origin
        proxy = {"Host": "domiot.example.org", "Origin": "https://domiot.example.org"}
        conn = wsock.connect(url, headers=proxy)
        assert ask(conn, cmd="hello")["error"] == "log in first"
        assert ask(conn, cmd="login", password="faux")["error"] == "wrong password"
        session = ask(conn, cmd="login", password="un-long-mot-de-passe")["session"]
        assert ask(conn, cmd="hello")["ok"] is True
        conn.close()
        again = wsock.connect(url, headers=proxy)
        assert ask(again, cmd="session", session="autre")["error"] == "log in again"
        assert ask(again, cmd="session", session=session)["ok"] is True
        assert ask(again, cmd="projects")["projects"] == []
        again.close()
        with pytest.raises(wsock.HandshakeError):
            wsock.connect(
                url, headers={"Host": "domiot.example.org", "Origin": "https://evil.example"}
            )
        page = s._page("GET", "/", {"host": "domiot.example.org"})
        assert page is not None and page[0] == "200 OK"
        assert "wss://domiot.example.org" in page[1]["Content-Security-Policy"]
        assert s._page("GET", "/", {"host": "evil.example"})[0] == "403 Forbidden"
    finally:
        s.close()


def test_the_logins_slow_down_and_stop_after_ten_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(editor.time, "sleep", lambda s: None)
    logins = editor.Logins("un-long-mot-de-passe")
    for _ in range(editor.Logins.FAILURES):
        with pytest.raises(EditorError, match="wrong"):
            logins.login("faux")
    with pytest.raises(EditorError, match="too many"):
        logins.login("un-long-mot-de-passe")
    with pytest.raises(EditorError, match="10 characters"):
        editor.Logins("court")
    with pytest.raises(EditorError, match="example"):
        editor.Logins("change-me-please")  # deploy/env.example's, once


def test_the_example_env_has_no_password() -> None:
    lines = (ROOT / "deploy" / "env.example").read_text("utf-8").splitlines()
    assert "DOMIOT_STUDIO_PASSWORD=" in lines


def test_wrong_passwords_block_only_their_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(editor.time, "sleep", lambda s: None)
    logins = editor.Logins("un-long-mot-de-passe")
    stranger = editor.client_address({"x-forwarded-for": "10.0.0.1, 203.0.113.9"})
    assert stranger == "203.0.113.9"  # what the proxy wrote, not what the client claims
    for _ in range(editor.Logins.FAILURES):
        with pytest.raises(EditorError, match="wrong"):
            logins.login("faux", stranger)
    with pytest.raises(EditorError, match="too many"):
        logins.login("un-long-mot-de-passe", stranger)
    assert logins.login("un-long-mot-de-passe", "198.51.100.7")
    v6 = [editor.client_address({"x-forwarded-for": f"2001:db8:1:2::{i}"}) for i in (1, 2)]
    assert v6[0] == v6[1] == "2001:db8:1:2::/64"
    assert editor.client_address({}) == editor.client_address({"x-forwarded-for": "?"}) == ""


class _Page:
    """A page of the studio, over its WebSocket."""

    def __init__(self, s: Server):
        self.conn = wsock.connect(f"ws://127.0.0.1:{s.port}{editor.PATH}?token={s.token}")
        self.conn.sock.settimeout(30)
        self.pushed: list[dict] = []

    def ask(self, cmd: str, **args: object) -> dict:
        self.conn.send(json.dumps({"id": 1, "cmd": cmd, **args}))
        while True:
            message = json.loads(self.conn.receive())
            if message["msg"] == "reply":
                return message
            self.pushed.append(message)

    def until(self, msg: str) -> dict:
        while True:
            message = json.loads(self.conn.receive())
            self.pushed.append(message)
            if message["msg"] == msg:
                return message


def test_two_pages_each_save_to_their_own_project(tmp_path: Path) -> None:
    s = Server(None, workspace=studio.Workspace(tmp_path))
    try:
        pc, phone = _Page(s), _Page(s)
        a = pc.ask("new_project", name="projet-a")
        phone.ask("new_project", name="projet-b")
        before = (tmp_path / "projet-b" / "domiot.yaml").read_text("utf-8")
        a["project"]["parts"][1]["color"] = "red"
        assert pc.ask("save", project=a["project"], header=a["header"], layout={})["ok"]
        assert pc.ask("write_file", path="scenarios/essai.yaml", text="# de A")["ok"]
        assert (tmp_path / "projet-b" / "domiot.yaml").read_text("utf-8") == before
        assert "color: red" in (tmp_path / "projet-a" / "domiot.yaml").read_text("utf-8")
        assert (tmp_path / "projet-b" / "scenarios" / "essai.yaml").read_text("utf-8") != "# de A"
        # A page that has opened nothing works on nothing; reloaded, it asks for its last one
        other = _Page(s)
        assert other.ask("save", project=a["project"])["error"] == "open a project first"
        assert other.ask("hello", open="projet-a")["opened"] == "projet-a"
        assert other.ask("hello", open="disparu")["ok"] is True
    finally:
        s.close()


def test_a_run_is_shown_to_the_pages_on_its_project(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    for name in ("un", "deux"):
        shutil.copytree(ROOT / "examples" / "boite-aux-lettres", root / name,
                        ignore=shutil.ignore_patterns("firmware"))  # fmt: skip
        (root / name / "firmware").mkdir()
    flash = tmp_path / "flash.bin"
    flash.write_bytes(b"\xff" * 4 * 1024 * 1024)
    args = ["--qemu", str(ROOT / "tests" / "fake_qemu.py"), "--flash", str(flash),
            "--broker", "builtin", "--home-assistant", "none"]  # fmt: skip
    s = Server(None, workspace=studio.Workspace(root), run_args=args)
    try:
        pc, phone = _Page(s), _Page(s)
        one = pc.ask("open", name="un")
        assert one["running"] is None
        two = phone.ask("open", name="deux")
        assert pc.ask("run_start", project=one["project"], scenario=one["scenarios"][0])["ok"]
        pc.until("run_started")
        assert phone.ask("projects")["ok"] and phone.pushed == []
        reply = phone.ask("run_start", project=two["project"], scenario=two["scenarios"][0])
        assert reply["error"] == "a run of un is already going: stop it first"
        assert phone.ask("run_stop")["error"] == "no run of this project is going"
        again = _Page(s)  # the PC's page, reloaded
        assert again.ask("hello", open="un")["running"] == "live"
        assert again.ask("run_stop")["ok"]
        again.until("run_exit")
        assert again.ask("hello", open="un")["running"] is None
    finally:
        s.close()


def test_invalid_yaml_does_not_lock_the_studio(tmp_path: Path) -> None:
    s = Server(None, workspace=studio.Workspace(tmp_path))
    try:
        page = _Page(s)
        good = page.ask("new_project", name="essai")
        text = page.ask("read_file", path="domiot.yaml")["text"]
        reply = page.ask("write_file", path="domiot.yaml", text="name: [oups\n")
        assert reply["ok"] and "not valid YAML" in reply["broken"] and reply["project"] is None
        again = _Page(s)
        assert [p["name"] for p in again.ask("hello")["projects"]] == ["essai"]
        assert "not valid YAML" in again.ask("open", name="essai")["broken"]
        # The drawing does not overwrite what it could not read
        reply = again.ask("save", project=good["project"])
        assert "fix domiot.yaml in Code first" in reply["error"]
        assert again.ask("read_file", path="domiot.yaml")["text"] == "name: [oups\n"
        reply = again.ask("write_file", path="domiot.yaml", text=text)
        assert reply["broken"] is None and reply["project"]["name"] == "essai"

        page.ask("new_system", name="maison", devices=["un", "deux"])
        reply = page.ask("write_system", name="maison", text="devices: [un\n")
        assert reply["ok"] and reply["errors"]
        assert "not valid YAML" in page.ask("add_device", name="maison", device="trois")["error"]
        assert _Page(s).ask("hello")["ok"] and page.ask("open_system", name="maison")["ok"]
    finally:
        s.close()


def test_a_bug_in_a_command_keeps_the_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    s = Server(None, workspace=studio.Workspace(tmp_path))
    try:
        page = _Page(s)
        monkeypatch.setattr(s.workspace, "projects", lambda: {}["absent"])
        assert "the studio failed: KeyError" in page.ask("projects")["error"]
        monkeypatch.undo()
        assert page.ask("projects")["ok"]
    finally:
        s.close()


def test_connections_that_never_log_in_are_limited(tmp_path: Path) -> None:
    s = Server(None, workspace=studio.Workspace(tmp_path), public_url="https://domiot.example.org",
               password="un-long-mot-de-passe")  # fmt: skip
    url = f"ws://127.0.0.1:{s.port}{editor.PATH}"
    try:
        owner = wsock.connect(url)
        owner.send(json.dumps({"id": 1, "cmd": "login", "password": "un-long-mot-de-passe"}))
        assert json.loads(owner.receive())["ok"]
        idle = [wsock.connect(url) for _ in range(s.MAX_WAITING + 5)]
        idle[0].sock.settimeout(10)
        with pytest.raises((wsock.Closed, ConnectionError)):
            idle[0].receive()  # the oldest went
        assert len(s.waiting) <= s.MAX_WAITING
        owner.send(json.dumps({"id": 2, "cmd": "projects"}))
        assert json.loads(owner.receive())["ok"]
    finally:
        s.close()


def test_a_project_is_renamed_with_its_name(server: Server, tmp_path: Path) -> None:
    server.handle({"cmd": "new_project", "name": "lampe", "firmware": "arduino"})
    file = tmp_path / "lampe" / "domiot.yaml"
    file.write_text(
        file.read_text(encoding="utf-8").replace("name: lampe", "name: lampe  # ici"),
        encoding="utf-8",
    )
    (tmp_path / "lampe" / ".domiot").mkdir()
    reply = server.handle({"cmd": "rename_project", "name": "lampe", "new": "garage"})
    names = {p["name"] for p in reply["projects"]}
    assert reply["made"] == "garage" and "garage" in names and "lampe" not in names
    text = (tmp_path / "garage" / "domiot.yaml").read_text(encoding="utf-8")
    assert "name: garage  # ici\n" in text
    assert not (tmp_path / "garage" / ".domiot").exists()  # built for the other folder
    # This page still had it open: it does not bring the old folder back
    with pytest.raises(EditorError, match="renamed or deleted"):
        server.handle({"cmd": "write_file", "path": "a.txt", "text": "x"})
    assert not (tmp_path / "lampe").exists()
    server.handle({"cmd": "new_project", "name": "lampe", "firmware": "arduino"})
    for new in ("garage", "Garage!", "../x", ""):
        with pytest.raises(studio.StudioError):
            server.handle({"cmd": "rename_project", "name": "lampe", "new": new})


def test_a_copy_is_another_project(server: Server, tmp_path: Path) -> None:
    server.handle({"cmd": "new_project", "name": "lampe", "firmware": "arduino"})
    (tmp_path / "lampe" / "firmware" / ".pio").mkdir()
    assert server.handle({"cmd": "duplicate_project", "name": "lampe"})["made"] == "lampe-2"
    assert server.handle({"cmd": "duplicate_project", "name": "lampe-2"})["made"] == "lampe-3"
    text = (tmp_path / "lampe-3" / "domiot.yaml").read_text(encoding="utf-8")
    assert "name: lampe-3\n" in text
    assert not (tmp_path / "lampe-2" / "firmware" / ".pio").exists()


def test_a_deleted_project_comes_back(server: Server, tmp_path: Path) -> None:
    server.handle({"cmd": "new_project", "name": "lampe", "firmware": "arduino"})
    before = (tmp_path / "lampe" / "domiot.yaml").read_bytes()
    gone = server.handle({"cmd": "delete_project", "name": "lampe"})
    assert "lampe" not in {p["name"] for p in gone["projects"]}
    assert [t["name"] for t in gone["trash"]] == ["lampe"]
    server.handle({"cmd": "new_project", "name": "lampe", "firmware": "arduino"})
    with pytest.raises(studio.StudioError, match="already a folder"):
        server.handle({"cmd": "restore_project", "key": gone["key"]})
    server.handle({"cmd": "rename_project", "name": "lampe", "new": "autre"})
    server.handle({"cmd": "restore_project", "key": gone["key"]})
    assert (tmp_path / "lampe" / "domiot.yaml").read_bytes() == before


def test_only_what_is_in_the_trash_is_deleted_for_good(server: Server, tmp_path: Path) -> None:
    for name in ("un", "deux"):
        server.handle({"cmd": "new_project", "name": name, "firmware": "arduino"})
    key = server.handle({"cmd": "delete_project", "name": "un"})["key"]
    left = server.handle({"cmd": "delete_project", "name": "deux"})["key"]
    after = server.handle({"cmd": "empty_trash", "keys": [key, "../un", "..", ""]})
    assert [t["key"] for t in after["trash"]] == [left]
    for bad in ("../un", "", "..", key):
        with pytest.raises(studio.StudioError):
            server.handle({"cmd": "restore_project", "key": bad})
    for bad in ("../un", ".trash", "", "rien"):
        with pytest.raises(studio.StudioError):
            server.handle({"cmd": "delete_project", "name": bad})


def test_a_systems_device_stays_in_its_system(server: Server) -> None:
    server.handle({"cmd": "new_system", "name": "ferme", "devices": ["a", "b"]})
    with pytest.raises(studio.StudioError, match=r"system\.yaml"):
        server.handle({"cmd": "delete_project", "name": "ferme/a"})
    made = server.handle({"cmd": "rename_project", "name": "ferme", "new": "chalet"})
    names = {p["name"] for p in made["projects"]}
    assert {"chalet", "chalet/a", "chalet/b"} <= names and "ferme" not in names


@pytest.mark.parametrize("chip", ["c3", "s3", "esp32"])
@pytest.mark.parametrize("starter", list(starters.STARTERS))
def test_every_starter_is_a_project_without_errors(server: Server, chip: str, starter: str) -> None:
    made = server.handle(
        {"cmd": "new_project", "name": "essai", "firmware": "arduino", "chip": chip,
         "starter": starter}
    )  # fmt: skip
    added = starters.STARTERS[starter]
    assert len(made["project"]["parts"]) == (3 if added else 2)
    issues = server.handle({**made, "cmd": "check"})["issues"]
    assert [i for i in issues if i["severity"] == "error"] == []
