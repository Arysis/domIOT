"""The studio (phase 4): `domiot studio [folder]`, a small server that stays open on a
folder of projects. The page lists them, creates new ones (`domiot new`'s template),
opens one in the wiring editor, and edits its text files: the firmware's code or
ESPHome YAML, the scenarios, Home Assistant's configuration. The run button is the
editor's.

The files the page may read and write are the project's text files, inside its folder,
never .domiot/ (the runs), the build folders or a link out of the folder. The rest is
the editor's security (ADR 0012): 127.0.0.1, a token, the Host and Origin checked.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import os
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any

import yaml

from . import newproject, starters, yaml12
from .project import PROJECT_FILE

SYSTEM_FILE = "system.yaml"
TEXT_SUFFIXES = {
    ".yaml", ".yml", ".cpp", ".c", ".h", ".hpp", ".ino", ".ini", ".md", ".txt", ".json",
    ".py", ".cmake", ".csv",
}  # fmt: skip
TEXT_NAMES = {"CMakeLists.txt", "Kconfig", "sdkconfig.defaults", ".gitignore"}
SKIP_DIRS = {".domiot", ".esphome", ".pio", "build", "managed_components", ".git", "__pycache__"}
# What a build leaves: made again, and tied to the folder it was made in
BUILT = (".domiot", ".esphome", ".pio", "__pycache__")
TRASH = ".trash"
SKIP_FILES = {"editor.json"}  # the drawing's positions: the editor writes it
MAX_BYTES = 512 * 1024
MAX_FILES = 400
MAX_ZIP = 700 * 1024  # a page's message is 1 MiB at most, in base64
_NAME = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?")
_TRASHED = re.compile(r"(\d{13})-(.+)")
_SCENARIO_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,40}")

SCENARIO = """\
format: 1
description: {description}
duration: 1h
start: "2027-01-11T08:00:00+01:00"
timezone: Europe/Paris
events: []
#  - at: day 1 08:05
#    do: bouton.press
checks: []
#  - output of led within 2s after bouton.press
"""


SYSTEM = """\
# Several devices on one clock: each folder below is a domIOT project. They share
# one Mosquitto and one Home Assistant, and talk through them.
format: 1
name: {name}
devices: [{devices}]
services:
  home_assistant:
    config: home-assistant
