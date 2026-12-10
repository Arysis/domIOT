#!/usr/bin/env python3
"""domIOT: check the event log of `domiot run examples/boite-aux-lettres`.

The check of milestone M1 (ADR 0003), on the real firmware in DomIOT-qemu: every day
of the run, the wake-ups and the mail of the scenario at their simulated times, the
wake-ups as the emulator saw them (DOMIOT_WAKE: the flap's pin at the exact time it
opened), the scenario's MQTT checks passed; and, with --max-seconds, how long it took
in real time (the MVP promises 7 simulated days in under 5 minutes).

M2a adds: the firmware set its clock by NTP at boot, and got the simulated date (the
scenario's start plus the virtual time of its request) from domiot's NTP server.

M2b adds, with --home-assistant: the run's Home Assistant notified "new mail" within
30 s of simulated time after the flap opened, every day, and nothing else.

M3b adds, with --energy: the battery curve (energy.csv, hour by hour), the
battery check of the scenario passed, and the voltage the firmware read through the
bridge's ADC (batterie_v in its messages) within --battery-tolerance of the model's.

Usage: check_run.py RUN_FOLDER [--max-seconds N] [--home-assistant] [--energy]
"""

import argparse
import bisect
import csv
import itertools
import json
from datetime import datetime
from pathlib import Path

S = 10**9
MIN = 60 * S
H = 60 * MIN
DAY = 24 * H


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--max-seconds", type=float, help="fail when the run took longer")
    parser.add_argument(
        "--home-assistant", action="store_true", help="the run had Home Assistant (M2b)"
    )
    parser.add_argument("--energy", action="store_true", help="the energy model ran (M3b)")
    parser.add_argument(
        "--battery-tolerance", type=float, default=0.1, metavar="V",
        help="largest difference between the firmware's battery reading and the model",
    )  # fmt: skip
    args = parser.parse_args()
    events = [
        json.loads(line) for line in (args.folder / "events.jsonl").read_text("utf-8").splitlines()
    ]
    lines = [(e["t_ns"], e["line"]) for e in events if e["kind"] == "firmware"]

    def first(text, after=0, within=None):
        for t, line in lines:
            if text in line and t >= after and (within is None or t <= after + within):
                return t
        where = f" between {after / H:.3f} h and {(after + within) / H:.3f} h" if within else ""
        raise AssertionError(f"no {text!r}{where}")

    assert events[0]["kind"] == "start" and events[-1]["kind"] == "end", "unfinished run"
    duration = events[0]["duration_ns"]
    assert events[-1]["t_ns"] == duration, events[-1]
    days = duration // DAY
    assert days >= 1, "run at least one day"
    boot = first("wake=demarrage")
    assert boot < MIN, f"boot at {boot / S} s"
    first("discovery=ok")
    # NTP: the date the firmware printed is the simulated date of its request
    answers = [e for e in events if e["kind"] == "ntp"]
    assert answers, "no NTP request reached domiot"
    ntp_line = next((line for t, line in lines if "ntp=" in line), None)
    assert ntp_line and "ntp=echec" not in ntp_line, f"the firmware has no time: {ntp_line}"
    got = datetime.fromisoformat(ntp_line.split("ntp=", 1)[1])
    expected = datetime.fromisoformat(answers[0]["wall"])  # the simulated date then
    assert abs((got - expected).total_seconds()) <= 2, f"NTP gave {got}, expected {expected}"
    wakes = {(e["t_ns"], e["cause"], e["pins"]) for e in events if e["kind"] == "wake"}
    assert wakes, "no wake event (DOMIOT_WAKE)"
    for day in range(days):
        midnight = day * DAY
        # The flap opens at 10:12: GPIO wake-up and the mail within a minute of it
        mail_at = midnight + 10 * H + 12 * MIN
        first("wake=gpio", mail_at, MIN)
        first("event=courrier", mail_at, MIN)
        assert (mail_at, "gpio", 1 << 5) in wakes, f"no GPIO5 wake-up at {mail_at / H:.3f} h"
        # The door opens at 18:30: mail collected
        door_at = midnight + 18 * H + 30 * MIN
        first("event=releve", door_at, MIN)
        assert (door_at, "gpio", 1 << 3) in wakes, f"no GPIO3 wake-up at {door_at / H:.3f} h"
    notes = [e for e in events if e["kind"] == "ha"]
    if args.home_assistant:
        assert notes, "no notification from Home Assistant"
        others = [n for n in notes if n["notification_id"] != "domiot_nouveau_courrier"]
        assert not others, f"other notifications: {others}"
        for day in range(days):
            mail_at = day * DAY + 10 * H + 12 * MIN
            assert any(mail_at <= n["t_ns"] <= mail_at + 30 * S for n in notes), (
                f"no 'new mail' notification within 30 s of {mail_at / H:.3f} h"
            )
    timer = sum(1 for _, cause, _ in wakes if cause == "timer")
    assert timer >= 3 * days, f"{timer} timer wake-ups in {days} day(s)"
    checks = {e["check"]: e["status"] for e in events if e["kind"] == "check"}
    for check, status in checks.items():
        if check.startswith("mqtt_message") or (
            args.home_assistant and check.startswith("ha_notification")
        ):
            assert status == "ok", f"{check}: {status}"
    # Every message carries the battery voltage, so the 6 h battery report counts from
    # the last message sent: never more than 6 h (and the wake-up) without news
    reports = [t for t, line in lines if "event=batterie" in line]
    assert reports, "no battery report"
    sleeps = [e for e in events if e["kind"] == "chip"]
    assert len(sleeps) >= 6 * days, f"{len(sleeps)} deep sleeps"
    messages = [e for e in events if e["kind"] == "mqtt" and e["topic"].endswith("/etat")]
    for kind in ("courrier", "releve"):
        count = sum(f'"evenement":"{kind}"' in m["payload"] for m in messages)
        assert count >= days, f"{count} {kind} messages in {days} day(s)"
    sent = [m["t_ns"] for m in messages] + [duration]
    longest = max(b - a for a, b in itertools.pairwise(sent))
    assert longest <= 6 * H + MIN, f"{longest / H:.2f} h without a message"
    energy_text = ""
    if args.energy:
        energy_text = check_energy(args, events, messages, duration) + "; "
    real = events[-1]["real_seconds"]
    print(
        f"OK: {days} day(s): boot, mail at 10:12 and collection at 18:30 every day, "
        f"{len(wakes)} wake-ups ({timer} timer), "
        f"clock set by NTP ({ntp_line.split('ntp=', 1)[1]}), "
        f"{len(reports)} battery reports, {len(sleeps)} deep sleeps, {len(messages)} MQTT "
        f"state messages, at most {longest / H:.2f} h between two; "
        + (f"{len(notes)} Home Assistant notifications; " if args.home_assistant else "")
        + energy_text
        + f"{real:.1f} s of real time ({real / days:.1f} s per simulated day)"
    )
    if args.max_seconds is not None:
        assert real <= args.max_seconds, (
            f"{days} day(s) took {real:.1f} s, more than the {args.max_seconds:g} s allowed"
        )


