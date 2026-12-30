"""``domiot run``: play a scenario on the real firmware, on one virtual clock.

The orchestrator

1. checks the project like ``domiot check`` and expands the scenario into
   dated actions;
2. builds the firmware (PlatformIO) into one flash image, starts the run's
   services (Mosquitto in Docker, or the built-in broker; an NTP server at the
   simulated date: see services.py) and QEMU paused, on a closed network where
   the firmware reaches only them (M2a);
3. arms the time gate at the next action, resumes, and on each pause either
   applies the action (a pin changes) or notes the chip falling asleep, then
   resumes: deep sleeps are skipped, never the scenario's actions;
4. writes every step to an event log (``events.jsonl``) and the whole serial
   output (``serial.log``), prints one line per awake period (every step with
   --details), and evaluates the scenario's checks it can already evaluate.

Times come from the emulator, not from when domiot reads: each serial line is a
DOMIOT_SERIAL event stamped with the virtual clock, each wake-up a DOMIOT_WAKE
event, and an MQTT message gets the virtual time of the guest's last network
packet. Idle time passes at once while the guest's network is quiet (fast idle,
ADR 0007), in real time with --idle real. When the virtual clock stops moving
for --stall seconds of real time while the machine runs, the run stops and says
what the emulator last did.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import queue
import subprocess
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import IO, Any

from . import api as control
from . import broker as mqtt
from . import (
    catalogue,
    controls,
    emulator,
    energy,
    esphome,
    fat,
    outputs,
    runchecks,
    runview,
    sensors,
    services,
    wiring,
    wsock,
)
from . import homeassistant as hass
from . import scenario as grammar
from .parts import Env, microphone, minitel, rc522, receiver
from .project import check_project
from .timeline import PIN_ACTIONS, Action, Clock, active_high, expand, span
from .world import QUANTITIES, World, WorldError

DOMIOT_PREFIX = "[domiot]"
LOG_FORMAT = 1  # of events.jsonl; see docs/run-log.md
BROKERS = ("auto", "mosquitto", "builtin", "none")
HOME_ASSISTANTS = ("auto", "docker", "none")
NO_DOCKER = (
    "--broker mosquitto needs Docker, and its engine does not answer. Start Docker "
    "Desktop (Windows, macOS) or the docker service (Linux), or run with --broker "
    "builtin."
)
# What the actions that are not played yet wait for (finding 19)
ENERGY = "the energy model (M3b)"
BRIDGE = "the sensor bridge (M3a)"
ACCESS_POINTS = "the emulator's open access points (Espressif, PICSimLabWifi, MasseyWifi)"


@dataclass
class Options:
    project: Path
    scenario: str | None = None
    free: bool = False  # no scenario: nothing happens but what a person does
    days: float | None = None
    qemu: str | None = None
    flash: Path | None = None
    env: str | None = None
    build: bool = True
    out: Path | None = None
    seed: int | None = None
    serial: bool = False
    details: bool = False
    broker: str = "auto"  # BROKERS
    home_assistant: str = "auto"  # HOME_ASSISTANTS
    fast_idle: bool = True
    link: str = "bridge"  # emulator.LINKS
    stall_s: float = 60
    qemu_args: list[str] = field(default_factory=list)
    api: bool = False  # the control API (M4, ADR 0012)
    paused: bool = False  # wait for the API's resume before the first step
    actions: str = "scenario"  # ACTION_SOURCES: who plays the scenario's part actions
    ui: bool = False  # the web UI (M5): served with the API, opened in the browser
    browser: bool = True  # open it in the browser


ACTION_SOURCES = ("scenario", "api")
# With the API, the machine stops at least once per simulated second while the chip is
# awake, so that a pause or an action from the API takes effect within that second
API_SLICE_NS = 1_000_000_000
# While an ESPHome device is awake and connected, Home Assistant's clock follows it in
# steps of this much: the device idles ahead at once, and one long move of Home
# Assistant's clock would let its keep-alive pings time out with the device paused
HA_SLICE_NS = 10_000_000_000
PACE_REAL_S = 0.2  # with a speed, the machine stops at least this often in real time
MAX_SPEED = 1e6  # past it, a chip goes as fast as it can anyway


@dataclass(frozen=True)
class PinAction:
    """An action the run plays at a pause of the machine: a GPIO level, or (``uart``
    0 or more) keys a terminal on a UART sends to the firmware (the Minitel, M10)."""

    action: Action
    pin: int
    level: bool
    uart: int = -1
    data: bytes = b""
    # A sound for an I2S microphone (M11): its port, rate and 16-bit mono samples
    sound: tuple[int, int, bytes] | None = None
    # A card held to an RC522 (M17): the reader's part id and the card's UID, "" for none
    card: tuple[str, str] | None = None
    # Pulses for a remote receiver (M17): its GPIO and the line's pulses (ns, + high)
    pulses: tuple[int, list[int]] | None = None
    # A part a hand moves (domiot.controls): its id and its new position
    place: tuple[str, Any] | None = None
    more: bool = False  # the rest of an action already told: an encoder's next edges


def _gpios(msg: dict[str, Any]) -> int:
    """The pins of a PWM or of a train of pulses, one bit each. An Arduino has one, whose
    number can be over 31."""
    return 1 << int(msg["gpio"]) if "gpio" in msg else int(msg["gpios"])


class RunError(Exception):
    pass


class HomeAssistantGone(Exception):
    """Home Assistant stopped answering during the run."""


class Stalled(Exception):
    """The virtual clock stopped moving while the machine was running."""


class StoppedByApi(Exception):
    """A client of the API asked the run to stop."""


def plan(project: dict, actions: list[Action]) -> tuple[list[PinAction], list[Action]]:
    """Split the actions into pin changes and those that wait for a later milestone."""
    parts = {p["id"]: p for p in project.get("parts") or []}
    on_pins, later = [], []
    for action in actions:
        part = parts.get(action.target)
        if part is not None and part.get("type") == "microphone":
            mic = microphone.Model(part, Env(world=None))  # type: ignore[arg-type]
            heard = mic.sound(action.action)
            if heard is not None:
                on_pins.append(PinAction(action, -1, False, sound=(mic.port, *heard)))
                continue
        if part is not None and part.get("type") in ("ir_receiver", "rf_receiver"):
            line = receiver.pulses(part, action.action)
            if line is not None and "pin" in part:
                on_pins.append(
                    PinAction(action, -1, False, pulses=(catalogue.pin_number(part["pin"]), line))
                )
                continue
        if part is not None and part.get("type") == "rc522":
            uid = rc522.Model.card(part, action.action)
            if uid is not None:
                on_pins.append(PinAction(action, -1, False, card=(str(part["id"]), uid)))
                continue
        if part is not None and part.get("type") == "minitel":
            keys = minitel.Model.key(action.action)
            if keys is not None:
                on_pins.append(PinAction(action, -1, False, int(part.get("uart", 2)), keys))
                continue
        if part is not None and part.get("type") in controls.TYPES:
            position = controls.position(part, action.action)
            if position is not None:
                on_pins.append(PinAction(action, -1, False, place=(str(part["id"]), position)))
            for dt, gpio, level in controls.moves(part, action.action):
                step = dataclasses.replace(action, t_ns=action.t_ns + dt)
                on_pins.append(PinAction(step, gpio, level, more=dt > 0))
            if controls.fits(part, action.action):
                continue
        levels = PIN_ACTIONS.get(part["type"], {}) if part else {}
        expander = catalogue.feeds(part).get("pin") if part else None
        if part is None or action.action not in levels or not (expander or "pin" in part):
            later.append(action)
            continue
        level = levels[action.action] == active_high(part)
        if expander:  # on a pin of an expander, which the firmware reads (ADR 0029)
            name, channel = expander
            channel = channel or first_channel(parts.get(name))
            on_pins.append(PinAction(action, -1, level, place=(name, (channel, level))))
            continue
        on_pins.append(PinAction(action, catalogue.pin_number(part["pin"]), level))
    on_pins.sort(key=lambda p: p.action.t_ns)
    return on_pins, later


def first_channel(expander: dict[str, Any] | None) -> str:
    """The channel of an expander when ``through`` names none."""
    kind = catalogue.part_types().get(str((expander or {}).get("type")))
    return kind.channels[0] if kind and kind.channels else ""


def waits_for(project: dict, action: Action) -> str:
    """The milestone an action that is not played yet needs: the weather and the
    power supplies act on the energy model; sensors on a bus, on the ADC or
    described in parts/ need the sensor bridge."""
    if action.target in catalogue.world_actions():
        return ENERGY
    part = next((p for p in project.get("parts") or [] if p.get("id") == action.target), None)
    part_type = catalogue.part_types().get(str(part.get("type"))) if part else None
    if part_type is not None and part_type.ports and not part_type.bus:
        return ENERGY
    return BRIDGE


def later_by_need(project: dict, later: list[Action]) -> dict[str, list[Action]]:
    groups: dict[str, list[Action]] = {}
    for action in later:
        groups.setdefault(waits_for(project, action), []).append(action)
    return groups


def _actions_text(actions: list[Action]) -> str:
    """'weather.overcast (for 72 h), usb.unplug x2'"""
    by_ref: dict[str, list[Action]] = {}
    for action in actions:
        by_ref.setdefault(action.ref, []).append(action)
    texts = []
    for ref, items in by_ref.items():
        text = ref + (f" x{len(items)}" if len(items) > 1 else "")
        lengths = sorted({a.length_ns for a in items if a.length_ns})
        if lengths:
            text += f" (for {', '.join(span(n) for n in lengths)})"
        texts.append(text)
    return ", ".join(texts)


def rest_levels(project: dict) -> dict[int, bool]:
    """Level of each input driven by the scenario before anything happens."""
    levels = {}
    for part in project.get("parts") or []:
        if part.get("type") in PIN_ACTIONS and "pin" in part:
            levels[catalogue.pin_number(part["pin"])] = not active_high(part)
        if part.get("type") == "ir_receiver" and not catalogue.board_of(project).networked:
            # An ESP32's emulator does so itself: the module's output is high between marks
            levels[catalogue.pin_number(part["pin"])] = True
        levels.update(controls.rest(part))
    return levels


def wifi_setup(project: dict) -> tuple[dict[str, str], str]:
    """The environment that names the emulator's access point after the project's
    network (``wifi`` in domiot.yaml, finding 24), and a description."""
    wifi = project.get("wifi")
    if not isinstance(wifi, dict) or not wifi.get("ssid"):
        return {}, ACCESS_POINTS
    env = {"DOMIOT_WIFI_SSID": str(wifi["ssid"])}
    text = f"access point {wifi['ssid']!r}, open"
    if channel := wifi.get("channel"):
        env["DOMIOT_WIFI_CHANNEL"] = str(channel)
        text += f", channel {channel}"
    return env, text


def _short(text: str, width: int = 110) -> str:
    return text if len(text) <= width else text[: width - 3] + "..."


class Log:
    """The timeline: on the console, in events.jsonl and in serial.log.

    Every event goes to events.jsonl; the console shows them one by one only
    with ``details`` (--details, --serial), otherwise runview prints one line
    per awake period."""

    def __init__(self, folder: Path, clock: Clock, out: IO[str], details: bool = True):
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = folder
        self.clock = clock
        self.out = out
        self.details = details
        self.events = (folder / "events.jsonl").open("w", encoding="utf-8")
        self.serial = (folder / "serial.log").open("w", encoding="utf-8")
        self.counts: Counter[str] = Counter()
        self.listeners: list[Any] = []  # the API's broadcast: each record as it is logged

    @property
    def start(self) -> datetime | None:
        return self.clock.start

    def say(self, text: str = "") -> None:
        print(text, file=self.out, flush=True)

    def event(self, t_ns: int, kind: str, text: str | None, show: bool = True, **data: Any) -> None:
        record = {"t_ns": t_ns, "time": self.clock.label(t_ns)}
        if (wall := self.clock.wall(t_ns)) is not None:
            record["wall"] = wall
        record.update(kind=kind, **data)
        self.events.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.counts[kind] += 1
        for listener in self.listeners:
            listener(record)
        if show and text is not None and self.details:
            self.say(f"{self.clock.label(t_ns)}  {kind:<8}  {text}")

    def serial_line(self, t_ns: int, line: str) -> None:
        self.serial.write(f"{self.clock.label(t_ns)} | {line}\n")

    def close(self) -> None:
        self.events.close()
        self.serial.close()


def _free_scenario(ui: bool) -> tuple[str, dict]:
    """A run without a scenario: the firmware and the parts, and a person's hand on
    them. A day of it with the web UI, ten minutes without."""
    return "free", {
        "format": 1,
        "duration": "1d" if ui else "10min",
        "start": "2027-01-11T08:00:00+01:00",
        "timezone": "Europe/Paris",
    }


def _pick_scenario(scenarios: dict[str, dict], name: str | None) -> tuple[str, dict]:
    if name is None:
        name = min(scenarios)
    if name not in scenarios:
        has = ", ".join(sorted(scenarios)) or "none"
        raise RunError(f"no scenario {name!r}; the project has: {has}")
    return name, scenarios[name]


def _firmware(opts: Options, project: dict, folder: Path, log: Log) -> tuple[Path, str]:
    """The flash image to boot and a description for the header."""
    cache = folder / ".domiot" / "build"
    chip = emulator.chip_of(project)
    if opts.flash is not None:
        image = emulator.ready_flash(opts.flash, cache, chip)
        padded = "" if image == opts.flash else f" (padded to 4 MB: {image})"
        return image, f"{opts.flash}{padded}"
    source = project.get("firmware") or {}
    config = _esphome_config(project, folder)
    if config is not None:
        try:
            image = esphome.build(config, opts.build, log.say, services.docker())
        except esphome.EsphomeError as exc:
            raise emulator.SetupError(str(exc)) from None
        return emulator.ready_flash(image, cache), f"{image} (ESPHome {config.path.name})"
    if "binary" in source:
        given = folder / str(source["binary"])
        image = emulator.ready_flash(given, cache, chip)
        return image, f"{given} (flash image)"
    if "idf" in source:
        from . import idf

        board = catalogue.boards().get(str(project.get("board")))
        target = board.chip if board is not None else "esp32c3"
        image, parts = idf.build(
            folder / str(source["idf"]), target, opts.build, cache, log.say, services.docker()
        )
        return image, f"{image} (ESP-IDF, {emulator.describe_parts(parts)})"
    firmware = folder / str(source.get("platformio", "firmware"))
    env = opts.env or emulator.default_env(firmware)
    image, parts = emulator.build_firmware(firmware, env, opts.build, cache, log.say, chip=chip)
    layout = f", {emulator.describe_parts(parts)}" if parts else ""
    return image, f"{image} (PlatformIO environment {env}{layout})"


def _esphome_config(project: dict, folder: Path) -> esphome.Config | None:
    """The ESPHome configuration of the project, None for another firmware."""
    rel = (project.get("firmware") or {}).get("esphome")
    if rel is None:
        return None
    try:
        return esphome.read(folder / str(rel))
    except esphome.EsphomeError as exc:
        raise emulator.SetupError(str(exc)) from None


@dataclass
class _Plan:
    """What the run plays: the project, its scenario and the expanded actions."""

    project: dict
    name: str
    scenario: dict
    duration: int
    on_pins: list[PinAction]
    later: list[Action]
    folder: Path = Path(".")


def run(opts: Options, out: IO[str] = sys.stdout) -> int:
    folder = opts.project
    from . import system

    if system.is_system(folder):  # several devices on one clock (M17)
        return system.run_system(opts, out)
    checked = check_project(folder)
    if checked.errors:
        for issue in checked.errors:
            print(issue, file=sys.stderr)
        print("The project has errors: fix them first (domiot check).", file=sys.stderr)
        return 1
    project = checked.project or {}
    for part in project.get("parts") or []:
        if part.get("type") == "microphone":
            part["_folder"] = str(folder)  # its sounds are files of the project
    board = catalogue.boards().get(str(project.get("board")))
    if board is not None and not board.emulated:
        print(
            f"{board.name} is not emulated"
            + (
                ": the studio sends its program to the real board."
                if board.real_only
                else " yet: choose another board (docs/en/new-project.md)."
            ),
            file=sys.stderr,
        )
        return 1
    try:
        if opts.free or (not checked.scenarios and opts.scenario is None):
            name, scenario = _free_scenario(opts.ui)
        else:
            name, scenario = _pick_scenario(checked.scenarios, opts.scenario)
    except RunError as exc:
        print(exc, file=sys.stderr)
        return 1
    duration = grammar.parse_duration(scenario["duration"])
    if opts.days is not None:
        duration = round(opts.days * grammar.DAY)
    on_pins, later = plan(project, expand(scenario, duration))
    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    folder_out = opts.out or folder / ".domiot" / "runs" / f"{name}-{stamp}"
    log = Log(folder_out, Clock.of(scenario), out, details=opts.details or opts.serial)
    try:
        the_plan = _Plan(project, name, scenario, duration, on_pins, later, folder)
        return _run(opts, the_plan, log)
    except emulator.SetupError as exc:
        print(f"Cannot start: {exc}", file=sys.stderr)
        return 1
    finally:
        log.close()


class _Services:
    """The run's services on its closed network (services.py): the firmware reaches
    these and nothing else, never a broker or a Home Assistant of this computer
    (critical finding 2), and two runs at once never see each other."""

    def __init__(
        self, opts: Options, inbox: queue.Queue, ntp_now: Any, ha_setup: HaSetup | None = None,
        logs: Path | None = None, network: bool = True,
    ):  # fmt: skip
        self.inbox = inbox
        self.redirects: list[services.Redirect] = []
        self.texts: dict[str, str] = {}
        self.mosquitto: services.Mosquitto | None = None
        self.subscriber: mqtt.Subscriber | None = None
        self.builtin: mqtt.Broker | None = None
        self.ntp: services.NtpServer | None = None
        self.ha: hass.HomeAssistant | None = None
        self.speech: services.Speech | None = None
        if not network:  # an Arduino board: nothing would ever connect
            return
        try:
            self._mqtt(opts.broker)
            if ha_setup is not None:
                self._home_assistant(opts.home_assistant, ha_setup)
            self.ntp = services.NtpServer(ntp_now)
            self.redirects.append(services.Redirect("udp", services.NTP_PORT, self.ntp.port))
            self.texts["NTP"] = (
                f"{services.HOST_ADDRESS}:{services.NTP_PORT} answers with the simulated date"
            )
        except BaseException:
            if logs is not None:  # what went wrong, before the containers go
                self.save_logs(logs)
            self.close()
            raise

    def save_logs(self, folder: Path) -> None:
        """Home Assistant's and the speech services' logs, into the run's folder."""
        with contextlib.suppress(Exception):
            if self.ha is not None:
                self.ha.save_log(folder / "home-assistant.log")
        with contextlib.suppress(Exception):
            if self.speech is not None:
                (folder / "speech.log").write_text(self.speech.logs(), encoding="utf-8")

    def _on_message(self, message: mqtt.Message) -> None:
        if self.ha is not None and message.topic in hass.OWN_TOPICS:
            return  # Home Assistant's own messages: not the firmware's
        self.inbox.put(("mqtt", message))

    def _mqtt(self, choice: str) -> None:
        where = f"{services.HOST_ADDRESS}:{services.MQTT_PORT}"
        if choice == "none":
            self.texts["MQTT"] = f"none (--broker none): connections to {where} are refused"
            return
        exe = services.docker() if choice in ("auto", "mosquitto") else None
        if choice == "mosquitto" and exe is None:
            raise emulator.SetupError(NO_DOCKER)
        if exe is not None:
            self.mosquitto = services.Mosquitto(exe)
            try:
                port = self.mosquitto.start()
                self.subscriber = _connect_subscriber(self._on_message, port)
            except (services.ServiceError, OSError) as exc:
                raise emulator.SetupError(f"Mosquitto did not start: {exc}") from None
            text = f"Mosquitto in Docker ({self.mosquitto.name}), at {where}"
        else:
            self.builtin = mqtt.Broker(self._on_message)
            self.builtin.start(0)  # a free port: nothing to share with another broker
            port = self.builtin.port
            why = "" if choice == "builtin" else ", Docker not found"
            text = f"domiot's built-in broker{why}, at {where}"
        self.redirects.append(services.Redirect("tcp", services.MQTT_PORT, port))
        self.texts["MQTT"] = text

    def _home_assistant(self, choice: str, setup: HaSetup) -> None:
        """The run's Home Assistant (M2b): in Docker, next to the run's Mosquitto."""
        if choice == "none":
            self.texts["HA"] = "none (--home-assistant none)"
            return
        why = setup.missing()
        if why is None and self.mosquitto is None:
            why = "it needs Mosquitto in Docker (--broker auto or mosquitto)"
        if why is not None:
            if choice == "docker":
                raise emulator.SetupError(f"--home-assistant docker: {why}")
            self.texts["HA"] = f"none: {why}"
            return
        assert self.mosquitto is not None and setup.config is not None
        assert setup.start_unix is not None
        self.ha = hass.HomeAssistant(
            self.mosquitto.exe, self.mosquitto.name, self.mosquitto.network, setup.say
        )
        self.ha.watch = list(setup.watch)
        setup.say(f"Starting Home Assistant {hass.HA_VERSION} in Docker...")
        try:
            self.ha.start(setup.config, setup.start_unix)
        except (services.ServiceError, OSError) as exc:
            raise emulator.SetupError(f"Home Assistant did not start: {exc}") from None
        self.texts["HA"] = (
            f"{hass.HA_VERSION} in Docker ({self.ha.name}), on the simulated clock, "
            f"configuration {setup.config}"
        )
        if setup.assist is not None:
            self._assist(setup)
        devices = list(setup.devices)
        if setup.esphome is not None:
            devices.append((setup.esphome, emulator.DEVICE_MAC))
        for device, mac in devices:
            try:
                self.ha.add_esphome(
                    esphome.mac_text(mac), device.name, device.friendly_name,
                    device.encryption_key,
                )  # fmt: skip
            except (services.ServiceError, OSError) as exc:
                raise emulator.SetupError(f"Home Assistant's ESPHome set-up: {exc}") from None
        if devices:
            port = esphome.OUTGOING_PORT
            self.redirects.append(services.Redirect("tcp", port, self.ha.dial_in_port))
            names = ", ".join(f"{d.name} ({esphome.mac_text(mac)})" for d, mac in devices)
            self.texts["ESPHome"] = (
                f"{names} dial{'s' if len(devices) == 1 else ''} Home Assistant "
                f"at {services.HOST_ADDRESS}:{port} (native API)"
            )

    def _assist(self, setup: HaSetup) -> None:
        """Whisper and Piper for Home Assistant's Assist (M11), on the run's network."""
        assert self.ha is not None and self.mosquitto is not None and setup.assist is not None
        language = str(setup.assist.get("language") or "en")
        try:
            self.speech = services.Speech(
                self.mosquitto.exe, self.mosquitto.name, self.mosquitto.network, language,
                setup.assist.get("voice"), str(setup.assist.get("model") or services.WHISPER_MODEL),
            )  # fmt: skip
            setup.say(
                f"Starting Whisper and Piper ({self.speech.voice}) for Assist: the first "
                "run downloads their models..."
            )
            self.speech.start()
            done = self.ha.add_assist(
                language, ("whisper", services.WHISPER_PORT), ("piper", services.PIPER_PORT)
            )
        except (services.ServiceError, OSError) as exc:
            raise emulator.SetupError(f"Assist's speech services: {exc}") from None
        self.texts["Assist"] = (
            f"{done.get('stt')} (Whisper {self.speech.model}) and {done.get('tts')} "
            f"(Piper {self.speech.voice}), in {language}"
        )

    def sync(self) -> int:
        """Mosquitto hands over what it received before now (the built-in broker
        hands each message over before acknowledging it); the number of domiot's
        last sync message, 0 without one."""
        if self.subscriber is None:
            return 0
        self.subscriber.sync()
        return self.subscriber.sync_sent

    def close(self) -> None:
        for close in (
            self.ha and self.ha.close,
            self.speech and self.speech.close,
            self.subscriber and self.subscriber.close,
            self.mosquitto and self.mosquitto.close,
            self.builtin and self.builtin.close,
            self.ntp and self.ntp.close,
        ):
            if close:
                with contextlib.suppress(Exception):
                    close()


