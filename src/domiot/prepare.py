"""`domiot prepare`: the build tools, downloaded before they are needed.

The first program of a computer downloads its compiler and its libraries, about 4 GB:
long after a click on ▶, when one waits for a LED. This builds `domiot new`'s project
once, in domIOT's data folder: the tools come, and the Arduino core stays compiled for
the projects to come (buildcache.shared_objects).
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path

from . import emulator, emulator_release, esphome, newproject, services

KINDS = tuple(newproject.FIRMWARES)


class PrepareError(Exception):
    pass


def _marks() -> Path:
    return emulator_release.data_home() / "prepared.json"


def _tools(kind: str) -> str:
    """What a preparation is good for: another ESPHome brings other tools."""
    return esphome.ESPHOME_VERSION if kind == "esphome" else "1"


def ready() -> dict[str, bool]:
    """The kinds of firmware whose tools are here."""
    try:
        marks = json.loads(_marks().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        marks = {}
    marks = marks if isinstance(marks, dict) else {}
    out = {kind: marks.get(kind) == _tools(kind) for kind in KINDS}
    # Projects built before, without domiot prepare, brought them too
    packages = emulator.platformio_home() / "packages" / "framework-arduinoespressif32"
    out["arduino"] = emulator.find_pio() is not None and (out["arduino"] or packages.is_dir())
    return out


def prepare(kind: str, chip: str, say: Callable[[str], None]) -> None:
    """Build a new project of this kind for this chip, then throw it away."""
    home = emulator_release.data_home()
    folder = home / "prepare" / f"{kind}-{chip}"
    shutil.rmtree(folder, ignore_errors=True)
    try:
        newproject.create(folder, chip=chip, name=folder.name, firmware=kind)
        if kind == "esphome":
            config = esphome.read(folder / f"{folder.name}.yaml")
            esphome.build(config, True, say, services.docker(), always=True)
        else:
            firmware = folder / "firmware"
            env = emulator.default_env(firmware)
            cache = folder / ".domiot" / "build"
            board = emulator.chip_of({"board": newproject.TEMPLATES[chip].board})
            emulator.build_firmware(firmware, env, True, cache, say, always=True, chip=board)
    except (newproject.NewProjectError, esphome.EsphomeError, emulator.SetupError) as exc:
        raise PrepareError(str(exc)) from None
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    marks = {k: _tools(k) for k, done in ready().items() if done or k == kind}
    _marks().write_text(json.dumps(marks) + "\n", encoding="utf-8")
