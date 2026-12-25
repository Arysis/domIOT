"""``domiot emulator install``: the tested DomIOT-qemu pre-release (finding 11)."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path

import pytest

from domiot import emulator, emulator_release
from domiot.cli import main

ROOT = Path(__file__).resolve().parent.parent


LOADER_ERROR = (
    "qemu-system-riscv32: error while loading shared libraries: libSDL2-2.0.so.0: "
    "cannot open shared object file: No such file or directory"
)
APT_LINE = "sudo apt install libpixman-1-0 libgcrypt20 libsdl2-2.0-0"


def _archive(
    folder: Path, name: str, binary: str = "", script: bytes = b"#!/bin/sh\n"
) -> tuple[Path, str]:
    """A release archive like build.yml makes: qemu/bin and qemu/share/qemu."""
    binary = binary or emulator_release.binary_in(Path(".")).name
    path = folder / name
    with tarfile.open(path, "w:xz") as tar:
        for member, data in (
            (f"qemu/bin/{binary}", script),
            ("qemu/share/qemu/esp32c3-rom.bin", b"rom"),
        ):
            info = tarfile.TarInfo(member)
            info.size, info.mode = len(data), 0o755
            tar.addfile(info, io.BytesIO(data))
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """A pinned pre-release served from a local folder, installed under tmp_path."""
    served = tmp_path / "served"
    served.mkdir()
    name = "DomIOT-qemu-riscv32-softmmu-v9.2.2_domiot.1-test.tar.xz"
    _, sha256 = _archive(served, name)
    key = emulator_release.platform_key() or "linux-x86_64"
    pin = {
        "repository": "Arysis/DomIOT-qemu",
        "tag": "v9.2.2-domiot.1",
        "commit": "0" * 40,
        "assets": {key: {"name": name, "sha256": sha256}},
    }
    monkeypatch.setattr(emulator_release, "pin", lambda: pin)
    monkeypatch.setattr(emulator_release, "platform_key", lambda *a: key)
    monkeypatch.setenv("DOMIOT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DOMIOT_EMULATOR_URL", served.as_uri())
    monkeypatch.delenv("DOMIOT_QEMU", raising=False)
    return pin


def test_install_checks_and_unpacks_the_archive(release: dict, tmp_path: Path) -> None:
    assert emulator_release.installed_binary() is None
    binary = emulator_release.install(say=lambda text: None)
    folder = tmp_path / "home" / "emulator" / "v9.2.2-domiot.1"
    assert binary == emulator_release.binary_in(folder) and binary.is_file()
    assert (folder / "qemu" / "share" / "qemu" / "esp32c3-rom.bin").is_file()
    marker = json.loads((folder / emulator_release.MARKER).read_text("utf-8"))
    assert marker["tag"] == "v9.2.2-domiot.1" and marker["commit"] == "0" * 40
    assert emulator_release.installed_binary() == binary
    # domiot run finds it, its ROM next to it
    assert emulator.find_qemu(None) == binary
    assert emulator.rom_dir(binary) == folder / "qemu" / "share" / "qemu"
    said: list[str] = []
    assert emulator_release.install(say=said.append) == binary  # already there
    assert said == [f"qemu-system-riscv32 v9.2.2-domiot.1 is already installed: {binary}"]


def test_a_wrong_checksum_installs_nothing(release: dict, tmp_path: Path) -> None:
    key = next(iter(release["assets"]))
    release["assets"][key]["sha256"] = "1" * 64
    with pytest.raises(emulator_release.InstallError, match="does not match the checksum"):
        emulator_release.install(say=lambda text: None)
    assert not (tmp_path / "home" / "emulator" / "v9.2.2-domiot.1").exists()
    assert emulator_release.installed_binary() is None


def test_another_pin_needs_another_install(release: dict) -> None:
    emulator_release.install(say=lambda text: None)
    release["tag"] = "v9.2.2-domiot.2"
    assert emulator_release.installed_binary() is None


def test_no_build_for_this_system(release: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(emulator_release, "platform_key", lambda *a: "linux-riscv64")
    with pytest.raises(emulator_release.InstallError, match="no build for this system"):
        emulator_release.install(say=lambda text: None)


def test_the_cli(release: dict, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["emulator", "path"]) == 1
    assert "is not installed: domiot emulator install" in capsys.readouterr().err
    assert main(["emulator", "install"]) == 0
    assert "Installed: " in capsys.readouterr().out
    assert main(["emulator", "path"]) == 0
    assert capsys.readouterr().out.strip().endswith(emulator_release.binary_in(Path(".")).name)


def test_no_pin_yet(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(emulator_release, "pin", lambda: {"repository": "a/b", "tag": None})
    assert emulator_release.installed_binary() is None
    assert main(["emulator", "install"]) == 1
    assert "pins no qemu-system-riscv32 yet" in capsys.readouterr().err


def test_platform_names() -> None:
    assert emulator_release.platform_key("Windows", "AMD64") == "windows-x86_64"
    assert emulator_release.platform_key("Linux", "x86_64") == "linux-x86_64"
    assert emulator_release.platform_key("Darwin", "arm64") == "macos-arm64"
    assert emulator_release.platform_key("Linux", "riscv64") is None


def test_the_ci_tests_the_pinned_emulator() -> None:
    """QEMU_REF, the emulator of the CI's end-to-end tests, is the pinned commit."""
    pin = json.loads((ROOT / "src" / "domiot" / "data" / "emulator.json").read_text("utf-8"))
    if not pin["tag"]:
        pytest.skip("no pre-release pinned yet")
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8")
    assert f"QEMU_REF: {pin['commit']}" in ci, "run tools/pin_emulator.py"
    names = {asset["name"] for asset in pin["assets"].values()}
    assert all(pin["tag"].replace("-", "_") in name for name in names)


