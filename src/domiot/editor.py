"""The wiring editor (M14): `domiot edit [project]` draws a project in the browser.

The page shows the board, the parts and their wires; it gets the catalogue and the
project from this server over a WebSocket on 127.0.0.1, sends each change back to be
checked by `domiot check`'s own rules, and saves `domiot.yaml`. Where each part sits
on the drawing is kept next to it, in `editor.json`.

Running (M15): the page's Run button saves, then starts `domiot run --ui` on the
project in a child process; this server talks to the run's control API (api.Client)
and relays its state and events to the page, which shows them on the drawing. The
page never reaches the run's API itself: one origin, one token.

Security as the run's API (ADR 0012): 127.0.0.1 only, a random token in the page's
fragment, the Host header checked, no other origin. The server writes two files of
the project folder, and starts one program: domiot run, on this project.
"""

from __future__ import annotations

import collections
import contextlib
import functools
import gzip
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import shlex
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from . import (
    api,
    buildcache,
    catalogue,
    guides,
    prepare,
    sending,
    stopping,
    studio,
    units,
    wokwi,
    wsock,
    yaml12,
)
from .project import PROJECT_FILE, check_project
from .yamltext import header_of, patch, plain, to_yaml

LAYOUT_FILE = "editor.json"
PATH = "/editor"
UI_FOLDER = Path(__file__).parent / "data" / "ui"
PAGES = {
    "/": ("edit.html", "text/html; charset=utf-8"),
    "/edit.js": ("edit.js", "text/javascript; charset=utf-8"),
    "/edit.css": ("edit.css", "text/css; charset=utf-8"),
    "/code.js": ("code.js", "text/javascript; charset=utf-8"),
    "/codemirror.js": ("codemirror.js", "text/javascript; charset=utf-8"),
    "/breadboard.js": ("breadboard.js", "text/javascript; charset=utf-8"),
    "/cables.js": ("cables.js", "text/javascript; charset=utf-8"),
    "/send.js": ("send.js", "text/javascript; charset=utf-8"),
    "/flash.js": ("flash.js", "text/javascript; charset=utf-8"),
    "/esptool.js": ("esptool.js", "text/javascript; charset=utf-8"),
    "/group.js": ("group.js", "text/javascript; charset=utf-8"),
    "/account.js": ("account.js", "text/javascript; charset=utf-8"),
    "/lang.js": ("lang.js", "text/javascript; charset=utf-8"),
    "/fr.js": ("fr.js", "text/javascript; charset=utf-8"),
}
# The parts' and boards' drawings (tools/part_art.py)
ART = {f"/art/{p.name}": p for p in sorted((UI_FOLDER / "art").glob("*.svg"))}
RUN_COMMANDS = (
    "state", "pause", "resume", "run_until", "speed", "trigger", "set", "type", "extend"
)  # fmt: skip
# The commands of the studio alone
PROJECT_COMMANDS = (
    "projects", "prepare", "new_project", "open", "export_project", "import_project",
    "rename_project", "duplicate_project", "delete_project", "restore_project", "empty_trash",
)  # fmt: skip
SYSTEM_COMMANDS = ("new_system", "open_system", "write_system", "add_device", "run_system")
FILE_COMMANDS = ("files", "read_file", "write_file", "delete_file", "new_scenario")
RUN_START_S = 3600  # building the firmware the first time can be long


class EditorError(Exception):
    pass


class Conflict(EditorError):
    """A file changed since the page read it: another page, or a text editor."""

    def __init__(self, path: str):
        super().__init__(f"{path} was changed elsewhere since this page read it")
        self.path = path


# --- The editor's side of a project ---------------------------------------------------


def catalogue_data(lang: str = "fr") -> dict[str, Any]:
    """What the page needs to draw and fill in parts and boards, with its words."""
    words = json.loads((UI_FOLDER / f"{lang}.json").read_text(encoding="utf-8"))
    translated = words.pop("guides", {})  # data/guides/ is in French
    types = {}
    for name, t in catalogue.part_types().items():
        guide = {**(guides.guides().get(name) or {}), **translated.get(name, {})}
        types[name] = {
            "guide": {
                **{k: guide.get(k) for k in ("use", "wiring")},
                "code": "code" in guide,
            },
            "description": t.description,
            "pin": t.pin,
            "bus": t.bus,
            "adc": t.adc,
            "adc_roles": list(t.adc_roles),
            "params": plain(t.params),
            "actions": list(t.actions),
            "quantities": list(t.quantities),
            "ports": dict(t.ports),
            "roles": list(t.roles),
            "outputs": list(t.outputs),
            "fed": list(t.fed_roles),  # its pins that can go to another part's output
            "signal": t.signal,
            "logic": t.logic,
            "reads": t.reads,
            "channels": list(t.channels),
            "addresses": list(t.addresses),
        }
    boards = {}
    for bid, b in catalogue.boards().items():
        boards[bid] = {
            "name": b.name,
            "chip": b.chip,
            "emulated": b.emulated,
            "real_only": b.real_only,
            "rails": list(b.rails),
            "pins": {pin: plain(info) for pin, info in b.pins.items()},
        }
    art = json.loads((UI_FOLDER / "art" / "art.json").read_text(encoding="utf-8"))
    return {"parts": types, "boards": boards, "art": art, "words": words}


def _drawn_shape(file: Path, project: dict, data: Any) -> None:
    """The plan is lists of parts and links and named buses. Anything else there is an
    error to correct as text: drawn, it would look empty, and saving would erase it."""

    def refuse(value: Any, path: list, wanted: type) -> None:
        if isinstance(value, wanted):
            return
        what = (
            "keys and values (key: value)" if wanted is dict else "a list (one '- ' line per item)"
        )
        where = ".".join(str(p + 1 if isinstance(p, int) else p) for p in path)
        raise EditorError(
            f"{file}, line {yaml12.line_of(data, path)}: {where}: expected {what}, not {value!r}"
        )

    for key in ("firmware", "buses", "wifi", "services", "parts", "power"):
        value = project.get(key)
        if value is None:
            continue
        refuse(value, [key], list if key in ("parts", "power") else dict)
        items = enumerate(value) if isinstance(value, list) else value.items()
        for name, item in items if key in ("parts", "power", "buses") else ():
            refuse(item, [key, name], dict)


