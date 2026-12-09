"""Are two runs of ``domiot run`` the same? The definition behind milestone M4's check.

Two runs of the same scenario are the same when

- they play the same project and scenario over the same simulated span, to its end;
- for each source of events (the firmware's lines, the scenario's actions, the chip's
  sleeps and wake-ups, the MQTT messages, Home Assistant's notifications, the checks) they have the same events in the
  same order;
- each event happens at the same simulated time, within a tolerance (1 s by default).

The tolerance exists because a run is not closed: while the firmware waits for the
host (the MQTT broker), idle time follows real time, so each wake-up can differ by a
few milliseconds from one run to the next. The sources are compared one by one,
because their relative order within such milliseconds is not part of the simulation
(a message reaches the broker while the firmware prints its next line). What only
describes the computer is ignored: real time, the log folder, QEMU's messages.

The CI runs the example's week twice and compares the two logs (docs/run-log.md).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

S = 10**9
# What must be equal in each source; t_ns and the times listed in TIMES are compared
# with the tolerance
SOURCES: dict[str, tuple[str, ...]] = {
    "firmware": ("line",),
    "scenario": ("action", "pin", "level"),
    "chip": ("state", "wake_gpio_high", "wake_gpio_low"),
    "mqtt": ("topic", "payload", "retain"),
    "wake": ("cause", "pins", "deep"),
    "check": ("check", "status", "detail"),
    "ha": ("notification_id", "title", "message"),
}
TIMES: dict[str, tuple[str, ...]] = {"chip": ("wake_deadline_ns",)}
HEAD = ("project", "scenario", "duration_ns")
SHOWN_PER_SOURCE = 5


@dataclass(frozen=True)
class Difference:
    source: str
    index: int  # 1-based position among the events of the source
    first: dict[str, Any] | None
    second: dict[str, Any] | None
    reason: str

    def __str__(self) -> str:
        def show(event: dict[str, Any] | None) -> str:
            if event is None:
                return "(none)"
            fields = {k: v for k, v in event.items() if k not in ("kind", "wall")}
            return json.dumps(fields, ensure_ascii=False)

        return (
            f"{self.source} #{self.index}: {self.reason}\n"
            f"  first:  {show(self.first)}\n  second: {show(self.second)}"
        )


@dataclass
class Comparison:
    differences: list[Difference] = field(default_factory=list)
    events: int = 0
    largest_ns: int = 0  # largest time difference between two matching events

    @property
    def same(self) -> bool:
        return not self.differences


def load(path: Path) -> list[dict[str, Any]]:
    """The events of a run: its folder or its events.jsonl."""
    file = path / "events.jsonl" if path.is_dir() else path
    lines = file.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def compare(
    first: list[dict[str, Any]], second: list[dict[str, Any]], tolerance_ns: int = S
) -> Comparison:
    result = Comparison()
    for name, events in (("first", first), ("second", second)):
        if not events or events[-1].get("kind") != "end":
            result.differences.append(
                Difference("end", 0, None, None, f"the {name} run did not reach its end")
            )
    head = [next((e for e in run if e.get("kind") == "start"), {}) for run in (first, second)]
    for key in HEAD:
        if head[0].get(key) != head[1].get(key):
            result.differences.append(
                Difference("start", 0, head[0], head[1], f"not the same {key}")
            )
    if result.differences:
        return result
    for source, keys in SOURCES.items():
        a = [e for e in first if e.get("kind") == source]
        b = [e for e in second if e.get("kind") == source]
        found = 0
        for i in range(max(len(a), len(b))):
            x = a[i] if i < len(a) else None
            y = b[i] if i < len(b) else None
            reason = _differ(x, y, keys, TIMES.get(source, ()), tolerance_ns, result)
            if reason is None:
                result.events += 1
                continue
            found += 1
            if found <= SHOWN_PER_SOURCE:
                result.differences.append(Difference(source, i + 1, x, y, reason))
    return result


def _differ(
    x: dict[str, Any] | None,
    y: dict[str, Any] | None,
    keys: tuple[str, ...],
    times: tuple[str, ...],
    tolerance_ns: int,
    result: Comparison,
) -> str | None:
    if x is None or y is None:
        return "only in one run"
    for key in keys:
        if x.get(key) != y.get(key):
            return f"not the same {key}"
    for key in ("t_ns", *times):
        gap = abs(int(x.get(key, 0)) - int(y.get(key, 0)))
        if gap > tolerance_ns:
            return f"{key} differs by {gap / S:.3f} s"
        result.largest_ns = max(result.largest_ns, gap)
    return None
