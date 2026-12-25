"""The local control API of a run (M4, ADR 0012): a WebSocket on 127.0.0.1.

A client sends commands ({"id", "cmd", ...}) and gets replies ({"msg": "reply",
"id", "ok", ...}), plus every event of the run as it is logged ({"msg": "event",
"event": the events.jsonl record}) and the run's moves ({"msg": "paused" |
"resumed" | "end"}). The commands reach the run's own thread through its inbox, so
the run handles them between two steps of the machine.

Security (ADR 0012): the server listens on 127.0.0.1 only; each run has its own
random token, in api.json (mode 0600) in the run's folder and in the project's
.domiot/api.json; a connection needs it (?token= or Authorization: Bearer), a Host
header of 127.0.0.1 or localhost on the API's port, and no Origin or the API's own
origin. No command runs a program or reads a file."""

from __future__ import annotations

import contextlib
import hmac
import json
import math
import os
import queue
import re
import secrets
from pathlib import Path
from typing import Any

from . import scenario as grammar
from . import wsock
from .timeline import Clock

VERSION = 1
PATH = "/api"
FILE = "api.json"
UI_FOLDER = Path(__file__).parent / "data" / "ui"
UI_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/lang.js": ("lang.js", "text/javascript; charset=utf-8"),
    "/fr.js": ("fr.js", "text/javascript; charset=utf-8"),
    "/fr.json": ("fr.json", "application/json"),
    "/en.json": ("en.json", "application/json"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
COMMANDS = (
    "hello",
    "state",
    "pause",
    "resume",
    "run_until",
    "speed",
    "trigger",
    "set",
    "type",
    "extend",
    "finish",
    "stop",
)


class ApiError(Exception):
    """A command the run cannot do; its text goes back to the client."""


def is_number(x: Any) -> bool:
    """A finite one: JSON as Python reads it has Infinity and NaN, a clock has not."""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def write_private(path: Path, text: str) -> None:
    """A file only the user can read (mode 0600 where the system has modes)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(FileNotFoundError):
        path.unlink()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


class Server:
    """The run's side. Commands go to the inbox as ("api", (connection, message));
    a new connection as ("api-open", connection)."""

    def __init__(self, inbox: queue.Queue, files: list[Path], port: int = 0, ui: bool = False):
        self.inbox = inbox
        self.token = secrets.token_urlsafe(32)
        self.ws = wsock.Server(
            self._accept, self._message, self._open, port=port, http=self._page if ui else None
        )
        self.port = self.ws.port
        self.url = f"ws://127.0.0.1:{self.port}{PATH}"
        # The web UI (M5): the token in the fragment, which the browser never sends
        self.ui_url = f"http://127.0.0.1:{self.port}/#token={self.token}" if ui else None
        self.files = files
        info: dict[str, Any] = {"url": self.url, "token": self.token, "pid": os.getpid()}
        if self.ui_url:
            info["ui"] = self.ui_url
        text = json.dumps(info, indent=2)
        for path in files:
            write_private(path, text + "\n")

    # --- Connections (on their own threads) -----------------------------------------

    def _host_ok(self, headers: dict[str, str]) -> bool:
        hosts = {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}
        return headers.get("host", "").lower() in hosts

    def _page(self, method: str, path: str, headers: dict[str, str]) -> wsock.Page | None:
        """The web UI's static files: no data in them, the page asks the API."""
        if not self._host_ok(headers):
            return ("403 Forbidden", {"Content-Type": "text/plain"}, b"bad Host header\n")
        if method != "GET" or path not in UI_FILES:
            return ("404 Not Found", {"Content-Type": "text/plain"}, b"not found\n")
        name, kind = UI_FILES[path]
        body = (UI_FOLDER / name).read_bytes()
        origins = f"ws://127.0.0.1:{self.port} ws://localhost:{self.port}"
        return (
            "200 OK",
            {
                "Content-Type": kind,
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": (
                    f"default-src 'self'; connect-src 'self' {origins}; img-src 'self' data:; "
                    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
                ),
            },
            body,
        )

    def _accept(
        self, path: str, query: dict[str, list[str]], headers: dict[str, str]
    ) -> str | None:
        if path != PATH:
            return f"the API is at {PATH}"
        if not self._host_ok(headers):
            return "the Host header must be 127.0.0.1 or localhost on the API's port"
        hosts = {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}
        origin = headers.get("origin")
        if origin is not None and origin.lower() not in {f"http://{h}" for h in hosts}:
            return "connections from web pages of other origins are refused"
        given = (query.get("token") or [""])[0]
        auth = headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            given = auth[7:].strip()
        if not given or not hmac.compare_digest(given.encode(), self.token.encode()):
            return "a valid token is needed (api.json in the run's folder)"
        return None

    def _open(self, conn: wsock.Connection) -> None:
        self.inbox.put(("api-open", conn))

    def _message(self, conn: wsock.Connection, text: str) -> None:
        why = "a command is a JSON object"
        try:
            message = json.loads(text)
        except ValueError as exc:
            message, why = None, f"bad JSON: {exc}"
        if not isinstance(message, dict):
            self.send(conn, {"msg": "reply", "id": None, "ok": False, "error": why})
            return
        self.inbox.put(("api", (conn, message)))

    # --- From the run ---------------------------------------------------------------

    def send(self, conn: wsock.Connection, message: dict[str, Any]) -> None:
        with contextlib.suppress(OSError, wsock.Closed):
            conn.send(json.dumps(message, ensure_ascii=False))

    def reply(self, conn: wsock.Connection, mid: Any, **data: Any) -> None:
        self.send(conn, {"msg": "reply", "id": mid, "ok": True, **data})

    def refuse(self, conn: wsock.Connection, mid: Any, why: str) -> None:
        self.send(conn, {"msg": "reply", "id": mid, "ok": False, "error": why})

    def broadcast(self, message: dict[str, Any]) -> None:
        self.ws.broadcast(json.dumps(message, ensure_ascii=False))

    def event(self, record: dict[str, Any]) -> None:
        self.broadcast({"msg": "event", "event": record})

    def close(self) -> None:
        self.ws.close()
        for path in self.files:
            with contextlib.suppress(OSError):
                path.unlink()


