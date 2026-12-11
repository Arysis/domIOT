"""The scenario's checks after ``domiot run`` (phase 1 review, suggestion 28).

``mqtt_message within W after part.action``: after each time the scenario did
part.action, the firmware must send an MQTT message within W of simulated time.
``ha_state within W after part.action``: an entity of an ESPHome device must change
state in the run's Home Assistant within W (M7).
``ha_notification within W after part.action``: the run's Home Assistant must
create (or update) a persistent notification within W, on its simulated clock (M2b).
A window that the end of the run cuts short is not counted.
``part.quantity OP VALUE UNIT always|at end``: a quantity of the energy model (M3b),
such as ``batterie.voltage > 3.3 V always``, over the whole run or at its end. A
failed check makes ``domiot run`` exit with code 1.
"""

from __future__ import annotations

import bisect
from collections.abc import Callable
from dataclasses import dataclass

from . import scenario as grammar
from . import units

# The unit each quantity of the energy model is given in
QUANTITY_UNITS = {"voltage": "V", "soc": "%", "current": "mA"}
Series = list[tuple[int, float]]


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
    quantity: Callable[[str, str], Series | None] | None = None,
    no_quantity: str | None = None,
    ha_state_times: list[int] | None = None,
) -> list[CheckResult]:
    """applied: (time, 'part.action') of each scenario action the run played;
    mqtt_times: when each MQTT message left the firmware; later: the actions the
    run does not play yet ('weather.overcast'), with what they need; ha_times: when
    Home Assistant created each notification, None when the run had none;
    ha_state_times: when an ESPHome entity changed state in Home Assistant."""
    results = []
    later = later or {}
    for text in checks:
        check = grammar.parse_check(text)
        text = " ".join(str(text).split())
        if isinstance(check, grammar.QuantityCheck):
            results.append(_quantity(text, check, quantity, no_quantity, label))
            continue
        ref = f"{check.after_part}.{check.after_action}"
        if ref in later:
            results.append(CheckResult(text, "later", f"{ref} is played with {later[ref]}"))
            continue
        if check.event == "mqtt_message" and not broker:
            results.append(CheckResult(text, "none", "not evaluated without a broker"))
            continue
        if check.event.startswith("ha_") and ha_times is None:
            results.append(CheckResult(text, "none", "not evaluated without Home Assistant"))
            continue
        times = {
            "mqtt_message": mqtt_times,
            "ha_notification": ha_times,
            "ha_state": ha_state_times,
        }
        messages = sorted(times[check.event] or [])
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


def _quantity(
    text: str,
    check: grammar.QuantityCheck,
    quantity: Callable[[str, str], Series | None] | None,
    no_quantity: str | None,
    label: Callable[[int], str],
) -> CheckResult:
    if quantity is None:
        why = no_quantity or "the project has no battery to follow"
        return CheckResult(text, "none", f"not evaluated: {why}")
    series = quantity(check.part, check.quantity)
    unit = QUANTITY_UNITS.get(check.quantity)
    if not series or unit is None:
        return CheckResult(text, "none", f"the energy model has no {check.part}.{check.quantity}")
    limit = check.value
    if check.unit:
        limit = float(units.parse(f"{check.value:g} {check.unit}").to(unit))
    if check.when == "at":
        return CheckResult(text, "none", "'at' is not evaluated yet: use always or at end")
    points = series[-1:] if check.when == "end" else series
    bad = [(t, v) for t, v in points if not _holds(v, check.op, limit)]
    worst = min(v for _, v in points) if check.op in (">", ">=") else max(v for _, v in points)
    if bad:
        t, v = bad[0]
        return CheckResult(text, "failed", f"{v:.3f} {unit} at {label(t)}")
    what = "lowest" if check.op in (">", ">=") else "highest"
    detail = f"{what} {worst:.3f} {unit}" if check.when == "always" else f"{worst:.3f} {unit}"
    return CheckResult(text, "ok", detail)


def _holds(value: float, op: str, limit: float) -> bool:
    return {
        ">": value > limit, ">=": value >= limit, "<": value < limit,
        "<=": value <= limit, "==": value == limit, "!=": value != limit,
    }.get(op, False)  # fmt: skip