class Project:
    """A project folder as the editor sees it."""

    def __init__(self, folder: Path, board: str = "esp32-c3-devkitm-1"):
        self.folder = folder
        self.default_board = board

    @property
    def file(self) -> Path:
        return self.folder / PROJECT_FILE

    def load(self) -> dict[str, Any]:
        header = ""
        if self.file.exists():
            text = self.file.read_text(encoding="utf-8")
            header = header_of(text)
            try:
                data = yaml12.load(text)
                project = plain(data)
            except yaml.YAMLError as exc:
                raise EditorError(f"{self.file} is not valid YAML: {exc}") from None
            if not isinstance(project, dict):
                raise EditorError(f"{self.file} is not a mapping")
            _drawn_shape(self.file, project, data)
        else:
            name = re.sub(r"[^a-z0-9]+", "-", self.folder.resolve().name.lower()).strip("-")
            project = {"format": 1, "name": name or "mon-projet", "board": self.default_board}
            project["parts"] = []
        layout: dict[str, Any] = {}
        path = self.folder / LAYOUT_FILE
        if path.exists():
            with contextlib.suppress(ValueError, OSError):
                layout = json.loads(path.read_text(encoding="utf-8"))
        return {
            "project": project,
            "layout": layout,
            "header": header,
            "exists": self.file.exists(),
            "version": studio.version(self.file),
            "folder": str(self.folder.resolve()),
            "scenarios": sorted(p.stem for p in (self.folder / "scenarios").glob("*.yaml")),
        }

    def text(self, project: dict, header: str = "") -> str:
        """domiot.yaml saying ``project``: the file's own text with only the changes."""
        try:
            text = self.file.read_text(encoding="utf-8")
        except (OSError, ValueError):
            return to_yaml(project, header)
        return patch(text, project, header)

    def check(self, project: dict, header: str = "") -> list[dict[str, Any]]:
        # The file itself when it says the same: its own lines, with its comments
        text = None if self._same(project, header) else self.text(project, header)
        result = check_project(self.folder, text=text)
        own = self.file.resolve()
        return [
            {
                "file": "domiot.yaml" if Path(i.file).resolve() == own else Path(i.file).name,
                "line": i.line,
                "where": i.where,
                "message": i.message,
                "severity": i.severity,
            }
            for i in result.issues
        ]

    def save(self, project: dict, layout: dict, header: str = "") -> list[str]:
        self.folder.mkdir(parents=True, exist_ok=True)
        if not self._same(project, header):
            text = self.text(project, header)
            self.file.write_text(text, encoding="utf-8", newline="\n")
        (self.folder / LAYOUT_FILE).write_text(
            json.dumps(layout, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
        return [PROJECT_FILE, LAYOUT_FILE]

    def _same(self, project: dict, header: str) -> bool:
        """domiot.yaml says this already: it stays as its author wrote it (its comments),
        when only the places of the parts changed or a run starts."""
        try:
            now = self.load()
        except (EditorError, ValueError, OSError):
            return False
        return bool(now["exists"]) and now["project"] == project and now["header"] == header

    def load_text(self) -> dict[str, Any]:
        """load(), also when domiot.yaml cannot be read as a project: "broken" says why,
        and the page opens it as text."""
        try:
            return {**self.load(), "broken": None}
        except (EditorError, ValueError) as exc:
            name = self.folder.resolve().name
            return {
                "project": {"format": 1, "name": name, "board": self.default_board, "parts": []},
                "layout": {},
                "header": "",
                "exists": True,
                "version": studio.version(self.file),
                "folder": str(self.folder.resolve()),
                "scenarios": sorted(p.stem for p in (self.folder / "scenarios").glob("*.yaml")),
                "broken": str(exc),
            }

    def drawable(self, message: dict[str, Any]) -> None:
        """Before the drawing is saved: never over a domiot.yaml it could not read, or
        that is no longer the one the page drew ("base", the version it read)."""
        loaded = self.load_text()
        other = message.get("base", loaded["version"]) != loaded["version"]
        if other and (loaded["broken"] or loaded["project"] != message.get("project")):
            raise Conflict(PROJECT_FILE)
        if loaded["broken"]:
            raise EditorError(f"fix domiot.yaml in Code first: {loaded['broken']}")


# --- A run started from the editor (M15) ----------------------------------------------


# gcc's lines: src/main.cpp:12:3: error: expected ';' before '}' token
_GCC = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^:\n]+\.(?:cpp|cc|c|hpp|h|ino)):(?P<line>\d+):(?:(?P<col>\d+):)? "
    r"(?:fatal )?error: (?P<message>.+)$",
    re.MULTILINE,
)
MAX_BUILD_ERRORS = 50


def build_errors(text: str, folder: Path) -> list[dict[str, Any]]:
    """The compiler's errors in a build's output, those in the project's files: gcc
    names a file from the folder PlatformIO or ESP-IDF was started in, or in full."""
    root = folder.resolve()
    bases = [root, *sorted({p.parent for name in ("platformio.ini", "CMakeLists.txt")
                            for p in (*root.glob(name), *root.glob(f"*/{name}"))})]  # fmt: skip
    found: list[dict[str, Any]] = []
    for m in _GCC.finditer(text.replace("\r\n", "\n")):
        for base in bases:
            path = (base / m["file"].replace("\\", "/")).resolve()
            if path.is_file() and path.is_relative_to(root):
                error = {
                    "file": path.relative_to(root).as_posix(),
                    "line": int(m["line"]),
                    "col": int(m["col"] or 1),
                    "message": m["message"].strip(),
                }
                if error not in found:
                    found.append(error)
                break
        if len(found) >= MAX_BUILD_ERRORS:
            break
    return found


def _broker(project: dict[str, Any]) -> list[str]:
    """A project without services runs with domIOT's own MQTT broker: Mosquitto in Docker
    takes seconds to start, for a program that often has no use of it."""
    return [] if project.get("services") else ["--broker", "builtin"]


