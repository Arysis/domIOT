"""Remote control transmitters on the RMT (M17): an infrared LED (``ir_transmitter``)
or a 433 MHz module (``rf_transmitter``). The emulator gives each transmission's
envelope, marks and spaces (the carrier is not modelled); this model decodes NEC
(infrared) and RC Switch protocol 1 (433 MHz, 24-bit codes) and counts the codes
sent, so that the same code sent again shows in the timeline."""

from __future__ import annotations

from typing import Any

from . import Env, OutputPart


def pulses(symbols: list[tuple[int, int, int, int]], tick_ns: float) -> list[tuple[int, float]]:
    """(level, us) runs, the equal neighbours merged, the zero durations dropped."""
    runs: list[tuple[int, float]] = []
    for l0, d0, l1, d1 in symbols:
        for level, ticks in ((l0, d0), (l1, d1)):
            if not ticks:
                continue
            us = ticks * tick_ns / 1000
            if runs and runs[-1][0] == level:
                runs[-1] = (level, runs[-1][1] + us)
            else:
                runs.append((level, us))
    return runs


def _near(us: float, target: float, tolerance: float = 0.3) -> bool:
    return abs(us - target) <= target * tolerance


def nec(runs: list[tuple[int, float]]) -> tuple[int, int] | None:
    """(address, command) of a NEC frame: a 9 ms mark, 4.5 ms space, 32 bits LSB
    first (560 us marks, spaces of 560 us for 0 and 1690 us for 1)."""
    for i in range(len(runs) - 66):
        (l0, m), (_, s) = runs[i], runs[i + 1]
        if l0 != 1 or not _near(m, 9000) or not _near(s, 4500):
            continue
        bits = 0
        for b in range(32):
            mark, space = runs[i + 2 + 2 * b][1], runs[i + 3 + 2 * b][1]
            if not _near(mark, 560, 0.5):
                return None
            bits |= (1 if space > 1100 else 0) << b
        return bits & 0xFFFF, bits >> 16 & 0xFF
    return None


def rc_switch(runs: list[tuple[int, float]]) -> tuple[int, int] | None:
    """(code, bits) of RC Switch protocol 1: T about 350 us, a bit is a high and a
    low of 1T and 3T (0) or 3T and 1T (1); a sync of 1T high, 31T low."""
    highs = [us for level, us in runs if level == 1]
    if len(highs) < 8:
        return None
    t = min(highs)
    best: tuple[int, int] | None = None
    code, n = 0, 0
    for i in range(len(runs) - 1):
        (lh, high), (ll, low) = runs[i], runs[i + 1]
        if lh != 1 or ll != 0:
            continue
        if low > 10 * t:  # a sync: the end of a code
            if n >= 8 and (best is None or n >= best[1]):
                best = (code, n)
            code, n = 0, 0
        elif _near(high, t, 0.5) and _near(low, 3 * t, 0.4):
            code, n = code << 1, n + 1
        elif _near(high, 3 * t, 0.4) and _near(low, t, 0.5):
            code, n = code << 1 | 1, n + 1
        else:
            code, n = 0, 0
    if n >= 8 and (best is None or n >= best[1]):
        best = (code, n)
    return best


class Model(OutputPart):
    RAIL = "none"  # a few mA, for a few milliseconds

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.last = "nothing sent"
        self.sent = 0
        self.code: dict[str, Any] = {}

    def rmt(
        self, t_ns: int, role: str, symbols: list[tuple[int, int, int, int]], tick_ns: float
    ) -> None:
        runs = pulses(symbols, tick_ns)
        code: dict[str, Any]
        if self.type == "ir_transmitter" and (found := nec(runs)):
            code = {"protocol": "nec", "address": found[0], "command": found[1]}
            what = f"NEC address 0x{found[0]:04X} command 0x{found[1]:02X}"
        elif self.type == "rf_transmitter" and (rc := rc_switch(runs)):
            code = {"protocol": "rc_switch", "code": f"{rc[0]:0{rc[1]}b}"}
            what = f"RC switch {rc[0]:0{rc[1]}b}"
        else:
            code = {"protocol": "raw", "pulses": len(runs)}
            what = f"{len(runs)} pulses"
        self.sent += 1
        self.code = code
        self.last = what

    def state(self) -> dict[str, Any]:
        return {"sent": self.sent, **self.code}

    def text(self) -> str:
        return self.last if not self.sent else f"{self.last} (#{self.sent})"


# --- What the receivers hear (M17) ------------------------------------------------

US = 1000  # ns


def nec_pulses(address: int, command: int) -> list[int]:
    """An NEC frame as marks (positive) and spaces (negative), in ns. A command of
    8 bits gets its inverse, as ESPHome's 16-bit commands carry it."""
    if command <= 0xFF:
        command |= (command ^ 0xFF) << 8
    data = (address & 0xFFFF) | (command & 0xFFFF) << 16
    out = [9000 * US, -4500 * US]
    for i in range(32):
        out += [560 * US, -(1690 if data >> i & 1 else 560) * US]
    return out + [560 * US]


def rc_switch_pulses(code: str, repeats: int = 4, t_us: int = 350) -> list[int]:
    """RC Switch protocol 1 sent ``repeats`` times: each bit a high and a low of 1T
    and 3T (0) or 3T and 1T (1), each code followed by its sync (1T high, 31T low)."""
    t = t_us * US
    out: list[int] = []
    for _ in range(repeats):
        for bit in code:
            out += [3 * t, -t] if bit == "1" else [t, -3 * t]
        out += [t, -31 * t]
    return out


def parse_code(type_name: str, text: Any) -> list[int]:
    """The pulses of a receiver's code: "NEC 0x00FF 0x45" for an ir_receiver, the
    bits ("000101...") of an RC Switch code for an rf_receiver."""
    words = str(text).split()
    if type_name == "ir_receiver":
        if len(words) != 3 or words[0].upper() != "NEC":
            raise ValueError(f"code {text!r}: NEC <address> <command>, such as NEC 0x00FF 0x45")
        try:
            address, command = int(words[1], 0), int(words[2], 0)
        except ValueError:
            raise ValueError(f"code {text!r}: numbers such as 0x00FF and 0x45") from None
        if not (0 <= address <= 0xFFFF and 0 <= command <= 0xFFFF):
            raise ValueError(f"code {text!r}: a 16-bit address and command")
        return nec_pulses(address, command)
    bits = str(text).strip()
    if not 8 <= len(bits) <= 64 or set(bits) - {"0", "1"}:
        raise ValueError(f"code {text!r}: the code's 8 to 64 bits, such as 000101010001")
    return rc_switch_pulses(bits)
