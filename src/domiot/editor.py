"""The wiring editor (M14): `domiot edit [project]` draws a project in the browser.

The page shows the board, the parts and their wires; it gets the catalogue and the
project from this server over a WebSocket on 127.0.0.1, sends each change back to be
checked by `domiot check`'s own rules, and saves `domiot.yaml`. Where each part sits
on the drawing is kept next to it, in `editor.json`.

Security as the run's API (ADR 0012): 127.0.0.1 only, a random token in the page's
fragment, the Host header checked, no other origin. The server writes two files of
the project folder, and nothing else.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import re
import secrets
import threading
from pathlib import Path
from typing import Any

import yaml

from . import catalogue, wsock, yaml12
from .project import PROJECT_FILE, check_project

LAYOUT_FILE = "editor.json"
PATH = "/editor"
UI_FOLDER = Path(__file__).parent / "data" / "ui"
PAGES = {
    "/": ("edit.html", "text/html; charset=utf-8"),
    "/edit.js": ("edit.js", "text/javascript; charset=utf-8"),
    "/edit.css": ("edit.css", "text/css; charset=utf-8"),
}
TOP_KEYS = ("format", "name", "board", "firmware", "buses", "parts", "power", "wifi", "services")
_PLAIN = re.compile(r"^[A-Za-z0-9_.+-][A-Za-z0-9_ .:/+%-]*$")  # and read back the same
_SPECIAL = {"true", "false", "null", "yes", "no", "on", "off", "~", ""}


PART_FIRST = ("id", "type", "bus", "pin", "pins")


class EditorError(Exception):
    pass


# --- YAML as a person writes it -------------------------------------------------------


def _scalar(key: str | None, value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, int):
        return f"0x{value:02x}" if key == "address" else str(value)
    if isinstance(value, float):
        return repr(value)
    text = str(value)
    if _PLAIN.match(text) and text.lower() not in _SPECIAL and not text[-1] in ": ":
        try:
            if yaml12.load(text) == text:
                return text
        except yaml.YAMLError:
            pass
    return json.dumps(text, ensure_ascii=False)


def _flow(value: Any, key: str | None = None) -> str:
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k}: {_flow(v, k)}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_flow(v) for v in value) + "]"
    return _scalar(key, value)


def _small(value: Any) -> bool:
    """A value written on one line: a mapping or list of scalars."""
    if isinstance(value, dict):
        return all(not isinstance(v, (dict, list)) for v in value.values())
    if isinstance(value, list):
        return all(not isinstance(v, (dict, list)) for v in value)
    return True


def _block(value: Any, indent: int) -> list[str]:
    pad = " " * indent
    lines = []
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, (dict, list)) and v and not _small(v):
                lines.append(f"{pad}{k}:")
                lines += _block(v, indent + 2)
            else:
                lines.append(f"{pad}{k}: {_flow(v, k)}")
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict) and item and (not _small(item) or len(item) > 3):
                inner = _block(item, indent + 2)
                inner[0] = f"{pad}- " + inner[0].lstrip()
                lines += inner
            else:
                lines.append(f"{pad}- {_flow(item)}")
    return lines


def to_yaml(project: dict, header: str = "") -> str:
    """domiot.yaml from the editor's project: the usual key order, a part per block,
    small mappings (pins, buses, power links) on one line."""
    keys = [k for k in TOP_KEYS if k in project] + [k for k in project if k not in TOP_KEYS]
    lines = [header.rstrip("\n")] if header.strip() else []
    for key in keys:
        value = project[key]
        if key == "parts" and isinstance(value, list) and value:
            lines.append("parts:")
            for part in value:
                if isinstance(part, dict):  # what a person writes first, then the rest
                    first = [k for k in PART_FIRST if k in part]
                    part = {k: part[k] for k in first + [k for k in part if k not in first]}
                inner = _block(part, 4)
                inner[0] = "  - " + inner[0].lstrip()
                lines += inner
        elif isinstance(value, (dict, list)) and value:
            lines.append(f"{key}:")
            lines += _block(value, 2)
        else:
            lines.append(f"{key}: {_flow(value, key)}")
    return "\n".join(lines) + "\n"


def header_of(text: str) -> str:
    """The comment lines a domiot.yaml starts with, kept when the editor saves it."""
    kept = []
    for line in text.splitlines():
        if not line.startswith("#"):
            break
        kept.append(line)
    return "\n".join(kept) + "\n" if kept else ""


def _plain(value: Any) -> Any:
    """yaml12's mappings and lists as JSON's."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


# --- The editor's side of a project ---------------------------------------------------