def check_energy(args, events, messages, duration) -> str:
    """The battery curve, its check, and what the firmware read on its ADC."""
    summary = next((e for e in events if e["kind"] == "energy"), None)
    assert summary is not None, "no energy event: the energy model did not run"
    with (args.folder / "energy.csv").open(encoding="utf-8") as f:
        curve = list(csv.DictReader(f))
    assert len(curve) >= duration // H + 1, f"{len(curve)} points for {duration / H:g} h"
    checks = {e["check"]: e for e in events if e["kind"] == "check"}
    battery = [c for name, c in checks.items() if name.startswith("batterie.")]
    assert battery and all(c["status"] == "ok" for c in battery), battery
    times = [int(r["t_ns"]) for r in curve]
    worst = 0.0
    readings = 0
    for m in messages:
        payload = json.loads(m["payload"])
        if "batterie_v" not in payload:
            continue
        i = max(0, bisect.bisect_right(times, m["t_ns"]) - 1)
        model = float(curve[i]["voltage_v"])
        worst = max(worst, abs(payload["batterie_v"] - model))
        readings += 1
    assert readings, "no battery reading in the firmware's messages"
    print(
        f"   battery read by the firmware: within {worst:.3f} V of the model ({readings} messages)"
    )
    assert worst <= args.battery_tolerance, (
        f"the firmware read the battery {worst:.3f} V away from the model"
    )
    return (
        f"battery {summary['soc_start']:.1f} % -> {summary['soc_end']:.1f} %, lowest "
        f"{summary['min_voltage']:.3f} V, read by the firmware within {worst:.3f} V"
    )


if __name__ == "__main__":
    main()
