"""Building less: what a firmware is made of, and the objects its projects share.

``fingerprint`` sums up everything a build reads in its folder. When it is the last
build's, a run starts at once instead of asking the build tool, which takes seconds to
answer that nothing changed. When a build may read something that is not in the folder (a
library next to it, a package fetched from the network), there is no fingerprint and the
tool decides.

``shared_objects`` is a folder where PlatformIO keeps what it compiled, for all the
projects: a new project finds the Arduino core there, already compiled.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import IO, Any

from . import __version__, emulator_release

# What a build writes, or never reads
_SKIP = {".pio", ".esphome", ".domiot", ".git", ".vscode", "__pycache__"}
_SKIP_ROOT = {"scenarios", "domiot.yaml", "editor.json"}  # domIOT's own, next to an ESPHome YAML
_SETTINGS = {".ini", ".csv", ".py", ".json", ".defaults", ".cmake"}
_TEXT = {".ini", ".yaml", ".yml", ".py", ".json", ".c", ".cpp", ".cc", ".h", ".hpp", ".ino", ".s"}
_MAX_BYTES = 64 << 20  # past it, asking the build tool is as quick
# Beyond the folder: a path that leaves it, a link, a remote package that is refreshed
_AWAY = re.compile(
    r"\.\.[\\/]|symlink:|file://|\$\{sysenv|github:|git@|https?://\S+\.git\b"
    r"|\burl:\s*\S*://|\bextra_scripts\b"
)
_ABSOLUTE = re.compile(r"""(?:^|[\s"'=:])(?:/[A-Za-z][\w.-]*/|[A-Za-z]:[\\/])""", re.MULTILINE)
# ESPHome's encryption key: 32 random bytes, which may read like /a/path/
_KEY = re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{43}=")

MAX_SHARED_BYTES = 3 << 30
_KEPT_SHARED_BYTES = 2 << 30


def _files(folder: Path) -> list[Path]:
    found = []
    for base, folders, names in os.walk(folder):
        skip = _SKIP | _SKIP_ROOT if Path(base) == folder else _SKIP
        folders[:] = sorted(d for d in folders if d not in skip)
        if any((Path(base) / d).is_symlink() for d in folders):
            raise ValueError("a link to another folder")
        found += [Path(base) / n for n in sorted(names) if n not in skip]
    return found


def fingerprint(folder: Path, *extra: Any, settings: bool = False) -> str | None:
    """A text that changes when a file of ``folder`` or ``extra`` does; None when the build
    may read more than the folder. settings: only the build's settings, not the sources."""
    digest = hashlib.sha256(json.dumps([__version__, *extra], default=str).encode())
    total = 0
    try:
        for path in _files(folder):
            if settings and path.suffix.lower() not in _SETTINGS:
                continue
            data = path.read_bytes()
            total += len(data)
            if total > _MAX_BYTES:
                return None
            if path.suffix.lower() in _TEXT:
                text = _KEY.sub("", data.decode("utf-8", errors="replace"))
                config = path.suffix.lower() in {".ini", ".yaml", ".yml"}
                if _AWAY.search(text) or (config and _ABSOLUTE.search(text)):
                    return None
            name = path.relative_to(folder).as_posix().encode()
            digest.update(b"%d %b %d " % (len(name), name, len(data)) + data)
    except (OSError, ValueError):
        return None
    return digest.hexdigest()


def tool(path: str) -> list[Any]:
    """A build command, and when it was installed or updated."""
    with contextlib.suppress(OSError):
        return [path, os.stat(path).st_mtime_ns]
    return [path]


def environment(*prefixes: str) -> dict[str, str]:
    """The environment variables a build tool listens to."""
    return {k: v for k, v in sorted(os.environ.items()) if k.startswith(prefixes)}


class Record:
    """What the last build was made from and gave, in a JSON file next to its image."""

    def __init__(self, path: Path):
        self.path = path
        self.data: dict[str, Any] = {}
        with contextlib.suppress(OSError, ValueError):
            data = json.loads(path.read_text(encoding="utf-8"))
            self.data = data if isinstance(data, dict) else {}

    def matches(self, name: str, key: str | None) -> bool:
        return key is not None and self.data.get(name) == key

    def write(self, **values: Any) -> None:
        """Not written down (a folder of root's, a full disk), the next run builds again."""
        self.data = values
        partial = self.path.with_name(self.path.name + ".part")
        with contextlib.suppress(OSError):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            partial.write_text(json.dumps(values, indent=1) + "\n", encoding="utf-8")
            partial.replace(self.path)


def _known() -> Path:
    return emulator_release.data_home() / "known-projects.json"


def known(folder: Path) -> bool:
    """This project was created or run by the person, on this computer. Building runs a
    project's own scripts: one just downloaded is not built because it was opened."""
    try:
        folders = json.loads(_known().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(folders, list) and str(folder.resolve()) in folders


def remember(folder: Path) -> None:
    if known(folder):
        return
    try:
        folders = json.loads(_known().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        folders = []
    kept = [f for f in folders if isinstance(f, str)] if isinstance(folders, list) else []
    with contextlib.suppress(OSError):  # it is then not built ahead, only when run
        _known().parent.mkdir(parents=True, exist_ok=True)
        _known().write_text(json.dumps([*kept[-999:], str(folder.resolve())]), encoding="utf-8")


@contextlib.contextmanager
def alone(path: Path, waiting: Callable[[], None]) -> Iterator[None]:
    """One build of a firmware at a time, whoever asks (the studio builds ahead while a run
    starts). ``path``: a lock file, let go by the system when its process ends. waiting() is
    called when another build holds it."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        file = path.open("a+b")
    except OSError:  # a folder one cannot write in: the build tool will say so
        yield
        return
    with file:
        if not _lock(file):
            waiting()
            while not _lock(file):
                time.sleep(0.1)
        yield


def _lock(file: IO[bytes]) -> bool:
    try:
        if sys.platform == "win32":
            import msvcrt

            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def shared_objects(inis: Iterable[Path]) -> Path | None:
    """The folder of the objects shared by the PlatformIO projects; None when the user
    chose one (PLATFORMIO_BUILD_CACHE_DIR, or build_cache_dir in platformio.ini)."""
    if os.environ.get("PLATFORMIO_BUILD_CACHE_DIR"):
        return None
    for ini in inis:
        with contextlib.suppress(OSError):
            if "build_cache_dir" in ini.read_text(encoding="utf-8", errors="replace"):
                return None
    folder = emulator_release.data_home() / "platformio-objects"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return folder


def prune(folder: Path, limit: int = MAX_SHARED_BYTES, keep: int = _KEPT_SHARED_BYTES) -> int:
    """Past ``limit`` bytes, delete the objects unused for the longest time until ``keep``
    are left. Returns how many went. An object deleted is compiled again when needed."""
    objects = []
    for path in folder.rglob("*"):
        with contextlib.suppress(OSError):
            stat = path.stat()
            if path.is_file() and path.name != "config":  # SCons's own settings
                objects.append((max(stat.st_atime, stat.st_mtime), stat.st_size, path))
    total = sum(size for _, size, _ in objects)
    gone = 0
    if total > limit:
        for _, size, path in sorted(objects, key=lambda o: o[0]):
            if total <= keep:
                break
            with contextlib.suppress(OSError):
                path.unlink()
                total -= size
                gone += 1
    return gone