@pytest.mark.skipif(sys.platform == "win32", reason="file permissions")
def test_the_binary_stays_executable(release: dict) -> None:
    binary = emulator_release.install(say=lambda text: None)
    assert binary.stat().st_mode & 0o100


def _script(path: Path, body: str) -> Path:
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for QEMU")
def test_a_missing_library_is_named_with_its_packages(tmp_path: Path) -> None:
    fine = _script(tmp_path / "fine", "echo 'QEMU emulator version 9.2.2'")
    assert emulator_release.start_problem(fine) is None
    broken = _script(tmp_path / "broken", f"echo '{LOADER_ERROR}' >&2; exit 127")
    problem = emulator_release.start_problem(broken)
    assert problem is not None and problem.splitlines()[0] == LOADER_ERROR
    assert APT_LINE in problem
    other = _script(tmp_path / "other", "echo 'something else' >&2; exit 1")
    assert emulator_release.start_problem(other) == "something else"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="checked on Linux only")
def test_install_says_when_the_emulator_does_not_start(
    release: dict, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The pre-release's Linux build needs libSDL2, which a fresh PC may lack."""
    key = next(iter(release["assets"]))
    script = f"#!/bin/sh\necho '{LOADER_ERROR}' >&2\nexit 127\n".encode()
    _, release["assets"][key]["sha256"] = _archive(
        tmp_path / "served", release["assets"][key]["name"], script=script
    )
    assert main(["emulator", "install"]) == 1
    err = capsys.readouterr().err
    assert f"The emulator is installed but does not start: {LOADER_ERROR}" in err
    assert APT_LINE in err
    # kept: once the libraries are there, no new download
    assert emulator_release.installed_binary() is not None


def test_the_store_python_installs_outside_appdata(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The Microsoft Store's Python redirects AppData\\Local: QEMU then lacks its ROM."""
    monkeypatch.delenv("DOMIOT_HOME", raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "me")
    monkeypatch.setattr(sys, "base_prefix", r"C:\Python312")
    assert emulator_release.data_home() == tmp_path / "Local" / "domiot"
    store = r"C:\Program Files\WindowsApps\PythonSoftwareFoundation.Python.3.12_3.12.2800.0_x64__qbz5n2kfra8p0"
    monkeypatch.setattr(sys, "base_prefix", store)
    assert emulator_release.data_home() == tmp_path / "me" / ".domiot"


def test_install_takes_what_exists_for_this_computer(
    release: dict, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    release["own"] = {"avr": {**release, "tag": "domiot-avr-1", "assets": {"other-system": {}}}}
    asked: list[str] = []
    monkeypatch.setattr(
        emulator_release, "install", lambda force, target: asked.append(target) or Path("x")
    )
    monkeypatch.setattr(emulator_release, "start_problem", lambda binary: None)
    assert main(["emulator", "install"]) == 0
    assert asked == ["riscv32"]
    assert "Not built for this system yet: domiot-avr" in capsys.readouterr().err
