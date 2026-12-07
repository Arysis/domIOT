"""``domiot run``: play a scenario on the real firmware, on one virtual clock.

Milestone M1 (ADR 0003): no Docker services yet. The orchestrator

1. checks the project like ``domiot check`` and expands the scenario into
   dated actions;
2. builds the firmware (PlatformIO) into one flash image, starts QEMU paused
   and a small MQTT broker in place of Mosquitto;
3. arms the time gate at the next action, resumes, and on each pause either
   applies the action (a pin changes) or notes the chip falling asleep, then
   resumes: deep sleeps are skipped, never the scenario's actions;
4. writes every step to an event log (``events.jsonl``) and the whole serial
   output (``serial.log``), and prints a readable timeline.
"""

from __future__ import annotations

import json
import queue
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import IO, Any

from . import broker as mqtt
from . import catalogue, emulator
from . import scenario as grammar
from .project import check_project
from .timeline import PIN_ACTIONS, Action, day_clock, expand, span, start_of, wall_clock

DOMIOT_PREFIX = "[domiot]"


@dataclass
class Options:
    project: Path
    scenario: str | None = None
    days: float | None = None
    qemu: str | None = None
    flash: Path | None = None
    env: str | None = None
    build: bool = True
    out: Path | None = None
    seed: int | None = None
    serial: bool = False
    broker: bool = True
    qemu_args: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PinAction:
    action: Action
    pin: int
    level: bool


class RunError(Exception):
    pass


def _gpio(pin: str) -> int:
    return int(pin.removeprefix("GPIO"))


def plan(project: dict, actions: list[Action]) -> tuple[list[PinAction], list[Action]]:
    """Split the actions into pin changes and those that wait for a later milestone."""
    parts = {p["id"]: p for p in project.get("parts") or []}
    on_pins, later = [], []
    for action in actions:
        part = parts.get(action.target)
        levels = PIN_ACTIONS.get(part["type"], {}) if part else {}
        if part is None or action.action not in levels or "pin" not in part:
            later.append(action)
            continue
        active_high = part.get("pull", "down") == "down"
        if part.get("normally") == "closed":
            active_high = not active_high
        level = levels[action.action] == active_high
        on_pins.append(PinAction(action, _gpio(part["pin"]), level))
    return on_pins, later


def rest_levels(project: dict) -> dict[int, bool]:
    """Level of each input driven by the scenario before anything happens."""
    levels = {}
    for part in project.get("parts") or []:
        if part.get("type") in PIN_ACTIONS and "pin" in part:
            at_rest_high = part.get("pull", "down") == "up"
            if part.get("normally") == "closed":
                at_rest_high = not at_rest_high
            levels[_gpio(part["pin"])] = at_rest_high
    return levels


def _pins(mask: int) -> str:
    return "/".join(f"GPIO{i}" for i in range(32) if mask >> i & 1)


def _short(text: str, width: int = 110) -> str:
    return text if len(text) <= width else text[: width - 3] + "..."


class Log:
    """The timeline: on the console, in events.jsonl and in serial.log."""

    def __init__(self, folder: Path, start: datetime | None, out: IO[str]):
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = folder
        self.start = start
        self.out = out
        self.events = (folder / "events.jsonl").open("w", encoding="utf-8")
        self.serial = (folder / "serial.log").open("w", encoding="utf-8")
        self.counts: Counter[str] = Counter()

    def say(self, text: str = "") -> None:
        print(text, file=self.out, flush=True)

    def event(self, t_ns: int, kind: str, text: str | None, show: bool = True, **data: Any) -> None:
        record = {"t_ns": t_ns, "time": day_clock(t_ns, self.start)}
        if (wall := wall_clock(t_ns, self.start)) is not None:
            record["wall"] = wall
        record.update(kind=kind, **data)
        self.events.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.counts[kind] += 1
        if show and text is not None:
            self.say(f"{day_clock(t_ns, self.start)}  {kind:<8}  {text}")

    def serial_line(self, t_ns: int, line: str) -> None:
        self.serial.write(f"{day_clock(t_ns, self.start)} | {line}\n")

    def close(self) -> None:
        self.events.close()
        self.serial.close()


def _pick_scenario(scenarios: dict[str, dict], name: str | None) -> tuple[str, dict]:
    if not scenarios:
        raise RunError("the project has no scenario (scenarios/*.yaml)")
    if name is None:
        name = min(scenarios)
    if name not in scenarios:
        raise RunError(f"no scenario {name!r}; the project has: {', '.join(sorted(scenarios))}")
    return name, scenarios[name]