@dataclass
class HaSetup:
    """What the run's Home Assistant needs from the project and the scenario."""

    config: Path | None  # services.home_assistant.config of domiot.yaml
    start_unix: float | None  # the scenario's start
    say: Any = print
    esphome: esphome.Config | None = None  # an ESPHome firmware, which dials in
    watch: list[str] = field(default_factory=list)  # entities followed for ha_state
    assist: dict | None = None  # services.home_assistant.assist: speech for Assist (M11)
    # Several ESPHome devices (a system, M17): each one's firmware and MAC
    # (esphome.Config, MAC): the field above hides the module's name
    devices: list[tuple[Any, bytes]] = field(default_factory=list)

    def missing(self) -> str | None:
        if self.config is None:
            return "the project has no services.home_assistant in domiot.yaml"
        if not self.config.is_dir():
            return f"no folder {self.config}"
        if self.start_unix is None:
            return "the scenario has no start date"
        return None


def ha_setup(project: dict, folder: Path, start: datetime | None, say: Any) -> HaSetup:
    ha = ((project.get("services") or {}).get("home_assistant")) or None
    config = None
    if isinstance(ha, dict) and ha.get("config"):
        config = folder / str(ha["config"])
    watch = [str(e) for e in (ha.get("watch") or [])] if isinstance(ha, dict) else []
    assist = ha.get("assist") if isinstance(ha, dict) else None
    return HaSetup(
        config, None if start is None else start.timestamp(), say, watch=watch,
        assist=assist if isinstance(assist, dict) else ({} if assist is True else None),
    )  # fmt: skip


