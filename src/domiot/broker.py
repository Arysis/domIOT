"""A small MQTT 3.1.1 broker for runs without services (milestone M1).

It accepts the firmware's connection, acknowledges what it publishes and hands
every message to the orchestrator, which writes it in the event log. It keeps
retained messages and forwards publications to subscribers, enough for a
firmware and a test client; Mosquitto replaces it from milestone M2 on.

QoS 0 and 1 are supported (QoS 2 is acknowledged as QoS 1). No authentication:
it listens on 127.0.0.1 only, where QEMU's user network sends the guest's
connections to the host address (192.168.4.2 in the example).

With ``refuse=True`` it only holds the port and closes every connection: the
firmware then finds no broker, and cannot reach another one on this computer.
"""

from __future__ import annotations

import contextlib
import socket
import struct
import threading
from collections.abc import Callable
from dataclasses import dataclass

CONNECT, CONNACK, PUBLISH, PUBACK = 1, 2, 3, 4
SUBSCRIBE, SUBACK, UNSUBSCRIBE, UNSUBACK = 8, 9, 10, 11
PINGREQ, PINGRESP, DISCONNECT = 12, 13, 14


@dataclass(frozen=True)
class Message:
    client: str
    topic: str
    payload: bytes
    retain: bool


def _encode_length(n: int) -> bytes:
    out = bytearray()
    while True:
        n, digit = divmod(n, 128)
        out.append(digit | (0x80 if n else 0))
        if not n:
            return bytes(out)


def packet(kind: int, flags: int, body: bytes) -> bytes:
    return bytes([kind << 4 | flags]) + _encode_length(len(body)) + body


def _string(data: bytes, pos: int) -> tuple[str, int]:
    (n,) = struct.unpack_from("!H", data, pos)
    return data[pos + 2 : pos + 2 + n].decode("utf-8", "replace"), pos + 2 + n


def topic_matches(pattern: str, topic: str) -> bool:
    p, t = pattern.split("/"), topic.split("/")
    for i, level in enumerate(p):
        if level == "#":
            return True
        if i >= len(t) or (level != "+" and level != t[i]):
            return False
    return len(p) == len(t)


class _Session:
    def __init__(self, broker: Broker, sock: socket.socket):
        self.broker = broker
        self.sock = sock
        self.client = "?"
        self.subscriptions: list[str] = []
        self.lock = threading.Lock()

    def send(self, data: bytes) -> None:
        with self.lock:
            try:
                self.sock.sendall(data)
            except OSError:
                pass

    def _read_exact(self, n: int) -> bytes:
        data = b""
        while len(data) < n:
            chunk = self.sock.recv(n - len(data))
            if not chunk:
                raise ConnectionError
            data += chunk
        return data

    def _read_packet(self) -> tuple[int, int, bytes]:
        first = self._read_exact(1)[0]
        length, shift = 0, 0
        while True:
            digit = self._read_exact(1)[0]
            length |= (digit & 0x7F) << shift
            shift += 7
            if not digit & 0x80:
                break
            if shift > 21:
                raise ConnectionError("malformed remaining length")
        return first >> 4, first & 0x0F, self._read_exact(length)

    def serve(self) -> None:
        try:
            while True:
                kind, flags, body = self._read_packet()
                if kind == CONNECT:
                    _, pos = _string(body, 0)  # protocol name
                    pos += 4  # level, flags, keep alive
                    self.client, _ = _string(body, pos)
                    self.send(packet(CONNACK, 0, b"\x00\x00"))
                elif kind == PUBLISH:
                    topic, pos = _string(body, 0)
                    qos = (flags >> 1) & 3
                    packet_id = body[pos : pos + 2] if qos else b""
                    pos += len(packet_id)
                    # Handed over before the acknowledgement: once a client has its
                    # PUBACK, domiot already has the message
                    self.broker.publish(Message(self.client, topic, body[pos:], bool(flags & 1)))
                    if qos:
                        self.send(packet(PUBACK, 0, packet_id))
                elif kind == SUBSCRIBE:
                    (packet_id,) = struct.unpack_from("!H", body, 0)
                    pos, granted = 2, bytearray()
                    while pos < len(body):
                        pattern, pos = _string(body, pos)
                        granted.append(min(body[pos], 1))
                        pos += 1
                        self.subscriptions.append(pattern)
                        self.broker.send_retained(self, pattern)
                    self.send(packet(SUBACK, 0, struct.pack("!H", packet_id) + granted))
                elif kind == UNSUBSCRIBE:
                    self.send(packet(UNSUBACK, 0, body[:2]))
                elif kind == PINGREQ:
                    self.send(packet(PINGRESP, 0, b""))
                elif kind == DISCONNECT:
                    break
        except (ConnectionError, OSError, IndexError, struct.error):
            pass
        finally:
            self.broker.forget(self)
            self.sock.close()


