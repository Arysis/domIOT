"""One visitor of the online studio, inside their container (online.py starts it).

`domiot visitor` is the studio on an empty folder, without a door: it talks to the server
outside through its standard input and output, one message a line, each with the number of
the page it comes from or goes to. When the input ends, so does the studio, and the
container with everything in it.

In: ``3 {"cmd": ...}``, a page's message; ``3``, that page is gone.
Out: ``3 {"msg": ...}``, for that page; ``0``, the studio is ready.
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import sys
import threading
from pathlib import Path
from typing import BinaryIO

from . import editor, studio, wsock

# Nothing of a run needs Docker or a network: there is none in the container
RUN_ARGS = ["--broker", "builtin", "--home-assistant", "none"]


class Page(wsock.Connection):
    """A page outside, as the studio's server sees its own connections."""

    def __init__(self, number: int, out: Outlet, server: editor.Server):
        self.number, self.out, self.server = number, out, server
        self.closed = False
        self.headers = {}
        self.messages: queue.Queue[str | None] = queue.Queue(maxsize=200)
        threading.Thread(target=self._work, daemon=True).start()

    def __hash__(self) -> int:
        return id(self)

    def _work(self) -> None:
        while (text := self.messages.get()) is not None:
            self.server._message(self, text)

    def send(self, text: str) -> None:
        if not self.closed:
            self.out.line(self.number, text)

    def close(self, code: int = 1000) -> None:
        self.closed = True


class Outlet:
    def __init__(self, stream: BinaryIO):
        self.stream = stream
        self.lock = threading.Lock()

    def line(self, number: int, text: str = "") -> None:
        # json.dumps writes no line break: one message is one line
        with self.lock, contextlib.suppress(OSError, ValueError):
            self.stream.write(f"{number} {text}\n".encode())
            self.stream.flush()


def home(tools: Path, folder: Path) -> dict[str, str]:
    """The visitor's own folder over the image's tools, which stay read-only: links to them,
    next to what PlatformIO and domIOT write. Returns the environment that says so."""
    ours, theirs = folder / "domiot", folder / "platformio"
    for source, dest in ((tools / "domiot", ours), (tools / "platformio", theirs)):
        dest.mkdir(parents=True, exist_ok=True)
        for path in source.iterdir() if source.is_dir() else ():
            # Not the locks and the states: a link to one could not be written
            tool = path.is_dir() and path.name not in ("platformio-objects", ".cache")
            if tool or path.name == "prepared.json":
                (dest / path.name).symlink_to(path)
    # What is already compiled: a link for each object, in folders where new ones can go
    compiled = tools / "domiot" / "platformio-objects"
    for base, _, names in os.walk(compiled):
        into = ours / "platformio-objects" / Path(base).relative_to(compiled)
        into.mkdir(parents=True, exist_ok=True)
        for name in names:
            if name == "config":
                (into / name).write_bytes((Path(base) / name).read_bytes())
            else:
                (into / name).symlink_to(Path(base) / name)
    return {
        "DOMIOT_HOME": str(ours),
        "DOMIOT_LIBRARIES": str(tools / "libraries"),
        "PLATFORMIO_CORE_DIR": str(theirs),
        "PLATFORMIO_SETTING_ENABLE_TELEMETRY": "no",
        "PLATFORMIO_SETTING_CHECK_PLATFORMIO_INTERVAL": "3650",
    }


def serve(root: Path, stdin: BinaryIO, stdout: BinaryIO, run_args: list[str]) -> None:
    out = Outlet(stdout)
    server = editor.Server(
        None, run_args=[*RUN_ARGS, *run_args], workspace=studio.Workspace(root),
        build_ahead=True, visitor=True,
    )  # fmt: skip
    pages: dict[int, Page] = {}
    out.line(0)
    try:
        for line in stdin:
            number_, _, text = line.decode("utf-8", errors="replace").strip().partition(" ")
            if not number_.isdigit():
                continue
            number = int(number_)
            page = pages.get(number)
            if text:
                if page is None:
                    page = pages[number] = Page(number, out, server)
                    with server.ws.lock:
                        server.ws.connections.add(page)
                try:
                    page.messages.put_nowait(text)
                except queue.Full:
                    mid = json.loads(text).get("id")
                    page.send(json.dumps({"msg": "reply", "id": mid, "ok": False,
                                          "error": "too many commands at once"}))  # fmt: skip
            elif page is not None:
                del pages[number]
                page.close()
                with server.ws.lock:
                    server.ws.connections.discard(page)
                server._left(page)
                with contextlib.suppress(queue.Full):
                    page.messages.put_nowait(None)
    finally:
        server.close()


def main(root: Path, tools: Path | None, run_args: list[str]) -> int:
    root.mkdir(parents=True, exist_ok=True)
    if tools is not None:
        os.environ.update(home(tools, root.parent / "tools"))
    # The messages keep the output to themselves: what a program prints goes with the errors
    stdin, stdout = sys.stdin.buffer, os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    serve(root, stdin, stdout, run_args)
    return 0