def catalogue_data() -> dict[str, Any]:
    """What the page needs to draw and fill in parts and boards."""
    types = {}
    for name, t in catalogue.part_types().items():
        types[name] = {
            "description": t.description,
            "pin": t.pin,
            "bus": t.bus,
            "adc": t.adc,
            "params": _plain(t.params),
            "actions": list(t.actions),
            "ports": dict(t.ports),
            "roles": list(t.roles),
            "addresses": list(t.addresses),
        }
    boards = {}
    for bid, b in catalogue.boards().items():
        boards[bid] = {
            "name": b.name,
            "chip": b.chip,
            "emulated": b.emulated,
            "rails": list(b.rails),
            "pins": {pin: _plain(info) for pin, info in b.pins.items()},
        }
    return {"parts": types, "boards": boards}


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
                project = _plain(yaml12.load(text))
            except yaml.YAMLError as exc:
                raise EditorError(f"{self.file} is not valid YAML: {exc}") from None
            if not isinstance(project, dict):
                raise EditorError(f"{self.file} is not a mapping")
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
            "folder": str(self.folder.resolve()),
        }

    def check(self, project: dict, header: str = "") -> list[dict[str, Any]]:
        result = check_project(self.folder, text=to_yaml(project, header))
        own = self.file.resolve()
        return [
            {
                "file": "domiot.yaml" if Path(i.file).resolve() == own else Path(i.file).name,
                "where": i.where,
                "message": i.message,
                "severity": i.severity,
            }
            for i in result.issues
        ]

    def save(self, project: dict, layout: dict, header: str = "") -> list[str]:
        self.folder.mkdir(parents=True, exist_ok=True)
        self.file.write_text(to_yaml(project, header), encoding="utf-8", newline="\n")
        (self.folder / LAYOUT_FILE).write_text(
            json.dumps(layout, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
        return [PROJECT_FILE, LAYOUT_FILE]


# --- The server -----------------------------------------------------------------------


class Server:
    def __init__(self, project: Project, port: int = 0):
        self.project = project
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.Lock()  # one save or check at a time
        self.ws = wsock.Server(self._accept, self._message, port=port, http=self._page)
        self.port = self.ws.port
        self.url = f"http://127.0.0.1:{self.port}/#token={self.token}"

    def _hosts(self) -> set[str]:
        return {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    def _page(self, method: str, path: str, headers: dict[str, str]) -> wsock.Page | None:
        if headers.get("host", "").lower() not in self._hosts():
            return ("403 Forbidden", {"Content-Type": "text/plain"}, b"bad Host header\n")
        if method != "GET" or path not in PAGES:
            return ("404 Not Found", {"Content-Type": "text/plain"}, b"not found\n")
        name, kind = PAGES[path]
        origins = f"ws://127.0.0.1:{self.port} ws://localhost:{self.port}"
        return (
            "200 OK",
            {
                "Content-Type": kind,
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": (
                    f"default-src 'self'; connect-src {origins}; img-src 'self' data:; "
                    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
                ),
            },
            (UI_FOLDER / name).read_bytes(),
        )

    def _accept(
        self, path: str, query: dict[str, list[str]], headers: dict[str, str]
    ) -> str | None:
        if path != PATH:
            return f"the editor is at {PATH}"
        if headers.get("host", "").lower() not in self._hosts():
            return "the Host header must be 127.0.0.1 or localhost on the editor's port"
        origin = headers.get("origin")
        if origin is not None and origin.lower() not in {f"http://{h}" for h in self._hosts()}:
            return "connections from web pages of other origins are refused"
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
            reply = self.handle(message)
            reply = {"msg": "reply", "id": mid, "ok": True, **reply}
        except (EditorError, ValueError, OSError) as exc:
            reply = {"msg": "reply", "id": mid, "ok": False, "error": str(exc)}
        with contextlib.suppress(OSError, wsock.Closed):
            conn.send(json.dumps(reply, ensure_ascii=False))

    def handle(self, message: dict[str, Any]) -> dict[str, Any]:
        cmd = message.get("cmd")
        with self.lock:
            if cmd == "hello":
                return {"catalogue": catalogue_data(), **self.project.load()}
            project = message.get("project")
            if not isinstance(project, dict):
                raise EditorError("the command needs the project")
            header = str(message.get("header") or "")
            if cmd == "check":
                return {"issues": self.project.check(project, header)}
            if cmd == "save":
                layout = message.get("layout")
                saved = self.project.save(
                    project, layout if isinstance(layout, dict) else {}, header
                )
                return {"saved": saved, "issues": self.project.check(project, header)}
        raise EditorError(f"unknown command {cmd!r} (hello, check, save)")

    def close(self) -> None:
        self.ws.close()
