"""domiot compare-runs: when two runs of the same scenario are the same."""

from __future__ import annotations

import copy
from typing import Any

from domiot.runcompare import S, compare

H = 3600 * S


def _run(shift_ns: int = 0) -> list[dict[str, Any]]:
    return [
        {"t_ns": 0, "kind": "start", "project": "p", "scenario": "s", "duration_ns": 24 * H},
        {"t_ns": 2 * S + shift_ns, "kind": "firmware", "line": "[domiot] wake=demarrage"},
        {"t_ns": 2 * S + shift_ns, "kind": "mqtt", "topic": "t", "payload": "1", "retain": True},
        {
            "t_ns": 3 * S + shift_ns,
            "kind": "chip",
            "state": "deep-sleep",
            "wake_deadline_ns": 6 * H + 3 * S + shift_ns,
            "wake_gpio_high": 40,
            "wake_gpio_low": 0,
        },
        {"t_ns": 10 * H, "kind": "scenario", "action": "a.open", "pin": 5, "level": 1},
        {"t_ns": 24 * H, "kind": "end", "real_seconds": 9.5},
    ]


def test_same_runs_within_the_tolerance() -> None:
    result = compare(_run(), _run(shift_ns=40 * 10**6))
    assert result.same, [str(d) for d in result.differences]
    assert result.events == 4 and result.largest_ns == 40 * 10**6


def test_a_late_event_or_another_line_differs() -> None:
    late = compare(_run(), _run(shift_ns=2 * S))
    assert not late.same
    assert "t_ns differs by 2.000 s" in str(late.differences[0])
    other = _run()
    other[1]["line"] = "[domiot] wake=gpio"
    result = compare(_run(), other)
    assert [(d.source, d.index, d.reason) for d in result.differences] == [
        ("firmware", 1, "not the same line")
    ]


def test_order_matters_within_a_source() -> None:
    first = _run()
    first.insert(2, {"t_ns": 2 * S, "kind": "firmware", "line": "[domiot] mqtt=ok"})
    second = copy.deepcopy(first)
    second[1], second[2] = second[2], second[1]
    assert not compare(first, second).same


def test_an_unfinished_run_or_another_scenario_is_not_the_same() -> None:
    assert "did not reach its end" in str(compare(_run(), _run()[:-1]).differences[0])
    other = _run()
    other[0]["scenario"] = "x"
    assert "not the same scenario" in str(compare(_run(), other).differences[0])
