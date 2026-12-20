"""DFPlayer Mini MP3 player (DFRobot) on a UART at 9600 baud: frames of ten bytes,
7E FF 06 <command> <feedback> <param high> <param low> <checksum high> <low> EF.
It keeps what it was told: the track playing, the volume, paused or stopped."""

from __future__ import annotations

from typing import Any

from . import Env, UartPart

NEXT, PREVIOUS, PLAY, VOLUME_UP, VOLUME_DOWN, VOLUME = 0x01, 0x02, 0x03, 0x04, 0x05, 0x06
RESET, RESUME, PAUSE, FOLDER, STOP, MP3_FOLDER, LOOP = 0x0C, 0x0D, 0x0E, 0x0F, 0x16, 0x12, 0x08


class Model(UartPart):
    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.buffer = b""
        self.track = 0
        self.volume = 30
        self.playing = False
        self.plays = 0

    def _command(self, command: int, param: int) -> None:
        if command in (PLAY, LOOP):
            self.track, self.playing = param, True
        elif command == FOLDER:
            self.track, self.playing = param & 0xFF, True
        elif command == MP3_FOLDER:
            self.track, self.playing = param, True
        elif command == NEXT:
            self.track, self.playing = self.track + 1, True
        elif command == PREVIOUS:
            self.track, self.playing = max(1, self.track - 1), True
        elif command == VOLUME:
            self.volume = min(30, param)
        elif command == VOLUME_UP:
            self.volume = min(30, self.volume + 1)
        elif command == VOLUME_DOWN:
            self.volume = max(0, self.volume - 1)
        elif command in (PAUSE, STOP, RESET):
            self.playing = False
        elif command == RESUME:
            self.playing = self.track > 0
        else:
            return
        if self.playing and command not in (VOLUME, VOLUME_UP, VOLUME_DOWN, RESUME):
            self.plays += 1

    def receive(self, t_ns: int, data: bytes) -> bool:
        super().receive(t_ns, data)
        before = self.text()
        self.buffer += data
        while len(self.buffer) >= 10:
            start = self.buffer.find(b"\x7e\xff\x06")
            if start < 0:
                self.buffer = self.buffer[-2:]
                break
            frame = self.buffer[start : start + 10]
            if len(frame) < 10:
                self.buffer = self.buffer[start:]
                break
            self.buffer = self.buffer[start + 10 :]
            if frame[9] == 0xEF:
                self._command(frame[3], frame[5] << 8 | frame[6])
        return self.text() != before

    def state(self) -> dict[str, Any]:
        return {"track": self.track, "volume": self.volume, "playing": self.playing,
                "plays": self.plays}  # fmt: skip

    def text(self) -> str:
        if not self.playing:
            return "stopped"
        return f"playing track {self.track}, volume {self.volume}"
