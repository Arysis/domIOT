#!/usr/bin/env python3
"""Every C++ example of the guides (src/domiot/data/guides/), as a person would try it:
a new C++ project on a chip, the part added, its example inserted by the studio's
own code, built by PlatformIO and run in the emulator, then what the program prints and
what the emulated part shows are compared with the guide's test.

    python3 tools/run_guides.py OUT [--chip c3|s3|esp32|uno|nano|mega|pico|esp8266] [--only TYPE ...] [--shard 1/3] [--write-only]
        [-- arguments of domiot run, like --qemu PATH]

--write-only stops after writing and checking the projects (no PlatformIO, no emulator)."""

from __future__ import annotations

import argparse
import json
import math
import os
import queue
import re
import subprocess
import sys
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from domiot import catalogue, guides, newproject, yaml12
from domiot.starters import FreePins, bus_pins, wire
from domiot.yamltext import to_yaml

NAMES = Path(guides.__file__).parent / "data" / "ui" / "fr.json"
CRASH = re.compile(
    r"Guru Meditation|abort\(\)|assert failed|panic|Stack smashing|E \(\d+\) (?!esp_core)"
)
# On the ESP8266, which has few pins, the part is alone: the button and the LED of a new
# project would take the SPI bus. It is built only (ADR 0028)
ALONE = """\
#include <Arduino.h>

void setup() {
  Serial.begin(115200);
}

void loop() {
  delay(20);
}
"""
# The optional pins an example needs to show what its guide says
OPTIONAL = {
    "dc_motor": ["ena"],
    "rotary_encoder": ["sw"],
    "joystick": ["sw"],
    "dip_switch": ["sw1", "sw2", "sw3"],
    "led_bar": ["led1", "led2", "led3"],
    "relay_board": ["in2", "in3", "in4"],
    "cover_motor": ["top", "bottom"],
    "drv8833": ["bin1", "bin2"],
    "ld2410": ["out"],
    "keypad": ["c4"],
    "seven_segment": ["d1", "d2"],
}
BATTERY: dict[str, Any] = {
    "parts": [
        {"id": "batterie", "type": "li_ion_18650", "capacity": "3000 mAh"},
        {"id": "regulateur", "type": "ldo_ht7333"},
    ],
    "power": [
        {"from": "batterie", "to": "regulateur"},
        {"from": "regulateur", "to": "board.3v3"},
        {"from": "batterie", "to": "essai"},
    ],
}


class NoRoom(Exception):
    """The board has fewer free pins than the example needs."""


def switch(part: dict[str, Any], via: dict[str, Any]) -> dict[str, Any]:
    """The relay or MOSFET in front of the part (ADR 0023), on the GPIOs it had."""
    relay: dict[str, Any] = {"id": "commande", "type": via["type"]}
    if "outputs" not in via:
        relay["pin"] = part.pop("pin")
        part["through"] = "commande"
        return relay
    relay["pins"], part["through"] = {}, {}
    for role, output in via["outputs"].items():  # a board of relays: k1 is behind in1
        relay["pins"][f"in{output[1:]}"] = part["pins"].pop(role)
        part["through"][role] = f"commande.{output}"
    return relay


def _tone(path: Path) -> None:
    """Two seconds of 440 Hz at half the full scale."""
    path.parent.mkdir()
    samples = [round(16384 * math.sin(2 * math.pi * 440 * n / 16000)) for n in range(32000)]
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"".join(s.to_bytes(2, "little", signed=True) for s in samples))


def write(folder: Path, name: str, chip: str) -> Path:
    """The project of a type's example."""
    where = folder / name
    newproject.create(where, chip, name.replace("_", "-"), "arduino")
    project = yaml12.load((where / "domiot.yaml").read_text(encoding="utf-8"))
    free = FreePins(chip)
    if chip == "esp8266":
        pins = [*free.digital, *(p["pin"] for p in project["parts"])]
        spi = bus_pins("spi", chip).values()
        free.digital = iter(sorted(pins, key=lambda pin: pin in spi))  # those last
        project["parts"] = []
        (where / "firmware/src/main.cpp").write_text(ALONE, encoding="utf-8")
    try:
        return _write(where, name, chip, project, free)
    except StopIteration:
        raise NoRoom(name) from None


