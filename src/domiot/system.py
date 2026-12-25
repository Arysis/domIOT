"""Several devices on one virtual clock (M17): ``domiot run`` on a folder whose
``system.yaml`` lists domIOT projects.

Each device is a project of its own (its board, firmware, parts and scenarios)
and runs on its own QEMU; the run plays the same scenario (by name) on each, with
one set of services: Mosquitto, Home Assistant (every ESPHome device dials it,
each with its own MAC) and NTP. The devices talk to each other through them.

The conductor keeps the machines together: each runs up to a common limit and
waits there; when all are there, Home Assistant moves to the next limit and they
go on. The limit is where the next device wants to stop on its own (an action, a
wake-up), at most SLICE_NS ahead while one of them is awake, so that what one
device sends reaches the others within that much simulated time.

    format: 1
    name: maison
    devices: [detecteur, eclairage]     # folders, each a domIOT project
    services:
      home_assistant: {config: home-assistant}
"""

from __future__ import annotations

import contextlib
import queue
import sys
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import IO, Any

import yaml

from . import emulator, services, yaml12
from . import scenario as grammar
from .project import check_project
from .timeline import Clock, expand

FILE = "system.yaml"
SLICE_NS = 1_000_000_000  # the most a device runs ahead of the others while awake


@dataclass
class Device:
    name: str
    folder: Path
    project: dict
    scenarios: dict[str, dict]


def is_system(folder: Path) -> bool:
    return (folder / FILE).is_file()


