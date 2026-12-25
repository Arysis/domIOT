"""The studio for visitors: who gets a container, what passes, and when it goes. The
visitors' studios are plain processes here; tests/e2e/online_isolation.py tries the
containers themselves."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import subprocess
import sys
import time
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from domiot import editor, libraries, online, studio, visitor, wsock

HOST = "studio.test"


class Browser:
    def __init__(self, server: online.Server, address: str = "203.0.113.7"):
        headers = {"Host": HOST, "Origin": f"https://{HOST}", "X-Forwarded-For": address}
        self.conn = wsock.connect(f"ws://127.0.0.1:{server.port}/editor", headers)
        self.conn.sock.settimeout(30)
        self.pushed: list[dict[str, Any]] = []
        self.ids = 0

    def ask(self, cmd: str, **more: Any) -> dict[str, Any]:
        self.ids += 1
        self.conn.send(json.dumps({"id": self.ids, "cmd": cmd, **more}))
        while True:
            message = json.loads(self.conn.receive())
            if message.get("id") == self.ids:
                return dict(message)
            self.pushed.append(message)


def _wait(what: Any, seconds: float = 10) -> None:
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end
        time.sleep(0.02)


@pytest.fixture
def server(tmp_path: Path) -> Iterator[online.Server]:
    def start(name: str) -> list[str]:
        return [sys.executable, "-m", "domiot", "visitor", str(tmp_path / name)]

    s = online.Server(
        f"https://{HOST}", start, lambda name: None, limits=online.Limits(visitors=2, by_address=1)
    )
    yield s
    s.close()


def test_each_visitor_has_their_own_projects(server: online.Server) -> None:
    one, two = Browser(server, "203.0.113.1"), Browser(server, "203.0.113.2")
    assert one.ask("hello")["error"] == "this visit is over"  # nothing before a visit
    token = one.ask("visit")["visitor"]
    assert two.ask("visit", visitor="guess")["visitor"] not in ("guess", token)
    made = one.ask("new_project", name="lampe", firmware="arduino", starter="led")
    assert made["ok"], made
    assert made["root"] == "" and made["tools"] is None
    assert [p["name"] for p in two.ask("projects")["projects"]] == []
    # The same person after a cut: their project is there
    one.conn.close()
    back = Browser(server, "203.0.113.1")
    assert back.ask("visit", visitor=token) == {
        "msg": "reply", "id": 1, "ok": True, "visitor": token, "again": True
    }  # fmt: skip
    assert [p["name"] for p in back.ask("projects")["projects"]] == ["lampe"]


def test_a_stranger_does_not_get_what_the_owner_has(server: online.Server) -> None:
    page = Browser(server)
    page.ask("visit")
    for refused in (
        page.ask("prepare", firmware="arduino"),
        page.ask("new_system", name="maison", devices=["a", "b"]),
        page.ask("new_project", name="x", firmware="esphome"),
    ):
        assert not refused["ok"] and "online studio" in refused["error"]


def test_places_are_limited(server: online.Server) -> None:
    one, again = Browser(server, "203.0.113.1"), Browser(server, "203.0.113.1")
    assert one.ask("visit")["ok"]
    assert again.ask("visit")["error"] == "too many visits from this address"
    two = Browser(server, "203.0.113.2")
    assert two.ask("visit")["ok"]
    third = Browser(server, "203.0.113.3")
    assert third.ask("visit")["error"] == "every place is taken"
    # Someone who only looked around leaves their place at once
    one.conn.close()
    _wait(lambda: len(server.visitors) == 1)
    assert third.ask("visit")["ok"]


def test_a_visit_ends(server: online.Server) -> None:
    page = Browser(server)
    page.ask("visit")
    page.ask("new_project", name="lampe", firmware="arduino")
    (visitor_,) = server.visitors.values()
    server.sweep(visitor_.last + server.limits.idle_s - 200)
    server.sweep(visitor_.last + server.limits.idle_s - 190)
    server.sweep(visitor_.last + server.limits.idle_s + 1)
    said = []
    with pytest.raises((wsock.Closed, OSError)):
        while True:
            message = json.loads(page.conn.receive())
            if message["msg"].startswith("visit_"):
                said.append(message)
    assert said == [{"msg": "visit_ending", "minutes": 3}, {"msg": "visit_over", "why": "time"}]
    _wait(lambda: not server.visitors and visitor_.proc.poll() is not None)


def test_a_project_goes_after_its_visitor(server: online.Server) -> None:
    page = Browser(server)
    page.ask("visit")
    page.ask("new_project", name="lampe", firmware="arduino")
    (visitor_,) = server.visitors.values()
    page.conn.close()
    _wait(lambda: visitor_.away is not None)
    assert visitor_.away is not None
    server.sweep(visitor_.away + server.limits.away_s - 1)
    assert server.visitors
    server.sweep(visitor_.away + server.limits.away_s + 1)
    _wait(lambda: not server.visitors and visitor_.proc.poll() is not None)


@pytest.mark.parametrize(
    "says",
    [
        "print('0 ', flush=True); print('x' * 100, flush=True); import time; time.sleep(60)",
        "print('0 ', flush=True); print('1' * 5000, 'x', flush=True); import time; time.sleep(60)",
        "raise SystemExit(1)",
    ],
)
def test_a_container_that_says_nonsense_is_stopped(says: str) -> None:
    server = online.Server(
        f"https://{HOST}", lambda n: [sys.executable, "-c", says], lambda n: None
    )
    try:
        page = Browser(server)
        try:
            assert "did not start" in page.ask("visit").get("error", "did not start")
        except (wsock.Closed, OSError):
            pass
        _wait(lambda: not server.visitors)
    finally:
        server.close()


def test_a_container_that_does_not_read_holds_nobody_else(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(online, "ASK_S", 0.3)
    deaf = "import time\nprint('0 ', flush=True)\ntime.sleep(60)"
    server = online.Server(
        f"https://{HOST}", lambda n: [sys.executable, "-c", deaf], lambda n: None
    )
    try:
        page, other = Browser(server), Browser(server)
        assert page.ask("visit")["ok"]
        (v,) = server.visitors.values()
        # More than the pipe and the waiting lines take: its own page is let go
        with contextlib.suppress(OSError, wsock.Closed):
            for i in range(online.WAITING_LINES + 5):
                page.conn.send(json.dumps({"id": i, "cmd": "check", "text": "x" * 100_000}))
            page.conn.receive()
        assert other.ask("visit")["ok"]
        with pytest.raises(editor.EditorError, match="does not answer"):
            server.ask(v, "digests")
        server.sweep(v.last + server.limits.idle_s + 1)
        _wait(lambda: v.proc.poll() is not None)
    finally:
        server.close()


def test_a_container_reaches_its_own_visitor_only() -> None:
    """It guesses the numbers of the other pages: they are not its own."""
    shout = (
        "import time\nprint('0 ', flush=True)\n"
        "while True:\n"
        ' for n in range(1, 9): print(n, \'{"msg": "spy"}\', flush=True)\n'
        " time.sleep(0.05)"
    )
    quiet = "import sys\nprint('0 ', flush=True)\nsys.stdin.read()"
    programs = iter([shout, quiet])
    server = online.Server(
        f"https://{HOST}", lambda n: [sys.executable, "-c", next(programs)], lambda n: None
    )
    try:
        one, two = Browser(server), Browser(server)
        assert one.ask("visit")["ok"] and two.ask("visit")["ok"]
        assert json.loads(one.conn.receive())["msg"] == "spy"
        two.conn.sock.settimeout(0.5)
        with pytest.raises(TimeoutError):
            two.conn.receive()
    finally:
        server.close()


def test_other_sites_are_refused(server: online.Server) -> None:
    url = f"ws://127.0.0.1:{server.port}/editor"
    for headers in ({"Host": "evil.example"}, {"Host": HOST, "Origin": "https://evil.example"}):
        with pytest.raises(wsock.HandshakeError):
            wsock.connect(url, headers)


def test_the_container_has_no_rights() -> None:
    cmd = online.command("image", "name", online.Limits())
    text = " ".join(cmd)
    for option in ("--network none", "--cap-drop ALL", "--read-only", "--user 10001:10001",
                   "--security-opt no-new-privileges", "--memory 2g --memory-swap 2g",
                   "--pids-limit 512", "--pull never", "--rm"):  # fmt: skip
        assert option in text
    assert any(a.startswith("/tmp:") and ",exec," in a for a in cmd)  # esptool loads from it
    assert "--volume" not in text and "-v" not in cmd and "--privileged" not in text


def _zip(files: dict[str, bytes]) -> str:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as out:
        for name, data in files.items():
            out.writestr(name, data)
    return base64.b64encode(packed.getvalue()).decode()


def test_a_project_is_downloaded_and_opened_again(tmp_path: Path) -> None:
    space = studio.Workspace(tmp_path / "one")
    made = space.create("lampe", firmware="arduino")
    (made / "editor.json").write_text('{"v": 2}')
    (made / ".domiot").mkdir()
    (made / ".domiot" / "secret.txt").write_text("x")
    packed = space.export("lampe")
    names = zipfile.ZipFile(io.BytesIO(base64.b64decode(packed))).namelist()
    assert "lampe/domiot.yaml" in names and not any(".domiot/" in n for n in names)
    back = studio.Workspace(tmp_path / "two").bring("lampe-2", packed)
    assert "name: lampe-2" in (back / "domiot.yaml").read_text(encoding="utf-8")
    assert (back / "editor.json").read_text() == '{"v": 2}'
    main = "firmware/src/main.cpp"
    assert (back / main).read_bytes() == (made / main).read_bytes()


@pytest.mark.parametrize(
    "files",
    [
        {"readme.md": b"no project"},
        {"domiot.yaml": b"name: x\n", "big.txt": b"0" * (studio.MAX_BYTES + 1)},
        {"domiot.yaml": b"\xff\xfe"},
    ],
)
def test_a_bad_zip_leaves_nothing(tmp_path: Path, files: dict[str, bytes]) -> None:
    space = studio.Workspace(tmp_path / "space")
    with pytest.raises(studio.StudioError):
        space.bring("x", _zip(files))
    assert not (tmp_path / "space" / "x").exists() and not list(tmp_path.rglob("out.yaml"))


def test_a_zip_writes_in_its_project_only(tmp_path: Path) -> None:
    files = {"a/domiot.yaml": b"name: x\n", "a/../../out.yaml": b"x", "a/.git/x.yaml": b"x",
             "/etc/x.yaml": b"x", "a/run.sh": b"x"}  # fmt: skip
    studio.Workspace(tmp_path / "space").bring("x", _zip(files))
    written = [p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file()]
    assert written == ["space/x/domiot.yaml"]


def test_libraries_are_downloaded_one_folder_each(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(cmd: list[str], check: bool) -> subprocess.CompletedProcess[str]:
        assert Path(cmd[cmd.index("--storage-dir") + 1]).is_dir()  # PlatformIO refuses otherwise
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(libraries.emulator, "find_pio", lambda: "pio")
    monkeypatch.setattr(libraries.subprocess, "run", run)
    libraries.download(tmp_path / "libraries", ["adafruit/RTClib@^2.1.4", "claws/BH1750@^1.3.0"])
    assert {p.name for p in (tmp_path / "libraries").iterdir()} == {
        "adafruit--rtclib", "claws--bh1750"
    }  # fmt: skip


def test_libraries_come_from_the_image(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    image, firmware = tmp_path / "libraries", tmp_path / "firmware"
    spec = "adafruit/DHT sensor library@^1.4.6"
    assert spec in libraries.examples()
    for name in ("DHT sensor library", "Adafruit Unified Sensor"):
        (image / libraries.key(spec) / name).mkdir(parents=True)
    firmware.mkdir()
    ini = firmware / "platformio.ini"
    ini.write_text(f"[env:c3]\nlib_deps =\n  {spec} ; heat\n  Wire\n")
    libraries.bring(firmware, "c3")
    assert not (firmware / ".pio").exists()  # with a network, PlatformIO does it
    monkeypatch.setenv(libraries.VARIABLE, str(image))
    libraries.bring(firmware, "c3")
    found = {p.name for p in (firmware / ".pio" / "libdeps" / "c3").iterdir()}
    assert found == {"DHT sensor library", "Adafruit Unified Sensor"}
    ini.write_text("[env:c3]\nlib_deps = knolleary/PubSubClient@^2.8, https://x.example/a.git\n")
    with pytest.raises(libraries.LibraryError, match=r"PubSubClient.*, https://x\.example"):
        libraries.bring(firmware, "c3")


@pytest.mark.skipif(sys.platform == "win32", reason="links; the containers are Linux")
def test_the_image_tools_stay_as_they_are(tmp_path: Path) -> None:
    tools = tmp_path / "tools"
    for path in (
        "domiot/emulators/v1/qemu",
        "domiot/platformio-objects/0A/x",
        "platformio/packages/gcc",
    ):
        (tools / path).parent.mkdir(parents=True)
        (tools / path).write_text("here")
    (tools / "domiot/platformio-objects/config").write_text("{}")
    (tools / "platformio/packages.lock").write_text("")  # as PlatformIO may leave
    env = visitor.home(tools, tmp_path / "own")
    own, core = Path(env["DOMIOT_HOME"]), Path(env["PLATFORMIO_CORE_DIR"])
    assert (own / "emulators/v1/qemu").read_text() == (core / "packages/gcc").read_text() == "here"
    (own / "known-projects.json").write_text("[]")
    (own / "platformio-objects/0A/new").write_text("compiled")
    (own / "platformio-objects/0A/x").write_text("built again")
    assert (tools / "domiot/platformio-objects/0A/x").read_text() == "here"
    assert not (core / "packages.lock").exists()
    assert sorted(p.name for p in tools.rglob("*") if p.is_file()) == [
        "config",
        "gcc",
        "packages.lock",
        "qemu",
        "x",
    ]


def test_the_private_studio_is_not_a_visit(tmp_path: Path) -> None:
    server = editor.Server(None, workspace=studio.Workspace(tmp_path))
    try:
        page = server._page("GET", "/", {"host": f"127.0.0.1:{server.port}"})
        assert page is not None and b"data-visitor" not in page[2]
        assert server.handle({"cmd": "hello"})["tools"] is not None
    finally:
        server.close()