class Runner:
    """`domiot run --ui --no-browser` on the project, in a child process, and a
    connection to its API. send() gets each message of the run for the page."""

    def __init__(self, folder: Path, extra: list[str], send: Any):
        self.folder = folder
        self.extra = extra
        self.send = send
        self.proc: subprocess.Popen[bytes] | None = None
        self.client: api.Client | None = None
        self.out: Path | None = None
        self.sent = 0  # bytes of the build's output the page has
        self.since = 0.0  # when it started
        self.lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, scenario: str | None = None, more: Sequence[str] = ()) -> dict[str, Any]:
        if self.running:
            raise EditorError("a run is already going: stop it first")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.out = self.folder / ".domiot" / "runs" / f"editor-{stamp}"
        self.out.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, "-m", "domiot", "run", str(self.folder), "--ui", "--no-browser"]
        # --serial: the page has a serial monitor
        cmd += ["--out", str(self.out), "--serial"]
        cmd += ["--scenario", scenario] if scenario else ["--free"]
        cmd += [*more, *self.extra]  # the user's own come last: they win
        log = (self.out / "editor-run.txt").open("wb")
        self.proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=self.folder,
                                     **stopping.child_flags())  # fmt: skip
        log.close()
        self.since = time.monotonic()
        threading.Thread(target=self._follow, daemon=True).start()
        return {"out": str(self.out), "command": shlex.join(cmd[1:])}

    def _tail(self, lines: int = 30) -> str:
        if self.out is None:
            return ""
        with contextlib.suppress(OSError):
            text = (self.out / "editor-run.txt").read_text(encoding="utf-8", errors="replace")
            return "\n".join(text.splitlines()[-lines:])
        return ""

    def _send_output(self) -> None:
        """What the build printed since the last time, whole lines, to the page."""
        assert self.out is not None
        with contextlib.suppress(OSError), (self.out / "editor-run.txt").open("rb") as file:
            file.seek(self.sent)
            data = file.read()
            data = data[: data.rfind(b"\n") + 1]
            if data:
                self.sent += len(data)
                lines = data.decode("utf-8", errors="replace").splitlines()
                self.send({"msg": "run_output", "lines": lines[-500:]})

    def _build_errors(self) -> list[dict[str, Any]]:
        """The compiler's errors in the project's own files, for the code editor."""
        if self.out is None:
            return []
        try:
            text = (self.out / "editor-run.txt").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        return build_errors(text, self.folder)

    def _follow(self) -> None:
        """Wait for the run's API, then relay the run to the page until its end."""
        proc, out = self.proc, self.out
        assert proc is not None and out is not None
        path = out / api.FILE
        deadline = time.monotonic() + RUN_START_S
        self.send({"msg": "run_starting", "out": str(out)})
        self.sent = 0
        while not path.exists() and proc.poll() is None and time.monotonic() < deadline:
            self._send_output()
            time.sleep(0.2)
        self._send_output()
        client = None
        if path.exists():
            for _ in range(50):  # the file comes just before the server listens
                try:
                    client = api.Client.from_file(path)
                    break
                except (OSError, ValueError, KeyError, wsock.Closed):
                    time.sleep(0.1)
        if client is None:
            stopping.ask(proc)
            code = proc.wait()
            self._send_output()
            self.send({"msg": "run_exit", "code": code, "tail": self._tail(),
                       "errors": self._build_errors()})  # fmt: skip
            return
        with self.lock:
            self.client = client
        self.send({"msg": "run_started", "out": str(out)})
        with contextlib.suppress(Exception):
            self.command({"cmd": "state", "id": "state"})
        try:
            while True:
                message = client.next()
                self.send({"msg": "run", "data": message})
        except (wsock.Closed, OSError, ValueError):
            pass
        with self.lock:
            self.client = None
        try:
            code = proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
            code = proc.wait()
        self.send({"msg": "run_exit", "code": code, "tail": self._tail()})

    def command(self, message: dict[str, Any]) -> None:
        """A command of the page for the run; its reply comes back as a run message."""
        cmd = message.get("cmd")
        if cmd not in RUN_COMMANDS:
            raise EditorError(f"the run does not take {cmd!r} from the editor")
        with self.lock:
            if self.client is None:
                raise EditorError("no run is going")
            self.client.conn.send(json.dumps(message, ensure_ascii=False))

    def stop(self) -> None:
        with self.lock:
            client = self.client
        if client is not None:
            with contextlib.suppress(Exception):
                client.conn.send(json.dumps({"id": "stop", "cmd": "stop"}))
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                stopping.ask(proc)


class SystemRunner:
    """`domiot run` on a system (several devices) in a child process: its console
    lines go to the page as they come (a system has no control API)."""

    def __init__(self, send: Any, extra: list[str]):
        self.send = send
        self.extra = extra
        self.proc: subprocess.Popen[str] | None = None
        self.name = ""

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, name: str, folder: Path, scenario: str | None) -> dict[str, Any]:
        if self.running:
            raise EditorError("a system's run is already going: stop it first")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out = folder / ".domiot" / "runs" / f"studio-{stamp}"
        cmd = [sys.executable, "-u", "-m", "domiot", "run", str(folder), "--out", str(out)]
        if scenario:
            cmd += ["--scenario", scenario]
        cmd += self.extra
        self.proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=folder, text=True,
            encoding="utf-8", errors="replace", **stopping.child_flags(),
        )  # fmt: skip
        self.name = name
        threading.Thread(target=self._follow, args=(self.proc, name), daemon=True).start()
        return {"out": str(out), "command": shlex.join(cmd[2:])}

    def _follow(self, proc: subprocess.Popen[str], name: str) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            self.send({"msg": "system_line", "system": name, "line": line.rstrip("\n")})
        self.send({"msg": "system_exit", "system": name, "code": proc.wait()})

    def stop(self) -> None:
        proc = self.proc
        if proc is not None:
            stopping.ask(proc)


