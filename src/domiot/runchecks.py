"""The scenario's checks after ``domiot run`` (phase 1 review, suggestion 28).

``mqtt_message within W after part.action`` is evaluated now, with the built-in
broker: after each time the scenario did part.action, the firmware must send an
MQTT message within W of simulated time. A window that the end of the run cuts
short is not counted. The other checks wait for their milestone:
``ha_notification`` for Home Assistant (M2b), quantities such as the battery voltage
for the energy model (M3b). A failed check makes ``domiot run`` exit with code 1.
"""

from __future__ import annotations

import bisect
from collections.abc import Callable
from dataclasses import dataclass

from . import scenario as grammar

LATER = {
    "ha_notification": "needs Home Assistant (M2b)",
    "quantity": "needs the energy model (M3b)",
}


@dataclass(frozen=True)
class CheckResult:
    text: str
    status: str  # "ok", "failed", "later" or "none"
    detail: str = ""
    passed: int = 0
    total: int = 0

    def line(self) -> str:
        tag = {"ok": "ok", "failed": "FAILED", "later": "later", "none": "none"}[self.status]
        return f"  {tag:<7} {self.text}" + (f": {self.detail}" if self.detail else "")


def evaluate(
    checks: list[str],
    applied: list[tuple[int, str]],
    mqtt_times: list[int],
    end_ns: int,
    broker: bool,
    label: Callable[[int], str],
    later: dict[str, str] | None = None,
) -> list[CheckResult]:
    """applied: (time, 'part.action') of each scenario action the run played;
    mqtt_times: when each MQTT message left the firmware; later: the actions the
    run does not play yet ('weather.overcast'), with what they need."""
    results = []
    messages = sorted(mqtt_times)
    later = later or {}
    for text in checks:
        check = grammar.parse_check(text)
        text = " ".join(str(text).split())
        if isinstance(check, grammar.QuantityCheck):
            results.append(CheckResult(text, "later", LATER["quantity"]))
            continue
        if check.event != "mqtt_message":
            results.append(CheckResult(text, "later", LATER[check.event]))
            continue
        ref = f"{check.after_part}.{check.after_action}"
        if ref in later:
            results.append(CheckResult(text, "later", f"{ref} is played with {later[ref]}"))
            continue
        if not broker:
            results.append(CheckResult(text, "none", "not evaluated without a broker"))
            continue
        passed, missed, cut = 0, [], 0
        for t, done in applied:
            if done != ref:
                continue
            i = bisect.bisect_left(messages, t)
            if i < len(messages) and messages[i] <= t + check.within_ns:
                passed += 1
            elif t + check.within_ns > end_ns:
                cut += 1  # the run ended before the window closed
            else:
                missed.append(t)
        total = passed + len(missed)
        if total == 0:
            why = "the run ended within the window" if cut else f"no {ref} in this run"
            results.append(CheckResult(text, "none", why))
        elif missed:
            detail = f"{passed} of {total}, the first miss at {label(missed[0])}"
            results.append(CheckResult(text, "failed", detail, passed, total))
        else:
            results.append(CheckResult(text, "ok", f"{passed} of {total}", passed, total))
    return results
