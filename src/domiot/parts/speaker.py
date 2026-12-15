"""An I2S amplifier and its speaker (M11): what the firmware plays is kept, then
saved in the run's folder as ``speaker-<id>.wav``.

The emulator sends what the I2S played as it was in the DMA, about 0.1 s per
message, and leaves out the silent ones: the WAV puts them back from the times.
Its rate, bits and channels are the firmware's (the first message's).
"""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

from . import Env, OutputPart

NS = 1_000_000_000


class Model(OutputPart):
    RAIL = "5v"

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.port = int(part.get("port", 0))
        self.format: tuple[int, int, int] | None = None  # rate, bits, channels
        self.chunks: list[tuple[int, bytes]] = []
        self.played_ns = 0
        self.last_ns = -1

    def pins(self) -> dict[int, str]:
        return {}

    def i2s(self, t_ns: int, rate: int, bits: int, channels: int, data: bytes) -> bool:
        """Audio the firmware played from t; True (it changes what the part shows)."""
        if self.format is None:
            self.format = (rate, bits, channels)
        elif self.format != (rate, bits, channels):
            return False  # another format in the same run: kept out of the WAV
        width = (bits + 7) // 8 * channels
        self.chunks.append((t_ns, data))
        self.played_ns += len(data) // width * NS // rate
        self.last_ns = t_ns
        return True

    def current(self) -> float:
        return 0.3 if self.chunks else 0.002  # MAX98357A playing, idle

    def state(self) -> dict[str, Any]:
        return {"played_s": round(self.played_ns / NS, 2)}

    def text(self) -> str:
        return f"played {self.played_ns / NS:.1f} s" if self.played_ns else "silent"

    def wav(self) -> bytes:
        """The frames of the whole play, silences put back, from the first sound."""
        if self.format is None:
            return b""
        rate, bits, channels = self.format
        width = (bits + 7) // 8 * channels
        start = self.chunks[0][0]
        out = bytearray()
        for t, data in self.chunks:
            at = (t - start) * rate // NS * width
            if at > len(out):
                out.extend(bytes(at - len(out)))
            out[at : at + len(data)] = data
        return bytes(out)

    def save(self, folder: Path) -> Path | None:
        if self.format is None:
            return None
        rate, bits, channels = self.format
        path = folder / f"speaker-{self.id}.wav"
        with wave.open(str(path), "wb") as w:
            w.setnchannels(channels)
            w.setsampwidth((bits + 7) // 8)
            w.setframerate(rate)
            w.writeframes(self.wav())
        return path
