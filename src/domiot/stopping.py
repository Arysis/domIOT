"""Asking a domiot process to stop, so that it stops its containers and emulators.

The studio stops a run with SIGTERM, as `docker stop` stops the studio. Python's own
answer to SIGTERM is to die at once, without the `finally:` that remove Mosquitto and
Home Assistant: the commands that own something turn it into Ctrl+C instead. Windows has
no SIGTERM to send: a child there gets Ctrl+Break, which needs a process group."""

from __future__ import annotations

import signal
import subprocess
import sys
import threading
from typing import Any

# Removing the containers of a run can take a while on a small server
STOP_S = 60.0


def as_interrupt() -> None:
    """In this process, SIGTERM (Ctrl+Break on Windows) stops like Ctrl+C, once."""
    if threading.current_thread() is not threading.main_thread():
        return
    signals = [signal.SIGTERM]
    if sys.platform == "win32":
        signals.append(signal.SIGBREAK)

    def stop(number: int, frame: Any) -> None:
        for s in signals:  # a second one does not cut the clean-up short
            signal.signal(s, signal.SIG_IGN)
        raise KeyboardInterrupt

    for s in signals:
        signal.signal(s, stop)


def child_flags(low: bool = False) -> dict[str, Any]:
    """Popen's arguments for a child that ask() can reach; low: on Windows, it leaves the
    computer to the others (elsewhere, the child itself does)."""
    if sys.platform == "win32":
        lower = subprocess.BELOW_NORMAL_PRIORITY_CLASS if low else 0
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | lower}
    return {}


def ask(proc: subprocess.Popen[Any], timeout: float = STOP_S) -> None:
    """Ask a child to stop and wait for it; kill it past the timeout."""
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        proc.send_signal(signal.CTRL_BREAK_EVENT)
    else:
        proc.terminate()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