_DAY_TIME = re.compile(r"^day\s+(\d+)\s+(\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d{1,3}))?)?$")


def parse_time(value: Any, clock: Clock, now: int) -> int:
    """A time of the run: nanoseconds from its start, 'day 2 10:12[:00[.000]]' on the
    scenario's clock, or '+10 min' from now."""
    if isinstance(value, bool):
        raise ApiError(f"not a time: {value!r}")
    if isinstance(value, int):
        return value
    if not isinstance(value, str):
        raise ApiError(f"not a time: {value!r}")
    text = value.strip()
    if text.startswith("+"):
        try:
            return now + grammar.parse_duration(text[1:].strip())
        except ValueError as exc:
            raise ApiError(f"not a duration: {text[1:]!r} ({exc})") from None
    m = _DAY_TIME.match(text)
    if m is None:
        raise ApiError(f"not a time: {text!r} (nanoseconds, 'day 2 10:12:00' or '+10 min')")
    day, hours, minutes = int(m[1]), int(m[2]), int(m[3])
    seconds, ms = int(m[4] or 0), int((m[5] or "0").ljust(3, "0"))
    tod = ((hours * 60 + minutes) * 60 + seconds) * grammar.S + ms * grammar.MS
    return clock.at(day, tod)


# --- The client side, for `domiot ctl` and scripts --------------------------------------


class Client:
    """A connection to a run's API. Events and moves that arrive while waiting for a
    reply are kept in `.pending` for next()."""

    def __init__(self, url: str, token: str, timeout: float = 10):
        self.conn = wsock.connect(url, {"Authorization": f"Bearer {token}"}, timeout=timeout)
        self.ids = 0
        self.pending: list[dict[str, Any]] = []

    @classmethod
    def from_file(cls, path: Path, timeout: float = 10) -> Client:
        info = json.loads(path.read_text(encoding="utf-8"))
        return cls(info["url"], info["token"], timeout)

    def next(self) -> dict[str, Any]:
        """The next message of the run (raises wsock.Closed at its end)."""
        if self.pending:
            return self.pending.pop(0)
        message: dict[str, Any] = json.loads(self.conn.receive())
        return message

    def call(self, cmd: str, **args: Any) -> dict[str, Any]:
        self.ids += 1
        mid = self.ids
        self.conn.send(json.dumps({"id": mid, "cmd": cmd, **args}))
        while True:
            message: dict[str, Any] = json.loads(self.conn.receive())
            if message.get("msg") == "reply" and message.get("id") in (mid, None):
                if not message.get("ok"):
                    raise ApiError(str(message.get("error")))
                return message
            self.pending.append(message)

    def wait(self, msg: str) -> dict[str, Any]:
        """Wait for a move ('paused', 'end'), skipping events."""
        while True:
            message = self.next()
            if message.get("msg") == msg:
                return message
            if message.get("msg") == "end" and msg != "end":
                raise ApiError(f"the run ended while waiting for '{msg}'")

    def close(self) -> None:
        self.conn.close()


def find_file(project: Path | None, run: Path | None) -> Path:
    """api.json of a run: in its folder (--run), else the project's latest run."""
    path = run / FILE if run is not None else (project or Path(".")) / ".domiot" / FILE
    if not path.exists():
        where = f"in {run}" if run is not None else f"for {project or Path('.')}"
        raise ApiError(f"no run with the API {where}: start one with domiot run --api")
    return path