def _firmware(opts: Options, project: dict, folder: Path, log: Log) -> tuple[Path, str]:
    """The flash image to boot and a description for the header."""
    if opts.flash is not None:
        if not opts.flash.is_file():
            raise emulator.SetupError(f"flash image not found: {opts.flash}")
        return opts.flash, str(opts.flash)
    firmware = folder / str((project.get("firmware") or {}).get("platformio", "firmware"))
    env = opts.env or emulator.default_env(firmware)
    build = emulator.build_firmware(firmware, env, opts.build, log.say)
    image = log.folder / "flash.bin"
    emulator.merge_flash(build, image, emulator.find_boot_app0())
    return image, f"{build} (PlatformIO environment {env})"


def run(opts: Options, out: IO[str] = sys.stdout) -> int:
    folder = opts.project
    checked = check_project(folder)
    if checked.errors:
        for issue in checked.errors:
            print(issue, file=sys.stderr)
        print("The project has errors: fix them first (domiot check).", file=sys.stderr)
        return 1
    project = checked.project or {}
    board = catalogue.boards().get(str(project.get("board")))
    if board is not None and not board.emulated:
        print(
            f"{board.name} is not emulated yet: domiot run needs an ESP32-C3 board.",
            file=sys.stderr,
        )
        return 1
    try:
        name, scenario = _pick_scenario(checked.scenarios, opts.scenario)
    except RunError as exc:
        print(exc, file=sys.stderr)
        return 1
    duration = grammar.parse_duration(scenario["duration"])
    if opts.days is not None:
        duration = round(opts.days * grammar.DAY)
    start = start_of(scenario)
    on_pins, later = plan(project, expand(scenario, duration))

    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    log = Log(opts.out or folder / ".domiot" / "runs" / f"{name}-{stamp}", start, out)
    try:
        return _run(
            opts, project, name, duration, on_pins, later, len(scenario.get("checks") or []), log
        )
    except emulator.SetupError as exc:
        print(f"Cannot start: {exc}", file=sys.stderr)
        return 1
    finally:
        log.close()