class Preparer:
    """`domiot prepare` in a child process: the build tools before the first project. Its
    output goes to the pages, which show how far it is."""

    TAIL = 30

    def __init__(self, send: Any):
        self.send = send
        self.proc: subprocess.Popen[str] | None = None
        self.kind = ""
        self.since = 0.0

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def view(self) -> dict[str, Any]:
        """What the page shows of the tools: here or not, or on their way."""
        going = {"kind": self.kind, "for": round(time.monotonic() - self.since)}
        return {**prepare.ready(), "going": going if self.running else None}

    def start(self, kind: str) -> dict[str, Any]:
        if self.running:
            raise EditorError("the tools are already being installed")
        if kind not in prepare.KINDS:
            raise EditorError(f"no tools for {kind!r}")
        self.proc = subprocess.Popen(
            [sys.executable, "-u", "-m", "domiot", "prepare", kind],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", **stopping.child_flags(),
        )  # fmt: skip
        self.kind, self.since = kind, time.monotonic()
        threading.Thread(target=self._follow, args=(self.proc,), daemon=True).start()
        return self.view()

    def _follow(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        tail: collections.deque[str] = collections.deque(maxlen=self.TAIL)
        for line in proc.stdout:
            tail.append(line.rstrip("\n"))
            self.send({"msg": "prepare_line", "line": tail[-1]})
        code = proc.wait()
        self.send({"msg": "prepare_exit", "code": code, "tail": "\n".join(tail),
                   "tools": self.view()})  # fmt: skip

    def stop(self) -> None:
        if self.proc is not None:
            stopping.ask(self.proc)


class Sender:
    """`domiot build`, for the real board: its output goes to the pages on the project; then
    the page takes the images (sending.image) and writes them itself, over USB."""

    def __init__(self, send: Any):
        self.send = send  # (folder, message)
        self.proc: subprocess.Popen[str] | None = None
        self.folder: Path | None = None  # the project
        self.built: tuple[Path, str | None] | None = None  # what was built: its folder, its env
        self.lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, folder: Path, project: dict[str, Any], values: dict[str, str]) -> None:
        with self.lock:
            if self.running:
                raise EditorError("a program is already being prepared for a board")
            where, extra = sending.real(folder, project, values)
            self.folder, self.built = folder, None
            env = dict(os.environ)
            if where != folder:  # the Wi-Fi's password is in it: not for the shared objects
                env["PLATFORMIO_BUILD_CACHE_DIR"] = str(where / ".domiot" / "objects")
            self.proc = subprocess.Popen(
                [sys.executable, "-u", "-m", "domiot", "build", "--if-changed", str(where), *extra],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace", cwd=where, env=env, **stopping.child_flags(),
            )  # fmt: skip
            built = (where, extra[1] if extra else None)
        threading.Thread(target=self._follow, args=(self.proc, folder, built), daemon=True).start()

    def _follow(
        self, proc: subprocess.Popen[str], folder: Path, built: tuple[Path, str | None]
    ) -> None:
        assert proc.stdout is not None
        lines: collections.deque[str] = collections.deque(maxlen=5000)
        for line in proc.stdout:
            lines.append(line.rstrip("\n"))
            self.send(folder, {"msg": "send_line", "lines": [lines[-1]]})
        code = proc.wait()
        if proc is not self.proc:
            return  # stopped: nobody waits for it
        if code == 0:
            self.built = built
        errors = build_errors("\n".join(lines), built[0]) if code else []
        tail = "\n".join(list(lines)[-15:])
        self.send(folder, {"msg": "send_exit", "code": code, "errors": errors, "tail": tail})

    def image(self, folder: Path, project: dict[str, Any]) -> dict[str, Any]:
        if self.folder != folder or self.built is None or self.running:
            raise EditorError("build the program first (domiot build)")
        return sending.image(self.built[0], project, self.built[1])

    def halt(self, folder: Path) -> None:
        """Nothing builds in this folder any more: it is about to move."""
        if self.folder is not None and self.folder.is_relative_to(folder):
            self.built = None
            self.stop()

    def stop(self, folder: Path | None = None) -> None:
        """Stop the build (of this project), without a word to its pages."""
        proc = self.proc
        if proc is not None and folder in (None, self.folder):
            self.proc = None
            stopping.ask(proc)


class Ahead:
    """`domiot build --if-changed` when a project is opened or saved: when ▶ is clicked the
    program is ready, and its mistakes show on their lines before that. One build at a
    time, at a low priority; it never downloads the tools (Preparer does, when asked)."""

    DELAY_S = 0.3  # a save is often followed by a run, which builds by itself

    def __init__(self, send: Any, enabled: bool):
        self.send = send  # (folder, message)
        self.enabled = enabled
        self.lock = threading.Lock()
        self.timers: dict[Path, threading.Timer] = {}
        self.pending: list[Path] = []  # waiting for the build that goes
        self.proc: subprocess.Popen[str] | None = None
        self.folder: Path | None = None  # what it builds
        self.since = 0.0

    def building(self, folder: Path) -> int | None:
        """For how many seconds this project has been building ahead, or None."""
        going = self.folder == folder and self.proc is not None and self.proc.poll() is None
        return round(time.monotonic() - self.since) if going else None

    def ask(self, folder: Path, project: dict[str, Any]) -> None:
        if not self.enabled or not self._possible(folder, project):
            return
        self.cancel(folder)
        timer = threading.Timer(self.DELAY_S, self._start, [folder])
        timer.daemon = True
        with self.lock:
            self.timers[folder] = timer
        timer.start()

    def halt(self, folder: Path) -> None:
        """Nothing builds in this folder any more: it is about to move."""
        with self.lock:
            inside = [f for f in (*self.timers, *self.pending) if f.is_relative_to(folder)]
            here = self.folder is not None and self.folder.is_relative_to(folder)
            proc = self.proc if here else None
        for f in inside:
            self.cancel(f)
        if proc is not None:
            stopping.ask(proc, timeout=10)

    def cancel(self, folder: Path) -> None:
        with self.lock:
            timer = self.timers.pop(folder, None)
            self.pending = [f for f in self.pending if f != folder]
        if timer is not None:
            timer.cancel()

    @staticmethod
    def _possible(folder: Path, project: dict[str, Any]) -> bool:
        """Known to the person, and its tools are here: this does not start a download of
        several GB."""
        if not buildcache.known(folder):
            return False
        firmware = project.get("firmware")
        if not isinstance(firmware, dict):
            return False
        if "platformio" in firmware:
            return prepare.ready()["arduino"]
        if "esphome" in firmware:
            built = (folder / ".esphome" / "domiot-build.json").is_file()
            return built or prepare.ready()["esphome"]
        return False

    def _start(self, folder: Path) -> None:
        with self.lock:
            self.timers.pop(folder, None)
            if not self.enabled:
                return
            if self.proc is not None:
                if folder not in self.pending:
                    self.pending.append(folder)
                return
            self.proc = subprocess.Popen(
                [sys.executable, "-u", "-m", "domiot", "build", "--if-changed", str(folder)],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace", cwd=folder,
                **stopping.child_flags(low=True),
            )  # fmt: skip
            self.folder, self.since = folder, time.monotonic()
            proc = self.proc
        threading.Thread(target=self._follow, args=(proc, folder), daemon=True).start()

    def _follow(self, proc: subprocess.Popen[str], folder: Path) -> None:
        assert proc.stdout is not None
        self.send(folder, {"msg": "ahead_start"})
        lines: collections.deque[str] = collections.deque(maxlen=5000)
        for line in proc.stdout:
            lines.append(line.rstrip("\n"))
            self.send(folder, {"msg": "ahead_line", "lines": [lines[-1]]})
        code = proc.wait()
        errors = build_errors("\n".join(lines), folder) if code else []
        self.send(folder, {"msg": "ahead_exit", "code": code, "errors": errors})
        with self.lock:
            self.proc = self.folder = None
            after = self.pending.pop(0) if self.pending else None
        if after is not None:
            self._start(after)

    def stop(self) -> None:
        with self.lock:
            self.enabled = False
            timers, self.timers, self.pending = list(self.timers.values()), {}, []
            proc = self.proc
        for timer in timers:
            timer.cancel()
        if proc is not None:
            stopping.ask(proc)


# --- The server -----------------------------------------------------------------------


