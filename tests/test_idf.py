"""ESP-IDF projects (M12): flasher_args.json, the build command, the checks."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from domiot import idf
from domiot.cli import main
from domiot.emulator import FLASH_SIZE, SetupError


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "fw"
    build = project / "build"
    (build / "bootloader").mkdir(parents=True)
    (build / "partition_table").mkdir()
    (project / "CMakeLists.txt").write_text("project(x)\n")
    (build / "bootloader" / "bootloader.bin").write_bytes(b"B" * 16)
    (build / "partition_table" / "partition-table.bin").write_bytes(b"P" * 16)
    (build / "app.bin").write_bytes(b"A" * 32)
    files = {
        "0x10000": "app.bin",
        "0x0": "bootloader/bootloader.bin",
        "0x8000": "partition_table/partition-table.bin",
    }
    (build / "flasher_args.json").write_text(json.dumps({"flash_files": files}))
    return project


def test_the_images_of_flasher_args_are_merged(tmp_path: Path) -> None:
    project = _project(tmp_path)
    image, parts = idf.build(project, "esp32c3", False, tmp_path / "cache", print, None)
    assert [offset for offset, _ in parts] == [0, 0x8000, 0x10000]
    data = image.read_bytes()
    assert len(data) == FLASH_SIZE
    assert data[:16] == b"B" * 16 and data[0x8000:0x8010] == b"P" * 16
    assert data[0x10000:0x10020] == b"A" * 32 and data[0x10020] == 0xFF


def test_without_a_build_it_says_how(tmp_path: Path) -> None:
    project = _project(tmp_path)
    (project / "build" / "flasher_args.json").unlink()
    with pytest.raises(SetupError, match="domiot build"):
        idf.build(project, "esp32c3", False, tmp_path / "cache", print, None)


def test_the_build_runs_in_the_pinned_image_without_idf_py(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(idf.shutil, "which", lambda name: None)
    cmd = idf.build_command(tmp_path, "esp32s3", "docker")
    assert cmd[:2] == ["docker", "run"] and idf.IDF_IMAGE in cmd
    assert "@sha256:" in idf.IDF_IMAGE
    assert cmd[-3:-1] == ["bash", "-c"] and "idf.py -DIDF_TARGET=esp32s3 build" in cmd[-1]
    with pytest.raises(SetupError, match="Docker"):
        idf.build_command(tmp_path, "esp32s3", None)
    monkeypatch.setattr(idf.shutil, "which", lambda name: "/idf/idf.py")
    assert idf.build_command(tmp_path, "esp32", None) == [
        "/idf/idf.py",
        "-DIDF_TARGET=esp32",
        "build",
    ]


def test_the_check_wants_an_idf_project_and_a_flash_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "fw").mkdir()
    for firmware, problem in (
        ("idf: fw", "not an ESP-IDF project"),
        ("binary: fw", "is not a file"),
        ("arduino: fw", "not built by domiot yet"),
    ):
        (tmp_path / "domiot.yaml").write_text(
            f"format: 1\nname: x\nboard: esp32-c3-devkitm-1\nfirmware:\n  {firmware}\n"
        )
        assert main(["check", str(tmp_path)]) == 1
        assert problem in capsys.readouterr().err