"""


class StudioError(Exception):
    pass


def _summary(folder: Path) -> dict[str, Any] | None:
    """What the list shows of a folder: a project, a system, or None."""
    if (folder / SYSTEM_FILE).is_file():
        try:
            data = yaml12.load((folder / SYSTEM_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError, yaml.YAMLError):
            data = {}
        devices = data.get("devices") if isinstance(data, dict) else None
        names = [str(d) for d in devices] if isinstance(devices, list) else []
        return {"kind": "system", "devices": names}
    if (folder / PROJECT_FILE).is_file():
        try:
            data = yaml12.load((folder / PROJECT_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError, yaml.YAMLError):
            data = {}
        data = data if isinstance(data, dict) else {}
        firmware = data.get("firmware")
        kind = next(iter(firmware), "") if isinstance(firmware, dict) and firmware else ""
        parts = data.get("parts")
        return {
            "kind": "project",
            "board": str(data.get("board") or ""),
            "firmware": str(kind),
            "parts": len(parts) if isinstance(parts, list) else 0,
        }
    return None


def valid_name(name: object) -> bool:
    return isinstance(name, str) and _NAME.fullmatch(name) is not None


def _changed(folder: Path) -> float:
    """When the project was last saved: the studio writes one of these each time."""
    times = [0.0]
    for name in (PROJECT_FILE, SYSTEM_FILE, "editor.json", "firmware/src/main.cpp"):
        with contextlib.suppress(OSError):
            times.append((folder / name).stat().st_mtime)
    return max(times)


class Workspace:
    """The studio's folder: one sub-folder per project (or per system of devices)."""

    def __init__(self, root: Path):
        self.root = root

    def projects(self) -> list[dict[str, Any]]:
        """Each project, the last saved first: name (its folder, "system/device" for a
        system's device)."""
        found: list[dict[str, Any]] = []
        if not self.root.is_dir():
            return found
        folders = sorted(p for p in self.root.iterdir() if p.is_dir())
        for folder in sorted(folders, key=_changed, reverse=True):
            if folder.name.startswith("."):
                continue
            info = _summary(folder)
            if info is None:
                continue
            found.append({"name": folder.name, "changed": _changed(folder), **info})
            for device in info.get("devices", []):
                sub = _summary(folder / device)
                if sub is not None and sub["kind"] == "project":
                    found.append({"name": f"{folder.name}/{device}", "system": folder.name, **sub})
        return found

    def folder(self, name: str) -> Path:
        """A project's folder from its name in the list, inside the workspace."""
        parts = str(name).split("/")
        if not 1 <= len(parts) <= 2 or not all(_NAME.fullmatch(p) or _safe(p) for p in parts):
            raise StudioError(f"no project {name!r}")
        folder = self.root.joinpath(*parts)
        if not _inside(folder, self.root) or _summary(folder) is None:
            raise StudioError(f"no project {name!r}")
        return folder

    def _new(self, name: str) -> Path:
        """The folder of a name that no project has."""
        if not _NAME.fullmatch(str(name)):
            raise StudioError(
                f"{name!r}: a project's name is lowercase letters, digits and dashes, "
                "1 to 32 of them (it is also the ESPHome device's name)"
            )
        dest = self.root / name
        if dest.exists():
            raise StudioError(f"there is already a folder {name}")
        return dest

    def own(self, name: str) -> Path:
        """A project or a system that can be renamed, copied or deleted from the list."""
        if "/" in str(name):
            raise StudioError("a device belongs to its system: change it in system.yaml")
        return self.folder(name)

    def rename(self, name: str, new: str) -> Path:
        source, dest = self.own(name), self._new(new)
        _move(source, dest)
        _renamed(dest, name, new)
        for built in BUILT:
            shutil.rmtree(dest / built, ignore_errors=True)
        return dest

    def duplicate(self, name: str) -> Path:
        """A copy, named after it: lamp-2, or the next number that is free."""
        source = self.own(name)
        base = re.sub(r"-\d+$", "", name)
        number = 2
        while (self.root / f"{base[:28].rstrip('-')}-{number}").exists():
            number += 1
        dest = self._new(f"{base[:28].rstrip('-')}-{number}")
        try:
            shutil.copytree(
                source, dest, symlinks=True, ignore=shutil.ignore_patterns(*BUILT, ".git")
            )
        except (OSError, shutil.Error) as exc:
            shutil.rmtree(dest, ignore_errors=True)
            raise StudioError(f"{name} was not copied: {exc}") from None
        _renamed(dest, name, dest.name)
        return dest

    # The trash: .trash/<time>-<name>, in the studio's folder. Nothing leaves it by itself

    def delete(self, name: str) -> str:
        """To the trash; returns its key there."""
        source = self.own(name)
        key = f"{time.time_ns() // 1_000_000}-{name}"
        (self.root / TRASH).mkdir(exist_ok=True)
        _move(source, self.root / TRASH / key)
        return key

    def trash(self) -> list[dict[str, Any]]:
        """What is in it, the last deleted first."""
        found = []
        with contextlib.suppress(OSError):
            for path in (self.root / TRASH).iterdir():
                hit = _TRASHED.fullmatch(path.name)
                if hit and path.is_dir() and not path.is_symlink():
                    found.append({"key": path.name, "name": hit[2], "deleted": int(hit[1]) / 1000})
        return sorted(found, key=lambda t: -float(t["deleted"]))

    def restore(self, key: str) -> Path:
        if not any(t["key"] == key for t in self.trash()):
            raise StudioError("this project is no longer in the trash")
        name = key.split("-", 1)[1]
        dest = self.root / name
        if dest.exists():
            raise StudioError(f"there is already a folder {name}")
        _move(self.root / TRASH / key, dest)
        return dest

    def empty_trash(self, keys: list[str]) -> None:
        """For good, what the page showed: not what another page deleted since."""
        for item in self.trash():
            if item["key"] in keys:
                shutil.rmtree(self.root / TRASH / item["key"], ignore_errors=True)
        if any(item["key"] in keys for item in self.trash()):
            raise StudioError("some files of the trash could not be deleted: a program uses them")

    # A project as one file, for the person to keep: its text files and its drawing

    def export(self, name: str) -> str:
        """The zip, in base64."""
        folder = self.own(name)
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as out:
            drawing = folder / "editor.json"
            if drawing.is_file() and _inside(drawing, folder):
                out.write(drawing, f"{name}/editor.json")
            for file in Files(folder).list():
                out.write(folder / file["path"], f"{name}/{file['path']}")
        return base64.b64encode(packed.getvalue()).decode()

    def bring(self, name: str, packed: str) -> Path:
        """A project from such a zip: only the files the studio edits."""
        dest = self._new(name)
        try:
            data = base64.b64decode(packed, validate=True)
            if len(data) > MAX_ZIP:
                raise StudioError(f"this file is too big ({MAX_ZIP // 1024} KB at most)")
            texts = _unpack(data)
        except (ValueError, zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError):
            raise StudioError("this file is not a project downloaded from the studio") from None
        dest.mkdir(parents=True)
        try:
            for path, text in texts.items():
                if path == "editor.json":
                    (dest / path).write_text(text, encoding="utf-8", newline="\n")
                else:
                    Files(dest).write(path, text)
        except (StudioError, OSError):
            shutil.rmtree(dest, ignore_errors=True)
            raise
        old = re.search(r"(?m)^name:[ \t]*['\"]?([\w-]+)", texts[PROJECT_FILE])
        if old:
            _renamed(dest, old[1], name)
        return dest

    # For the account of the person whose online studio this is (members.py)

    def digests(self) -> dict[str, tuple[str, float]]:
        """Each project by name: a digest of what export() packs, and when it changed."""
        out = {}
        for project in self.projects():
            if project["kind"] != "project" or "system" in project:
                continue
            folder = self.root / project["name"]
            digest = hashlib.sha256()
            for path in ["editor.json", *(f["path"] for f in Files(folder).list())]:
                with contextlib.suppress(OSError):
                    data = (folder / path).read_bytes()
                    digest.update(f"{path}\0{len(data)}\0".encode() + data)
            out[project["name"]] = (digest.hexdigest(), project["changed"])
        return out

    def take_in(self, name: str, packed: str, changed: float) -> None:
        """A project from the account, as old as it was there."""
        folder = self.bring(name, packed)
        for path in folder.rglob("*"):
            if path.is_file():
                os.utime(path, (changed, changed))

    def create(
        self, name: str, chip: str = "c3", firmware: str = "esphome", starter: str = "led"
    ) -> Path:
        dest = self._new(name)
        try:
            if firmware == "arduino":
                starters.create(dest, chip, name, starter)
            else:
                newproject.create(dest, chip=chip, name=name, firmware=firmware)
        except newproject.NewProjectError as exc:
            raise StudioError(str(exc)) from None
        return dest


