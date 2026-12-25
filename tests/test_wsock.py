"""The WebSocket frames (wsock.py): what a page cannot do to the server with them."""

from __future__ import annotations

import os
import socket
import threading

import pytest

from domiot import wsock


def _pair() -> tuple[wsock.Connection, socket.socket]:
    ours, theirs = socket.socketpair()
    theirs.settimeout(10)
    ours.settimeout(10)
    return wsock.Connection(ours, client=False), theirs


@pytest.mark.parametrize("size", [0, 1, 3, 4, 5, 126, 70_000])
def test_a_message_comes_back_whole(size: int) -> None:
    server, page = _pair()
    text = "é".join("x" * (size // 2 + 1) for _ in range(2))[:size]
    client = wsock.Connection(page, client=True)
    # Sent while it is read: a Mac's socket holds 8 KB
    sending = threading.Thread(target=client.send, args=(text,))
    sending.start()
    assert server.receive() == text
    sending.join(10)


def test_masking_twice_gives_the_same() -> None:
    data, key = b"\0" + os.urandom(1000), os.urandom(4)
    assert wsock._masked(data, key) == bytes(b ^ key[i % 4] for i, b in enumerate(data))
    assert wsock._masked(wsock._masked(data, key), key) == data


def test_a_message_of_endless_empty_pieces_is_refused() -> None:
    server, page = _pair()
    empty = bytes([wsock.CONTINUATION, 0x80]) + b"\0\0\0\0"
    page.sendall(bytes([wsock.TEXT, 0x80]) + b"\0\0\0\0" + empty * wsock.MAX_FRAGMENTS)
    with pytest.raises(wsock.Closed, match="too big"):
        server.receive()


def test_a_message_too_big_in_pieces_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wsock, "MAX_MESSAGE", 100)
    server, page = _pair()
    page.sendall(wsock._frame(wsock.TEXT, b"x" * 60, True).replace(b"\x81", b"\x01", 1))
    page.sendall(wsock._frame(wsock.CONTINUATION, b"x" * 60, True))
    with pytest.raises(wsock.Closed, match="too big"):
        server.receive()