def _connect_subscriber(on_message: Any, port: int, timeout: float = 30) -> mqtt.Subscriber:
    """Mosquitto's port is published before Mosquitto listens: retry a few seconds."""
    end = time.monotonic() + timeout
    while True:
        try:
            return mqtt.Subscriber(on_message, port)
        except (OSError, ConnectionError):
            if time.monotonic() > end:
                raise
            time.sleep(0.2)


def _run(opts: Options, the_plan: _Plan, log: Log) -> int:
    chip = emulator.chip_of(the_plan.project)
    qemu = emulator.find_qemu(opts.qemu, chip)
    inbox: queue.Queue = queue.Queue()
    player = _Player(opts, the_plan, log, inbox)
    # The firmware first: a build error shows before Home Assistant's start-up
    flash, firmware_text = _firmware(opts, the_plan.project, opts.project, log)
    setup = ha_setup(the_plan.project, opts.project, log.clock.start, log.say)
    setup.esphome = _esphome_config(the_plan.project, opts.project)
    player.services = _Services(
        opts, inbox, player.ntp_now, setup, log.folder, network=player.board.networked
    )
    if opts.api:
        player.api = control.Server(
            inbox,
            # The run's own last: who waits for it finds the project's there too
            [opts.project / ".domiot" / control.FILE, log.folder / control.FILE],
            ui=opts.ui,
        )
        log.listeners.append(player.api.event)
    try:
        efuse = log.folder / f"{chip.name}.efuse"
        if player.chip_spec.efuse:  # the ESP32's eFuse defaults already hold a MAC
            emulator.make_efuse(efuse)
        player.header(qemu, firmware_text)
        code = player.play(qemu, flash, efuse)
        if player.api is not None:
            player.api.broadcast({"msg": "end", "code": code, "t_ns": player.now})
        return code
    finally:
        if player.api is not None:
            player.api.close()
        player.services.save_logs(log.folder)
        player.services.close()


