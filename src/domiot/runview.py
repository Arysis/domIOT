"""What ``domiot run`` prints while it runs (phase 1 review, suggestion 31).

By default, one line per awake period: what woke the chip (power-on, the timer, a
pin and the scenario action that moved it), how long it stayed awake, what it did
(scenario actions, MQTT messages) and how it went back to sleep. A scenario action
that does not wake the sleeping chip gets a line of its own. An awake period longer
than a minute of simulated time (a firmware that does not sleep) is shown as it
goes. ``--details`` prints every step instead, ``--serial`` every serial line too.
The event log (events.jsonl) always has everything.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable

from . import scenario as grammar
from .timeline import span

LONG_NS = grammar.MIN


def pins_text(mask: int) -> str:
    return "/".join(f"GPIO{i}" for i in range(32) if mask >> i & 1)


def mqtt_text(topics: Counter[str], most: int = 3) -> str:
    """'2 MQTT messages (bal/etat x2)'; past three topics, how many more."""
    count = sum(topics.values())
    if not count:
        return "no MQTT message"
    names = [t if n == 1 else f"{t} x{n}" for t, n in topics.items()]
    if len(names) > most:
        names = names[:most] + [f"{len(names) - most} more topics"]
    return f"{count} MQTT message{'s' if count > 1 else ''} ({', '.join(names)})"


class Periods:
    """The compact timeline: one line when each awake period ends."""

    def __init__(self, say: Callable[[str], None], label: Callable[[int], str]):
        self.say = say
        self.label = label
        self.awake = True
        self.t = 0
        self.cause = "power-on"
        self.trigger: list[str] = []
        self.items: list[tuple[int, str, str, str]] = []  # (t, kind, text, MQTT topic)
        self.streaming = False
        self.asleep_actions: list[tuple[int, str]] = []
        self.slept_at = -1
        # MQTT messages that came before the wake-up of their period: the broker runs
        # on a thread of its own, the wake-up comes through QMP
        self.early: list[tuple[int, str, str]] = []

    def _line(self, t: int, kind: str, text: str) -> None:
        self.say(f"{self.label(t)}  {kind:<8}  {text}")

    def _cause(self) -> str:
        return self.cause + (f" ({', '.join(self.trigger)})" if self.trigger else "")

    def _progress(self, t: int) -> None:
        if self.awake and not self.streaming and t - self.t > LONG_NS:
            self.streaming = True
            self._line(self.t, "wake", f"{self._cause()}, awake for more than {span(LONG_NS)}:")
            for when, kind, text, _ in self.items:
                self._line(when, kind, text)
            self.items = []

    def output(self, t: int, part: str, text: str | None) -> None:
        """A part the firmware drives changed (M9): a line of its own under its period."""
        line = f"{part} {text}"
        if not self.awake:
            self._line(t, "output", line)
            return
        self._progress(t)
        if self.streaming:
            self._line(t, "output", line)
        else:
            self.items.append((t, "output", line, ""))

    def firmware(self, t: int) -> None:
        self._progress(t)

    def scenario(self, t: int, text: str) -> None:
        if not self.awake:
            self.asleep_actions.append((t, text))
            return
        self._progress(t)
        if self.streaming:
            self._line(t, "scenario", text)
        else:
            self.items.append((t, "scenario", text, ""))

    def mqtt(self, t: int, topic: str, text: str) -> None:
        if not self.awake:
            if t > self.slept_at:  # sent after the last sleep: its wake-up is coming
                self.early.append((t, topic, text))
            else:  # from a period already printed
                self._line(t, "mqtt", text)
            return
        self._progress(t)
        if self.streaming:
            self._line(t, "mqtt", text)
        else:
            self.items.append((t, "mqtt", text, topic))

    def notification(self, t: int, text: str) -> None:
        """Home Assistant's notifications come when domiot moves its clock, after the
        line of their period: each on a line of its own."""
        if self.awake and not self.streaming:
            self.items.append((t, "ha", text, ""))
        else:
            self._line(t, "ha", text)

    def wake(self, t: int, cause: str) -> None:
        if self.awake:  # woken again without a pause at the sleep: end the period here
            self.sleep(t, "")
        for when, text in self.asleep_actions:
            if when < t:  # it did not wake the chip
                self._line(when, "scenario", text)
        self.trigger = [text for when, text in self.asleep_actions if when == t]
        self.asleep_actions = []
        self.awake, self.t, self.cause = True, t, cause
        self.items, self.streaming = [], False
        early, self.early = self.early, []
        for when, topic, text in early:
            if when >= t:
                self.items.append((when, "mqtt", text, topic))
            else:
                self._line(when, "mqtt", text)

    def sleep(self, t: int, how: str) -> None:
        """The chip falls asleep: the line of the period that ends."""
        if not self.awake:
            return
        self._progress(t)
        if self.streaming:
            self._line(t, "sleep", f"after {span(t - self.t)} awake" + (f"; {how}" if how else ""))
        else:
            actions = [text for _, kind, text, _ in self.items if kind == "scenario"]
            notes = [
                (when, kind, text) for when, kind, text, _ in self.items if kind in ("ha", "output")
            ]
            topics = Counter(topic for _, kind, _, topic in self.items if kind == "mqtt")
            text = f"{self._cause()}: awake {span(t - self.t)}"
            if actions:
                text += f", {', '.join(actions)}"
            text += f", {mqtt_text(topics)}" + (f"; {how}" if how else "")
            self._line(self.t, "wake", text)
            for when, kind, note in notes:
                self._line(when, kind, note)
        self.awake, self.slept_at = False, t
        self.items = []

    def end(self, t: int) -> None:
        if self.awake:
            self.sleep(t, "still awake at the end")
        for when, kind, text in sorted(
            [(w, "scenario", x) for w, x in self.asleep_actions]
            + [(w, "mqtt", x) for w, _, x in self.early]
        ):
            self._line(when, kind, text)
        self.asleep_actions, self.early = [], []
