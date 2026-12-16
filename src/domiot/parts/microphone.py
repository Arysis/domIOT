"""An I2S microphone (M11): the scenario's ``say_<name>`` plays a WAV file into it.

The emulator's I2S takes 16-bit mono samples at their own rate (the bridge's
``i2s_in``) and hands them to the firmware at the rate it set, as many channels
and bits as it reads; then silence. So any 16-bit WAV does: stereo is mixed down.
"""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

from . import Env, OutputPart

SAY = "say_"


class SoundError(ValueError):
    """A sound of the microphone cannot be read."""


def read_wav(path: Path) -> tuple[int, bytes]:
    """(rate, 16-bit little-endian mono samples) of a 16-bit PCM WAV file."""
    try:
        with wave.open(str(path), "rb") as w:
            if w.getsampwidth() != 2:
                raise SoundError(f"{path.name}: 16-bit PCM only, not {8 * w.getsampwidth()}-bit")
            rate, channels = w.getframerate(), w.getnchannels()
            frames = w.readframes(w.getnframes())
    except (OSError, EOFError, wave.Error) as exc:
        raise SoundError(f"{path.name}: {exc}") from None
    if channels == 1:
        return rate, frames
    samples = memoryview(frames).cast("h")
    mono = [sum(samples[i : i + channels]) // channels for i in range(0, len(samples), channels)]
    return rate, b"".join(int(v).to_bytes(2, "little", signed=True) for v in mono)


class Model(OutputPart):
    RAIL = "3v3"

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.port = int(part.get("port", 0))
        self.folder = Path(part.get("_folder", "."))
        self.sounds = {str(k): str(v) for k, v in (part.get("sounds") or {}).items()}
        self.said = 0

    def pins(self) -> dict[int, str]:
        return {}  # the emulator's I2S plays it, not GPIO levels

    def sound(self, action: str) -> tuple[int, bytes] | None:
        """(rate, samples) for an action say_<name>, or None if it is not one."""
        name = action.removeprefix(SAY)
        if not action.startswith(SAY) or name not in self.sounds:
            return None
        self.said += 1
        return read_wav(self.folder / self.sounds[name])

    def current(self) -> float:
        return 0.0014  # INMP441, awake

    def state(self) -> dict[str, Any]:
        return {"said": self.said}
