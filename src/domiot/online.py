"""`domiot online`: the studio open to anyone, without an account (ADR 0024).

Building and running a project is running its author's code. So this server runs none of it:
each visitor gets a container of their own (visitor.py), without network, without rights,
on a read-only image, with a limit on its memory, its processors and its processes. Its
projects are in memory; the container goes when the visitor does, and they go with it.

This server serves the page and carries the messages between a visitor's pages and their
container, over `docker run`'s standard input and output: no port is opened and no folder
is shared. It reads the messages of the pages; what comes out of a container is not
trusted, and goes to that container's visitor only.
"""

from __future__ import annotations

import collections
import contextlib
import hmac
import json
import secrets
import shlex
import socket
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from . import editor, wsock

LABEL = "domiot.visitor"
LINE_BYTES = 8 << 20  # the longest message of a container (the catalogue is under 1 MB)
READY_S = 60.0
PAGES = 4  # of one visitor: the page opened again while the old connection dies
WAITING_PAGES = 100  # pages without a container: the place is full
MESSAGES_S = 50  # of one page, in a second; past it, they wait
IDLE = ("hello", "projects", "open", "files")  # looking around: nothing is lost by leaving


@dataclass
class Limits:
    visitors: int = 4
    by_address: int = 2
    memory: str = "2g"  # with the files, which are in memory
    disk: str = "1g"
    cpus: float = 2.0
    processes: int = 512
    away_s: float = 15 * 60  # without a page: a phone that sleeps, a page opened again
    idle_s: float = 60 * 60  # with a page, where nobody does anything
    visit_s: float = 4 * 3600
    warning_s: float = 5 * 60


def command(image: str, name: str, limits: Limits, runtime: str = "") -> list[str]:
    """`docker run` for one visitor. Every line is a limit on code by a stranger."""
    owned = "uid=10001,gid=10001,mode=0700,nosuid,nodev"
    return [
        "docker", "run", "--rm", "--interactive", "--name", name, "--label", LABEL,
        "--pull", "never", "--log-driver", "none", "--init",
        *(["--runtime", runtime] if runtime else []),
        "--network", "none",
        "--user", "10001:10001", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--read-only",
        "--tmpfs", f"/visitor:{owned},size={limits.disk}",
        # exec: esptool unpacks itself there, and Docker's own default refuses to load it
        "--tmpfs", f"/tmp:{owned},exec,size=256m",
        "--tmpfs", f"/var/tmp:{owned},size=64m",  # the emulator's copy of the flash
        "--memory", limits.memory, "--memory-swap", limits.memory,
        "--cpus", str(limits.cpus), "--cpu-shares", "512",
        "--pids-limit", str(limits.processes), "--ulimit", "nofile=4096:4096",
        "--ulimit", "core=0",
        "--env", f"PLATFORMIO_RUN_JOBS={max(1, round(limits.cpus))}",
        image,
    ]  # fmt: skip


@dataclass(eq=False)
class Visitor:
    token: str
    address: str
    name: str
    proc: subprocess.Popen[bytes]
    started: float
    last: float  # their last message
    away: float | None = None  # since when they have no page
    worked: bool = False
    warned: bool = False
    pages: dict[int, wsock.Connection] = field(default_factory=dict)
    ready: threading.Event = field(default_factory=threading.Event)
    writing: threading.Lock = field(default_factory=threading.Lock)

    def write(self, number: int, text: str = "") -> None:
        assert self.proc.stdin is not None
        with self.writing:
            self.proc.stdin.write(f"{number} {text}".rstrip().encode() + b"\n")
            self.proc.stdin.flush()


