"""Compare the ``[domiot]`` lines of two serial logs: the simulator against a real board.

The mailbox firmware prints stable lines for machines, such as
``[domiot] wake=gpio pending=0x02`` or ``[domiot] sleep=600 gpio_mask=0x08 open=1``.
Two runs of the same scenario must print the same lines in the same order; sleep
durations may differ by a tolerance, because a real board computes them from its own
clock.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_LINE = re.compile(r"\[domiot\] (.+?)\s*$")
TOLERANT_KEYS = ("sleep",)


def domiot_lines(text: str) -> list[str]:
    """The ``[domiot]`` lines of a log, without what comes before the tag."""
    return [m.group(1) for line in text.splitlines() if (m := _LINE.search(line))]


def _close(a: str, b: str, tolerance: int) -> bool:
    words_a, words_b = a.split(), b.split()
    if len(words_a) != len(words_b):
        return False
    for x, y in zip(words_a, words_b, strict=True):
        if x == y:
            continue
        key_x, _, value_x = x.partition("=")
        key_y, _, value_y = y.partition("=")
        if key_x != key_y or key_x not in TOLERANT_KEYS:
            return False
        if not (value_x.isdigit() and value_y.isdigit()):
            return False
        if abs(int(value_x) - int(value_y)) > tolerance:
            return False
    return True


@dataclass(frozen=True)
class Difference:
    index: int  # 1-based position among the [domiot] lines
    simulated: str | None
    real: str | None

    def __str__(self) -> str:
        return (
            f"line {self.index}:\n  simulator: {self.simulated or '(none)'}\n"
            f"  board:     {self.real or '(none)'}"
        )


def compare(simulated: str, real: str, sleep_tolerance_s: int = 1) -> list[Difference]:
    """Differences between the [domiot] lines of two logs, in order."""
    sim, board = domiot_lines(simulated), domiot_lines(real)
    differences = []
    for index in range(max(len(sim), len(board))):
        a = sim[index] if index < len(sim) else None
        b = board[index] if index < len(board) else None
        if a is None or b is None or not _close(a, b, sleep_tolerance_s):
            differences.append(Difference(index + 1, a, b))
    return differences
