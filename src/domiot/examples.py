"""The examples that come with domIOT: `domiot example NAME [DIR]` copies one."""

from __future__ import annotations

import shutil
from pathlib import Path

# In the wheel they are next to the package (pyproject.toml, force-include); in a
# clone of the repository, at its root
_PLACES = (
    Path(__file__).parent / "data" / "examples",
    Path(__file__).resolve().parents[2] / "examples",
)
_SKIP = shutil.ignore_patterns(
    ".domiot", ".pio", "secrets.ini", "secrets.yaml", ".esphome", "__pycache__"
)


class ExampleError(Exception):
    pass


def folder() -> Path | None:
    return next((p for p in _PLACES if p.is_dir()), None)


def names() -> list[str]:
    root = folder()
    if root is None:
        return []
    return sorted(
        p.name
        for p in root.iterdir()
        if (p / "domiot.yaml").is_file() or (p / "system.yaml").is_file()
    )


def copy(name: str, dest: Path) -> Path:
    root = folder()
    if root is None or name not in names():
        known = ", ".join(names()) or "none"
        raise ExampleError(f"no example named {name!r} (examples: {known})")
    if dest.exists() and any(dest.iterdir()):
        raise ExampleError(f"{dest} already exists and is not empty")
    shutil.copytree(root / name, dest, ignore=_SKIP, dirs_exist_ok=True)
    return dest