class Server(editor.Site):
    """The page for everyone, and one container for each visitor."""

    def __init__(
        self,
        public_url: str,
        start: Callable[[str], Sequence[str]],
        stop: Callable[[str], None],
        port: int = 0,
        limits: Limits | None = None,
    ):
        """start(name): the command of a visitor's studio; stop(name) removes it."""
        super().__init__(public_url)
        self.start, self.stop = start, stop
        self.limits = limits or Limits()
        self.marks = {b'<html lang="fr">': b'<html lang="fr" data-visitor>'}
        self.visitors: dict[str, Visitor] = {}
        self.of: dict[wsock.Connection, tuple[Visitor, int]] = {}
        self.waiting: dict[wsock.Connection, None] = {}  # no visitor yet, oldest first
        self.rates: dict[wsock.Connection, tuple[int, int]] = {}
        self.numbers = 0
        self.lock = threading.Lock()
        self.closing = threading.Event()
        self.ws = wsock.Server(
            self._accept, self._message, port=port, http=self._page,
            on_open=self._arrived, on_close=self._left,
        )  # fmt: skip
        self.port = self.ws.port
        threading.Thread(target=self._watch, daemon=True).start()

    # The pages

    def _accept(
        self, path: str, query: dict[str, list[str]], headers: dict[str, str]
    ) -> str | None:
        return self._refused(path, headers)

    def _arrived(self, conn: wsock.Connection) -> None:
        # A page that does not read what it is sent does not hold its container's messages
        limit = struct.pack("ll", 20, 0)
        with contextlib.suppress(OSError):
            conn.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, limit)
            conn.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        with self.lock:
            self.waiting[conn] = None
            oldest = next(iter(self.waiting)) if len(self.waiting) > WAITING_PAGES else None
            if oldest is not None:
                del self.waiting[oldest]
        if oldest is not None:
            oldest.close()

    def _left(self, conn: wsock.Connection) -> None:
        with self.lock:
            self.waiting.pop(conn, None)
            self.rates.pop(conn, None)
            visitor, number = self.of.pop(conn, (None, 0))
            if visitor is None:
                return
            visitor.pages.pop(number, None)
            if not visitor.pages:
                visitor.away = time.monotonic()
        with contextlib.suppress(OSError, ValueError):
            visitor.write(number)
        if not visitor.pages and not visitor.worked:
            self.end(visitor)

    def _slow(self, conn: wsock.Connection) -> None:
        second = int(time.monotonic())
        with self.lock:
            since, count = self.rates.get(conn, (second, 0))
            count = count + 1 if since == second else 1
            self.rates[conn] = (second, count)
        if count > MESSAGES_S:
            time.sleep(1)

    def _message(self, conn: wsock.Connection, text: str) -> None:
        self._slow(conn)
        mid = None
        try:
            message = json.loads(text)
            if not isinstance(message, dict):
                raise editor.EditorError("a command is a JSON object")
            mid = message.get("id")
            if message.get("cmd") == "visit":
                reply = self._visit(conn, str(message.get("visitor") or ""))
                conn.send(json.dumps({"msg": "reply", "id": mid, "ok": True, **reply}))
                return
            with self.lock:
                visitor, number = self.of.get(conn, (None, 0))
            if visitor is None:
                raise editor.EditorError("this visit is over")
            visitor.last = time.monotonic()
            visitor.worked = visitor.worked or message.get("cmd") not in IDLE
            visitor.write(number, json.dumps(message))
        except (editor.EditorError, ValueError, RecursionError) as exc:
            conn.send(json.dumps({"msg": "reply", "id": mid, "ok": False, "error": str(exc)}))
        except OSError:  # the container is gone
            conn.close()

    def _visit(self, conn: wsock.Connection, token: str) -> dict[str, Any]:
        """This page's visitor: the one it was before, or a new one if there is room."""
        address = editor.client_address(conn.headers)
        with self.lock:
            if conn in self.of:
                raise editor.EditorError("this page already has its visit")
            known = next(
                (v for v in self.visitors.values()
                 if hmac.compare_digest(v.token.encode(), token.encode())), None,
            )  # fmt: skip
            if known is None:
                if len(self.visitors) >= self.limits.visitors:
                    raise editor.EditorError("every place is taken")
                here = sum(v.address == address for v in self.visitors.values())
                if address and here >= self.limits.by_address:
                    raise editor.EditorError("too many visits from this address")
                visitor = self._new(address)
            else:
                visitor = known
            oldest = min(visitor.pages) if len(visitor.pages) >= PAGES else None
            dropped = visitor.pages.get(oldest) if oldest is not None else None
            self.numbers += 1
            number = self.numbers
            visitor.pages[number] = conn
            visitor.away = None
            visitor.last = time.monotonic()
            self.of[conn] = (visitor, number)
            self.waiting.pop(conn, None)
        if dropped is not None:
            dropped.close()
        if not visitor.ready.wait(READY_S) or visitor.proc.poll() is not None:
            self.end(visitor)
            raise editor.EditorError("the studio did not start: try again in a moment")
        return {"visitor": visitor.token, "again": known is not None}

    # The containers

    def _new(self, address: str) -> Visitor:
        name = f"domiot-visitor-{secrets.token_hex(8)}"
        try:
            proc = subprocess.Popen(
                list(self.start(name)),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )  # fmt: skip
        except OSError as exc:
            print(f"A visitor's container did not start: {exc}", file=sys.stderr, flush=True)
            raise editor.EditorError("the studio did not start: try again in a moment") from None
        now = time.monotonic()
        visitor = Visitor(secrets.token_urlsafe(32), address, name, proc, now, now)
        self.visitors[visitor.token] = visitor
        threading.Thread(target=self._errors, args=(visitor,), daemon=True).start()
        threading.Thread(target=self._read, args=(visitor,), daemon=True).start()
        return visitor

    def _errors(self, visitor: Visitor) -> None:
        """Docker's own words when a container does not start; a stranger's code writes here
        too once it has, and that is thrown away."""
        assert visitor.proc.stderr is not None
        tail: collections.deque[bytes] = collections.deque(maxlen=20)
        while line := visitor.proc.stderr.readline(500):
            tail.append(line)
        if not visitor.ready.is_set() and tail:
            text = b"".join(tail).decode("utf-8", errors="replace")
            print(f"A visitor's container did not start:\n{text}", file=sys.stderr, flush=True)

    def _read(self, visitor: Visitor) -> None:
        """What a container says, to the page of its visitor that it names."""
        assert visitor.proc.stdout is not None
        while line := visitor.proc.stdout.readline(LINE_BYTES):
            number_, _, text = line.partition(b" ")
            if not line.endswith(b"\n") or not number_.isdigit() or len(number_) > 15:
                break
            number = int(number_)
            if number == 0:
                visitor.ready.set()
                continue
            with self.lock:
                conn = visitor.pages.get(number)
            if conn is None:
                continue
            try:
                conn.send(text.decode("utf-8", errors="replace").rstrip("\n"))
            except (OSError, wsock.Closed):
                conn.close()
        self.end(visitor)
        visitor.ready.set()  # whoever waits for it sees that it is over

    def end(self, visitor: Visitor, why: str = "") -> None:
        """Their container and their projects go. why: said to the page that is there."""
        with self.lock:
            if self.visitors.pop(visitor.token, None) is None:
                return
            pages = list(visitor.pages.values())
            for conn in pages:
                self.of.pop(conn, None)
            visitor.pages = {}
        for conn in pages:
            with contextlib.suppress(OSError, wsock.Closed):
                if why:
                    conn.send(json.dumps({"msg": "visit_over", "why": why}))
            conn.close()
        self.stop(visitor.name)
        with contextlib.suppress(OSError):
            visitor.proc.kill()
        visitor.proc.wait()

    def _watch(self) -> None:
        while not self.closing.wait(min(5.0, self.limits.away_s / 4)):
            self.sweep(time.monotonic())

    def sweep(self, now: float) -> None:
        with self.lock:
            visitors = list(self.visitors.values())
        for v in visitors:
            left = min(v.started + self.limits.visit_s, v.last + self.limits.idle_s) - now
            if v.away is not None and now - v.away > self.limits.away_s:
                self.end(v)
            elif left <= 0:
                self.end(v, "time")
            elif left > self.limits.warning_s:
                v.warned = False
            elif not v.warned:
                v.warned = True
                minutes = max(1, round(left / 60))
                for conn in list(v.pages.values()):
                    with contextlib.suppress(OSError, wsock.Closed):
                        conn.send(json.dumps({"msg": "visit_ending", "minutes": minutes}))

    def close(self) -> None:
        self.closing.set()
        self.ws.close()
        with self.lock:
            visitors = list(self.visitors.values())
        for visitor in visitors:
            self.end(visitor)


def _docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=False)


def remove(name: str) -> None:
    _docker("rm", "--force", name)


def check(image: str) -> None:
    """Docker answers and has the image; what a server that was cut left is removed."""
    try:
        found = _docker("image", "inspect", "--format", "{{.Id}}", image)
        left = _docker("ps", "--all", "--quiet", "--filter", f"label={LABEL}").stdout.split()
    except OSError:
        raise editor.EditorError("Docker is not here: each visitor gets a container") from None
    if found.returncode:
        raise editor.EditorError(
            f"no image {image}: build it first (docs/en/online.md). {found.stderr.strip()}"
        )
    if left:
        remove_all = _docker("rm", "--force", *left)
        if remove_all.returncode:
            print(remove_all.stderr, file=sys.stderr)


def serve(
    public_url: str, image: str, port: int, limits: Limits, runtime: str, command_line: str = ""
) -> Server:
    """command_line: a studio without a container, for the tests of the page only."""
    if command_line:
        cmd = shlex.split(command_line)

        def start(name: str) -> list[str]:
            return [part.replace("{name}", name) for part in cmd]

        return Server(public_url, start, lambda name: None, port, limits)
    check(image)
    return Server(
        public_url, lambda name: command(image, name, limits, runtime), remove, port, limits
    )
