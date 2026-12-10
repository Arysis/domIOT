#!/usr/bin/env python3
"""The criterion of M4: a scripted client drives a run through the control API.

Starts `domiot run ... --api --paused --actions api --out OUT`, then plays the
scenario's part actions itself: for each, run_until its time, trigger it; then
resume to the end. `domiot compare-runs` with a run from the command line must
then find the same log.

    python3 tests/e2e/api_drive.py OUT -- examples/boite-aux-lettres --seed 1 ...
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from domiot import api


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("run_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    run_args = [a for a in args.run_args if a != "--"]
    cmd = ["domiot", "run", *run_args, "--api", "--paused", "--actions", "api"]
    cmd += ["--out", str(args.out)]
    log = (args.out.parent / f"{args.out.name}.txt").open("w", encoding="utf-8")
    proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
    file = args.out / api.FILE
    deadline = time.monotonic() + 600  # the firmware build, Home Assistant's start-up
    while not file.exists():
        if proc.poll() is not None:
            print(f"the run ended before its API opened ({proc.returncode})")
            return 1
        if time.monotonic() > deadline:
            proc.kill()
            print("no API after 10 minutes")
            return 1
        time.sleep(0.2)
    client = api.Client.from_file(file)
    hello = client.wait("hello")
    todo = hello["next_actions"]
    print(f"{hello['project']}, scenario {hello['scenario']}: {len(todo)} part actions to play")
    started = time.monotonic()
    for i, action in enumerate(todo):
        client.call("run_until", t=action["t_ns"])
        paused = client.wait("paused")
        if paused["t_ns"] != action["t_ns"]:
            print(f"paused at {paused['time']}, not at {action['time']}")
            return 1
        if i == 0:  # the command line sees the same run
            state = subprocess.run(
                ["domiot", "ctl", "state", "--run", str(args.out)],
                capture_output=True, text=True, check=True,
            ).stdout  # fmt: skip
            print(f"domiot ctl state at {json.loads(state)['time']}: ok")
        client.call("trigger", action=action["action"])
    client.call("resume")
    end = client.wait("end")
    code = proc.wait(timeout=120)
    print(f"played {len(todo)} actions, run ended with code {code} "
          f"in {time.monotonic() - started:.1f} s")  # fmt: skip
    return 0 if end.get("code") == 0 and code == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
