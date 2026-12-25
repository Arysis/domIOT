"""A small WebSocket server and client (RFC 6455), from the standard library.

Enough for the local control API (ADR 0012): text messages, ping, close, one
thread per connection. domIOT adds no dependency for it."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import os
import socket
import struct
import threading
import urllib.parse
from collections.abc import Callable

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 1 << 20  # 1 MiB: the API's messages are small
MAX_FRAGMENTS = 1024  # of one message: empty ones never end it, nor make it too big

TEXT, BINARY, CLOSE, PING, PONG, CONTINUATION = 0x1, 0x2, 0x8, 0x9, 0xA, 0x0


class Closed(Exception):
    """The other side closed the connection."""


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def _masked(data: bytes, key: bytes) -> bytes:
    """data, each byte XORed with the key's (twice gives it back). As one big number: byte
    by byte, a message of 1 MiB would hold every thread for a while."""
    n = len(data)
    pad = (key * (n // 4 + 1))[:n]
    return (int.from_bytes(data) ^ int.from_bytes(pad)).to_bytes(n)


def _frame(opcode: int, payload: bytes, mask: bool) -> bytes:
    head = bytes([0x80 | opcode])
    bit = 0x80 if mask else 0
    n = len(payload)
    if n < 126:
        head += bytes([bit | n])
    elif n < 1 << 16:
        head += bytes([bit | 126]) + struct.pack("!H", n)
    else:
        head += bytes([bit | 127]) + struct.pack("!Q", n)
    if not mask:
        return head + payload
    key = os.urandom(4)
    return head + key + _masked(payload, key)


class Connection:
    """One WebSocket connection, either side. send() may be called from any thread."""

    def __init__(self, sock: socket.socket, client: bool, buffered: bytes = b""):
        self.sock = sock
        self.client = client  # a client masks what it sends
        self.lock = threading.Lock()
        self.closed = False
        self.buffer = buffered  # what came with the handshake
        self.headers: dict[str, str] = {}  # the handshake's (server side)

    def _read_exact(self, n: int) -> bytes:
        while len(self.buffer) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise Closed("connection closed")
            self.buffer += chunk
        data, self.buffer = self.buffer[:n], self.buffer[n:]
        return data

    def send(self, text: str) -> None:
        self._send(TEXT, text.encode())

    def _send(self, opcode: int, payload: bytes) -> None:
        with self.lock:
            if self.closed and opcode != CLOSE:
                raise Closed("connection closed")
            self.sock.sendall(_frame(opcode, payload, self.client))

    def receive(self) -> str:
        """The next text message; raises Closed at the end."""
        parts: list[bytes] = []
        size = 0
        while True:
            b0, b1 = self._read_exact(2)
            fin, opcode = b0 & 0x80, b0 & 0x0F
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read_exact(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read_exact(8))[0]
            if size + n > MAX_MESSAGE or len(parts) >= MAX_FRAGMENTS:
                self.close(1009)
                raise Closed("message too big")
            key = self._read_exact(4) if b1 & 0x80 else None
            if not self.client and key is None:
                self.close(1002)
                raise Closed("a client must mask its frames")
            payload = self._read_exact(n)
            if key is not None:
                payload = _masked(payload, key)
            if opcode == PING:
                self._send(PONG, payload)
                continue
            if opcode == PONG:
                continue
            if opcode == CLOSE:
                with contextlib.suppress(OSError, Closed):
                    self._send(CLOSE, payload[:2])
                self.closed = True
                raise Closed("closed by the other side")
            if opcode in (TEXT, BINARY, CONTINUATION):
                parts.append(payload)
                size += n
                if fin:
                    return b"".join(parts).decode("utf-8")

    def close(self, code: int = 1000) -> None:
        if not self.closed:
            with contextlib.suppress(OSError, Closed):
                self._send(CLOSE, struct.pack("!H", code))
            self.closed = True
        with contextlib.suppress(OSError):
            self.sock.shutdown(socket.SHUT_RDWR)
        self.sock.close()


def _read_request(sock: socket.socket) -> tuple[str, dict[str, str], bytes]:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            raise Closed("connection closed during the handshake")
        data += chunk
        if len(data) > 16384:
            raise Closed("handshake too long")
    head, _, rest = data.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    headers = {}
    for line in lines[1:]:
        name, _, value = line.partition(":")
        headers[name.strip().lower()] = value.strip()
    return lines[0], headers, rest


def _refuse(sock: socket.socket, status: str, why: str) -> None:
    body = (why + "\n").encode()
    with contextlib.suppress(OSError):
        sock.sendall(
            f"HTTP/1.1 {status}\r\nContent-Type: text/plain; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
            + body
        )
    sock.close()


# A plain HTTP answer: status ("200 OK"), headers, body
Page = tuple[str, dict[str, str], bytes]


def _answer(sock: socket.socket, status: str, headers: dict[str, str], body: bytes) -> None:
    head = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
    with contextlib.suppress(OSError):
        sock.sendall(
            f"HTTP/1.1 {status}\r\n{head}Content-Length: {len(body)}\r\n"
            "Connection: close\r\n\r\n".encode()
            + body
        )
    sock.close()


class Server:
    """Listens on 127.0.0.1 only (ADR 0012). accept(path, query, headers) returns why
    a connection is refused, or None; then on_message(connection, text) is called on
    the connection's own thread, on_close(connection) at its end."""

    def __init__(
        self,
        accept: Callable[[str, dict[str, list[str]], dict[str, str]], str | None],
        on_message: Callable[[Connection, str], None],
        on_open: Callable[[Connection], None] | None = None,
        on_close: Callable[[Connection], None] | None = None,
        port: int = 0,
        http: Callable[[str, str, dict[str, str]], Page | None] | None = None,
    ):
        self.http = http
        self.accept = accept
        self.on_message = on_message
        self.on_open = on_open
        self.on_close = on_close
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", port))
        self.sock.listen(8)
        self.port: int = self.sock.getsockname()[1]
        self.connections: set[Connection] = set()
        self.lock = threading.Lock()
        self.running = True
        threading.Thread(target=self._serve, name="api-accept", daemon=True).start()

    def _serve(self) -> None:
        while self.running:
            try:
                sock, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(sock,), daemon=True).start()

    def _handle(self, sock: socket.socket) -> None:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            sock.settimeout(10)
            request, headers, early = _read_request(sock)
            sock.settimeout(None)
        except (OSError, Closed, UnicodeDecodeError):
            sock.close()
            return
        method, _, rest = request.partition(" ")
        target = rest.rpartition(" ")[0]
        url = urllib.parse.urlsplit(target)
        if method != "GET" or headers.get("upgrade", "").lower() != "websocket":
            page = self.http(method, url.path, headers) if self.http is not None else None
            if page is None:
                _refuse(sock, "426 Upgrade Required", "this port speaks WebSocket only")
            else:
                _answer(sock, *page)
            return
        why = self.accept(url.path, urllib.parse.parse_qs(url.query), headers)
        if why is not None:
            _refuse(sock, "403 Forbidden", why)
            return
        key = headers.get("sec-websocket-key", "")
        try:
            sock.sendall(
                b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                b"Connection: Upgrade\r\nSec-WebSocket-Accept: "
                + accept_key(key).encode()
                + b"\r\n\r\n"
            )
        except OSError:
            sock.close()
            return
        conn = Connection(sock, client=False, buffered=early)
        conn.headers = headers
        with self.lock:
            self.connections.add(conn)
        try:
            if self.on_open is not None:
                self.on_open(conn)
            while True:
                self.on_message(conn, conn.receive())
        except (Closed, OSError, UnicodeDecodeError):
            pass
        finally:
            with self.lock:
                self.connections.discard(conn)
            conn.close()
            if self.on_close is not None:
                self.on_close(conn)

    def broadcast(self, text: str) -> None:
        with self.lock:
            connections = list(self.connections)
        for conn in connections:
            with contextlib.suppress(OSError, Closed):
                conn.send(text)

    def close(self) -> None:
        self.running = False
        with contextlib.suppress(OSError):
            self.sock.close()
        with self.lock:
            connections = list(self.connections)
        for conn in connections:
            conn.close(1001)


