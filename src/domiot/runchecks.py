"""The scenario's checks after ``domiot run`` (phase 1 review, suggestion 28).

``mqtt_message within W after part.action``: after each time the scenario did
part.action, the firmware must send an MQTT message within W of simulated time.
``ha_notification within W after part.action``: the run's Home Assistant must
create (or update) a persistent notification within W, on its simulated clock (M2b).
A window that the end of the run cuts short is not counted. Quantities such as the
battery voltage wait for the energy model (M3b). A failed check makes
``domiot run`` exit with code 1.
"""

from __future__ import annotations

import bisect
from collections.abc import Callable
from dataclasses import dataclass

from . import scenario as grammar

LATER = {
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
    ha_times: list[int] | None = None,
) -> list[CheckResult]:
    """applied: (time, 'part.action') of each scenario action the run played;
    mqtt_times: when each MQTT message left the firmware; later: the actions the
    run does not play yet ('weather.overcast'), with what they need; ha_times: when
    Home Assistant created each notification, None when the run had none."""
    results = []
    later = later or {}
    for text in checks:
        check = grammar.parse_check(text)
        text = " ".join(str(text).split())
        if isinstance(check, grammar.QuantityCheck):
            results.append(CheckResult(text, "later", LATER["quantity"]))
            continue
        ref = f"{check.after_part}.{check.after_action}"
        if ref in later:
            results.append(CheckResult(text, "later", f"{ref} is played with {later[ref]}"))
            continue
        if check.event == "mqtt_message" and not broker:
            results.append(CheckResult(text, "none", "not evaluated without a broker"))
            continue
        if check.event == "ha_notification" and ha_times is None:
            results.append(CheckResult(text, "none", "not evaluated without Home Assistant"))
            continue
        messages = sorted(mqtt_times if check.event == "mqtt_message" else ha_times or [])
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
