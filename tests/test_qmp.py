"""QMP the other way round (finding 21): domiot listens, QEMU connects."""

from __future__ import annotations

import json
import queue
import socket
import threading

import pytest

from domiot import emulator


def _qemu(port: int, script) -> threading.Thread:
    """A stand-in for QEMU's side of QMP: connects, greets, then runs script(file)."""

    def serve() -> None:
        with socket.create_connection(("127.0.0.1", port)) as conn:
            f = conn.makefile("rw", encoding="utf-8", newline="\n")
            script(f)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return thread


def _greet(f) -> None:
    f.write(json.dumps({"QMP": {"version": {}, "capabilities": []}}) + "\n")
    f.flush()


def _answer(f, value=None) -> dict:
    request = json.loads(f.readline())
    f.write(json.dumps({"return": value if value is not None else {}, "id": request["id"]}) + "\n")
    f.flush()
    return request


def test_a_late_reply_is_not_taken_for_the_next_one() -> None:
    listener = emulator.QmpListener()
    replied = threading.Event()

    def script(f) -> None:
        _greet(f)
        _answer(f)  # qmp_capabilities
        slow = json.loads(f.readline())  # no answer in time...
        replied.wait(5)
        f.write(json.dumps({"return": "late", "id": slow["id"]}) + "\n")  # ...then one
        f.flush()
        _answer(f, 42)

    _qemu(listener.port, script)
    qmp = emulator.Qmp(listener.accept(lambda: True, timeout=5), queue.Queue())
    with pytest.raises(emulator.Unresponsive, match="no answer in 0.2 s"):
        qmp.command("qom-get", 0.2, path="/machine/timegate", property="clock-ns")
    replied.set()
    assert qmp.command("qom-get", path="/machine/timegate", property="clock-ns") == 42
    qmp.close()


def test_events_go_to_the_inbox_and_a_closed_link_is_an_error() -> None:
    listener = emulator.QmpListener()

    def script(f) -> None:
        _greet(f)
        _answer(f)
        f.write(json.dumps({"event": "STOP", "data": {}}) + "\n")
        f.flush()

    thread = _qemu(listener.port, script)
    inbox: queue.Queue = queue.Queue()
    qmp = emulator.Qmp(listener.accept(lambda: True, timeout=5), inbox)
    assert inbox.get(timeout=5) == ("qmp", {"event": "STOP", "data": {}})
    thread.join(5)
    qmp.closed.wait(5)
    with pytest.raises(RuntimeError, match="QMP connection closed"):
        qmp.command("cont")
    qmp.close()


def test_the_port_is_closed_once_qemu_is_there() -> None:
    listener = emulator.QmpListener()
    port = listener.port
    _qemu(port, lambda f: (_greet(f), _answer(f), f.readline()))
    qmp = emulator.Qmp(listener.accept(lambda: True, timeout=5), queue.Queue())
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
    qmp.close()


def test_something_else_on_the_port_is_refused() -> None:
    listener = emulator.QmpListener()

    def script(f) -> None:
        f.write("HTTP/1.1 400 Bad Request\n")
        f.flush()

    _qemu(listener.port, script)
    with pytest.raises(emulator.SetupError, match="not QEMU"):
        emulator.Qmp(listener.accept(lambda: True, timeout=5), queue.Queue())


def test_no_qemu_at_all() -> None:
    listener = emulator.QmpListener()
    with pytest.raises(emulator.SetupError, match="stopped at start-up"):
        listener.accept(lambda: False, timeout=5)
    listener = emulator.QmpListener()
    with pytest.raises(emulator.SetupError, match="did not connect"):
        listener.accept(lambda: True, timeout=0.5)


def test_qemu_gone_after_its_greeting_is_a_setup_error() -> None:
    """Seen on Windows: QEMU greets, then the link closes before qmp_capabilities."""
    listener = emulator.QmpListener()
    _qemu(listener.port, _greet)  # greets, then closes
    with pytest.raises(emulator.SetupError, match="closed QMP at start-up"):
        emulator.Qmp(listener.accept(lambda: True, timeout=5), queue.Queue())