class Logins:
    """The studio on a server (a VPS behind an HTTPS proxy): a password instead of the
    link's token. A right password gives a session token, which the page keeps; the
    failures are slowed down and, past FAILURES in WINDOW_S from one address, that
    address is refused for WINDOW_S: a stranger does not lock the owner out."""

    FAILURES = 10
    WINDOW_S = 600.0
    SESSION_S = 30 * 86400.0
    EXAMPLES = ("change-me-please",)  # what deploy/env.example once held: public

    def __init__(self, password: str):
        if password in self.EXAMPLES:
            raise EditorError("this password is the documentation's example: choose your own")
        if len(password) < 10:
            raise EditorError("the studio's password needs 10 characters or more")
        self.digest = hashlib.sha256(password.encode()).digest()
        self.sessions: dict[str, float] = {}
        self.failures: dict[str, list[float]] = {}  # by address
        self.lock = threading.Lock()

    def login(self, password: str, address: str = "") -> str:
        now = time.monotonic()
        given = hashlib.sha256(str(password).encode()).digest()
        right = hmac.compare_digest(given, self.digest)
        with self.lock:
            recent = {
                a: kept
                for a, times in self.failures.items()
                if (kept := [t for t in times if now - t < self.WINDOW_S])
            }
            self.failures = recent
            if len(recent.get(address, ())) >= self.FAILURES:
                raise EditorError("too many wrong passwords: wait ten minutes")
            if not right:
                recent.setdefault(address, []).append(now)
        if not right:
            time.sleep(1)  # this connection's thread only
            raise EditorError("wrong password")
        session = secrets.token_urlsafe(32)
        with self.lock:
            self.sessions[session] = now + self.SESSION_S
        return session

    def valid(self, session: str) -> bool:
        now = time.monotonic()
        with self.lock:
            self.sessions = {k: v for k, v in self.sessions.items() if v > now}
            return any(hmac.compare_digest(session.encode(), k.encode()) for k in self.sessions)

    def logout(self, session: str) -> None:
        with self.lock:
            self.sessions.pop(session, None)


def client_address(headers: dict[str, str]) -> str:
    """Who is behind the proxy: the last X-Forwarded-For entry, the one the proxy
    itself wrote. An IPv6 client owns a /64: that counts as one address."""
    text = headers.get("x-forwarded-for", "").rpartition(",")[2].strip()
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return ""
    if address.version == 6:
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


_STATIC: dict[str, tuple[int, tuple[bytes, str, bytes]]] = {}


def _static(name: str) -> tuple[bytes, str, bytes]:
    """A file of the page: its bytes, its ETag and its bytes compressed, made once."""
    path = UI_FOLDER / name
    changed = path.stat().st_mtime_ns
    if name not in _STATIC or _STATIC[name][0] != changed:
        data = path.read_bytes()
        tag = f'"{hashlib.sha256(data).hexdigest()[:20]}"'
        _STATIC[name] = (changed, (data, tag, gzip.compress(data, 6)))
    return _STATIC[name][1]


class Site:
    """The page's files, for this server's own addresses only: the computer's, and the
    public one that a proxy serves."""

    port = 0

    def __init__(self, public_url: str | None = None):
        self.marks: dict[bytes, bytes] = {}  # what this server changes in the page
        self.public: tuple[str, str] | None = None  # (host, origin)
        if public_url:
            parsed = urlsplit(public_url)
            if (
                parsed.scheme not in ("https", "http")
                or not parsed.netloc
                or parsed.path not in ("", "/")
            ):
                raise EditorError(
                    f"{public_url!r}: the public address is like https://domiot.example.org"
                )
            self.public = (parsed.netloc.lower(), f"{parsed.scheme}://{parsed.netloc.lower()}")

    def _hosts(self) -> set[str]:
        hosts = {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}
        return hosts | {self.public[0]} if self.public else hosts

    def _origins(self) -> set[str]:
        local = {f"http://{h}" for h in (f"127.0.0.1:{self.port}", f"localhost:{self.port}")}
        return local | {self.public[1]} if self.public else local

    def _refused(self, path: str, headers: dict[str, str]) -> str | None:
        """Why this connection is not one of the page's, or None."""
        if path != PATH:
            return f"the editor is at {PATH}"
        if headers.get("host", "").lower() not in self._hosts():
            return "the Host header must be 127.0.0.1 or localhost on the editor's port"
        origin = headers.get("origin")
        if origin is not None and origin.lower() not in self._origins():
            return "connections from web pages of other origins are refused"
        return None

    def _page(self, method: str, path: str, headers: dict[str, str]) -> wsock.Page | None:
        if headers.get("host", "").lower() not in self._hosts():
            return ("403 Forbidden", {"Content-Type": "text/plain"}, b"bad Host header\n")
        nonce = secrets.token_urlsafe(16)
        if method == "GET" and path in ART:
            headers_ = {
                "Content-Type": "image/svg+xml",
                "Cache-Control": "max-age=3600",  # the sheet shows them again and again
                "X-Content-Type-Options": "nosniff",
                # Only a picture: its own styles, nothing else
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
            }
            return ("200 OK", headers_, ART[path].read_bytes())
        if method != "GET" or path not in PAGES:
            return ("404 Not Found", {"Content-Type": "text/plain"}, b"not found\n")
        name, kind = PAGES[path]
        data, tag, packed = _static(name)
        if path != "/" and tag in headers.get("if-none-match", ""):
            return ("304 Not Modified", {"ETag": tag, "Cache-Control": "no-cache"}, b"")
        encoding = {}
        if path == "/":
            data = data.replace(b"{{nonce}}", nonce.encode())
            for old, new in self.marks.items():
                data = data.replace(old, new)
        elif "gzip" in headers.get("accept-encoding", ""):
            data, encoding = packed, {"Content-Encoding": "gzip"}
        origins = f"ws://127.0.0.1:{self.port} ws://localhost:{self.port}"
        if self.public:
            scheme = "wss" if self.public[1].startswith("https") else "ws"
            origins += f" {scheme}://{self.public[0]}"
        return (
            "200 OK",
            {
                "Content-Type": kind,
                # Asked again each time, sent only when it changed; the page has its number
                **(
                    {"Cache-Control": "no-store"}
                    if path == "/"
                    else {"Cache-Control": "no-cache", "ETag": tag, "Vary": "Accept-Encoding"}
                ),
                **encoding,
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": (
                    f"default-src 'self'; connect-src {origins}; img-src 'self' data:; "
                    # The code editor's own <style>, with this page's number
                    f"style-src 'self' 'nonce-{nonce}'; "
                    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
                ),
            },
            data,
        )


