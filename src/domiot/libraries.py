"""Arduino libraries for a computer without network: the visitors' containers (online.py).

``python -m domiot.libraries FOLDER`` downloads those of the parts' examples, when the
visitors' image is made; each goes in a folder of its own, with what it needs. With
DOMIOT_LIBRARIES naming that folder, a build first copies the ones platformio.ini asks for
where PlatformIO looks for them (.pio/libdeps): it finds them there and downloads nothing.
"""

from __future__ import annotations

import configparser
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

from . import emulator, guides

VARIABLE = "DOMIOT_LIBRARIES"


class LibraryError(Exception):
    pass


def key(spec: str) -> str:
    """'adafruit/DHT sensor library@^1.4.6' -> 'adafruit--dht-sensor-library'"""
    name = spec.split("@")[0].strip().lower()
    return "--".join(re.sub(r"[^a-z0-9]+", "-", p).strip("-") for p in name.split("/"))


def examples() -> list[str]:
    """What the parts' examples put in lib_deps."""
    found: dict[str, str] = {}
    for guide in guides.guides().values():
        code = guide.get("code") or []
        for item in code if isinstance(code, list) else [code]:
            for spec in item.get("libraries") or []:
                found.setdefault(key(spec), spec)
    return [found[k] for k in sorted(found)]


def download(folder: Path, specs: Iterable[str]) -> None:
    pio = emulator.find_pio()
    if pio is None:
        raise LibraryError("PlatformIO not found: pip install platformio")
    for spec in specs:
        storage = folder / key(spec)
        storage.mkdir(parents=True, exist_ok=True)  # PlatformIO wants it there
        cmd = [pio, "pkg", "install", "--storage-dir", str(storage), "--library", spec]
        if subprocess.run(cmd, check=False).returncode:
            raise LibraryError(f"{spec} was not downloaded")


def asked(ini: Path) -> list[str]:
    """The lib_deps of every section of a platformio.ini."""
    config = configparser.ConfigParser(
        interpolation=None, strict=False, inline_comment_prefixes=(" ;",)
    )
    try:
        config.read_string(ini.read_text(encoding="utf-8"))
    except (OSError, ValueError, configparser.Error):
        return []  # PlatformIO says what is wrong with it
    found = []
    for section in config.sections():
        for item in re.split(r"\n|, ", config.get(section, "lib_deps", fallback="")):
            item = item.strip()
            # One word is a library of the Arduino core (Wire), ${...} is another section's
            if item and not item.startswith((";", "#", "${")) and re.search(r"[/:]", item):
                found.append(item)
    return found


def bring(firmware: Path, env: str) -> None:
    """Before a build: the libraries it asks for, from the folder of DOMIOT_LIBRARIES."""
    source = os.environ.get(VARIABLE)
    if not source:
        return
    missing = []
    for spec in asked(firmware / "platformio.ini"):
        here = Path(source) / key(spec)
        if "://" in spec or not here.is_dir():
            missing.append(spec)
            continue
        for library in sorted(p for p in here.iterdir() if p.is_dir()):
            dest = firmware / ".pio" / "libdeps" / env / library.name
            if not dest.exists():
                shutil.copytree(library, dest)
    if missing:
        raise LibraryError(
            f"this server does not have the library {', '.join(missing)}: without an account, "
            "only those of the parts' examples are here"
        )


if __name__ == "__main__":
    download(Path(sys.argv[1]), examples())
