"""ESP-IDF projects without Arduino nor PlatformIO (M12): idf.py build, then the
images listed in build/flasher_args.json merged into one flash image."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from .emulator import SetupError, merge_flash

IDF_VERSION = "v5.5.7"
# Pinned by digest: the same compiler and libraries on every computer
IDF_IMAGE = (
    f"espressif/idf:{IDF_VERSION}"
    "@sha256:aa17bee083eb2dddc80b9e42303da1b37c2339cec539fcb38ebf32c5c3e5cafe"
)


def flash_parts(build_dir: Path) -> list[tuple[int, Path]]:
    """Where each image goes in flash, from idf.py's flasher_args.json: the
    bootloader, the partition table, ota data if any and the application."""
    args_file = build_dir / "flasher_args.json"
    if not args_file.is_file():
        raise SetupError(
            f"no {args_file.name} in {build_dir}: build the project (domiot build), "
            "or give a ready flash image with --flash"
        )
    try:
        files = json.loads(args_file.read_text(encoding="utf-8"))["flash_files"]
        return sorted((int(offset, 0), build_dir / rel) for offset, rel in files.items())
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise SetupError(f"{args_file} cannot be read: {exc}") from None


def build_command(project: Path, target: str, docker: str | None) -> list[str]:
    """idf.py on the PATH (an ESP-IDF shell), else the pinned ESP-IDF image."""
    idf_py = shutil.which("idf.py")
    if idf_py is not None:
        return [idf_py, f"-DIDF_TARGET={target}", "build"]
    if docker is None:
        raise SetupError(
            "neither idf.py (an ESP-IDF shell) nor Docker found: install one of them so "
            "that domiot can build the ESP-IDF project, or give a flash image with --flash"
        )
    cmd = [docker, "run", "--rm", "-v", f"{project.resolve()}:/project", "-w", "/project"]
    build = f"idf.py -DIDF_TARGET={target} build"
    if sys.platform != "win32" and hasattr(os, "getuid"):
        # The image's tools want root; what the build leaves belongs to the user
        build += f"; s=$?; chown -R {os.getuid()}:{os.getgid()} /project; exit $s"
    return cmd + [IDF_IMAGE, "bash", "-c", build]


def build(
    project: Path,
    target: str,
    build: bool,
    cache: Path,
    say: Callable[[str], None],
    docker: str | None,
) -> tuple[Path, list[tuple[int, Path]]]:
    """Build the ESP-IDF project for target (esp32c3, esp32, esp32s3) and merge its
    images into cache/idf/flash.bin; without build, the last build is used."""
    if not (project / "CMakeLists.txt").is_file():
        raise SetupError(f"{project} is not an ESP-IDF project: no CMakeLists.txt")
    if build:
        cmd = build_command(project, target, docker)
        say(f"Building the firmware: idf.py build for {target} (in {project})")
        if subprocess.run(cmd, cwd=project, check=False).returncode:
            raise SetupError("the firmware build failed (idf.py build)")
    parts = flash_parts(project / "build")
    image = cache / "idf" / "flash.bin"
    merge_flash(parts, image)
    return image, parts