def load(folder: Path) -> tuple[dict, list[Device], list[str]]:
    """The system file, its devices (checked like domiot check) and the errors."""
    errors: list[str] = []
    try:
        data = yaml12.load((folder / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        return {}, [], [f"{FILE}: {exc}"]
    if not isinstance(data, dict) or data.get("format") != 1:
        return {}, [], [f"{FILE}: format: 1 and devices: [...] at the top"]
    names = data.get("devices")
    if not isinstance(names, list) or len(names) < 2:
        errors.append(f"{FILE}: devices: two or more project folders")
        names = names if isinstance(names, list) else []
    devices = []
    for name in names:
        sub = folder / str(name)
        if not (sub / "domiot.yaml").is_file():
            errors.append(f"{FILE}: device {name!r}: no {sub / 'domiot.yaml'}")
            continue
        checked = check_project(sub)
        errors += [f"{name}: {e}" for e in checked.errors]
        if checked.project is not None:
            devices.append(Device(str(name), sub, checked.project, checked.scenarios))
    errors += _other_refs(devices)
    if len({d.project.get("name") for d in devices}) < len(devices):
        errors.append(f"{FILE}: each device's project needs a name of its own")
    return data, devices, errors


def _other_refs(devices: list[Device]) -> list[str]:
    """Checks "after <device>/<part>.<action>": that device and that part."""
    parts = {d.name: {str(p.get("id")) for p in d.project.get("parts") or []} for d in devices}
    errors = []
    for d in devices:
        for scenario_name, scenario in d.scenarios.items():
            for text in scenario.get("checks") or []:
                check = grammar.parse_check(text)
                after = getattr(check, "after_part", None) or ""
                if "/" not in after:
                    continue
                device, part = after.split("/", 1)
                if device not in parts:
                    errors.append(f"{d.name}: scenario {scenario_name}: no device {device!r}")
                elif part not in parts[device]:
                    errors.append(f"{d.name}: scenario {scenario_name}: {device} has no {part!r}")
    return errors


def common_scenario(devices: list[Device], name: str | None) -> tuple[str, list[str]]:
    """The scenario all the devices play: the one named, or the only name they share."""
    shared = set.intersection(*(set(d.scenarios) for d in devices)) if devices else set()
    if name is None:
        if len(shared) != 1:
            names = ", ".join(sorted(shared)) or "none"
            return "", [f"choose a scenario all the devices have (--scenario): {names}"]
        name = next(iter(shared))
    if name not in shared:
        return "", [f"every device needs a scenario {name!r}"]
    errors = []
    first = devices[0].scenarios[name]
    for d in devices[1:]:
        other = d.scenarios[name]
        for key in ("start", "duration", "timezone"):
            if other.get(key) != first.get(key):
                errors.append(f"{d.name}: scenario {name}: the same {key} as {devices[0].name}'s")
    return name, errors


def device_mac(i: int) -> bytes:
    return bytes([0x02, 0xD0, 0x10, 0, 0, i + 1])


class _Prefixed:
    """Each device's lines, with its name in front."""

    def __init__(self, out: IO[str], name: str, lock: threading.Lock):
        self.out, self.prefix, self.lock = out, f"[{name}] ", lock
        self.buffer = ""

    def write(self, text: str) -> int:
        with self.lock:
            self.buffer += text
            *lines, self.buffer = self.buffer.split("\n")
            for line in lines:
                self.out.write(self.prefix + line + "\n")
            self.out.flush()
        return len(text)

    def flush(self) -> None:
        with self.lock:
            self.out.flush()


class _FanOut:
    """The services' inbox: each device's player gets every message."""

    def __init__(self) -> None:
        self.inboxes: list[queue.Queue] = []

    def put(self, item: Any) -> None:
        for inbox in self.inboxes:
            inbox.put(item)


class Conductor:
    """Holds each machine at the common limit until all are there (see the module)."""

    def __init__(self, services: Any, start_unix_ns: int | None, duration: int):
        self.cv = threading.Condition()
        self.services = services
        self.start_unix_ns = start_unix_ns
        self.duration = duration
        self.limit = 0
        self.generation = 0
        self.players: list[Any] = []
        self.names: list[str] = []
        self.active: set[int] = set()  # indexes of the players still running
        self.waiting: set[int] = set()
        self.ended = False  # Home Assistant's last move made
        self.gone: str | None = None  # why Home Assistant stopped answering

    def add(self, player: Any, name: str) -> None:
        self.names.append(name)
        self.players.append(player)
        self.active.add(len(self.players) - 1)
        player.conductor = self

    def _index(self, player: Any) -> int:
        return next(i for i, p in enumerate(self.players) if p is player)

    def start(self) -> None:
        self.ha_to(0, quiet=False)
        self.limit = SLICE_NS  # the devices start awake

    def reached(self, player: Any, now: int) -> None:
        with self.cv:
            i = self._index(player)
            generation = self.generation
            self.waiting.add(i)
            if self.active <= self.waiting:
                self._advance()
                return
            while self.generation == generation and i in self.active and self.gone is None:
                self.cv.wait(0.5)
            self._check()

    def done(self, player: Any) -> None:
        """The player stopped (the end, or an error): the others go on without it.
        Never raises: without Home Assistant, reached() and finish() tell each player."""
        from .run import HomeAssistantGone

        with self.cv:
            i = self._index(player)
            self.active.discard(i)
            self.waiting.discard(i)
            with contextlib.suppress(HomeAssistantGone):
                if self.gone is not None:
                    self.ended = self.ended or not self.active
                elif self.active and self.active <= self.waiting:
                    self._advance()
                elif not self.active and not self.ended:
                    self.ended = True
                    self.ha_to(self.duration, quiet=False)
            self.cv.notify_all()

    def _check(self) -> None:
        from .run import HomeAssistantGone

        if self.gone is not None:
            raise HomeAssistantGone(self.gone)

    def finish(self, player: Any) -> None:
        """Wait for every device's end, so that the checks see Home Assistant's last
        states."""
        with self.cv:
            while not self.ended and self.gone is None:
                self.cv.wait(0.5)
            self._check()
            player.others = [
                (t, f"{name}/{ref}")
                for other, name in zip(self.players, self.names)
                if other is not player
                for t, ref in other.applied
            ]

    def _advance(self) -> None:
        players = [self.players[i] for i in self.active]
        awake = any(p.kicked or p.chip == "awake" for p in players)
        nxt = min(p.wants for p in players)
        if awake:
            nxt = min(nxt, self.limit + SLICE_NS)
        nxt = min(max(nxt, self.limit + 1), max(self.duration, self.limit + 1))
        self.ha_to(nxt, quiet=not awake)
        self.limit = nxt
        self.waiting.clear()
        self.generation += 1
        self.cv.notify_all()

    def ha_to(self, t: int, quiet: bool) -> None:
        ha = self.services.ha if self.services is not None else None
        if ha is None or self.start_unix_ns is None:
            return
        from .run import HomeAssistantGone

        sync = self.services.sync()
        try:
            steps = ha.advance((self.start_unix_ns + t) / 1e9, sync, quiet)
            notes = ha.notifications()
            states = ha.states()
        except (services.ServiceError, OSError) as exc:
            with self.cv:  # every device stops, not only the one that found out
                self.gone = str(exc)
                self.cv.notify_all()
            raise HomeAssistantGone(self.gone) from None
        for p in self.players:
            p.ha_steps += steps
            p.ha_events(states, notes)


def run_system(opts: Any, out: IO[str] = sys.stdout) -> int:
    from . import run as runmod

    folder = opts.project
    data, devices, errors = load(folder)
    name, more = common_scenario(devices, opts.scenario) if not errors else ("", [])
    errors += more
    if errors:
        for e in errors:
            print(e, file=sys.stderr)
        print("The system has errors: fix them first (domiot check).", file=sys.stderr)
        return 1
    if opts.api or opts.ui:
        print("domiot run --api and --ui take one device, not a system.", file=sys.stderr)
        return 1
    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    out_root = opts.out or folder / ".domiot" / "runs" / f"{name}-{stamp}"
    lock = threading.Lock()
    fan = _FanOut()
    players: list[Any] = []
    logs: list[Any] = []
    flashes: list[tuple[Path, str]] = []
    qemus: list[Path] = []
    the_services = None
    threads: list[threading.Thread] = []
    try:
        for i, d in enumerate(devices):
            scenario = d.scenarios[name]
            duration = grammar.parse_duration(scenario["duration"])
            if opts.days is not None:
                duration = round(opts.days * grammar.DAY)
            for part in d.project.get("parts") or []:
                if part.get("type") == "microphone":
                    part["_folder"] = str(d.folder)
            on_pins, later = runmod.plan(d.project, expand(scenario, duration))
            dopts = replace(opts, project=d.folder, out=out_root / d.name, scenario=name)
            prefixed: Any = _Prefixed(out, d.name, lock)
            log = runmod.Log(out_root / d.name, Clock.of(scenario), prefixed,
                             details=opts.details or opts.serial)  # fmt: skip
            logs.append(log)
            the_plan = runmod._Plan(d.project, name, scenario, duration, on_pins, later, d.folder)
            inbox: queue.Queue = queue.Queue()
            fan.inboxes.append(inbox)
            player = runmod._Player(dopts, the_plan, log, inbox)
            player.chip_spec = emulator.chip_of(d.project)
            qemus.append(emulator.find_qemu(opts.qemu, player.chip_spec))
            flashes.append(runmod._firmware(dopts, d.project, d.folder, log))
            players.append(player)
        # One set of services; every ESPHome device dials the one Home Assistant
        setup = runmod.ha_setup(data, folder, logs[0].clock.start, logs[0].say)
        for i, d in enumerate(devices):
            config = runmod._esphome_config(d.project, d.folder)
            if config is not None:
                setup.devices.append((config, device_mac(i)))
        inbox_all: Any = fan
        the_services = runmod._Services(opts, inbox_all, players[0].ntp_now, setup, out_root)
        conductor = Conductor(the_services, players[0].start_unix_ns, players[0].duration)
        for p, d in zip(players, devices):
            p.services = the_services
            conductor.add(p, d.name)
        conductor.start()
        codes = [1] * len(players)

        def play(i: int) -> None:
            p, log = players[i], logs[i]
            efuse = log.folder / "esp32c3.efuse"
            if p.chip_spec.efuse:
                emulator.make_efuse(efuse, device_mac(i))
            p.header(qemus[i], flashes[i][1])
            try:
                codes[i] = p.play(qemus[i], flashes[i][0], efuse)
            except Exception as exc:  # noqa: BLE001 - one device's error ends its run
                log.say(f"Stopped: {exc}")
                conductor.done(p)

        threads = [
            threading.Thread(target=play, args=(i,), daemon=True) for i in range(len(players))
        ]
        for t in threads:
            t.start()
        while any(t.is_alive() for t in threads):
            time.sleep(0.2)
        failed = [d.name for d, c in zip(devices, codes) if c]
        print(f"System {data.get('name') or folder.name}: {len(devices)} devices, "
              + ("all their checks passed." if not failed else f"failed: {', '.join(failed)}."),
              file=out)  # fmt: skip
        return max(codes)
    except (emulator.SetupError, runmod.HomeAssistantGone) as exc:
        print(f"Cannot start: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        with lock:  # the devices are still writing: on a line of its own
            print("Interrupted.", file=out)
        return 130
    finally:
        # Interrupted: each player closes its own machine when its emulator goes
        for p in players:
            machine = getattr(p, "machine", None)
            if machine is not None and machine.proc.poll() is None:
                machine.proc.kill()
        for t in threads:
            if t.ident is not None:  # started
                t.join(timeout=10)
        if the_services is not None:
            the_services.save_logs(out_root)
            the_services.close()
        for log in logs:
            log.close()