def _run(
    opts: Options,
    project: dict,
    name: str,
    duration: int,
    on_pins: list[PinAction],
    later: list[Action],
    scenario_checks: int,
    log: Log,
) -> int:
    folder = opts.project
    qemu = emulator.find_qemu(opts.qemu)
    flash, firmware_text = _firmware(opts, project, folder, log)
    efuse = log.folder / "esp32c3.efuse"
    emulator.make_efuse(efuse)

    inbox: queue.Queue = queue.Queue()
    broker = None
    if opts.broker:
        broker = mqtt.Broker(lambda message: inbox.put(("mqtt", message)))
        try:
            broker.start(1883)
            broker_text = "built-in broker on 127.0.0.1:1883 (Mosquitto comes with M2)"
        except OSError:
            broker = None
            broker_text = (
                "port 1883 is taken: the firmware talks to the broker already running "
                "there, its messages are not in this log"
            )
    else:
        broker_text = "none (--no-broker): the firmware's MQTT connections fail"

    days = duration / grammar.DAY
    start_text = f" from {start.isoformat(sep=' ')}" if (start := log.start) else ""
    log.say(f"domIOT run: {project.get('name')}, scenario {name}, {days:g} day(s){start_text}")
    log.say(f"  emulator  {qemu}")
    log.say(f"  firmware  {firmware_text}")
    log.say(f"  MQTT      {broker_text}")
    log.say(f"  scenario  {len(on_pins)} pin changes")
    if later:
        refs = sorted({a.ref for a in later})
        log.say(f"            not simulated before the energy model (M3): {', '.join(refs)}")
    log.say(f"  log       {log.folder}")
    log.say()

    qmp_port = emulator.free_port()
    cmd = emulator.qemu_command(qemu, flash, efuse, qmp_port, opts.seed, opts.qemu_args)
    (log.folder / "qemu-command.txt").write_text(" ".join(cmd) + "\n", encoding="utf-8")
    machine = emulator.Machine(cmd, inbox, qmp_port)
    started = time.monotonic()
    tail: list[str] = []
    state = {"now": 0}
    wakes: Counter[str] = Counter()
    log.event(
        0,
        "start",
        None,
        show=False,
        project=project.get("name"),
        scenario=name,
        duration_ns=duration,
    )

    def handle(item: tuple[str, Any], now: int | None = None) -> None:
        kind, value = item
        if kind == "serial":
            t = machine.clock() if now is None else now
            state["now"] = max(state["now"], t)
            log.serial_line(t, value)
            tail.append(value)
            del tail[:-30]
            domiot = value.startswith(DOMIOT_PREFIX)
            if domiot and " wake=" in f" {value}":
                wakes[value.split("wake=", 1)[1].split()[0]] += 1
            if domiot or opts.serial:
                text = value[len(DOMIOT_PREFIX) :].strip() if domiot else value
                log.event(t, "firmware", text, line=value)
        elif kind == "mqtt":
            t = machine.clock() if now is None else now
            payload = value.payload.decode("utf-8", "replace")
            retained = " (retained)" if value.retain else ""
            log.event(
                t,
                "mqtt",
                _short(f"{value.topic}{retained} {payload}"),
                topic=value.topic,
                payload=payload,
                retain=value.retain,
            )

    def drain(now: int) -> None:
        """Serial lines still in the pipe when the machine pauses belong to now."""
        quiet_until = time.monotonic() + 0.1
        while time.monotonic() < quiet_until:
            try:
                item = inbox.get(timeout=0.02)
            except queue.Empty:
                continue
            if item[0] in ("serial", "mqtt"):
                handle(item, now)
                quiet_until = time.monotonic() + 0.1
            else:
                inbox.put(item)  # an exit: seen by the main loop
                return

    pending = list(on_pins)
    try:
        for pin, level in rest_levels(project).items():
            machine.set_pin(pin, level)
        fired = machine.gate_fired()

        def arm(now: int) -> None:
            target = min([p.action.t_ns for p in pending] + [duration])
            if target > now:
                machine.gate(target)

        arm(0)
        machine.resume()
        while True:
            try:
                item = inbox.get(timeout=1)
            except queue.Empty:
                continue
            kind, value = item
            if kind == "exit":
                log.say(f"The emulator stopped (exit code {value}). Its last lines:")
                for line in tail[-15:]:
                    log.say(f"  | {line}")
                return 1
            if kind != "qmp":
                handle(item)
                continue
            if value.get("event") != "STOP":
                continue
            now = machine.clock()
            drain(now)
            if machine.gate_fired() != fired:  # the gate: an action, or the end
                fired = machine.gate_fired()
                while pending and pending[0].action.t_ns <= now:
                    p = pending.pop(0)
                    machine.set_pin(p.pin, p.level)
                    log.event(
                        now,
                        "scenario",
                        f"{p.action.ref} (GPIO{p.pin} {'high' if p.level else 'low'})",
                        action=p.action.ref,
                        pin=p.pin,
                        level=int(p.level),
                    )
                if now >= duration:
                    break
            else:  # pause-on-sleep: the chip is falling asleep
                sleep_state = machine.rtc("sleep-state")
                deadline = machine.rtc("wake-deadline-ns")
                high, low = machine.rtc("wake-gpio-high"), machine.rtc("wake-gpio-low")
                ways = []
                if deadline >= 0:
                    ways.append(f"in {span(deadline - now)} ({day_clock(deadline, log.start)})")
                if high:
                    ways.append(f"when {_pins(high)} goes high")
                if low:
                    ways.append(f"when {_pins(low)} goes low")
                log.event(
                    now,
                    "chip",
                    f"{sleep_state}, wakes {' or '.join(ways) or 'never'}",
                    state=sleep_state,
                    wake_deadline_ns=deadline,
                    wake_gpio_high=high,
                    wake_gpio_low=low,
                )
            arm(now)
            machine.resume()
    except KeyboardInterrupt:
        log.say(f"Interrupted at {day_clock(state['now'], log.start)}.")
        return 130
    finally:
        machine.close()
        if broker is not None:
            broker.close()

    elapsed = time.monotonic() - started
    log.event(duration, "end", None, show=False, real_seconds=round(elapsed, 1))
    log.say()
    log.say(
        f"Done: {days:g} day(s) simulated in {_minutes(elapsed)} "
        f"(x{duration / grammar.S / max(elapsed, 0.001):,.0f} faster than real time)."
    )
    log.say(f"  deep sleeps        {log.counts['chip']}")
    if wakes:
        log.say(
            f"  wake-ups           {sum(wakes.values())} "
            f"({', '.join(f'{k} {v}' for k, v in sorted(wakes.items()))})"
        )
    log.say(f"  scenario actions   {log.counts['scenario']}")
    log.say(f"  MQTT messages      {log.counts['mqtt']}")
    if scenario_checks:
        log.say(
            "  The scenario's checks are not evaluated yet: they need Home Assistant (M2) "
            "and the energy model (M3)."
        )
    log.say(f"Event log: {log.folder / 'events.jsonl'}")
    return 0


def _minutes(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.0f} s"
    return f"{int(seconds // 60)} min {int(seconds % 60):02d} s"