def _unpack(data: bytes) -> dict[str, str]:
    """A zip's text files by path, from the folder that holds domiot.yaml. What it says of
    its sizes is not believed: a small file can unpack to gigabytes."""
    with zipfile.ZipFile(io.BytesIO(data)) as packed:
        names = [n for n in packed.namelist() if not n.endswith("/")]
        roots = sorted((n for n in names if n.split("/")[-1] == PROJECT_FILE), key=len)
        if not roots:
            raise ValueError("no domiot.yaml")
        base = roots[0][: -len(PROJECT_FILE)]
        out: dict[str, str] = {}
        total = 0
        for name in names:
            path = name.removeprefix(base)
            wanted = path == "editor.json" or _editable(Path(path))
            if not name.startswith(base) or not wanted:
                continue
            with packed.open(name) as file:
                content = file.read(MAX_BYTES + 1)
            total += len(content)
            if len(content) > MAX_BYTES or total > 8 * MAX_BYTES or len(out) >= MAX_FILES:
                raise ValueError("too big")
            out[path] = content.decode("utf-8")
    return out


def _move(source: Path, dest: Path) -> None:
    try:
        source.rename(dest)
    except OSError as exc:  # Windows: a file open in another program holds the folder
        raise StudioError(
            f"{source.name} is in use: close the programs that use its files, then try again "
            f"({exc.strerror or exc})"
        ) from None


