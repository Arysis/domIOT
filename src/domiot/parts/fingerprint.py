"""Optical fingerprint reader (R307, AS608, FPM10A) at 57600 baud.

``fingers`` names the fingers it knows, with their number in its memory; present_<name>
puts one on the glass, present_unknown another one, remove takes it away. It answers what
Adafruit's library asks: an image, its template, a search, and enrolling or deleting the
numbers 1 to 20. An unknown finger that is enrolled is known from then on."""

from __future__ import annotations

from typing import Any

from . import Env, UartPart

PRESENT, UNKNOWN, REMOVE = "present_", "unknown", "remove"
OK, NO_FINGER, NOT_FOUND = 0x00, 0x02, 0x09
VERIFY, IMAGE, TEMPLATE, SEARCH, MODEL, STORE = 0x13, 0x01, 0x02, 0x04, 0x05, 0x06
DELETE, EMPTY, PARAMETERS, COUNT, FAST_SEARCH = 0x0C, 0x0D, 0x0F, 0x1D, 0x1B
LED_ON, LED_OFF = 0x50, 0x51
CAPACITY = 127
ENROLL = range(1, 21)
SCORE = 150


def packet(kind: int, data: bytes) -> bytes:
    body = bytes([kind]) + (len(data) + 2).to_bytes(2, "big") + data
    return b"\xef\x01\xff\xff\xff\xff" + body + (sum(body) & 0xFFFF).to_bytes(2, "big")


def fingers(part: dict) -> dict[str, int]:
    """The fingers it knows at the start; ValueError for a number it has not."""
    found: dict[str, int] = {}
    for name, number in (part.get("fingers") or {}).items():
        try:
            n = int(str(number))
        except ValueError:
            n = 0
        if not 1 <= n <= CAPACITY:
            raise ValueError(f"finger {name!r}: its number in the reader, 1 to {CAPACITY}")
        if n in found.values():
            raise ValueError(f"finger {name!r}: the number {n} is already another one's")
        found[str(name)] = n
    return found


def held(part: dict, action: str) -> str | None:
    """The finger an action puts on the glass ("" for none); None: not one of its actions."""
    if action == REMOVE:
        return ""
    name = action.removeprefix(PRESENT)
    known = name == UNKNOWN or name in (part.get("fingers") or {})
    return name if action.startswith(PRESENT) and known else None


class Model(UartPart):
    BAUD = 57600
    SLICE_NS = 1_000_000_000

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.memory = {number: name for name, number in fingers(part).items()}
        self.finger = ""
        self.heard = b""

    def place(self, finger: str) -> None:
        self.finger = finger

    def receive(self, t_ns: int, data: bytes) -> bool:
        """What it is told to keep or to forget."""
        super().receive(t_ns, data)
        before = dict(self.memory)
        self.heard = (self.heard + data)[-256:]
        while (at := self.heard.find(b"\xef\x01")) >= 0 and len(self.heard) >= at + 9:
            length = int.from_bytes(self.heard[at + 7 : at + 9], "big")
            if len(self.heard) < at + 9 + length:
                break
            self._obey(self.heard[at + 9 : at + 7 + length])
            self.heard = self.heard[at + 9 + length :]
        return self.memory != before

    def _obey(self, data: bytes) -> None:
        number = int.from_bytes(data[2:4], "big") if data[:1] == bytes([STORE]) else 0
        if number in ENROLL and self.finger:
            self.memory[number] = self.finger
        elif data[:1] == bytes([DELETE]):
            self.memory.pop(int.from_bytes(data[1:3], "big"), None)
        elif data[:1] == bytes([EMPTY]):
            self.memory.clear()

    def number(self) -> int | None:
        return next((n for n, name in sorted(self.memory.items()) if name == self.finger), None)

    def device(self, t_ns: int) -> dict[str, Any]:
        there = OK if self.finger else NO_FINGER
        number = self.number()
        found = bytes([NOT_FOUND, 0, 0, 0, 0])
        if number is not None:
            found = bytes([OK]) + number.to_bytes(2, "big") + SCORE.to_bytes(2, "big")
        answers: dict[bytes, bytes] = {
            bytes([VERIFY, 0, 0, 0, 0]): bytes([OK]),
            # Status, system, capacity, security 3, address, packets of 128, 6 x 9600 baud
            bytes([PARAMETERS]): bytes(
                [OK, 0, 0, 0, 9, 0, CAPACITY, 0, 3, *b"\xff" * 4, 0, 2, 0, 6]
            ),
            bytes([IMAGE]): bytes([there]),
            bytes([TEMPLATE, 1]): bytes([there]),
            bytes([TEMPLATE, 2]): bytes([there]),
            bytes([MODEL]): bytes([there]),
            bytes([FAST_SEARCH, 1, 0, 0, 0, 0xA3]): found,
            bytes([EMPTY]): bytes([OK]),
            bytes([COUNT]): bytes([OK]) + len(self.memory).to_bytes(2, "big"),
            bytes([LED_ON]): bytes([OK]),
            bytes([LED_OFF]): bytes([OK]),
        }
        for size in (64, CAPACITY):  # the library's own size, or the one it asked for
            for slot in (1, 2):
                answers[bytes([SEARCH, slot, 0, 0, 0, size])] = found
        for n in ENROLL:
            answers[bytes([STORE, 1, 0, n])] = bytes([there])
            answers[bytes([DELETE, 0, n, 0, 1])] = bytes([OK])
        return {
            "replies": {packet(1, a).hex(): packet(7, r).hex() for a, r in answers.items()},
            "delay_us": 5000,
        }

    def state(self) -> dict[str, Any]:
        return {"finger": self.finger, "known": len(self.memory)}

    def text(self) -> str:
        known = f"{len(self.memory)} known"
        if not self.finger:
            return f"no finger, {known}"
        number = self.number()
        return f"finger {self.finger} ({'unknown' if number is None else number}), {known}"
