"""LD2410 presence radar (Hi-Link) at 256000 baud: someone moving, someone still, or no one.

It sends its report ten times a second and answers the usual commands (configuration mode,
firmware version, parameters); its OUT pin is high while it sees someone. ``distance`` is
how far that person is. The gates and their sensitivity cannot be changed."""

from __future__ import annotations

from typing import Any

from ..catalogue import pin_number
from . import Env, UartPart

NOBODY, MOVING, STILL = 0, 1, 2
PLACES = {"move": MOVING, "stay": STILL, "leave": NOBODY}
WORDS = {NOBODY: "nobody", MOVING: "moving", STILL: "still"}
GATES = 8


def frame(body: bytes, head: str, tail: str) -> bytes:
    return bytes.fromhex(head) + len(body).to_bytes(2, "little") + body + bytes.fromhex(tail)


def command(body: bytes) -> bytes:
    return frame(body, "fdfcfbfa", "04030201")


def _commands() -> dict[str, str]:
    parameters = bytes([0xAA, GATES, GATES, GATES, *[50, 50, 40, 30, 20, 15, 15, 15, 15],
                        *[0, 0, 40, 40, 30, 30, 20, 20, 20], 5, 0])  # fmt: skip
    answers = {
        b"\xff\x00\x01\x00": b"\x01\x00\x40\x00",  # the configuration mode, in
        b"\xfe\x00": b"",  # and out
        b"\x62\x00": b"", b"\x63\x00": b"",
        b"\x61\x00": parameters,
        b"\xa0\x00": bytes.fromhex("0000040216220624"),  # its firmware, V2.04
        b"\xa2\x00": b"", b"\xa3\x00": b"",
    }  # fmt: skip
    return {
        command(asked).hex(): command(bytes([asked[0], 1, 0, 0]) + answer).hex()
        for asked, answer in answers.items()
    }


class Model(UartPart):
    BAUD = 256000
    SLICE_NS = 1_000_000_000

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        out = (part.get("pins") or {}).get("out")
        self.out = None if out is None else pin_number(out)
        self.centimetres = round(self.param("distance", "m", "2 m") * 100)
        self.seen = NOBODY

    def place(self, seen: int) -> None:
        self.seen = seen

    def report(self) -> bytes:
        far = self.centimetres.to_bytes(2, "little")
        none = b"\x00\x00\x00"
        moving = far + b"\x50" if self.seen == MOVING else none
        still = far + b"\x46" if self.seen == STILL else none
        body = bytes([2, 0xAA, self.seen]) + moving + still + (far if self.seen else b"\0\0")
        return frame(body + b"\x55\x00", "f4f3f2f1", "f8f7f6f5")

    def device(self, t_ns: int) -> dict[str, Any]:
        return {"replies": _commands(), "stream": self.report().hex(), "period_ms": 100}

    def inputs(self, t_ns: int) -> dict[int, bool]:
        return {} if self.out is None else {self.out: self.seen != NOBODY}

    def state(self) -> dict[str, Any]:
        return {"presence": WORDS[self.seen], "distance_cm": self.centimetres if self.seen else 0}

    def text(self) -> str:
        return f"{WORDS[self.seen]}, {self.centimetres} cm" if self.seen else WORDS[NOBODY]