class Server(Site):
    """The editor's server: one project (domiot edit), or the studio's folder of
    projects (domiot studio), where each page opens one project after another. What a
    page saves goes to the project that page opened, whatever the others opened since."""

    MAX_WAITING = 50  # connections that have not logged in; past it the oldest goes

    def __init__(
        self, project: Project | None, port: int = 0, run_args: list[str] | None = None,
        workspace: studio.Workspace | None = None, public_url: str | None = None,
        password: str | None = None, build_ahead: bool = False, visitor: bool = False,
    ):  # fmt: skip
        """public_url: where an HTTPS proxy serves this server (https://host), whose
        Host and Origin are then accepted too; password: log in with it instead of the
        link's token. visitor: this is a stranger's studio (visitor.py), without the tools'
        installation, the systems and the server's paths. The server itself still listens on 127.0.0.1 only."""
        if project is None and workspace is None:
            raise EditorError("the editor needs a project or a studio folder")
        super().__init__(public_url)
        self.visitor = visitor
        self.logins = Logins(password) if password else None
        self.authed: set[wsock.Connection] = set()  # with a password: the logged-in pages
        self.project = project  # domiot edit's
        self.opened: dict[wsock.Connection | None, Project] = {}  # the studio's, by page
        self.waiting: dict[wsock.Connection, None] = {}  # not logged in, oldest first
        self.workspace = workspace
        self.run_args = list(run_args or [])
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.Lock()  # one save or check at a time
        self.pages = threading.Lock()  # opened, waiting and authed
        self.ws = wsock.Server(
            self._accept, self._message, port=port, http=self._page,
            on_open=self._arrived, on_close=self._left,
        )  # fmt: skip
        self.runner = self._new_runner(project.folder if project else Path("."))
        self.system_runner = SystemRunner(self.broadcast, self.run_args)
        self.preparer = Preparer(self.broadcast)
        given = any(a in self.run_args for a in ("--flash", "--no-build", "--env"))
        self.ahead = Ahead(self._run_send, build_ahead and not given)
        self.sender = Sender(self._run_send)
        self.port = self.ws.port
        self.url = f"http://127.0.0.1:{self.port}/#token={self.token}"

    def _arrived(self, conn: wsock.Connection) -> None:
        if self.logins is None:
            return
        with self.pages:
            self.waiting[conn] = None
            oldest = next(iter(self.waiting)) if len(self.waiting) > self.MAX_WAITING else None
            if oldest is not None:
                del self.waiting[oldest]
        if oldest is not None:
            oldest.close()

    def _left(self, conn: wsock.Connection) -> None:
        with self.pages:
            self.waiting.pop(conn, None)
            self.opened.pop(conn, None)
            self.authed.discard(conn)

    def _current(self, conn: wsock.Connection | None) -> Project | None:
        """The project a page works on."""
        if self.workspace is None:
            return self.project
        project = self.opened.get(conn)
        if project is not None and not project.folder.is_dir():
            # Another page did it: saving here would bring half of a project back
            raise EditorError("this project was renamed or deleted: go back to the list")
        return project

    def _new_runner(self, folder: Path) -> Runner:
        return Runner(folder, self.run_args, functools.partial(self._run_send, folder))

    def _run_send(self, folder: Path, message: dict[str, Any]) -> None:
        """A run's messages, to the pages on its project only."""
        with self.pages:
            pages = {c for c, p in self.opened.items() if p.folder == folder}
        self.broadcast(message, None if self.workspace is None else pages)
        if message.get("msg") == "run_exit":  # saved during the run
            self._build_ahead(Project(folder))

    def _build_ahead(self, project: Project) -> None:
        """Not during its run: the emulator reads the image."""
        if not self.ahead.enabled or self._running(project):
            return
        loaded = project.load_text()
        if not loaded["broken"]:
            self.ahead.ask(project.folder, loaded["project"])

    def _running(self, project: Project) -> str | None:
        """Whether a run of this project goes: a page opened meanwhile shows it."""
        if not self.runner.running or self.runner.folder != project.folder:
            return None
        return "live" if self.runner.client is not None else "starting"

    def _own_runner(self, conn: wsock.Connection | None) -> Runner:
        project = self._current(conn)
        if project is None or self.runner.folder != project.folder:
            raise EditorError("no run of this project is going")
        return self.runner

    def _open(
        self, name: str, conn: wsock.Connection | None, first: bool = False, lang: str = "fr"
    ) -> dict[str, Any]:
        """The studio: the page opens another project; the other pages keep theirs."""
        assert self.workspace is not None
        folder = self.workspace.folder(name)
        if (folder / studio.SYSTEM_FILE).is_file():
            raise EditorError(f"{name} is a system: open one of its devices")
        with self.pages:
            if conn is None or not conn.closed:
                self.opened[conn] = Project(folder)
        return self._hello(conn, first, lang)

    def _hello(
        self, conn: wsock.Connection | None, first: bool = True, lang: str = "fr"
    ) -> dict[str, Any]:
        """first: with the catalogue, which the page then keeps."""
        out: dict[str, Any] = {"studio": self.workspace is not None}
        if first:
            out["catalogue"] = catalogue_data(lang)
        if self.workspace is not None:
            out["projects"] = self.workspace.projects()
            out["root"] = "" if self.visitor else str(self.workspace.root.resolve())
            out["tools"] = self._tools()
            out["trash"] = self.workspace.trash()
        project = self._current(conn)
        if project is None:
            return {**out, "project": None}
        loaded = project.load_text()
        loaded["running"] = self._running(project)
        loaded["building_for"] = self.ahead.building(project.folder)
        self._build_ahead(project)
        loaded["running_for"] = round(time.monotonic() - self.runner.since)
        if self.workspace is not None:
            loaded["opened"] = project.folder.relative_to(self.workspace.root).as_posix()
        return {**out, **loaded, "files": studio.Files(project.folder).list()}

    def _list(self) -> dict[str, Any]:
        assert self.workspace is not None
        return {
            "projects": self.workspace.projects(),
            "trash": self.workspace.trash(),
            "tools": self._tools(),
        }

    def _tools(self) -> dict[str, Any] | None:
        """None for a visitor: what the image has is what there is."""
        return None if self.visitor else self.preparer.view()

    def _change_list(self, cmd: str, message: dict[str, Any]) -> dict[str, Any]:
        """Rename, copy, delete: "made" is the project it gives, "key" where it went."""
        assert self.workspace is not None
        name = str(message.get("name") or "")
        key = str(message.get("key") or "")
        out: dict[str, Any] = {}
        if cmd == "restore_project":
            out["made"] = self.workspace.restore(key).name
        elif cmd == "empty_trash":
            keys = message.get("keys")
            self.workspace.empty_trash([str(k) for k in keys] if isinstance(keys, list) else [])
        else:
            folder = self.workspace.own(name)
            known = buildcache.known(folder)
            if cmd == "duplicate_project":
                made = self.workspace.duplicate(name)
            else:
                runs = [r.folder for r in [self.runner] if r.running]
                if self.system_runner.running:
                    runs.append(self.workspace.root / self.system_runner.name)
                if any(f.is_relative_to(folder) for f in runs):
                    raise EditorError(f"a run of {name} is already going: stop it first")
                self.ahead.halt(folder)
                self.sender.halt(folder)
                if cmd == "delete_project":
                    return {"key": self.workspace.delete(name), **self._list()}
                made = self.workspace.rename(name, str(message.get("new") or ""))
            if known:
                buildcache.remember(made)
            out["made"] = made.name
        return {**out, **self._list()}

    def _studio(
        self, cmd: str, message: dict[str, Any], conn: wsock.Connection | None
    ) -> dict[str, Any] | None:
        """The studio's commands: on its projects, its systems and a project's text files.
        None: it is another command."""
        if cmd in FILE_COMMANDS:
            return self._files(cmd, message, conn)
        if self.visitor and cmd in ("digests", "take_in"):  # members.py asks, not the page
            return self._for_account(cmd, message)
        if cmd not in PROJECT_COMMANDS and cmd not in SYSTEM_COMMANDS:
            return None
        if self.workspace is None:
            raise EditorError("this is domiot edit, on one project: domiot studio lists them")
        if self.visitor and (cmd == "prepare" or cmd in SYSTEM_COMMANDS):
            raise EditorError("not in the online studio")
        if cmd in SYSTEM_COMMANDS:
            return self._systems(self.workspace, cmd, message)
        return self._projects(self.workspace, cmd, message, conn)

    def _for_account(self, cmd: str, message: dict[str, Any]) -> dict[str, Any]:
        assert self.workspace is not None
        if cmd == "digests":
            return {"projects": self.workspace.digests()}
        self.workspace.take_in(
            str(message.get("name")), str(message.get("zip")), float(message["changed"])
        )
        return {}

    def _projects(
        self, workspace: studio.Workspace, cmd: str, message: dict[str, Any],
        conn: wsock.Connection | None,
    ) -> dict[str, Any]:  # fmt: skip
        name = str(message.get("name") or "")
        if cmd == "projects":
            return self._list()
        if cmd == "prepare":
            return {"tools": self.preparer.start(str(message.get("firmware") or "arduino"))}
        if cmd == "open":
            return self._open(name, conn)
        if cmd == "export_project":
            return {"name": name.replace("/", "-"), "zip": workspace.export(name)}
        if cmd == "import_project":
            workspace.bring(name, str(message.get("zip") or ""))
            return self._open(name, conn)
        if cmd == "new_project":
            firmware = str(message.get("firmware") or "esphome")
            if self.visitor and firmware != "arduino":
                raise EditorError("in the online studio, a project is in C++")
            chip, starter = str(message.get("chip") or "c3"), str(message.get("starter") or "led")
            buildcache.remember(workspace.create(name, chip, firmware, starter))
            return self._open(name, conn)
        return self._change_list(cmd, message)

    def _systems(
        self, workspace: studio.Workspace, cmd: str, message: dict[str, Any]
    ) -> dict[str, Any]:
        name = str(message.get("name") or "")
        chip = str(message.get("chip") or "c3")
        if cmd == "new_system":
            devices = message.get("devices")
            if not isinstance(devices, list):
                raise EditorError("new_system needs the devices' names")
            made = studio.create_system(workspace, name, devices, chip)
            return {**made.view(), "projects": workspace.projects()}
        one = studio.System(workspace, name)
        if cmd == "open_system":
            return {**one.view(), "running": self.system_runner.running}
        if cmd == "write_system":
            return one.write(str(message.get("text") or ""))
        if cmd == "add_device":
            view = one.add_device(str(message.get("device") or ""), chip)
            return {**view, "projects": workspace.projects()}
        if self.runner.running:
            raise EditorError("a project's run is going: stop it first")
        view = one.view()
        if view["errors"]:
            raise EditorError("fix the system first: " + "; ".join(view["errors"]))
        scenario = message.get("scenario")
        return self.system_runner.start(one.name, one.folder, str(scenario) if scenario else None)

    def _files(
        self, cmd: str, message: dict[str, Any], conn: wsock.Connection | None
    ) -> dict[str, Any]:
        project = self._current(conn)
        if project is None:
            raise EditorError("open a project first")
        files = studio.Files(project.folder)
        path = str(message.get("path") or "")
        if cmd == "read_file":
            return {"path": path, "text": files.read(path), "version": files.version(path)}
        if cmd == "write_file":
            text = str(message.get("text") or "")
            now = files.version(path)
            other = message.get("base", now) != now
            if other and (now is None or files.read(path) != text):
                raise Conflict(path)
            files.write(path, text)
            self._build_ahead(project)
        elif cmd == "delete_file":
            files.delete(path)
        elif cmd == "new_scenario":
            path = files.new_scenario(str(message.get("name") or ""))
        loaded = project.load_text()
        broken = loaded["broken"]
        return {
            "path": path,
            "version": files.version(path) if path else None,
            "files": files.list(),
            "scenarios": loaded["scenarios"],
            # The page redraws from domiot.yaml when its code was written
            "project": loaded["project"] if path == PROJECT_FILE and not broken else None,
            "broken": broken,
            "header": loaded["header"],
        }

    def _example(self, message: dict[str, Any], project: dict[str, Any]) -> dict[str, Any]:
        """The program and platformio.ini as the page has them, with a part's example;
        nothing is written, the page shows them as typed."""
        parts = project.get("parts") or []
        part = next((p for p in parts if p.get("id") == message.get("part")), None)
        if part is None or part.get("type") not in catalogue.part_types():
            raise EditorError(f"no part {message.get('part')!r} to insert the code of")
        names = json.loads((UI_FOLDER / "fr.json").read_text(encoding="utf-8"))["parts"]
        texts = [str(message.get(k) or "") for k in ("sketch", "ini")]
        try:
            sketch, ini = guides.insert(part, project, texts[0], texts[1], names)
        except (guides.GuideError, units.UnitError) as exc:
            raise EditorError(str(exc)) from exc
        return {"sketch": sketch, "ini": ini}

    def _accept(
        self, path: str, query: dict[str, list[str]], headers: dict[str, str]
    ) -> str | None:
        why = self._refused(path, headers)
        if why is not None:
            return why
        if self.logins is not None:
            return None  # the page logs in on the connection: nothing passes before
        given = (query.get("token") or [""])[0]
        if not given or not hmac.compare_digest(given.encode(), self.token.encode()):
            return "a valid token is needed"
        return None

    def _message(self, conn: wsock.Connection, text: str) -> None:
        mid = None
        try:
            message = json.loads(text)
            if not isinstance(message, dict):
                raise EditorError("a command is a JSON object")
            mid = message.get("id")
            if self.logins is not None and conn not in self.authed:
                reply = self._login(conn, message)
                with self.pages:
                    self.waiting.pop(conn, None)
            elif message.get("cmd") == "logout" and self.logins is not None:
                self.logins.logout(str(message.get("session") or ""))
                self._left(conn)
                reply = {}
            else:
                reply = self.handle(message, conn)
            reply = {"msg": "reply", "id": mid, "ok": True, **reply}
        except (
            EditorError, studio.StudioError, sending.SendError, ValueError, OSError,
        ) as exc:  # fmt: skip
            reply = {"msg": "reply", "id": mid, "ok": False, "error": str(exc)}
            if isinstance(exc, Conflict):
                reply["conflict"] = exc.path
        except Exception as exc:  # noqa: BLE001 - a bug in one command keeps the page connected
            traceback.print_exc()
            error = f"the studio failed: {type(exc).__name__}: {exc}"
            reply = {"msg": "reply", "id": mid, "ok": False, "error": error}
        with contextlib.suppress(OSError, wsock.Closed):
            conn.send(json.dumps(reply, ensure_ascii=False))

    def _login(self, conn: wsock.Connection, message: dict[str, Any]) -> dict[str, Any]:
        """Before anything else on a connection, with a password: log in, or come
        back with the session the page kept."""
        assert self.logins is not None
        cmd = message.get("cmd")
        if cmd == "login":
            session = self.logins.login(
                str(message.get("password") or ""), client_address(conn.headers)
            )
        elif cmd == "session" and self.logins.valid(str(message.get("session") or "")):
            session = str(message.get("session"))
        elif cmd == "session":
            raise EditorError("log in again")
        else:
            raise EditorError("log in first")
        with self.pages:
            if not conn.closed:
                self.authed.add(conn)
        return {"session": session}

    def broadcast(
        self, message: dict[str, Any], to: set[wsock.Connection | None] | None = None
    ) -> None:
        """To every page, or to these; never to one that has not logged in."""
        text = json.dumps(message, ensure_ascii=False)
        if self.logins is None:
            with self.ws.lock:
                pages = list(self.ws.connections)
        else:
            with self.pages:
                pages = list(self.authed)
        for conn in pages:
            if to is None or conn in to:
                with contextlib.suppress(OSError, wsock.Closed):
                    conn.send(text)

    def handle(
        self, message: dict[str, Any], conn: wsock.Connection | None = None
    ) -> dict[str, Any]:
        """One command of a page (conn: which one; None in the tests)."""
        cmd = message.get("cmd")
        if cmd == "run_cmd":
            inner = message.get("run")
            if not isinstance(inner, dict):
                raise EditorError("run_cmd needs the run's command")
            self._own_runner(conn).command(inner)
            return {}
        if cmd == "stop_system":
            threading.Thread(target=self.system_runner.stop, daemon=True).start()
            return {}
        if cmd == "run_stop":
            threading.Thread(target=self._own_runner(conn).stop, daemon=True).start()
            return {}
        if cmd == "import_wokwi":
            return self.import_wokwi(message.get("diagram"), self._current(conn))
        with self.lock:
            if cmd == "hello":
                lang = "en" if message.get("lang") == "en" else "fr"
                last = message.get("open")  # what the page showed before it was reloaded
                if last and self.workspace is not None:
                    with contextlib.suppress(EditorError, studio.StudioError):
                        return self._open(str(last), conn, first=True, lang=lang)
                return self._hello(conn, lang=lang)
            reply = self._studio(str(cmd), message, conn)
            if reply is not None:
                return reply
            current = self._current(conn)
            if current is None:
                raise EditorError("open a project first")
            project = message.get("project")
            if not isinstance(project, dict):
                raise EditorError("the command needs the project")
            header = str(message.get("header") or "")
            if cmd == "check":
                # The text too: the page shows domiot.yaml beside the drawing
                return {
                    "issues": current.check(project, header),
                    "text": current.text(project, header),
                }
            if cmd == "insert_example":
                return self._example(message, project)
            if cmd == "save":
                current.drawable(message)
                layout = message.get("layout")
                saved = current.save(project, layout if isinstance(layout, dict) else {}, header)
                self._build_ahead(current)
                return {
                    "saved": saved,
                    "issues": current.check(project, header),
                    "version": studio.version(current.file),
                }
            if cmd == "send_needs":  # what the page asks before it builds for a real board
                return sending.network(current.folder, project)
            if cmd == "send_stop":
                self.sender.stop(current.folder)
                return {}
            if cmd == "send_image":
                return self.sender.image(current.folder, project)
            if cmd == "send_build":
                if self.runner.running and self.runner.folder == current.folder:
                    raise EditorError("a run is already going: stop it first")
                self._ready(current, project, header, message, "domiot build")
                values = message.get("values")
                self.ahead.cancel(current.folder)
                self.sender.start(
                    current.folder, project, values if isinstance(values, dict) else {}
                )
                return {"version": studio.version(current.file)}
            if cmd == "run_start":
                if self.runner.running:
                    raise EditorError(
                        f"a run of {self.runner.folder.name} is already going: stop it first"
                    )
                self._ready(current, project, header, message, "domiot run")
                scenario = message.get("scenario")
                if self.runner.folder != current.folder:
                    self.runner = self._new_runner(current.folder)
                self.ahead.cancel(current.folder)
                return self.runner.start(str(scenario) if scenario else None, _broker(project))
        known = (
            "hello", "check", "insert_example", "save", "run_start", "run_cmd", "run_stop",
            "send_needs", "send_build", "send_stop", "send_image", "import_wokwi",
            *PROJECT_COMMANDS, *FILE_COMMANDS,
        )  # fmt: skip
        raise EditorError(f"unknown command {cmd!r} ({', '.join(known)})")

    def _ready(
        self, current: Project, project: dict, header: str, message: dict[str, Any], who: str
    ) -> None:
        """What builds reads the files: what is drawn is saved, and has no error."""
        current.drawable(message)
        layout = message.get("layout")
        current.save(project, layout if isinstance(layout, dict) else {}, header)
        if any(i["severity"] == "error" for i in current.check(project, header)):
            raise EditorError(f"fix the problems first: {who} would refuse them")
        buildcache.remember(current.folder)

    def import_wokwi(self, text: Any, project: Project | None) -> dict[str, Any]:
        """A Wokwi diagram.json's wiring, for the page to show; nothing is written."""
        try:
            diagram = json.loads(str(text))
        except ValueError as exc:
            raise EditorError(f"not JSON: {exc}") from None
        if not isinstance(diagram, dict):
            raise EditorError("not a Wokwi diagram")
        try:
            name = project.folder.resolve().name if project else "projet"
            imported = wokwi.convert(diagram, name)
        except wokwi.WokwiError as exc:
            raise EditorError(str(exc)) from None
        return {"project": plain(imported.project), "notes": imported.notes}

    def close(self) -> None:
        self.ahead.stop()
        self.sender.stop()
        self.preparer.stop()
        self.system_runner.stop()
        self.runner.stop()
        self.ws.close()