def _renamed(folder: Path, old: str, new: str) -> None:
    """The name: line follows the folder's, when it was the same."""
    for file in (folder / PROJECT_FILE, folder / SYSTEM_FILE):
        with contextlib.suppress(OSError, UnicodeDecodeError):
            text = file.read_bytes().decode("utf-8")
            line = rf"(?m)^(name:[ \t]*)(['\"]?){re.escape(old)}\2(?=[ \t\r]*(?:#.*)?$)"
            changed = re.sub(line, rf"\g<1>\g<2>{new}\g<2>", text, count=1)
            if changed != text:
                file.write_bytes(changed.encode("utf-8"))


class System:
    """A system's folder: its system.yaml and its devices, for the page."""

    def __init__(self, workspace: Workspace, name: str):
        folder = workspace.folder(name)
        if not (folder / SYSTEM_FILE).is_file():
            raise StudioError(f"{name} is not a system")
        self.workspace, self.name, self.folder = workspace, name, folder

    @property
    def file(self) -> Path:
        return self.folder / SYSTEM_FILE

    def view(self) -> dict[str, Any]:
        from . import system as multi

        _, devices, errors = multi.load(self.folder)
        shared = sorted(set.intersection(*(set(d.scenarios) for d in devices))) if devices else []
        return {
            "system": self.name,
            "text": self.file.read_text(encoding="utf-8"),
            "devices": [
                {
                    "name": d.name,
                    "board": str(d.project.get("board") or ""),
                    "project": f"{self.name}/{d.name}",
                }
                for d in devices
            ],
            "scenarios": shared,
            "errors": errors,
        }

    def write(self, text: str) -> dict[str, Any]:
        if len(text.encode("utf-8")) > MAX_BYTES:
            raise StudioError("too big")
        self.file.write_text(text, encoding="utf-8", newline="\n")
        return self.view()

    def add_device(self, device: str, chip: str = "c3") -> dict[str, Any]:
        """A new device: a project from the template, added to devices: [...]."""
        if not _NAME.fullmatch(str(device)):
            raise StudioError(f"{device!r}: lowercase letters, digits and dashes")
        if (self.folder / device).exists():
            raise StudioError(f"there is already a folder {device} in {self.name}")
        try:
            data = yaml12.load(self.file.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise StudioError(f"{SYSTEM_FILE} is not valid YAML: {exc}") from None
        names = data.get("devices") if isinstance(data, dict) else None
        if not isinstance(names, list):
            raise StudioError(f"{SYSTEM_FILE} has no devices: [...] list to add to")
        try:
            newproject.create(self.folder / device, chip=chip, name=device)
        except newproject.NewProjectError as exc:
            raise StudioError(str(exc)) from None
        text = self.file.read_text(encoding="utf-8")
        old = "devices: [" + ", ".join(str(n) for n in names) + "]"
        if old in text:
            text = text.replace(old, "devices: [" + ", ".join([*map(str, names), device]) + "]")
        else:  # written by hand otherwise: the list in flow style, comments above kept
            text = re.sub(r"(?m)^devices:.*(?:\n[ \t]+-.*)*", "devices: [" + ", ".join(
                [*map(str, names), device]) + "]", text, count=1)  # fmt: skip
        self.file.write_text(text, encoding="utf-8", newline="\n")
        return self.view()


def create_system(workspace: Workspace, name: str, devices: list[str], chip: str) -> System:
    """A system folder with its devices, each from domiot new's template, and the
    Home Assistant they share."""
    if not _NAME.fullmatch(str(name)):
        raise StudioError(f"{name!r}: lowercase letters, digits and dashes, 1 to 32 of them")
    devices = [str(d).strip() for d in devices if str(d).strip()]
    if len(devices) < 2:
        raise StudioError("a system has two devices or more")
    if len(set(devices)) < len(devices):
        raise StudioError("each device needs a name of its own")
    for d in devices:
        if not _NAME.fullmatch(d):
            raise StudioError(f"{d!r}: a device's name is lowercase letters, digits and dashes")
    dest = workspace.root / name
    if dest.exists():
        raise StudioError(f"there is already a folder {name}")
    dest.mkdir(parents=True)
    for d in devices:
        try:
            newproject.create(dest / d, chip=chip, name=d)
        except newproject.NewProjectError as exc:
            raise StudioError(str(exc)) from None
    (dest / "home-assistant").mkdir()
    (dest / "home-assistant" / "configuration.yaml").write_text(
        newproject._HA, encoding="utf-8", newline="\n"
    )
    (dest / SYSTEM_FILE).write_text(
        SYSTEM.format(name=name, devices=", ".join(devices)), encoding="utf-8", newline="\n"
    )
    return System(workspace, name)


def _safe(part: str) -> bool:
    """A folder name of the list (examples have dashes and digits)."""
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", part)) and ".." not in part


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def version(path: Path) -> str | None:
    """A file's content as a short text, to see that someone else changed it."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    except OSError:
        return None


def _editable(rel: Path) -> bool:
    if any(p in SKIP_DIRS or p.startswith(".") and p != ".gitignore" for p in rel.parts[:-1]):
        return False
    name = rel.name
    if name in SKIP_FILES:
        return False
    return name in TEXT_NAMES or rel.suffix.lower() in TEXT_SUFFIXES


class Files:
    """A project's text files, for the page's code editor."""

    def __init__(self, folder: Path):
        self.folder = folder

    def list(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        root = self.folder.resolve()
        for path in sorted(self.folder.rglob("*")):
            rel = path.relative_to(self.folder)
            if any(p in SKIP_DIRS for p in rel.parts):
                continue
            if not path.is_file() or not _editable(rel) or not _inside(path, root):
                continue
            out.append({"path": rel.as_posix(), "size": path.stat().st_size})
            if len(out) >= MAX_FILES:
                break
        return out

    def _path(self, rel: str) -> Path:
        text = str(rel).replace("\\", "/").strip()
        parts = [p for p in text.split("/") if p]
        if not parts or any(p in ("..", ".") for p in parts) or text.startswith("/"):
            raise StudioError(f"{rel!r} is not a file of the project")
        path = self.folder.joinpath(*parts)
        if not _inside(path, self.folder) or not _editable(Path(*parts)):
            raise StudioError(f"{rel!r} is not a text file the studio edits")
        return path

    def read(self, rel: str) -> str:
        path = self._path(rel)
        if not path.is_file():
            raise StudioError(f"no file {rel}")
        if path.stat().st_size > MAX_BYTES:
            raise StudioError(f"{rel} is too big for the page ({MAX_BYTES // 1024} KB at most)")
        return path.read_text(encoding="utf-8", errors="replace")

    def version(self, rel: str) -> str | None:
        """What tells one content of a file from another; None when there is no file."""
        return version(self._path(rel))

    def write(self, rel: str, text: str) -> None:
        if len(text.encode("utf-8")) > MAX_BYTES:
            raise StudioError(f"too big for the page ({MAX_BYTES // 1024} KB at most)")
        path = self._path(rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def delete(self, rel: str) -> None:
        path = self._path(rel)
        if path.name == PROJECT_FILE and path.parent == self.folder:
            raise StudioError("domiot.yaml is the project itself: it stays")
        if not path.is_file():
            raise StudioError(f"no file {rel}")
        path.unlink()

    def new_scenario(self, name: str) -> str:
        if not _SCENARIO_NAME.fullmatch(str(name)):
            raise StudioError(f"{name!r}: a scenario's name is lowercase letters, digits, - and _")
        rel = f"scenarios/{name}.yaml"
        if self._path(rel).exists():
            raise StudioError(f"there is already a scenario {name}")
        self.write(rel, SCENARIO.format(description=f"Scenario {name}."))
        return rel