def _write(where: Path, name: str, chip: str, project: dict[str, Any], free: FreePins) -> Path:
    test = guides.guides()[name]["test"]
    part = wire("essai", name, chip, project, free)
    if name in OPTIONAL:
        part.setdefault("pins", {}).update(zip(OPTIONAL[name], free.digital, strict=False))
    behind = [switch(part, test["via"])] if test.get("via") else []
    part.update(test.get("part") or {})
    types = catalogue.part_types()
    others = [
        other if "through" in other else {**other, "pin": free.take(types[other["type"]].adc)}
        for other in test.get("with") or []
    ]
    project["parts"] += [*behind, part, *others]
    if test.get("battery"):
        project["parts"] += BATTERY["parts"]
        project["power"] = BATTERY["power"]
    if sound := test.get("sound"):
        part["sounds"] = {sound: f"sons/{sound}.wav"}
        _tone(where / part["sounds"][sound])
    (where / "domiot.yaml").write_text(to_yaml(project), encoding="utf-8")
    sketch, ini = where / "firmware/src/main.cpp", where / "firmware/platformio.ini"
    names = json.loads(NAMES.read_text(encoding="utf-8"))["parts"]
    texts = (sketch.read_text(encoding="utf-8"), ini.read_text(encoding="utf-8"))
    for one in (part, *(x for x in others if "through" not in x)):
        texts = guides.insert(one, project, *texts, names)
    for path, text in zip((sketch, ini), texts, strict=True):
        path.write_text(text, encoding="utf-8")
    scenario = {"format": 1, "duration": "40s", "start": "2027-01-11T08:00:00+01:00"}
    scenario["timezone"] = "Europe/Paris"
    scenario.update({k: test[k] for k in ("world", "events") if test.get(k)})
    (where / "scenarios").mkdir()
    (where / "scenarios" / "essai.yaml").write_text(to_yaml(scenario), encoding="utf-8")
    return where


def problems(name: str, out: Path) -> list[str]:
    """What the run did not show."""
    test = guides.guides()[name]["test"]
    serial = (out / "serial.log").read_text(encoding="utf-8", errors="replace")
    found = [f"not printed: {x!r}" for x in test.get("serial") or [] if not re.search(x, serial)]
    log = (out / "events.jsonl").read_text(encoding="utf-8").splitlines()
    events = [e for e in map(json.loads, log) if e.get("part") == "essai"]
    shown = [e["shows"] for e in events if e["kind"] == "output" and e.get("shows")]
    frames = [e for e in events if e["kind"] == "display"]
    shown += [" | ".join(x.rstrip() for x in e["lines"]) for e in frames if "lines" in e]
    for other, wanted in (test.get("also") or {}).items():
        texts = {e.get("shows") or "" for e in map(json.loads, log) if e.get("part") == other}
        if not any(re.search(wanted, x) for x in texts):
            found.append(f"{other} never showed {wanted!r}, but {sorted(texts)[:12]}")
    if "output" in test and not any(re.search(test["output"], x) for x in shown):
        found.append(f"the part never showed {test['output']!r}, but {sorted(set(shown))[:12]}")
    pictures = {e.get("bits") or e.get("png") for e in frames} - {None}
    if test.get("screen") and len(pictures) < 3:  # it counts the seconds
        found.append(f"the screen showed {len(pictures)} pictures")
    return found


def where_it_crashed(where: Path, panic: str) -> list[str]:
    """The functions of the code addresses in a crash's registers and stack."""
    tools = Path.home() / ".platformio/packages"
    elf = next(where.glob("firmware/.pio/build/*/firmware.elf"), None)
    cpu = "xtensa" if "Backtrace:" in panic else "riscv32"
    decoder = next(tools.glob(f"toolchain-{cpu}*/bin/{cpu}*-elf-addr2line"), None)
    addresses = list(dict.fromkeys(re.findall(r"0x4[02][0-9a-f]{6}", panic)))
    if "register dump" not in panic or decoder is None or elf is None or not addresses:
        return []
    done = subprocess.run(
        [decoder, "-pfiaC", "-e", elf, *addresses], check=False, capture_output=True, text=True
    )
    return [done.stdout or done.stderr]