class Broker:
    """Listens on host:port in a thread; on_message gets every publication."""

    def __init__(
        self,
        on_message: Callable[[Message], None],
        host: str = "127.0.0.1",
        refuse: bool = False,
    ):
        self.on_message = on_message
        self.host = host
        self.refuse = refuse
        self.retained: dict[str, Message] = {}
        self.sessions: list[_Session] = []
        self.lock = threading.Lock()
        self.server: socket.socket | None = None
        self.port = 0

    def start(self, port: int = 1883) -> None:
        """Raises OSError when the port is taken (another broker is running)."""
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows: no silent sharing
            server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            server.bind((self.host, port))
            server.listen()
        except OSError:
            server.close()
            raise
        self.server = server
        self.port = server.getsockname()[1]
        threading.Thread(target=self._accept, name="mqtt-broker", daemon=True).start()

    def _accept(self) -> None:
        assert self.server is not None
        while True:
            try:
                sock, _ = self.server.accept()
            except OSError:
                return
            if self.refuse:  # a reset, as if nothing listened
                with contextlib.suppress(OSError):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                sock.close()
                continue
            # Small packets go out at once (a SUBACK right after the retained messages)
            with contextlib.suppress(OSError):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            session = _Session(self, sock)
            with self.lock:
                self.sessions.append(session)
            threading.Thread(target=session.serve, daemon=True).start()

    def publish(self, message: Message) -> None:
        with self.lock:
            if message.retain:
                if message.payload:
                    self.retained[message.topic] = message
                else:
                    self.retained.pop(message.topic, None)
            targets = [
                s
                for s in self.sessions
                if any(topic_matches(p, message.topic) for p in s.subscriptions)
            ]
        body = struct.pack("!H", len(message.topic.encode())) + message.topic.encode()
        for session in targets:
            session.send(packet(PUBLISH, 0, body + message.payload))
        self.on_message(message)

    def send_retained(self, session: _Session, pattern: str) -> None:
        with self.lock:
            messages = [m for t, m in self.retained.items() if topic_matches(pattern, t)]
        for m in messages:
            body = struct.pack("!H", len(m.topic.encode())) + m.topic.encode() + m.payload
            session.send(packet(PUBLISH, 1, body))

    def forget(self, session: _Session) -> None:
        with self.lock:
            if session in self.sessions:
                self.sessions.remove(session)

    def close(self) -> None:
        if self.server is not None:
            # shutdown() wakes the thread blocked in accept(): on Linux, close()
            # alone leaves the port listening until accept() returns
            with contextlib.suppress(OSError):
                self.server.shutdown(socket.SHUT_RDWR)
            self.server.close()
        with self.lock:
            sessions = list(self.sessions)
        for session in sessions:
            try:
                session.sock.close()
            except OSError:
                pass


class Subscriber:
    """An MQTT client of domiot on another broker (Mosquitto): it subscribes to
    every topic and hands each message to on_message, like the built-in broker.

    The publisher is not known through a subscription: Message.client is "".
    ``sync()`` returns once the broker has handled everything it had received
    before the call (two round trips of a message of domiot's own)."""

    SYNC_TOPIC = "domiot-run/sync"  # domiot's own, never handed to on_message

    def __init__(self, on_message: Callable[[Message], None], port: int, host: str = "127.0.0.1"):
        self.on_message = on_message
        self.sock = socket.create_connection((host, port), timeout=30)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.reader = _Session(None, self.sock)  # type: ignore[arg-type]  # reads packets
        self.lock = threading.Lock()
        self.synced = threading.Condition()
        self.sync_seen = 0
        self.sync_sent = 0
        body = _mqtt_string("MQTT") + bytes([4, 0x02]) + struct.pack("!H", 0)
        body += _mqtt_string("domiot")
        self._send(packet(CONNECT, 0, body))
        kind, _, ack = self.reader._read_packet()
        if kind != CONNACK or len(ack) < 2 or ack[1] != 0:
            self.sock.close()
            raise ConnectionError(f"the broker refused domiot's connection ({ack.hex()})")
        self._send(packet(SUBSCRIBE, 2, struct.pack("!H", 1) + _mqtt_string("#") + b"\x01"))
        while True:  # retained messages may come before the SUBACK
            kind, flags, body = self.reader._read_packet()
            if kind == SUBACK:
                break
            if kind == PUBLISH:
                self._publication(flags, body)
        self.sock.settimeout(None)
        threading.Thread(target=self._read, name="mqtt-subscriber", daemon=True).start()

    def _send(self, data: bytes) -> None:
        with self.lock:
            self.sock.sendall(data)

    def _publication(self, flags: int, body: bytes) -> None:
        topic, pos = _string(body, 0)
        qos = (flags >> 1) & 3
        if qos:
            self._send(packet(PUBACK, 0, body[pos : pos + 2]))
            pos += 2
        if topic == self.SYNC_TOPIC:
            with self.synced:
                self.sync_seen = max(self.sync_seen, int(body[pos:] or b"0"))
                self.synced.notify_all()
            return
        self.on_message(Message("", topic, body[pos:], bool(flags & 1)))

    def _read(self) -> None:
        try:
            while True:
                kind, flags, body = self.reader._read_packet()
                if kind == PUBLISH:
                    self._publication(flags, body)
        except (ConnectionError, OSError, IndexError, struct.error, ValueError):
            pass
        with self.synced:
            self.sync_seen = 1 << 62  # nobody to wait for any more
            self.synced.notify_all()

    def sync(self, timeout: float = 5) -> bool:
        for _ in range(2):
            self.sync_sent += 1
            if not self._wait_sync(self.sync_sent, timeout):
                return False
        return True

    def _wait_sync(self, n: int, timeout: float) -> bool:
        topic = _mqtt_string(self.SYNC_TOPIC)
        with contextlib.suppress(OSError):
            self._send(packet(PUBLISH, 0, topic + str(n).encode()))
        with self.synced:
            return self.synced.wait_for(lambda: self.sync_seen >= n, timeout)

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self._send(packet(DISCONNECT, 0, b""))
        with contextlib.suppress(OSError):
            self.sock.shutdown(socket.SHUT_RDWR)
        self.sock.close()


def _mqtt_string(text: str) -> bytes:
    data = text.encode()
    return struct.pack("!H", len(data)) + data
