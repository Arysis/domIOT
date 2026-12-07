#!/usr/bin/env python3
"""domIOT: check the event log of `domiot run examples/boite-aux-lettres --days 1`.

This is the check of milestone M1 (ADR 0003), on the real firmware in DomIOT-qemu:
the wake-ups and the mail of the scenario at their simulated times.

Usage: check_run.py RUN_FOLDER
"""

import itertools
import json
import sys
from pathlib import Path

S = 10**9
MIN = 60 * S
H = 60 * MIN
DAY = 24 * H


def main() -> None:
    folder = Path(sys.argv[1])
    events = [
        json.loads(line) for line in (folder / "events.jsonl").read_text("utf-8").splitlines()
    ]
    lines = [(e["t_ns"], e["line"]) for e in events if e["kind"] == "firmware"]

    def first(text, after=0, within=None):
        for t, line in lines:
            if text in line and t >= after and (within is None or t <= after + within):
                return t
        where = f" between {after / H:.3f} h and {(after + within) / H:.3f} h" if within else ""
        raise AssertionError(f"no {text!r}{where}")

    assert events[0]["kind"] == "start" and events[-1]["kind"] == "end", "unfinished run"
    assert events[-1]["t_ns"] == DAY, events[-1]
    boot = first("wake=demarrage")
    assert boot < MIN, f"boot at {boot / S} s"
    first("discovery=ok")
    # The flap opens at 10:12: GPIO wake-up and the mail within a minute of it
    mail_at = 10 * H + 12 * MIN
    first("wake=gpio", mail_at, MIN)
    first("event=courrier", mail_at, MIN)
    # The door opens at 18:30: mail collected
    first("event=releve", 18 * H + 30 * MIN, MIN)
    # Every message carries the battery voltage, so the 6 h battery report counts from
    # the last message sent: never more than 6 h (and the wake-up) without news
    reports = [t for t, line in lines if "event=batterie" in line]
    assert reports, "no battery report"
    sleeps = [e for e in events if e["kind"] == "chip"]
    assert len(sleeps) >= 6, f"{len(sleeps)} deep sleeps"
    messages = [e for e in events if e["kind"] == "mqtt" and e["topic"].endswith("/etat")]
    assert any('"evenement":"courrier"' in m["payload"] for m in messages), messages
    assert any('"evenement":"releve"' in m["payload"] for m in messages), messages
    sent = [m["t_ns"] for m in messages] + [DAY]
    longest = max(b - a for a, b in itertools.pairwise(sent))
    assert longest <= 6 * H + MIN, f"{longest / H:.2f} h without a message"
    print(
        f"OK: boot, mail at 10:12, collection at 18:30, {len(reports)} battery reports, "
        f"{len(sleeps)} deep sleeps, {len(messages)} MQTT state messages, "
        f"at most {longest / H:.2f} h between two"
    )


if __name__ == "__main__":
    main()