def run(where: Path, extra: list[str], caches: queue.Queue[Path]) -> tuple[str, list[str], float]:
    """Builds and runs one example, with a cache that no other build is using."""
    cache = caches.get()
    try:
        return _run(where, extra, {**os.environ, "PLATFORMIO_BUILD_CACHE_DIR": str(cache)})
    finally:
        caches.put(cache)


def real_only(where: Path) -> bool:
    """A board that domIOT does not simulate: its programs are built, for the real one."""
    project = yaml12.load((where / "domiot.yaml").read_text(encoding="utf-8"))
    return catalogue.board_of(project).real_only


def _run(where: Path, extra: list[str], env: dict[str, str]) -> tuple[str, list[str], float]:
    name = where.name
    started = time.monotonic()

    def step(*command: str) -> str | None:
        done = subprocess.run(
            [sys.executable, "-m", "domiot", *command],
            check=False, capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=env,
        )  # fmt: skip
        with (where / "log.txt").open("a", encoding="utf-8") as log:
            log.write(done.stdout + done.stderr)
        if done.returncode:
            lines = (done.stdout + done.stderr).splitlines()
            errors = [x for x in lines if "error" in x.lower()][:12]
            return "\n".join([f"domiot {command[0]} failed", *errors, "...", *lines[-15:]])
        return None

    out = where / "run"
    failed = step("build", str(where))
    if real_only(where):
        return name, [failed] if failed else [], time.monotonic() - started
    failed = failed or step(
        "run", str(where), "--no-build", "--seed", "1", "--broker", "builtin",
        "--out", str(out), *extra,
    )  # fmt: skip
    found = [failed] if failed else []
    if (out / "serial.log").exists():
        missing = problems(name, out)
        if missing:
            log = (out / "serial.log").read_text(encoding="utf-8", errors="replace").splitlines()
            crash = next((i for i, x in enumerate(log) if CRASH.search(x)), len(log) - 15)
            missing.append("\n".join(log[max(0, crash) : crash + 15]))
            missing += where_it_crashed(where, "\n".join(log[max(0, crash) : crash + 45]))
        found += missing
    return name, found, time.monotonic() - started


def main() -> int:
    parser = argparse.ArgumentParser(description="Build and run every C++ example.")
    parser.add_argument("out", type=Path)
    parser.add_argument("--chip", choices=list(newproject.TEMPLATES), default="c3")
    parser.add_argument("--only", nargs="*", help="these part types only")
    parser.add_argument("--shard", default="1/1", help="2/3: the second third of them")
    parser.add_argument("--write-only", action="store_true")
    parser.add_argument("run_args", nargs="*", help="after --: for domiot run")
    args = parser.parse_args()
    shard, shards = map(int, args.shard.split("/"))
    board = catalogue.boards()[newproject.TEMPLATES[args.chip].board]
    names = [n for n in sorted(guides.guides()) if guides.runs_on(n, board.chip)]
    names = args.only or names[shard - 1 :: shards]
    places = []
    for name in names:
        try:
            places.append(write(args.out, name, args.chip))
        except NoRoom:
            print(f"left out: {name} needs more pins than this board has free")
    for where in places:
        subprocess.run([sys.executable, "-m", "domiot", "check", str(where)], check=True)
    if args.write_only:
        return 0
    # The framework is the same for all: compiled once, then taken from a cache. One for
    # each build at a time: SCons fails when two of them write its index together
    caches: queue.Queue[Path] = queue.LifoQueue()
    for number in range(2):
        caches.put((args.out / f".cache-{number}").resolve())
    bad = 0

    def tell(result: tuple[str, list[str], float]) -> int:
        name, found, seconds = result
        print(f"{'FAILED' if found else 'ok':6} {name} ({seconds:.0f} s)", flush=True)
        for text in found:
            print("       " + text.replace("\n", "\n       "), flush=True)
        return bool(found)

    bad += tell(run(places[0], args.run_args, caches))  # alone: it installs the tools
    with ThreadPoolExecutor(2) as pool:
        for result in pool.map(lambda p: run(p, args.run_args, caches), places[1:]):
            bad += tell(result)
    what = "are built for" if board.real_only else "do what their guide says on"
    print(f"{len(places) - bad} of {len(places)} examples {what} the {args.chip}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
