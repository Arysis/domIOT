"""What domiot run prints (suggestion 31) and how it judges the checks (suggestion 28)."""

from __future__ import annotations

from collections import Counter

from domiot.runchecks import evaluate
from domiot.runview import Periods, mqtt_text
from domiot.scenario import MIN, H, S


def _label(t: int) -> str:
    return f"t={t // S}s"


def _periods() -> tuple[Periods, list[str]]:
    lines: list[str] = []
    return Periods(lines.append, _label), lines


def test_one_line_per_awake_period() -> None:
    view, lines = _periods()
    view.mqtt(2 * S, "bal/etat", "bal/etat {}")
    view.sleep(3 * S, "deep-sleep, wakes in 6 h")
    view.scenario(10 * S, "trappe.close")  # asleep: did not wake the chip
    view.scenario(20 * S, "trappe.open")
    view.wake(20 * S, "GPIO5")
    view.scenario(21 * S, "porte.open")
    view.mqtt(22 * S, "bal/etat", "")
    view.mqtt(22 * S, "bal/etat", "")
    view.sleep(23 * S, "deep-sleep, wakes in 10 min")
    view.end(30 * S)
    assert lines == [
        (
            "t=0s  wake      power-on: awake 3.0 s, 1 MQTT message (bal/etat); "
            "deep-sleep, wakes in 6 h"
        ),
        "t=10s  scenario  trappe.close",
        (
            "t=20s  wake      GPIO5 (trappe.open): awake 3.0 s, porte.open, "
            "2 MQTT messages (bal/etat x2); deep-sleep, wakes in 10 min"
        ),
    ]


def test_a_message_may_come_before_its_wake_up() -> None:
    """The broker and QMP are two threads: the message of a period can be read
    before the event of the wake-up that started it."""
    view, lines = _periods()
    view.sleep(1 * S, "deep-sleep")
    view.mqtt(H + 2 * S, "bal/etat", "")  # its wake-up, at 1 h, is not read yet
    view.wake(H, "timer")
    view.sleep(H + 3 * S, "deep-sleep")
    assert (
        lines[1] == "t=3600s  wake      timer: awake 3.0 s, 1 MQTT message (bal/etat); deep-sleep"
    )
    assert len(lines) == 2


def test_a_long_awake_period_is_shown_as_it_goes() -> None:
    view, lines = _periods()
    view.mqtt(1 * S, "a", "a 1")
    view.firmware(2 * MIN)  # still awake after a minute: no sleep in this firmware?
    assert lines == ["t=0s  wake      power-on, awake for more than 1 min:", "t=1s  mqtt      a 1"]
    view.mqtt(3 * MIN, "a", "a 2")
    view.end(H)
    assert lines[2:] == [
        "t=180s  mqtt      a 2",
        "t=3600s  sleep     after 1 h awake; still awake at the end",
    ]


def test_topics_are_counted() -> None:
    assert mqtt_text(Counter()) == "no MQTT message"
    assert mqtt_text(Counter({"a": 1, "b": 2, "c": 1, "d": 1})) == (
        "5 MQTT messages (a, b x2, c, 1 more topics)"
    )


def test_mqtt_checks() -> None:
    checks = [
        "mqtt_message within 30s after trappe.open",
        "mqtt_message within 1s after trappe.open",
        "mqtt_message within 30s after porte.open",
        "mqtt_message within 30s after soleil.sunny",
        "ha_notification within 30s after trappe.open",
        "batterie.voltage > 3.3 V always",
    ]
    applied = [(10 * S, "trappe.open"), (100 * S, "trappe.open"), (190 * S, "trappe.open")]
    sent = [12 * S, 105 * S, 191 * S]  # the last one after the end, still within 30 s
    results = evaluate(checks, applied, sent, 195 * S, True, _label, {"soleil.sunny": "M3b"})
    assert [(r.status, r.detail) for r in results] == [
        ("ok", "3 of 3"),
        ("failed", "1 of 3, the first miss at t=10s"),
        ("none", "no porte.open in this run"),
        ("later", "soleil.sunny is played with M3b"),
        ("none", "not evaluated without Home Assistant"),
        ("none", "not evaluated: the project has no battery to follow"),
    ]
    assert results[1].line() == (
        "  FAILED  mqtt_message within 1s after trappe.open: 1 of 3, the first miss at t=10s"
    )
    # A window that the end of the run cuts short counts neither way
    cut = evaluate(checks[:1], [(190 * S, "trappe.open")], [], 195 * S, True, _label)
    assert (cut[0].status, cut[0].detail) == ("none", "the run ended within the window")
    unchecked = evaluate(checks[:1], applied, sent, 195 * S, False, _label)
    assert unchecked[0].status == "none" and "without a broker" in unchecked[0].detail


def test_ha_notification_checks() -> None:
    """M2b: Home Assistant's notifications, on its simulated clock, after the action."""
    checks = ["ha_notification within 30s after trappe.open"]
    applied = [(10 * S, "trappe.open"), (100 * S, "trappe.open")]
    ok = evaluate(checks, applied, [], 195 * S, True, _label, ha_times=[10 * S, 101 * S])
    assert (ok[0].status, ok[0].detail) == ("ok", "2 of 2")
    # MQTT messages do not count for it, nor a notification before the action
    late = evaluate(checks, applied, [11 * S], 195 * S, True, _label, ha_times=[9 * S, 131 * S])
    assert (late[0].status, late[0].detail) == ("failed", "0 of 2, the first miss at t=10s")


def test_home_assistant_notifications_in_the_view() -> None:
    lines: list[str] = []
    view = Periods(lines.append, _label)
    view.notification(1 * S, "notification A")  # while awake: after the period's line
    view.sleep(2 * S, "deep-sleep")
    view.notification(3 * S, "notification B")  # Home Assistant alone: a line now
    assert [line.split("  ")[1].strip() for line in lines] == ["wake", "ha", "ha"]
    assert lines[1].endswith("notification A") and lines[2].endswith("notification B")
