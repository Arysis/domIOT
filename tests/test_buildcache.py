"""Building less: when a build is skipped, what the projects share, the tools ahead."""

import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from domiot import buildcache, editor, emulator, esphome, newproject, prepare, studio


class FakePio:
    """PlatformIO's run and metadata, as domIOT calls them."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.shared: list[str | None] = []

    def run(self, cmd: list[str], cwd: Path, env: dict, **_: object) -> object:
        build = Path(cwd) / ".pio" / "build" / "esp32-c3"
        if cmd[1] == "run":
            self.calls.append("run")
            self.shared.append(env.get("PLATFORMIO_BUILD_CACHE_DIR"))
            build.mkdir(parents=True, exist_ok=True)
            source = (Path(cwd) / "src" / "main.cpp").read_bytes()
            (build / "firmware.bin").write_bytes(source)
            (build.parent / "project.checksum").write_text(f"with {self.shared[-1]}")
            return subprocess.CompletedProcess(cmd, 0)
        self.calls.append("metadata")
        data = {"esp32-c3": {"prog_path": str(build / "firmware.elf"), "extra": {}}}
        return subprocess.CompletedProcess(cmd, 0, json.dumps(data) + "\n", "")


@pytest.fixture
def pio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakePio:
    fake = FakePio()
    monkeypatch.setenv("DOMIOT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PLATFORMIO_CORE_DIR", str(tmp_path / "core"))
    monkeypatch.delenv("PLATFORMIO_BUILD_CACHE_DIR", raising=False)
    monkeypatch.setattr(emulator, "find_pio", lambda: "pio")
    monkeypatch.setattr(emulator.subprocess, "run", fake.run)
    return fake


def _project(folder: Path) -> Path:
    newproject.create(folder, "c3", folder.name, "arduino")
    return folder / "firmware"


def _build(firmware: Path, always: bool = False, build: bool = True) -> bytes:
    cache = firmware.parent / ".domiot" / "build"
    image, parts = emulator.build_firmware(
        firmware, "esp32-c3", build, cache, lambda _: None, emulator.C3, always=always
    )
    assert [offset for offset, _ in parts] == [0x10000]
    return image.read_bytes()[0x10000:0x10100]


def test_a_firmware_that_did_not_change_is_not_built_again(tmp_path: Path, pio: FakePio) -> None:
    firmware = _project(tmp_path / "a")
    main = firmware / "src" / "main.cpp"
    first = _build(firmware)
    assert pio.calls == ["run", "metadata"]
    assert _build(firmware) == first and pio.calls == ["run", "metadata"]
    _build(firmware, always=True)  # domiot build
    assert pio.calls == ["run", "metadata", "run"]
    # The program changes: built, and the settings that did not change are not asked again
    main.write_text("// other\n" + main.read_text(encoding="utf-8"), encoding="utf-8")
    assert _build(firmware).startswith(b"// other")
    assert pio.calls == ["run", "metadata", "run", "run"]
    # A library is added: all of it again
    with (firmware / "platformio.ini").open("a", encoding="utf-8") as ini:
        ini.write("  a/b@1\n")
    _build(firmware)
    assert pio.calls[-2:] == ["run", "metadata"]
    # An image that went away is built again
    (firmware.parent / ".domiot" / "build" / "esp32-c3" / "flash.bin").unlink()
    _build(firmware)
    assert pio.calls[-1] == "run"


def test_a_file_saved_during_the_build_is_built_next_time(
    tmp_path: Path, pio: FakePio, monkeypatch: pytest.MonkeyPatch
) -> None:
    firmware = _project(tmp_path / "a")
    main = firmware / "src" / "main.cpp"
    real = pio.run

    def slow(cmd: list[str], **kwargs: object) -> object:
        done = real(cmd, **kwargs)  # type: ignore[arg-type]
        if cmd[1] == "run":
            main.write_text("// saved meanwhile\n", encoding="utf-8")
        return done

    monkeypatch.setattr(emulator.subprocess, "run", slow)
    _build(firmware)
    assert _build(firmware).startswith(b"// saved meanwhile")


def test_an_encryption_key_is_not_a_path(tmp_path: Path) -> None:
    config = tmp_path / "a.yaml"
    config.write_text(f'key: "/ab/{"c" * 39}="\n', encoding="utf-8")
    assert buildcache.fingerprint(tmp_path) is not None
    config.write_text(f'path: "/ab/{"c" * 39}"\n', encoding="utf-8")
    assert buildcache.fingerprint(tmp_path) is None


def test_projects_share_their_objects(
    tmp_path: Path, pio: FakePio, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = str(tmp_path / "home" / "platformio-objects")
    firmware = _project(tmp_path / "a")
    _build(firmware)
    _build(_project(tmp_path / "b"))
    _build(firmware, always=True)
    assert pio.shared == [shared] * 3
    # Built by another tool since (its settings differ): not started over for the cache
    (firmware / ".pio" / "build" / "project.checksum").write_text("VS Code's")
    _build(firmware, always=True)
    _build(firmware, always=True)
    assert pio.shared[3:] == [None, None]
    # A folder of one's own stays the one used
    own = _project(tmp_path / "c")
    ini = own / "platformio.ini"
    ini.write_text("[platformio]\nbuild_cache_dir = mine\n" + ini.read_text("utf-8"), "utf-8")
    _build(own)
    assert pio.shared[-1] is None
    monkeypatch.setenv("PLATFORMIO_BUILD_CACHE_DIR", "/mine")
    _build(_project(tmp_path / "d"))
    assert pio.shared[-1] == "/mine"


@pytest.mark.parametrize(
    ("file", "text"),
    [
        ("src/main.cpp", '#include "../../shared.h"\n'),
        ("platformio.ini", "[env:x]\nlib_deps = symlink://lib\n"),
        ("platformio.ini", "[env:x]\nlib_extra_dirs = /home/me/libs\n"),
        ("platformio.ini", "[env:x]\nlib_extra_dirs = D:\\libs\n"),
        ("platformio.ini", "[env:x]\nextra_scripts = version.py\n"),
        ("d.yaml", "external_components:\n  - source: github://a/b\n"),
        ("d.yaml", "packages:\n  a:\n    url: https://example.org/a\n"),
    ],
)
def test_a_build_that_reads_elsewhere_is_never_skipped(
    tmp_path: Path, file: str, text: str
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.cpp").write_text("int a;  // see https://example.org\n")
    assert buildcache.fingerprint(tmp_path) is not None
    (tmp_path / file).write_text(text)
    assert buildcache.fingerprint(tmp_path) is None


def test_the_fingerprint_follows_the_sources_only(tmp_path: Path) -> None:
    (tmp_path / "d.yaml").write_text("esphome:\n  name: d\n")
    first = buildcache.fingerprint(tmp_path)
    for name in ("domiot.yaml", "editor.json", "scenarios/a.yaml", ".esphome/x", ".domiot/y"):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("x")
    assert buildcache.fingerprint(tmp_path) == first
    assert buildcache.fingerprint(tmp_path, "another tool") != first
    (tmp_path / "sub" / "scenarios").mkdir(parents=True)
    (tmp_path / "sub" / "scenarios" / "a.cpp").write_text("x")
    assert buildcache.fingerprint(tmp_path) != first


def test_the_shared_objects_stay_within_a_size(tmp_path: Path) -> None:
    for i in range(10):
        path = tmp_path / f"{i:02}" / "object"
        path.parent.mkdir()
        path.write_bytes(b"x" * 100)
        os.utime(path, (1000 + i, 1000 + i))
    assert buildcache.prune(tmp_path, limit=1000, keep=500) == 0
    assert buildcache.prune(tmp_path, limit=900, keep=500) == 5
    assert sorted(p.parent.name for p in tmp_path.glob("*/object")) == [
        "05",
        "06",
        "07",
        "08",
        "09",
    ]


def test_esphome_is_not_run_again_for_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    newproject.create(tmp_path / "a", "c3", "a", "esphome")
    config = esphome.read(tmp_path / "a" / "a.yaml")
    commands: list[list[str]] = []

    def run(cmd: list[str], **_: object) -> object:
        commands.append(cmd)
        config.factory_bins[0].parent.mkdir(parents=True, exist_ok=True)
        config.factory_bins[0].write_bytes(bytes([len(commands)]))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(esphome, "find_esphome", lambda: None)
    monkeypatch.setattr(esphome.subprocess, "run", run)
    said: list[str] = []
    for always, count in ((False, 1), (False, 1), (True, 2)):
        esphome.build(config, True, said.append, "docker", always=always)
        assert len(commands) == count
    assert "has not changed" in said[1]
    with config.path.open("a", encoding="utf-8") as file:
        file.write("# changed\n")
    esphome.build(config, True, said.append, "docker")
    assert len(commands) == 3
    # In Docker it compiles in the volume, not in the shared folder
    (env,) = [a for a in commands[0] if a.startswith("ESPHOME_BUILD_PATH=")]
    assert env.startswith("ESPHOME_BUILD_PATH=/cache/")
    assert commands[0][-2:] == ["a.yaml", "a"]


def test_the_tools_are_prepared_ahead(tmp_path: Path, pio: FakePio) -> None:
    assert prepare.ready() == {"esphome": False, "arduino": False}
    prepare.prepare("arduino", "c3", lambda _: None)
    assert pio.calls[0] == "run"
    assert prepare.ready() == {"esphome": False, "arduino": True}
    assert not any((tmp_path / "home" / "prepare").iterdir())


def test_the_studio_says_whether_the_tools_are_here(tmp_path: Path, pio: FakePio) -> None:
    server = editor.Server(None, workspace=studio.Workspace(tmp_path))
    try:
        tools = server.handle({"cmd": "hello"})["tools"]
        assert tools == {"esphome": False, "arduino": False, "going": None}
        with pytest.raises(editor.EditorError, match="no tools"):
            server.handle({"cmd": "prepare", "firmware": "cobol"})
    finally:
        server.close()


def test_two_builds_of_a_firmware_wait_for_each_other(tmp_path: Path) -> None:
    lock = tmp_path / "cache" / "lock"
    order: list[str] = []
    inside, waits = threading.Event(), threading.Event()

    def second() -> None:
        inside.wait(5)
        with buildcache.alone(lock, waits.set):
            order.append("second")

    thread = threading.Thread(target=second)
    thread.start()
    with buildcache.alone(lock, lambda: order.append("waited for nothing")):
        inside.set()
        assert waits.wait(5)
        order.append("first")
    thread.join(5)
    assert order == ["first", "second"]


def test_two_projects_do_not_write_the_shared_objects_together(
    tmp_path: Path, pio: FakePio, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = pio.run
    going: list[str] = []
    together: list[list[str]] = []

    def slow(cmd: list[str], cwd: Path, env: dict, **more: object) -> object:
        going.append(str(cwd))
        time.sleep(0.05)
        if len(going) > 1:
            together.append(list(going))
        done = real(cmd, cwd=cwd, env=env, **more)
        going.remove(str(cwd))
        return done

    monkeypatch.setattr(emulator.subprocess, "run", slow)
    projects = [_project(tmp_path / name) for name in "abc"]
    with ThreadPoolExecutor() as pool:
        list(pool.map(_build, projects))
    assert pio.calls.count("run") == 3
    assert together == []


@pytest.fixture
def ahead(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[editor.Ahead]:
    """The studio's builds ahead, the tools being here and `domiot build` a stand-in."""
    monkeypatch.setenv("DOMIOT_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(prepare, "ready", lambda: {"arduino": True, "esphome": False})
    monkeypatch.setattr(editor.Ahead, "DELAY_S", 0.05)
    real = subprocess.Popen

    def popen(cmd: list[str], **options: Any) -> Any:
        assert cmd[2:6] == ["-m", "domiot", "build", "--if-changed"]
        script = "print('src/main.cpp:2:1: error: no'); raise SystemExit(1)"
        return real([sys.executable, "-c", script], **options)

    monkeypatch.setattr(editor.subprocess, "Popen", popen)
    sent: queue.Queue[dict[str, Any]] = queue.Queue()
    out = editor.Ahead(lambda folder, message: sent.put({**message, "of": folder.name}), True)
    out.sent = sent  # type: ignore[attr-defined]
    yield out
    out.stop()


def _until_exit(ahead: editor.Ahead) -> dict[str, Any]:
    while True:
        message = ahead.sent.get(timeout=20)  # type: ignore[attr-defined]
        if message["msg"] == "ahead_exit":
            return message


def test_a_project_is_built_ahead_and_its_mistakes_told(tmp_path: Path, ahead) -> None:
    firmware = _project(tmp_path / "essai")
    folder = firmware.parent
    drawn = {"firmware": {"platformio": "firmware"}}
    ahead.ask(folder, drawn)
    assert not ahead.timers  # only opened, never run here: its scripts are not started
    buildcache.remember(folder)
    ahead.ask(folder, drawn)
    ahead.ask(folder, drawn)  # saved twice in a row: one build
    told = _until_exit(ahead)
    assert told["code"] == 1 and told["of"] == "essai"
    assert [e["line"] for e in told["errors"]] == [2]
    time.sleep(0.3)
    assert ahead.sent.empty()


def test_nothing_is_downloaded_or_built_ahead_without_being_asked(tmp_path: Path, ahead) -> None:
    folder = _project(tmp_path / "essai").parent
    buildcache.remember(folder)
    ahead.ask(folder, {"firmware": {"esphome": "essai.yaml"}})  # its tools are not here
    ahead.ask(folder, {"firmware": None})
    assert not ahead.timers
    ahead.ask(folder, {"firmware": {"platformio": "firmware"}})
    ahead.cancel(folder)  # a run starts: it builds by itself
    assert not ahead.timers
    ahead.stop()
    ahead.ask(folder, {"firmware": {"platformio": "firmware"}})
    assert not ahead.timers


def test_a_studio_run_uses_docker_only_for_a_project_with_services() -> None:
    assert editor._broker({"parts": []}) == ["--broker", "builtin"]
    assert editor._broker({"services": {"mqtt": {}}}) == []