class _Player:
    """One run of the scenario on the machine."""

    def __init__(self, opts: Options, the_plan: _Plan, log: Log, inbox: queue.Queue):
        self.opts = opts
        self.plan = the_plan
        self.duration = the_plan.duration
        self.log = log
        self.inbox = inbox
        self.board = catalogue.board_of(the_plan.project)
        self.chip_spec = emulator.chip_of(the_plan.project)
        self.wifi_env, self.wifi_text = wifi_setup(the_plan.project)
        self.view = None if log.details else runview.Periods(log.say, log.clock.label)
        self.now = 0  # the latest virtual time seen
        self.tail: list[str] = []  # the last serial lines, for error reports
        self.wakes: Counter[str] = Counter()
        self.unfinished: dict[int, tuple[int, str]] = {}  # UART -> (time, start of a line)
        self.applied: list[tuple[int, str]] = []  # (time, part.action) played
        self.others: list[tuple[int, str]] = []  # a system's other devices': device/part.action
        self.mqtt_times: list[int] = []
        self.ha_times: list[int] = []  # Home Assistant's notifications
        self.ha_state_times: list[int] = []  # state changes of ESPHome entities
        self.esphome = bool((the_plan.project.get("firmware") or {}).get("esphome"))
        # Home Assistant's state changes to follow: ESPHome's entities, or those watched
        ha = (the_plan.project.get("services") or {}).get("home_assistant")
        self.follow_states = self.esphome or bool(isinstance(ha, dict) and ha.get("watch"))
        self.ha_steps = 0
        self.ha_seconds = 0.0
        # With --actions api, the scenario's part actions wait for the API's client
        self.expected = list(the_plan.on_pins) if opts.actions == "api" else []
        self.pending = [] if opts.actions == "api" else list(the_plan.on_pins)
        # The control API (M4)
        self.api: control.Server | None = None
        self.paused = opts.paused  # held between two steps, until a resume
        self.pause_asked = False  # a pause at the next stop
        self.stop_asked = False
        self.hold: int | None = None  # run_until: pause there
        self.speed: float | None = None  # simulated seconds per real second; None: at once
        self.pace = (0, time.monotonic())  # (virtual ns, real s) the speed counts from
        self.placed: dict[str, str] = {}  # part moved by hand -> its last action
        self.busy: dict[str, int] = {}  # encoder -> when its last edge from the API is due
        self.injected: list[PinAction] = []  # the API's actions, for the next stop
        self.kicked = False  # a pin moved at this stop: the chip may wake at once
        self.chip = "awake"
        self.levels: dict[int, bool] = {}  # the input pins the run drives
        self.samples_sent = 0  # the battery samples sent to the API's clients
        self.at_end = False  # paused at the end of the scenario (--ui)
        self.paused_at: int | None = None  # the time of the pause the API sees
        self.deferred: list[tuple[str, Any]] = []  # inbox entries taken early (settle)
        self.fired = 0
        # The watchdog (finding 20): the last time the virtual clock moved
        self.stall_s = max(0.0, opts.stall_s)
        self.moved = (-1, time.monotonic())  # (virtual ns, real s)
        self.next_probe = 0.0
        self.services: _Services | None = None
        # Several devices on one clock (M17): the conductor holds each machine at its
        # limit until all are there; wants is where this one would go next on its own
        self.conductor: Any = None
        self.wants = 0
        self.energy, self.energy_text = self._energy(opts, the_plan, log)
        self.ha_values: defaultdict[str, list[tuple[int, str]]] = defaultdict(list)
        self.world, self.sensors, self.sensors_text = self._sensors(opts, the_plan, log)
        self.outputs, self.outputs_text = self._outputs(opts, the_plan)
        self.output_times: defaultdict[str, list[int]] = defaultdict(list)
        # Each terminal's whole screen when it changes (display of ... shows)
        self.screens: defaultdict[str, list[tuple[int, str]]] = defaultdict(list)
        self.out_levels: dict[int, bool] = {}  # the level of each pin the firmware drives
        start = log.clock.start
        self.start_unix_ns = (
            None if start is None else round(start.timestamp()) * 10**9 + (start.microsecond * 1000)
        )

    def _energy(
        self, opts: Options, the_plan: _Plan, log: Log
    ) -> tuple[energy.Model | None, str | None]:
        """The energy model (M3b) and the header's line about it; it plays the
        scenario's weather, which then no longer waits for a later milestone."""
        try:
            model = energy.build(the_plan.project, the_plan.folder, the_plan.scenario,
                                 log.clock.start)  # fmt: skip
        except energy.EnergyError as exc:
            return None, f"none: {exc}"
        if model is None:
            return None, None
        if opts.link != "bridge":
            return None, "none: the power states come over the bridge (--link bridge)"
        weather = [a for a in the_plan.later if a.target == "weather"]
        model.schedule_weather((a.t_ns, a.action, a.length_ns) for a in weather)
        the_plan.later = [a for a in the_plan.later if a.target != "weather"]
        parts = [f"{model.battery_id} {model.soc():.0f} %"]
        if model.panel_w:
            source = Path(model.weather.source).name if model.weather else "no weather data"
            parts.append(f"panel {model.panel_w:g} W ({source})")
        parts.append("calibrated" if model.calibrated else "not calibrated")
        return model, ", ".join(parts)

    def _sensors(
        self, opts: Options, the_plan: _Plan, log: Log
    ) -> tuple[World, sensors.Sensors | None, str | None]:
        """The world of the scenario and the I2C parts that read it (M8)."""
        model = self.energy
        sun = None
        if model is not None and model.weather is not None:
            sun = lambda t: model.irradiance(t) * model.sky
        try:
            world = World(the_plan.scenario.get("world"), log.clock.start, sun)
            parts = sensors.Sensors(the_plan.project, world, model)
            for card in parts.cards() if opts.link == "bridge" else ():
                card.prepare(the_plan.folder, log.folder)
        except (WorldError, sensors.SensorError, fat.CardError, OSError) as exc:
            raise RunError(str(exc)) from None
        if not parts:
            return world, None, None
        if opts.link != "bridge":
            return world, None, "none: the sensors are played over the bridge (--link bridge)"
        return world, parts, parts.text()

    def _outputs(self, opts: Options, the_plan: _Plan) -> tuple[outputs.Outputs | None, str | None]:
        """The parts the firmware drives (M9); what they draw goes to the energy model."""
        model = self.energy
        electric = None
        if model is not None:
            electric = lambda: (model.voltage(), model.battery_current())
        env = Env(
            self.world, electric, model.soc if model is not None else None,
            self.chip_spec.name, self.board.supply,
        )  # fmt: skip
        try:
            parts = outputs.Outputs(the_plan.project, env)
        except outputs.OutputError as exc:
            raise RunError(str(exc)) from None
        if not parts:
            return None, None
        if opts.link != "bridge":
            return None, "none: the bridge tells what the firmware drives (--link bridge)"
        if model is not None:
            model.loads = parts.currents
        for expander in self.sensors.expanders() if self.sensors is not None else ():
            parts.drive(0, expander.id, expander.feeds(), expander.feed_hz)  # at power-on
        return parts, parts.text()

    def feed_i2c(self, t: int) -> None:
        """The I2C parts' tables for the time the firmware reads them: t."""
        if self.sensors is not None:
            self.sensors.feed(self.machine, max(t, self.now))
        if self.outputs is not None:
            self._outputs_changed(self.now, self.outputs.tick(self.now))
            for gpio, level in self.outputs.inputs(max(t, self.now)).items():
                if self.levels.get(gpio) != level:
                    self.machine.set_pin(gpio, level)
                    self.levels[gpio] = level
            self.outputs.feed(self.machine, max(t, self.now))

    def feed_adc(self) -> None:
        """The dividers' voltages on their ADC pins, before the machine runs on."""
        if self.energy is None:
            return
        self.energy.advance(self.now)
        for gpio, raw in self.energy.adc_inputs():
            self.machine.set_adc(gpio, raw)

    def ntp_now(self) -> int | None:
        """NTP's answer, on the NTP thread: the simulated date of the request (the
        guest's last network packet), or None without a start date or a machine."""
        machine: emulator.Machine | None = getattr(self, "machine", None)  # set by play()
        if self.start_unix_ns is None or machine is None:
            return None
        t = machine.net_time()
        self.inbox.put(("ntp", t))
        return self.start_unix_ns + t

    # --- Before ---------------------------------------------------------------------

    def network_header(self) -> None:
        log = self.log
        log.say(f"  Wi-Fi     {self.wifi_text}")
        assert self.services is not None
        for name, text in self.services.texts.items():
            if name == "NTP" and log.start is None:
                text = "no answer: the scenario has no start date"
            log.say(f"  {name:<9} {text}")
        log.say("  network   closed: the firmware reaches only these services")

    def header(self, qemu: Path, firmware_text: str) -> None:
        log, the_plan = self.log, self.plan
        days = self.duration / grammar.DAY
        start_text = ""
        if (start := log.start) is not None:
            zone = the_plan.scenario.get("timezone")
            start_text = f" from {start.isoformat(sep=' ')}" + (f" ({zone})" if zone else "")
        log.say(
            f"domIOT run: {the_plan.project.get('name')}, scenario {the_plan.name}, "
            f"{days:g} day(s){start_text}"
        )
        log.say(f"  emulator  {qemu}")
        log.say(f"  firmware  {firmware_text}")
        if not self.board.networked:
            log.say("  network   none on this board")
        else:
            self.network_header()
        log.say(f"  scenario  {len(the_plan.on_pins)} pin changes")
        for need, actions in later_by_need(the_plan.project, the_plan.later).items():
            log.say(f"            later, with {need}: {_actions_text(actions)}")
        log.say(f"  idle time {'at once' if self.opts.fast_idle else 'in real time'} (--idle)")
        log.say(f"  link      {self.opts.link} (--link)")
        if self.energy_text is not None:
            log.say(f"  energy    {self.energy_text}")
        if self.sensors_text is not None:
            log.say(f"  sensors   {self.sensors_text}")
        if self.outputs_text is not None:
            log.say(f"  outputs   {self.outputs_text}")
        if self.api is not None:
            how = []
            if self.opts.paused:
                how.append("paused until a client resumes")
            if self.opts.actions == "api":
                how.append(f"{len(self.expected)} part action(s) left to the client")
            more = f"; {', '.join(how)}" if how else ""
            log.say(f"  api       {self.api.url} (token in {log.folder / control.FILE}){more}")
            if self.api.ui_url is not None:
                opened = self.opts.browser and _open_browser(self.api.ui_url)
                where = "opened in your browser" if opened else "domiot ctl ui prints its link"
                log.say(f"  ui        http://127.0.0.1:{self.api.port}/ ({where})")
        log.say(f"  log       {log.folder}")
        log.say()

    # --- The machine's events ------------------------------------------------------

    def progressed(self, t: int) -> None:
        if t > self.moved[0]:
            self.moved = (t, time.monotonic())

    def serial_line(self, t: int, uart: int, text: str) -> None:
        line = text if uart == 0 else f"[uart{uart}] {text}"
        self.now = max(self.now, t)
        self.log.serial_line(t, line)
        self.tail.append(line)
        del self.tail[:-30]
        domiot = line.startswith(DOMIOT_PREFIX)
        if domiot or self.opts.serial:
            shown = line[len(DOMIOT_PREFIX) :].strip() if domiot else line
            self.log.event(t, "firmware", shown, line=line)
        if self.view:
            self.view.firmware(t)

    def serial_event(self, data: dict[str, Any]) -> None:
        uart, t, text = int(data["uart"]), int(data["clock-ns"]), str(data["line"])
        self.progressed(t)
        if uart in self.unfinished:
            t, before = self.unfinished.pop(uart)
            text = before + text
        if data.get("eol", True):
            self.serial_line(t, uart, text)
        else:
            self.unfinished[uart] = (t, text)

    def finish_lines(self) -> None:
        """A line left unfinished when the chip falls asleep ends there."""
        for uart, (t, text) in sorted(self.unfinished.items()):
            self.serial_line(t, uart, text)
        self.unfinished.clear()

    def wake(self, data: dict[str, Any]) -> None:
        """DOMIOT_WAKE: the RTC woke the chip (finding 16), whatever the firmware says."""
        t, cause = int(data["clock-ns"]), str(data["cause"])
        pins, deep = int(data.get("pins", 0)), bool(data.get("deep", True))
        self.progressed(t)
        self.now = max(self.now, t)
        self.wakes[cause] += 1
        self.chip = "awake"
        what = "timer" if cause == "timer" else runview.pins_text(pins) or cause
        sleep = "deep sleep" if deep else "light sleep"
        self.log.event(t, "wake", f"{what}, from {sleep}", cause=cause, pins=pins, deep=deep)
        if self.view:
            self.view.wake(t, what)

    def bridge_event(self, msg: dict[str, Any]) -> None:
        """What only the bridge tells: output pins and power states, kept in the log
        (for the energy model) but not shown."""
        t = int(msg["t"])
        if msg["msg"] == "pin":
            gpio, level = int(msg["gpio"]), int(msg["level"])
            text = f"{self.board.pin_name(gpio)} {'high' if level else 'low'}"
            self.log.event(t, "pin", text, show=False, gpio=gpio, level=level)
            self.out_levels[gpio] = bool(level)
            if self.outputs is not None:
                self._outputs_changed(t, self.outputs.pin(t, gpio, bool(level)))
        elif msg["msg"] == "pwm" and self.outputs is not None:
            mask, duty, freq = _gpios(msg), float(msg["duty"]), float(msg["freq"])
            self._outputs_changed(t, self.outputs.pwm(t, mask, duty, freq))
        elif msg["msg"] == "rmt" and self.outputs is not None:
            words = bytes.fromhex(str(msg["symbols"]))
            mask, tick = _gpios(msg), float(msg["tick_ns"])
            self._outputs_changed(t, self.outputs.rmt(t, mask, words, tick))
        elif msg["msg"] == "power":
            cpu, radio = str(msg["cpu"]), str(msg["radio"])
            text = f"CPU {cpu}, radio {radio}"
            self.log.event(t, "power", text, show=False, cpu=cpu, radio=radio)
            if self.energy is not None:
                self.energy.power(t, cpu, radio)
        elif msg["msg"] == "i2c" and self.sensors is not None:
            bus, addr, data = int(msg["bus"]), int(msg["addr"]), bytes.fromhex(str(msg["data"]))
            self._display(t, self.sensors.write(t, bus, addr, data))
            chip = self.sensors.by_address.get((bus, addr))
            if self.outputs is not None and chip is not None:
                driven = self.outputs.drive(t, chip.id, chip.feeds(), chip.feed_hz)
                self._outputs_changed(t, driven)
        elif msg["msg"] == "spi" and self.sensors is not None:
            data = bytes.fromhex(str(msg["data"]))
            self._display(t, self.sensors.spi(t, data, self.out_levels))
        elif msg["msg"] == "i2s" and self.outputs is not None:
            data = bytes.fromhex(str(msg["data"]))
            fmt = int(msg["rate"]), int(msg["bits"]), int(msg["channels"])
            self._outputs_changed(t, self.outputs.i2s(t, int(msg["port"]), *fmt, data))
        elif msg["msg"] == "logic" and self.outputs is not None:
            self._outputs_changed(t, self.outputs.told(msg))
        elif msg["msg"] == "uart" and self.outputs is not None:
            data = bytes.fromhex(str(msg["data"]))
            changed = self.outputs.uart(t, int(msg["uart"]), data)
            self._outputs_changed(t, changed)
            for part in changed:
                self._display(t, part)

    def _display(self, t: int, display: Any) -> None:
        """A screen whose picture changed: the log and the web UI."""
        if display is None:
            return
        frame = display.frame()
        self.log.event(t, "display", None, show=False, part=display.id, **(frame or {}))
        if self.api is not None:
            self.api.broadcast({"msg": "display", "part": display.id, "t_ns": t, **(frame or {})})

    def _outputs_changed(self, t: int, changed: list[Any]) -> None:
        """Parts the firmware just changed: the timeline, the web UI, the energy."""
        if self.energy is not None:
            self.energy.advance(t)  # up to now with what they drew before
        for part in changed:
            text = part.text()
            self.output_times[part.id].append(t)
            if hasattr(part, "screen"):
                self.screens[part.id].append((t, part.screen()))
            state = {"type": part.type, "shows": text, **part.state()}
            self.log.event(t, "output", f"{part.id} {text}", part=part.id, **state)
            if self.view:
                self.view.output(t, part.id, text)
            if self.api is not None:
                self.api.broadcast({"msg": "output", "part": part.id, "t_ns": t, "state": state})

    def mqtt_message(self, message: mqtt.Message) -> None:
        payload = message.payload.decode("utf-8", "replace")
        retained = " (retained)" if message.retain else ""
        t = self.machine.net_time()
        text = _short(f"{message.topic}{retained} {payload}")
        self.mqtt_times.append(t)
        self.log.event(t, "mqtt", text, topic=message.topic, payload=payload, retain=message.retain)
        if self.view:
            self.view.mqtt(t, message.topic, text)

    def take(self, kind: str, value: Any) -> str | None:
        """Handle an inbox entry; 'stop' and 'exit' are left to the caller."""
        if kind == "exit":
            return "exit"
        if kind == "mqtt":
            self.mqtt_message(value)
            return None
        if kind == "ntp":
            self.log.event(value, "ntp", "answered with the simulated date")
            return None
        if kind == "bridge":
            self.bridge_event(value)
            return None
        if kind == "bridge-error":
            raise emulator.BridgeError(value)
        if kind == "api-open":
            self.hello(value)
            return None
        if kind == "api":
            self.command(*value)
            return None
        name = value.get("event")
        if name == "DOMIOT_SERIAL":
            self.serial_event(value["data"])
        elif name == "DOMIOT_WAKE":
            self.wake(value["data"])
        elif name == "STOP":
            return "stop"
        return None

    # --- At each pause --------------------------------------------------------------

    def apply_actions(self, now: int) -> None:
        while self.pending and self.pending[0].action.t_ns <= now:
            self.play_pin(now, self.pending.pop(0))

    def play_pin(self, now: int, p: PinAction) -> None:
        """An action reaches the machine: a pin's level, or what its part does instead."""
        self.kicked = True
        ref = p.action.ref
        if p.sound is not None:
            port, rate, samples = p.sound
            self.machine.i2s_in(port, rate, samples)
            seconds = len(samples) / 2 / rate
            text = f"{ref} (I2S{port}, {seconds:.1f} s at {rate} Hz)"
            self._played(now, ref, text, i2s=port, seconds=seconds)
        elif p.pulses is not None:
            gpio, pulses = p.pulses
            self.machine.rmt_in(gpio, pulses)
            ms = sum(abs(x) for x in pulses) / 1e6
            text = f"{ref} ({self.board.pin_name(gpio)}, {len(pulses)} pulses, {ms:.0f} ms)"
            self._played(now, ref, text, pin=gpio, pulses=len(pulses))
        elif p.card is not None:
            part_id, uid = p.card
            if self.sensors is not None:
                self.sensors.hold_card(part_id, uid)
                self.sensors.feed(self.machine, now)
            text = f"{ref} ({'card ' + uid if uid else 'no card'} on the reader)"
            self._played(now, ref, text, card=uid)
        elif p.place is not None:
            part_id, position = p.place
            self.placed[p.action.target] = p.action.action
            if self.sensors is not None:
                self.sensors.place(part_id, position)
            if self.outputs is not None:
                self.outputs.place(part_id, position)
            self.feed_i2c(now)
            self._played(now, ref, ref)
        elif p.uart >= 0:
            self.machine.uart_in(p.uart, p.data)
            text = f"{ref} (UART{p.uart} {p.data.hex(' ')})"
            self._played(now, ref, text, uart=p.uart, data=p.data.hex())
        else:
            self.machine.set_pin(p.pin, p.level)
            self.levels[p.pin] = p.level
            if self.energy is not None:
                self.energy.pin(now, p.pin, p.level)
            if not p.more:  # else one of several moves: the action is said once
                text = f"{ref} ({self.board.pin_name(p.pin)} {'high' if p.level else 'low'})"
                self._played(now, ref, text, pin=p.pin, level=int(p.level))

    def _played(self, now: int, ref: str, text: str, **data: Any) -> None:
        self.applied.append((now, ref))
        self.log.event(now, "scenario", text, action=ref, **data)
        if self.view:
            self.view.scenario(now, ref)

    def settle(self) -> None:
        """While the machine is paused, only MQTT messages can still come: the broker
        runs on a thread of its own, and a message the firmware sent just before
        sleeping may land after the pause. Take those already here, so that they
        count in the awake period that sent them; keep anything else for later."""
        while True:
            try:
                kind, value = self.inbox.get_nowait()
            except queue.Empty:
                return
            if kind == "mqtt":
                self.mqtt_message(value)
            else:
                self.deferred.append((kind, value))

    def home_assistant(self, t: int) -> None:
        """Move Home Assistant's clock to t, never past QEMU's next event: the caller
        gives that one. Then log the notifications it created meanwhile."""
        ha = self.services.ha if self.services is not None else None
        if ha is None or self.start_unix_ns is None:
            return
        real = time.monotonic()
        assert self.services is not None
        # What the firmware sent before now reaches Home Assistant before its clock
        # moves on (Mosquitto hands messages over in order)
        sync = self.services.sync()
        try:
            quiet = self.esphome and self.chip != "awake"
            self.ha_steps += ha.advance((self.start_unix_ns + t) / 1e9, sync, quiet)
            notes = ha.notifications()
            states = ha.states() if self.follow_states else []
        except (services.ServiceError, OSError) as exc:
            raise HomeAssistantGone(str(exc)) from None
        self.ha_seconds += time.monotonic() - real
        self.ha_events(states, notes)

    def ha_events(self, states: list[Any], notes: list[Any]) -> None:
        """Home Assistant's state changes and notifications since its last move, into
        the log and the checks."""
        self.moved = (self.moved[0], time.monotonic())  # Home Assistant's time is not a stall
        assert self.start_unix_ns is not None
        for change in states:
            at = round(change.t_unix * 1e9) - self.start_unix_ns
            if at < 0:
                continue  # restored at start-up
            self.ha_state_times.append(at)
            self.ha_values[change.entity_id].append((at, change.new))
            text = _short(f"{change.entity_id}: {change.old or '-'} -> {change.new}")
            self.log.event(
                at, "ha", text, entity_id=change.entity_id, old=change.old, new=change.new,
            )  # fmt: skip
            if self.view:
                self.view.notification(at, text)
        for note in notes:
            at = round(note.t_unix * 1e9) - self.start_unix_ns
            early = at < 0  # Home Assistant's start-up, before the scenario
            title = f"{note.title}: " if note.title else ""
            text = _short(
                f"notification {title}{' '.join(note.message.split())}"
                + (" (at start-up)" if early else "")
            )
            at = max(0, at)
            if not early:
                self.ha_times.append(at)
            self.log.event(
                at, "ha", text, notification_id=note.notification_id,
                title=note.title, message=note.message, start_up=early,
            )  # fmt: skip
            if self.view:
                self.view.notification(at, text)

    def asleep(self, now: int) -> int:
        """Pause-on-sleep: the chip is falling asleep."""
        self.finish_lines()
        machine, label = self.machine, self.log.clock.label
        sleep_state = machine.rtc("sleep-state")
        self.chip = str(sleep_state)
        deadline = machine.rtc("wake-deadline-ns")
        high, low = machine.rtc("wake-gpio-high"), machine.rtc("wake-gpio-low")
        if self.services is not None:
            self.services.sync()
        self.settle()
        ways, short = [], []
        if deadline >= 0:
            ways.append(f"in {span(deadline - now)} ({label(deadline)})")
            short.append(f"in {span(deadline - now)}")
        if high:
            ways.append(f"when {runview.pins_text(high)} goes high")
        if low:
            ways.append(f"when {runview.pins_text(low)} goes low")
        short += ways[1:] if deadline >= 0 else ways
        self.log.event(
            now,
            "chip",
            f"{sleep_state}, wakes {' or '.join(ways) or 'never'}",
            state=sleep_state,
            wake_deadline_ns=deadline,
            wake_gpio_high=high,
            wake_gpio_low=low,
        )
        if self.view:
            self.view.sleep(now, f"{sleep_state}, wakes {' or '.join(short) or 'never'}")
        return int(deadline)

    def arm(self, now: int) -> int:
        """Arm the time gate at the next action or the end (or the API's next stop);
        that time."""
        target = min([p.action.t_ns for p in self.pending] + [self.duration])
        if self.hold is not None and self.hold > now:
            target = min(target, self.hold)
        if self.api is not None:
            target = min(target, self.check_in(now))
        if self.sensors is not None and (self.kicked or self.chip == "awake"):
            target = min(target, now + self.sensors.slice_ns)  # the tables follow the world
        moving = self.outputs.slice_ns if self.outputs is not None else None
        if moving is not None and (self.kicked or self.chip == "awake"):
            target = min(target, now + moving)
        ha = self.services.ha if self.services is not None else None
        if self.esphome and ha is not None and (self.kicked or self.chip == "awake"):
            target = min(target, now + HA_SLICE_NS)
        self.wants = target
        if self.conductor is not None:
            target = min(target, max(self.conductor.limit, now))
        if target > now:
            self.machine.gate(target)
        return target

    def check_in(self, now: int) -> int:
        """With the API: the next stop for its commands and its speed."""
        nxt = 1 << 62
        if self.speed is not None:
            nxt = now + max(1, round(self.speed * PACE_REAL_S * 1e9))
        if self.kicked or self.chip == "awake":
            return min(nxt, now + API_SLICE_NS)
        deadline = int(self.machine.rtc("wake-deadline-ns"))
        if deadline >= now:  # a second after the timer wakes it
            nxt = min(nxt, deadline + API_SLICE_NS)
        return nxt

    def watch(self) -> None:
        """Stop when the virtual clock has not moved for stall_s of real time."""
        if not self.stall_s:
            return
        real = time.monotonic()
        if real < self.next_probe:
            return
        self.next_probe = real + min(5.0, self.stall_s / 4)
        with contextlib.suppress(emulator.Unresponsive):  # a stuck QEMU: no progress
            self.progressed(self.machine.clock(timeout=max(1.0, min(10.0, self.stall_s / 2))))
        still = time.monotonic() - self.moved[1]
        if still >= self.stall_s:
            raise Stalled(f"{still:.0f}")

    # --- The run --------------------------------------------------------------------

    def play(self, qemu: Path, flash: Path, efuse: Path) -> int:
        opts, log = self.opts, self.log
        listener = emulator.QmpListener("the bridge" if opts.link == "bridge" else "QMP")
        assert self.services is not None
        cmd = emulator.qemu_command(
            qemu,
            flash,
            efuse,
            listener.port,
            opts.seed,
            opts.qemu_args,
            nic=services.nic(self.services.redirects),
            link=opts.link,
            chip=self.chip_spec,
        )
        (log.folder / "qemu-command.txt").write_text(" ".join(cmd) + "\n", encoding="utf-8")
        log.event(
            0,
            "start",
            None,
            show=False,
            format=LOG_FORMAT,
            project=self.plan.project.get("name"),
            scenario=self.plan.name,
            duration_ns=self.duration,
            fast_idle=opts.fast_idle,
            link=opts.link,
            timezone=self.plan.scenario.get("timezone"),
            wifi_ssid=self.wifi_env.get("DOMIOT_WIFI_SSID"),
        )
        self.machine = emulator.Machine(
            cmd,
            self.inbox,
            listener,
            log.folder / "qemu.log",
            env=self.wifi_env,
            link=opts.link,
            chip=self.chip_spec,
        )
        self.started = time.monotonic()
        try:
            ended = self._loop()
        except KeyboardInterrupt:
            log.say(f"Interrupted at {log.clock.label(self.now)}.")
            return 130
        except StoppedByApi:
            log.say(f"Stopped by the API at {log.clock.label(self.now)}.")
            return 130
        except Stalled as exc:
            return self.stuck(f"the virtual clock has not moved for {exc} s of real time")
        except HomeAssistantGone as exc:
            log.say(f"Home Assistant stopped answering at {log.clock.label(self.now)}: {exc}")
            return 1
        except emulator.Unresponsive as exc:
            return self.stuck(f"the emulator stopped answering ({exc})")
        except emulator.BridgeError as exc:
            log.say(
                f"The emulator refused a message from domiot at {log.clock.label(self.now)}: {exc}"
            )
            return 1
        except (RuntimeError, OSError):  # QMP gone: QEMU stopped or crashed
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.machine.proc.wait(timeout=5)
            if self.machine.alive():
                raise
            return self.stopped()
        finally:
            self.finish_lines()
            self.machine.close()
            if self.conductor is not None:
                self.conductor.done(self)
        if ended and self.conductor is not None:
            self.conductor.finish(self)  # Home Assistant's last move, for all the checks
        return self.summary() if ended else self.stopped()

    def _loop(self) -> bool:
        """Play until the end (True) or until QEMU exits (False)."""
        machine = self.machine
        raw_uarts = self.outputs.raw_uarts() if self.outputs else None
        told = wiring.wiring(self.plan.project) if self.chip_spec.own else None
        machine.setup(self.opts.fast_idle, raw_uarts, told)
        for pin, level in rest_levels(self.plan.project).items():
            machine.set_pin(pin, level)
            self.levels[pin] = level
            if self.energy is not None:
                self.energy.pins[pin] = level
        self.fired = machine.gate_fired()
        self.between(0)
        self.arm(0)
        if self.conductor is None:
            self.home_assistant(0)
        self.feed_adc()
        self.feed_i2c(0)
        self.go()
        while True:
            try:
                kind, value = self.deferred.pop(0) if self.deferred else self.inbox.get(timeout=0.5)
            except queue.Empty:
                self.watch()
                continue
            what = self.take(kind, value)
            if what == "exit":
                return False
            if what != "stop":
                self.watch()
                continue
            # Every line written before the pause is already here: the emulator
            # sends them before the STOP event, in the same stream
            now = machine.clock()
            self.progressed(now)
            self.now = max(self.now, now)
            self.kicked = False
            deadline = None
            if machine.gate_fired() != self.fired:  # the gate: an action, the end, the API
                self.fired = machine.gate_fired()
                self.apply_actions(now)
                if now >= self.duration and self.opts.ui and self.api is not None:
                    # The UI: the end of the scenario is a pause; the page offers more
                    # days (extend) or the end of the run (resume)
                    self.home_assistant(self.duration)
                    self.at_end = self.paused = True
                    self.between(now)
                    self.at_end = False
                if now >= self.duration:
                    self._drain()
                    if self.conductor is None:
                        self.home_assistant(self.duration)
                    return True
                moves = self.outputs is not None and self.outputs.slice_ns is not None
                if (self.api is not None or self.sensors is not None or moves) and (
                    self.chip_spec.sleep
                ):
                    # A chip without the sleep port (the S3) has no sleep state: awake
                    self.chip = str(machine.rtc("sleep-state"))
            else:
                deadline = self.asleep(now)
            self.between(now)
            gate = self.arm(now)
            # Home Assistant goes as far as the chip's next move: now, or while the
            # chip sleeps, its wake-up (the timer, or the gate's next action)
            wakes = now
            if not self.kicked and self.chip != "awake":
                if deadline is None:
                    deadline = int(machine.rtc("wake-deadline-ns"))
                wakes = min(gate, deadline) if deadline >= 0 else gate
            if self.conductor is None:
                self.home_assistant(max(now, wakes))
            elif now >= self.conductor.limit:
                # The other devices catch up; Home Assistant follows them all. A
                # sleeping chip wants to go on until its wake-up
                asleep = not self.kicked and self.chip != "awake"
                if asleep and deadline is not None and deadline > now:
                    self.wants = min(self.wants, deadline)
                self.conductor.reached(self, now)
                gate = self.arm(now)
            self.feed_adc()
            self.feed_i2c(wakes)
            self.go()

    def send_samples(self) -> None:
        """The battery's new hourly samples, to the API's clients (the UI's curve)."""
        model = self.energy
        if self.api is None or model is None or len(model.samples) <= self.samples_sent:
            return
        new = model.samples[self.samples_sent :]
        self.api.broadcast({
            "msg": "battery", "from": self.samples_sent,
            "samples": [[x.t_ns, round(x.soc, 3), round(x.voltage, 4)] for x in new],
        })  # fmt: skip
        self.samples_sent = len(model.samples)

    def go(self) -> None:
        self.send_samples()
        if self.api is not None and self.paused_at is not None:
            self.paused_at = None
            self.api.broadcast({"msg": "resumed", "t_ns": self.now})
        self.moved = (self.moved[0], time.monotonic())  # a pause is not a stall
        self.machine.resume()

    # --- The control API (M4) --------------------------------------------------------

    def play_injected(self, now: int) -> None:
        """The API's actions. An encoder's edges keep their pace, one detent after the
        other however fast the client asks for them. A quick click presses and releases
        a button between two stops, or within a few milliseconds: the program still sees
        it pressed for a while, then released for a while before the next press."""
        for p in self.injected:
            target = p.action.target
            sprung = controls.springs_back(p.action.action)
            step = controls.CLICK_NS if sprung else controls.STEP_NS
            busy = self.busy.get(target, -step - 1)
            if not p.more and busy + (step if sprung else 0) < now:
                self.play_pin(now, p)
                if sprung:
                    self.busy[target] = now
                continue
            self.busy[target] = (busy if sprung and busy + step >= now else max(busy, now)) + step
            action = dataclasses.replace(p.action, t_ns=self.busy[target])
            self.pending.append(dataclasses.replace(p, action=action))
            self.pending.sort(key=lambda q: q.action)
        self.injected.clear()

    def between(self, now: int) -> None:
        """At a stop: the API's actions, its pauses and its speed."""
        if self.api is None:
            return
        self.play_injected(now)
        if self.stop_asked:
            raise StoppedByApi
        if self.hold is not None and now >= self.hold:
            self.hold = None
            self.paused = True
        if self.pause_asked:
            self.pause_asked = False
            self.paused = True
        while True:
            if self.paused and self.paused_at is None:
                self.paused_at = now
                self.api.broadcast({
                    "msg": "paused", "t_ns": now, "time": self.log.clock.label(now),
                    "at_end": self.at_end,
                })  # fmt: skip
            wait = self.pace_wait(now)
            if not self.paused and wait <= 0:
                break
            try:
                kind, value = self.inbox.get(timeout=0.5 if self.paused else min(0.5, wait))
            except queue.Empty:
                continue
            if kind in ("api", "api-open"):
                self.take(kind, value)
                self.play_injected(now)  # at once: the machine is stopped
                if self.stop_asked:
                    raise StoppedByApi
            elif kind == "mqtt":
                self.mqtt_message(value)
            else:
                self.deferred.append((kind, value))
        if self.paused_at is not None and self.speed is not None:
            self.pace = (now, time.monotonic())

    def extend(self, days: Any) -> dict[str, Any]:
        """More days after the scenario's end: its repeated events go on ("every day at
        10:12"), its one-off ones do not come back."""
        if not control.is_number(days) or not 0 < days <= 365:
            raise control.ApiError("extend: days is a number above 0, up to 365")
        old = self.duration
        new = old + round(days * grammar.DAY)
        on_pins, later = plan(self.plan.project, expand(self.plan.scenario, new))
        self.pending += [p for p in on_pins if p.action.t_ns >= old]
        self.pending.sort(key=lambda p: p.action)
        more = [a for a in later if a.t_ns >= old]
        if self.energy is not None:
            weather = [a for a in more if a.target == "weather"]
            self.energy.schedule_weather((a.t_ns, a.action, a.length_ns) for a in weather)
            more = [a for a in more if a.target != "weather"]
        self.plan.later += more
        self.duration = self.plan.duration = new
        self.log.event(self.now, "extend", None, show=False, duration_ns=new, days=days)
        self.log.say(f"{self.log.clock.label(self.now)}  run       {days:g} more day(s), "
                     f"to {self.log.clock.label(new)}")  # fmt: skip
        if self.at_end:
            self.paused = self.pause_asked = False
        return {"duration_ns": new, "time": self.log.clock.label(new)}

    def pace_wait(self, now: int) -> float:
        """Real seconds to wait before the machine may go on at the API's speed."""
        if self.speed is None:
            return 0.0
        since, real = self.pace
        return (now - since) / 1e9 / self.speed - (time.monotonic() - real)

    def parts(self) -> list[dict[str, Any]]:
        """The parts on a pin the run drives, their actions and their state now."""
        parts = []
        for part in self.plan.project.get("parts") or []:
            if part.get("type") in controls.TYPES:
                parts.append({
                    "id": part["id"], "type": part["type"], "pin": None,
                    "actions": controls.actions(part), "level": None,
                    "state": self.placed.get(str(part["id"])),
                    **({"closed": controls.closed(part, self.levels)}
                       if part["type"] == "dip_switch" else {}),
                })  # fmt: skip
                continue
            names = list(PIN_ACTIONS.get(str(part.get("type")), {}))
            through = catalogue.feeds(part).get("pin")
            if not names or not (through or "pin" in part):
                continue
            actions = [Action(0, 0, str(part["id"]), name, -1) for name in names]
            on_pins, _ = plan(self.plan.project, actions)
            pin = None if through else catalogue.pin_number(part["pin"])
            level = self.levels.get(pin) if pin is not None else None
            if through:  # as the last action left it, else at rest
                moved = self.placed.get(str(part["id"]))
                level = next((p.level for p in on_pins if p.action.action == moved),
                             not active_high(part))  # fmt: skip
            now = next((p.action.action for p in on_pins if p.level == level), None)
            parts.append({
                "id": part["id"], "type": part["type"], "pin": pin,
                "pin_name": ".".join(filter(None, through)) if through else part["pin"],
                "actions": names,
                "level": None if level is None else int(level), "state": now,
            })  # fmt: skip
        return parts

    def state(self, samples_from: int = 0) -> dict[str, Any]:
        label = self.log.clock.label
        scenario = self.expected if self.opts.actions == "api" else self.pending
        state: dict[str, Any] = {
            "api": control.VERSION,
            "project": self.plan.project.get("name"),
            "scenario": self.plan.name,
            "duration_ns": self.duration,
            "t_ns": self.now,
            "time": label(self.now),
            "paused": self.paused_at is not None,
            "at_end": self.at_end,
            "speed": self.speed,
            "hold_ns": self.hold,
            "actions": self.opts.actions,
            "chip": self.chip,
            "next_actions": [
                {"t_ns": p.action.t_ns, "time": label(p.action.t_ns), "action": p.action.ref}
                for p in scenario
                if not p.more
            ],
            "played": len(self.applied),
            "counts": dict(self.log.counts),
            "parts": self.parts(),
            "world": {
                name: {"value": round(value, 3), "set": self.world.is_set(name)}
                for name, value in self.world.all_at(self.now).items()
            },
        }
        if self.sensors is not None:
            state["displays"] = self.sensors.displays()
            state["sensors"] = self.sensors.readings(self.now)
        if self.outputs is not None:
            state["outputs"] = self.outputs.states()
            if terminals := self.outputs.displays():
                state["displays"] = {**state.get("displays", {}), **terminals}
        if self.energy is not None:
            model = self.energy
            state["battery"] = {
                "part": model.battery_id,
                "soc_pct": round(model.soc(), 3),
                "voltage_v": round(model.voltage(), 4),
                "samples_from": samples_from,
                # (t_ns, state of charge %, voltage V) once per simulated hour
                "samples": [
                    [x.t_ns, round(x.soc, 3), round(x.voltage, 4)]
                    for x in model.samples[max(0, samples_from) :]
                ],
            }
        return state

    def hello(self, conn: wsock.Connection) -> None:
        assert self.api is not None
        self.api.send(conn, {"msg": "hello", **self.state()})

    def command(self, conn: wsock.Connection, message: dict[str, Any]) -> None:
        assert self.api is not None
        mid, cmd = message.get("id"), message.get("cmd")
        try:
            data = self.do(cmd, message)
        except control.ApiError as exc:
            self.api.refuse(conn, mid, str(exc))
            return
        self.api.reply(conn, mid, **data)

    def do(self, cmd: Any, message: dict[str, Any]) -> dict[str, Any]:
        if cmd in ("hello", "state"):
            since = message.get("samples_from", 0)
            return {"state": self.state(since if isinstance(since, int) else 0)}
        if cmd == "pause":
            if self.paused_at is None:
                self.paused = self.pause_asked = True
            return {}
        if cmd in ("resume", "finish"):  # at the end of the scenario: the run ends
            self.paused = self.pause_asked = False
            self.hold = None
            return {}
        if cmd == "extend":
            return self.extend(message.get("days"))
        if cmd == "run_until":
            return self._run_until(message.get("t"))
        if cmd == "speed":
            return self._set_speed(message.get("x"))
        if cmd == "trigger":
            return self._trigger(str(message.get("action") or ""))
        if cmd == "set":
            return self._set_world(str(message.get("quantity") or ""), message.get("value"))
        if cmd == "type":
            return self._type(str(message.get("part") or ""), message.get("text"))
        if cmd == "stop":
            self.stop_asked = True
            return {}
        raise control.ApiError(f"unknown command {cmd!r} ({', '.join(control.COMMANDS)})")

    def _run_until(self, when: Any) -> dict[str, Any]:
        label = self.log.clock.label
        t = control.parse_time(when, self.log.clock, self.now)
        if t <= self.now:
            raise control.ApiError(f"{label(t)} is not after the run's time ({label(self.now)})")
        if t > self.duration:
            raise control.ApiError(f"{label(t)} is after the end ({label(self.duration)})")
        self.hold = t
        self.paused = self.pause_asked = False
        return {"t_ns": t, "time": label(t)}

    def _set_speed(self, x: Any) -> dict[str, Any]:
        if x in (None, "max"):
            self.speed = None
        elif control.is_number(x) and x > 0:
            self.speed = min(float(x), MAX_SPEED)
            self.pace = (self.now, time.monotonic())
        else:
            raise control.ApiError("speed: x is a number above 0, or null for at once")
        return {"speed": self.speed}

    def _trigger(self, ref: str) -> dict[str, Any]:
        target, _, name = ref.partition(".")
        on_pins, _later = plan(self.plan.project, [Action(self.now, 0, target, name, -1)])
        if not target or not name or not on_pins:
            raise control.ApiError(
                f"{ref!r} is not an action of a part on a pin (for example reed_trappe.open)"
            )
        self.injected.extend(on_pins)
        return {"action": ref}

    def _set_world(self, name: str, value: Any) -> dict[str, Any]:
        """A quantity of the world by hand (the studio's sliders); null: the scenario's."""
        if value is not None and not control.is_number(value):
            raise control.ApiError("set: value is a number, or null for the scenario's")
        try:
            self.world.set(name, None if value is None else float(value), self.now)
        except WorldError as exc:
            raise control.ApiError(str(exc)) from None
        shown = "back to the scenario" if value is None else f"{value:g} {QUANTITIES[name]}"
        self.log.event(self.now, "world", f"{name} {shown}", quantity=name, value=value)
        return {"quantity": name, "value": value}

    def _type(self, pid: str, text: Any) -> dict[str, Any]:
        """Text typed on a terminal's keyboard (the Minitel, M10)."""
        parts = self.plan.project.get("parts") or []
        part = next((p for p in parts if p.get("id") == pid), None)
        if part is None or part.get("type") != "minitel":
            raise control.ApiError(f"type: {pid!r} is not a Minitel of the project")
        if not isinstance(text, str) or not text or len(text) > 256:
            raise control.ApiError("type: text is 1 to 256 characters")
        data = minitel.Model.typed(text)
        action = Action(self.now, 0, pid, "type", -1)
        self.injected.append(PinAction(action, -1, False, int(part.get("uart", 2)), data))
        return {"part": pid, "bytes": len(data)}

    def _drain(self) -> None:
        """What was already received before the end."""
        for kind, value in self.deferred:
            self.take(kind, value)
        self.deferred.clear()
        while True:
            try:
                kind, value = self.inbox.get_nowait()
            except queue.Empty:
                return
            self.take(kind, value)

    # --- After ----------------------------------------------------------------------

    def _last_lines(self) -> None:
        if self.tail:
            self.log.say("Last serial lines:")
            for line in self.tail[-10:]:
                self.log.say(f"  | {line}")

    def stopped(self) -> int:
        self.log.say(f"The emulator stopped{self.machine.messages() or '.'}")
        self._last_lines()
        return 1

    def stuck(self, why: str) -> int:
        """The watchdog: the machine runs but the simulation does not move."""
        label = self.log.clock.label(self.now)
        self.log.event(self.now, "stall", None, show=False, why=why)
        self.log.say(
            f"The simulation is stuck at {label}: {why}. domiot stopped it "
            f"(--stall sets how long to wait, 0 waits for ever)."
        )
        if messages := self.machine.messages():
            self.log.say(f"The emulator was still running{messages}")
        self._last_lines()
        return 1

    def summary(self) -> int:
        log, duration = self.log, self.duration
        if self.view:
            self.view.end(duration)
        elapsed = time.monotonic() - self.started
        later = {a.ref: waits_for(self.plan.project, a) for a in self.plan.later}
        model = self.energy
        if model is not None:
            model.finish(duration)
            model.write_csv(log.folder / "energy.csv", log.clock.label)
            self.send_samples()
            mean = sum(w.charge_mas for w in model.wakes) / max(1, len(model.wakes))
            log.event(
                duration, "energy", None, show=False, battery=model.battery_id,
                soc_start=round(model.samples[0].soc, 3), soc_end=round(model.soc(), 3),
                min_voltage=round(model.min_voltage, 4), min_voltage_ns=model.min_voltage_ns,
                wake_charge_mas=round(mean, 3), wakes=len(model.wakes),
                calibrated=model.calibrated,
            )  # fmt: skip
        results = runchecks.evaluate(
            [str(c) for c in self.plan.scenario.get("checks") or []],
            self.applied + self.others,
            self.mqtt_times,
            duration,
            self.opts.broker != "none",
            log.clock.label,
            later,
            ha_times=self.ha_times if self.services and self.services.ha else None,
            ha_state_times=self.ha_state_times if self.services and self.services.ha else None,
            ha_values=self.ha_values if self.services and self.services.ha else None,
            world=self.world.at,
            output_times=self.output_times if self.outputs is not None else None,
            screens=dict(self.screens),
            quantity=model.quantity if model is not None else None,
            no_quantity=(self.energy_text or "").removeprefix("none: ") or None,
        )
        for result in results:
            log.event(
                duration,
                "check",
                None,
                show=False,
                check=result.text,
                status=result.status,
                detail=result.detail,
            )
        ha = self.services.ha if self.services is not None else None
        if ha is not None and ha.stop_names:
            top = ", ".join(f"{n} {c:,}" for n, c in ha.stop_names.most_common(3))
            log.event(duration, "ha_clock", None, show=False, stops=self.ha_steps, most=top)
        log.event(duration, "end", None, show=False, real_seconds=round(elapsed, 1))
        days = duration / grammar.DAY
        log.say()
        log.say(
            f"Done: {days:g} day(s) simulated in {_minutes(elapsed)} "
            f"(x{duration / grammar.S / max(elapsed, 0.001):,.0f} faster than real time)."
        )
        log.say(f"  deep sleeps        {log.counts['chip']}")
        if self.wakes:
            causes = ", ".join(f"{k} {v}" for k, v in sorted(self.wakes.items()))
            log.say(f"  wake-ups           {sum(self.wakes.values())} ({causes})")
        log.say(f"  scenario actions   {log.counts['scenario']}")
        log.say(f"  MQTT messages      {log.counts['mqtt']}")
        if self.services is not None and self.services.ha is not None:
            states = len(self.ha_state_times)
            notes = log.counts["ha"] - states
            changes = f", {states} state change(s) of ESPHome entities" if self.esphome else ""
            log.say(
                f"  Home Assistant     {notes} notification(s){changes}; its clock: "
                f"{self.ha_steps:,} stops, {_minutes(self.ha_seconds)}"
            )
            ha = self.services.ha if self.services is not None else None
            if ha is not None and ha.stop_names:
                top = ", ".join(f"{n} {c:,}" for n, c in ha.stop_names.most_common(3))
                log.say(f"  its clock stopped  most for {top}")
        if model is not None:
            for line in energy.summary_lines(model, log.clock.label):
                log.say(f"  {line}")
            log.say(f"  battery curve      {log.folder / 'energy.csv'}")
        if self.sensors is not None:
            for path in self.sensors.save_displays(log.folder):
                log.say(f"  display            {path}")
            for card in self.sensors.cards():
                try:
                    where, count = card.save(log.folder)
                except (fat.CardError, OSError) as exc:
                    log.say(f"  memory card        {card.id}: {exc}")
                else:
                    log.say(f"  memory card        {count} file(s) in {where}")
        if self.outputs is not None:
            for path in self.outputs.save_displays(log.folder):
                log.say(f"  display            {path}")
            for path in self.outputs.save_sounds(log.folder):
                log.say(f"  sound              {path}")
        if results:
            log.say("Checks of the scenario:")
            for result in results:
                log.say(result.line())
        log.say(f"Event log: {log.folder / 'events.jsonl'}")
        failed = sum(r.status == "failed" for r in results)
        if failed:
            log.say(f"{failed} check{'s' if failed > 1 else ''} failed.")
            return 1
        return 0


def _open_browser(url: str) -> bool:
    import webbrowser

    try:
        return webbrowser.open(url)
    except webbrowser.Error:
        return False


def _minutes(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.0f} s"
    return f"{int(seconds // 60)} min {int(seconds % 60):02d} s"
