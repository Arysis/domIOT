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
``entity follows world.quantity within V UNIT``: each numeric state the entity takes
in Home Assistant is within V of the world's quantity at that time (M8).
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
    ha_values: dict[str, list[tuple[int, str]]] | None = None,
    world: Callable[[str, int], float] | None = None,
    output_times: dict[str, list[int]] | None = None,
    screens: dict[str, list[tuple[int, str]]] | None = None,
) -> list[CheckResult]:
    """applied: (time, 'part.action') of each scenario action the run played;
    mqtt_times: when each MQTT message left the firmware; later: the actions the
    run does not play yet ('weather.overcast'), with what they need; ha_times: when
    Home Assistant created each notification, None when the run had none;
    ha_state_times: when an ESPHome entity changed state in Home Assistant;
    ha_values: each entity's (time, state); world: the world's quantity at a time;
    output_times: when each part the firmware drives changed, None without any;
    screens: each terminal's (time, whole screen as text), for "display of ... shows"."""
    results = []
    later = later or {}
    for text in checks:
        check = grammar.parse_check(text)
        text = " ".join(str(text).split())
        if isinstance(check, grammar.QuantityCheck):
            results.append(_quantity(text, check, quantity, no_quantity, label))
            continue
        if isinstance(check, grammar.FollowCheck):
            results.append(_follows(text, check, ha_values, world, label))
            continue
        if isinstance(check, grammar.ShowsCheck):
            results.append(_shows(text, check, screens, applied, end_ns, later, label))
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
        if check.event == "output" and output_times is None:
            results.append(CheckResult(text, "none", "not evaluated without output parts"))
            continue
        outs = output_times or {}
        if check.of is not None:
            changed = outs.get(check.of, [])
        else:
            changed = [t for times_ in outs.values() for t in times_]
        states = ha_state_times
        if check.entity is not None:
            states = [t for t, _ in (ha_values or {}).get(check.entity, [])]
        times = {
            "mqtt_message": mqtt_times,
            "ha_notification": ha_times,
            "ha_state": states,
            "output": changed,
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


def _follows(
    text: str,
    check: grammar.FollowCheck,
    ha_values: dict[str, list[tuple[int, str]]] | None,
    world: Callable[[str, int], float] | None,
    label: Callable[[int], str],
) -> CheckResult:
    if ha_values is None or world is None:
        return CheckResult(text, "none", "not evaluated without Home Assistant")
    unit = {"temperature": "degC", "humidity": "%", "pressure": "Pa", "light": "lx"}[check.quantity]
    # The entity's unit is the check's: hPa in the check reads the states in hPa
    scale = float(units.parse(f"1 {check.unit}").to(unit))
    within = check.within * scale
    passed, bad, worst, first_bad = 0, 0, 0.0, None
    for t, state in ha_values.get(check.entity, []):
        try:
            value = float(state) * scale
        except ValueError:
            continue  # unknown, unavailable
        gap = abs(value - world(check.quantity, t))
        worst = max(worst, gap)
        if gap <= within:
            passed += 1
            continue
        bad += 1
        if first_bad is None:
            first_bad = (t, gap)
    total = passed + bad
    if total == 0:
        return CheckResult(text, "none", f"{check.entity} took no number in this run")
    shown = f"{worst / scale:.3g} {check.unit}"
    if first_bad is not None:
        t, gap = first_bad
        detail = (
            f"{passed} of {total}, off by {gap / scale:.3g} {check.unit} at {label(t)}, "
            f"at most {shown}"
        )
        return CheckResult(text, "failed", detail, passed, total)
    return CheckResult(text, "ok", f"{total} values, at most {shown} off", passed, total)


def _shows(
    text: str,
    check: grammar.ShowsCheck,
    screens: dict[str, list[tuple[int, str]]] | None,
    applied: list[tuple[int, str]],
    end_ns: int,
    later: dict[str, str],
    label: Callable[[int], str],
) -> CheckResult:
    if screens is None or check.part not in screens:
        return CheckResult(text, "none", f"{check.part} is not a screen the run follows")
    shown = screens[check.part]
    if check.within_ns is None:
        if shown and check.text in shown[-1][1]:
            return CheckResult(text, "ok", f"at {label(shown[-1][0])}")
        return CheckResult(text, "failed", "not on the screen at the end")
    ref = f"{check.after_part}.{check.after_action}"
    if ref in later:
        return CheckResult(text, "later", f"{ref} is played with {later[ref]}")
    times = [t for t, _ in shown]
    passed, missed, cut = 0, [], 0
    for t, done in applied:
        if done != ref:
            continue
        # The screen as it was at t, then each screen up to the end of the window
        i = max(bisect.bisect_right(times, t) - 1, 0)
        j = bisect.bisect_right(times, t + check.within_ns)
        if any(check.text in screen for _, screen in shown[i:j]):
            passed += 1
        elif t + check.within_ns > end_ns:
            cut += 1
        else:
            missed.append(t)
    total = passed + len(missed)
    if total == 0:
        why = "the run ended within the window" if cut else f"no {ref} in this run"
        return CheckResult(text, "none", why)
    if missed:
        detail = f"{passed} of {total}, the first miss at {label(missed[0])}"
        return CheckResult(text, "failed", detail, passed, total)
    return CheckResult(text, "ok", f"{passed} of {total}", passed, total)


def _holds(value: float, op: str, limit: float) -> bool:
    return {
        ">": value > limit, ">=": value >= limit, "<": value < limit,
        "<=": value <= limit, "==": value == limit, "!=": value != limit,
    }.get(op, False)  # fmt: skip