class HandshakeError(Exception):
    pass


def connect(url: str, headers: dict[str, str] | None = None, timeout: float = 10) -> Connection:
    """A client connection to ws://host:port/path?query."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "ws" or parts.hostname is None or parts.port is None:
        raise ValueError(f"not a ws://host:port URL: {url}")
    sock = socket.create_connection((parts.hostname, parts.port), timeout=timeout)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    key = base64.b64encode(os.urandom(16)).decode()
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    extra = "".join(f"{k}: {v}\r\n" for k, v in (headers or {}).items())
    sock.sendall(
        (
            f"GET {path} HTTP/1.1\r\nHost: {parts.hostname}:{parts.port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n{extra}\r\n"
        ).encode()
    )
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            sock.close()
            raise HandshakeError("the server closed the connection")
        data += chunk
    head, _, rest = data.partition(b"\r\n\r\n")
    status = head.split(b"\r\n", 1)[0].decode("latin-1")
    if " 101 " not in status + " ":
        sock.close()
        raise HandshakeError(f"{status}: {rest.decode('utf-8', 'replace').strip()}")
    if accept_key(key).encode() not in head:
        sock.close()
        raise HandshakeError("bad Sec-WebSocket-Accept")
    sock.settimeout(None)
    return Connection(sock, client=True, buffered=rest)
