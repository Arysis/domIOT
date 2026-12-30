"""The domiot command."""

from __future__ import annotations

import argparse
import contextlib
import os
import shlex
import sys
from collections.abc import Callable
from pathlib import Path

from . import __version__
from .logcompare import compare, domiot_lines
from .newproject import TEMPLATES
from .project import check_project
from .scenario import DAY, parse_duration

S = 10**9
CHIPS = tuple(TEMPLATES)


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _check_system(args: argparse.Namespace) -> int:
    from . import system

    data, devices, errors = system.load(Path(args.project))
    _, more = system.common_scenario(devices, None) if not errors else ("", [])
    # Several shared scenarios are fine here; domiot run --scenario picks one
    errors += [e for e in more if not e.startswith("choose a scenario")]
    for issue in errors:
        print(issue, file=sys.stderr)
    if errors:
        print(f"{_plural(len(errors), 'error')}.", file=sys.stderr)
        return 1
    print(f"System {data.get('name')!r}: {_plural(len(devices), 'device')}.")
    for d in devices:
        print(f"  - {d.name}: {d.project.get('name')!r} on {d.project.get('board')}, "
              f"{_plural(len(d.project.get('parts') or []), 'part')}")  # fmt: skip
    print("OK")
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    from . import system

    if system.is_system(Path(args.project)):
        return _check_system(args)
    result = check_project(args.project)
    for issue in result.issues:
        print(issue, file=sys.stderr)
    errors, warnings = len(result.errors), len(result.warnings)
    if errors or (args.strict and warnings):
        print(f"{_plural(errors, 'error')}, {_plural(warnings, 'warning')}.", file=sys.stderr)
        return 1
    project = result.project or {}
    print(
        f"Project {project.get('name')!r} on {project.get('board')}: "
        f"{_plural(len(project.get('parts') or []), 'part')}, "
        f"{_plural(len(result.scenarios), 'scenario')}."
    )
    for name, scenario in result.scenarios.items():
        days = parse_duration(scenario["duration"]) / DAY  # display only
        print(
            f"  - {name}: {days:g} day(s), "
            f"{_plural(len(scenario.get('events') or []), 'event rule')}, "
            f"{_plural(len(scenario.get('checks') or []), 'check')}"
        )
    print(f"OK, {_plural(warnings, 'warning')}" if warnings else "OK")
    return 0


def _cmd_compare_logs(args: argparse.Namespace) -> int:
    simulated = Path(args.simulated).read_text(encoding="utf-8", errors="replace")
    real = Path(args.real).read_text(encoding="utf-8", errors="replace")
    differences = compare(simulated, real, args.sleep_tolerance)
    for difference in differences:
        print(difference)
    if differences:
        print(f"{_plural(len(differences), 'difference')}.", file=sys.stderr)
        return 1
    print(f"Same {_plural(len(domiot_lines(simulated)), '[domiot] line')}.")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    from . import stopping
    from .run import Options, run

    stopping.as_interrupt()  # the studio's Stop: the containers go too
    return run(
        Options(
            project=Path(args.project),
            scenario=args.scenario,
            free=args.free,
            days=args.days,
            qemu=args.qemu,
            flash=Path(args.flash) if args.flash else None,
            env=args.env,
            build=not args.no_build,
            out=Path(args.out) if args.out else None,
            seed=args.seed,
            serial=args.serial,
            details=args.details,
            broker="none" if args.no_broker else args.broker,
            home_assistant=args.home_assistant,
            stall_s=args.stall,
            fast_idle=args.idle == "fast",
            link=args.link,
            qemu_args=shlex.split(args.qemu_args or ""),
            api=args.api or args.paused or args.actions == "api" or args.ui,
            paused=args.paused or args.ui,
            actions=args.actions,
            ui=args.ui,
            browser=not args.no_browser,
        )
    )


def _ctl_time(text: str) -> int | str:
    return int(text) if text.isdigit() else text


def _cmd_ctl(args: argparse.Namespace) -> int:
    """Drive a run that has the API (domiot run --api)."""
    import json

    from . import api, wsock

    try:
        path = api.find_file(Path(args.project), Path(args.run) if args.run else None)
        if args.command == "ui":
            link = json.loads(path.read_text(encoding="utf-8")).get("ui")
            if not link:
                print("This run has no web UI: start it with domiot run --ui", file=sys.stderr)
                return 1
            print(link)
            return 0
        client = api.Client.from_file(path)
    except (api.ApiError, OSError, wsock.HandshakeError, ValueError) as exc:
        print(f"Cannot reach the run: {exc}", file=sys.stderr)
        return 1
    try:
        if args.command == "events":
            while True:
                message = client.next()
                if message.get("msg") == "event":
                    event = message["event"]
                    rest = {
                        k: v for k, v in event.items() if k not in ("t_ns", "time", "wall", "kind")
                    }
                    print(
                        f"{event['time']}  {event['kind']:<8}  {json.dumps(rest, ensure_ascii=False)}"
                    )
                elif message.get("msg") == "end":
                    print(f"end, code {message.get('code')}")
                    return 0
                elif message.get("msg") in ("paused", "resumed"):
                    print(f"{message.get('time', '')}  {message['msg']}".strip())
        value = args.value or []
        if args.command == "run-until":
            argv: dict[str, object] = {"t": _ctl_time(" ".join(value))}
        elif args.command == "speed":
            argv = {"x": None if value in ([], ["max"]) else float(value[0])}
        elif args.command == "trigger":
            argv = {"action": value[0] if value else ""}
        elif args.command == "type":
            # domiot ctl type minitel "1" : text typed on the Minitel's keyboard
            argv = {"part": value[0] if value else "", "text": " ".join(value[1:])}
        else:
            argv = {}
        reply = client.call(args.command.replace("-", "_"), **argv)
        if args.command == "run-until" and args.wait:
            paused = client.wait("paused")
            print(f"paused at {paused['time']}")
            return 0
        for key in ("msg", "id", "ok"):
            reply.pop(key, None)
        print(json.dumps(reply.get("state", reply), indent=2, ensure_ascii=False))
        return 0
    except api.ApiError as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 1
    except (wsock.Closed, OSError):
        print("The run ended.", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"Bad value: {exc}", file=sys.stderr)
        return 2
    finally:
        client.close()


def _cmd_example(args: argparse.Namespace) -> int:
    from . import examples

    if not args.name:
        for name in examples.names():
            print(name)
        return 0
    dest = Path(args.dir or args.name)
    try:
        examples.copy(args.name, dest)
    except examples.ExampleError as exc:
        print(f"Cannot copy: {exc}", file=sys.stderr)
        return 1
    print(f"Copied the example {args.name} to {dest}. Run it with: domiot run {dest}")
    return 0


def _cmd_new(args: argparse.Namespace) -> int:
    from . import newproject

    dest = Path(args.dir)
    if args.firmware is None:
        args.firmware = "esphome" if args.chip in newproject.FIRMWARES["esphome"] else "arduino"
    try:
        newproject.create(dest, chip=args.chip, name=args.name, firmware=args.firmware)
    except newproject.NewProjectError as exc:
        print(f"Cannot create the project: {exc}", file=sys.stderr)
        return 1
    print(
        f"Created the project in {dest}: a push button and a LED on an "
        f"{newproject.TEMPLATES[args.chip].board}, in "
        f"{'C++ (Arduino): firmware/src/main.cpp' if args.firmware == 'arduino' else 'ESPHome'}.\n"
        f"Check it with: domiot check {dest}\n"
        + (
            f"Send it to the board from: domiot studio {dest.resolve().parent}"
            if args.chip == "esp8266"
            else f"Run it with: domiot run {dest} --ui"
        )
    )
    return 0


def _serve(close: Callable[[], None]) -> None:
    """Wait for Ctrl+C (or docker stop), then close the server."""
    import time

    from . import stopping

    try:
        stopping.as_interrupt()
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        close()


def _cmd_studio(args: argparse.Namespace) -> int:
    import webbrowser

    from . import editor, studio

    root = Path(args.dir).resolve()
    if root.exists() and not root.is_dir():
        print(f"{root} is not a folder", file=sys.stderr)
        return 1
    root.mkdir(parents=True, exist_ok=True)
    password = None
    if args.password_file:
        password = Path(args.password_file).read_text(encoding="utf-8").strip()
    elif args.public_url:
        password = os.environ.get("DOMIOT_STUDIO_PASSWORD") or None
    if args.public_url and not password:
        print("A studio on a server needs a password: DOMIOT_STUDIO_PASSWORD or "
              "--password-file", file=sys.stderr)  # fmt: skip
        return 1
    try:
        server = editor.Server(
            None, port=args.port, run_args=shlex.split(args.run_args or ""),
            workspace=studio.Workspace(root), public_url=args.public_url, password=password,
            build_ahead=not args.no_build_ahead,
        )  # fmt: skip
    except editor.EditorError as exc:
        print(f"Cannot start the studio: {exc}", file=sys.stderr)
        return 1
    url = f"{args.public_url.rstrip('/')}/" if args.public_url else server.url
    print(
        f"The studio is open at {url}\nIts projects are the folders of "
        f"{root.resolve()}. Ctrl+C to stop.",
        flush=True,  # read by scripts through a pipe
    )
    if not args.no_browser and not args.public_url:
        with contextlib.suppress(webbrowser.Error):
            webbrowser.open(server.url)
    _serve(server.close)
    return 0


def _cmd_visitor(args: argparse.Namespace) -> int:
    from . import stopping, visitor

    stopping.as_interrupt()
    with contextlib.suppress(KeyboardInterrupt):
        return visitor.main(Path(args.dir).resolve(), args.tools, shlex.split(args.run_args or ""))
    return 0


def _cmd_online(args: argparse.Namespace) -> int:
    import sqlite3

    from . import editor, online

    limits = online.Limits(
        visitors=args.visitors, by_address=args.by_address, memory=args.memory, cpus=args.cpus
    )
    try:
        server = online.serve(
            args.public_url,
            args.image,
            args.port,
            limits,
            args.runtime,
            args.without_container,
            args.accounts,
        )
    except (editor.EditorError, OSError, sqlite3.Error) as exc:
        print(f"Cannot start the online studio: {exc}", file=sys.stderr)
        return 1
    if args.without_container:
        print("WITHOUT CONTAINERS: visitors' code runs on this computer. Tests only.",
              file=sys.stderr)  # fmt: skip
    print(f"The online studio listens on http://127.0.0.1:{server.port} for {args.public_url}, "
          f"{limits.visitors} visitors at once. Ctrl+C to stop.", flush=True)  # fmt: skip
    _serve(server.close)
    return 0


def _cmd_edit(args: argparse.Namespace) -> int:
    import webbrowser

    from . import editor

    folder = Path(args.dir).resolve()  # the runs are started from inside it
    if folder.exists() and not folder.is_dir():
        print(f"{folder} is not a folder", file=sys.stderr)
        return 1
    project = editor.Project(folder, board=args.board)
    try:
        project.load()
    except editor.EditorError as exc:
        print(f"Cannot open the project: {exc}", file=sys.stderr)
        return 1
    server = editor.Server(
        project, port=args.port, run_args=shlex.split(args.run_args or ""),
        build_ahead=not args.no_build_ahead,
    )  # fmt: skip
    print(
        f"The editor is open at {server.url}\nIt saves to {project.file}. Ctrl+C to stop.",
        flush=True,  # read by scripts through a pipe
    )
    if not args.no_browser:
        with contextlib.suppress(webbrowser.Error):
            webbrowser.open(server.url)
    _serve(server.close)
    return 0


def _install_emulators(force: bool = False) -> int:
    from . import emulator_release as release

    # The ESP32-C3's emulator, then the others that this domiot pins
    targets = ["riscv32"] + [t for t in release.TARGETS if t != "riscv32" and release.assets(t)]
    here = [t for t in targets if release.platform_key() in release.assets(t)]
    if missing := [release.TARGETS[t] for t in targets if t not in here]:
        print(f"Not built for this system yet: {', '.join(missing)}", file=sys.stderr)
    for target in here or targets[:1]:  # none: install() says what there is
        try:
            installed = release.install(force=force, target=target)
        except release.InstallError as exc:
            print(f"Cannot install: {exc}", file=sys.stderr)
            return 1
        if sys.platform.startswith("linux") and (problem := release.start_problem(installed)):
            print(f"The emulator is installed but does not start: {problem}", file=sys.stderr)
            return 1
    return 0


def _firmware_kind(text: str) -> str:
    if text not in ("arduino", "esphome"):
        raise argparse.ArgumentTypeError(f"{text!r} is not arduino or esphome")
    return text


def _cmd_prepare(args: argparse.Namespace) -> int:
    from . import newproject, prepare, stopping

    stopping.as_interrupt()  # the studio stops it with its page's server
    kinds = list(dict.fromkeys(args.firmware)) or ["arduino"]
    for kind in kinds:
        if args.chip not in newproject.FIRMWARES[kind]:
            has = ", ".join(newproject.FIRMWARES[kind])
            print(f"Cannot prepare: {kind} is for {has}", file=sys.stderr)
            return 1
    if _install_emulators():
        return 1
    for kind in kinds:
        try:
            prepare.prepare(kind, args.chip, lambda line: print(line, flush=True))
        except prepare.PrepareError as exc:
            print(f"Cannot prepare: {exc}", file=sys.stderr)
            return 1
    print(f"Ready: the first {' or '.join(kinds)} project will not wait for its tools.")
    return 0


def _cmd_emulator(args: argparse.Namespace) -> int:
    from . import emulator_release as release

    if args.action == "install":
        return _install_emulators(args.force)
    binary = release.installed_binary()
    if binary is None:
        if tag := release.pinned_tag():
            print(f"DomIOT-qemu {tag} is not installed: domiot emulator install", file=sys.stderr)
        else:
            print("This domiot pins no emulator yet: give one with --qemu.", file=sys.stderr)
        return 1
    print(binary)
    return 0


def _say(line: str) -> None:
    print(line, flush=True)  # in order with the build tool's own lines


def _cmd_build(args: argparse.Namespace) -> int:
    from . import emulator

    always = not args.if_changed
    if not always and sys.platform != "win32":
        os.nice(5)  # the studio's builds ahead: nobody waits for them
    result = check_project(args.project)
    for issue in result.errors:
        print(issue, file=sys.stderr)
    if result.errors:
        return 1
    project = Path(args.project)
    source = (result.project or {}).get("firmware") or {}
    if "esphome" in source:
        from . import esphome, services

        try:
            config = esphome.read(project / str(source["esphome"]))
            image = esphome.build(config, True, _say, services.docker(), always=always)
        except esphome.EsphomeError as exc:
            print(f"Cannot build: {exc}", file=sys.stderr)
            return 1
        print(f"Flash image: {image} (ESPHome's firmware.factory.bin)")
        return 0
    if "binary" in source:
        print(f"Nothing to build: the project gives a flash image, {source['binary']}")
        return 0
    firmware = project / str(source.get("platformio", "firmware"))
    try:
        if "idf" in source:
            from . import catalogue, idf, services

            board = catalogue.boards().get(str((result.project or {}).get("board")))
            image, parts = idf.build(
                project / str(source["idf"]),
                board.chip if board is not None else "esp32c3",
                True,
                project / ".domiot" / "build",
                print,
                services.docker(),
            )
        else:
            env = args.env or emulator.default_env(firmware)
            image, parts = emulator.build_firmware(
                firmware,
                env,
                True,
                project / ".domiot" / "build",
                _say,
                always=always,
                chip=emulator.chip_of(result.project or {}),
            )
        if args.out:
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(image.read_bytes())
            image = out
    except emulator.SetupError as exc:
        print(f"Cannot build: {exc}", file=sys.stderr)
        return 1
    print(f"Flash image: {image} (4 MB)")
    for offset, path in parts:
        print(f"  0x{offset:06x}  {path}")
    return 0


def _cmd_import_wokwi(args: argparse.Namespace) -> int:
    from . import wokwi

    diagram = Path(args.diagram)
    out = Path(args.dir) if args.dir else diagram.parent
    if (out / "domiot.yaml").exists() and not args.force:
        print(f"{out / 'domiot.yaml'} exists: use --force to replace it", file=sys.stderr)
        return 1
    try:
        result = wokwi.import_diagram(diagram, out)
    except wokwi.WokwiError as exc:
        print(f"Cannot import: {exc}", file=sys.stderr)
        return 1
    parts = result.project.get("parts") or []
    print(f"Wrote {out / 'domiot.yaml'}: {result.project['board']}, {len(parts)} part(s).")
    for note in result.notes:
        print(f"  note: {note}")
    print(f"Next: add a scenario in {out / 'scenarios'}, then domiot check {out}")
    return 0


def _cmd_compare_runs(args: argparse.Namespace) -> int:
    from .runcompare import compare as compare_runs
    from .runcompare import load

    result = compare_runs(
        load(Path(args.first)), load(Path(args.second)), round(args.tolerance * S)
    )
    for difference in result.differences:
        print(difference)
    if not result.same:
        print(
            f"The runs differ ({_plural(len(result.differences), 'difference')} shown).",
            file=sys.stderr,
        )
        return 1
    print(
        f"Same runs: {_plural(result.events, 'event')}, the largest time difference "
        f"is {result.largest_ns / 10**6:.1f} ms (tolerance {args.tolerance:g} s)."
    )
    return 0


def _positive_days(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of days") from None
    if value <= 0:
        raise argparse.ArgumentTypeError("the number of days must be more than 0")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="domiot", description=__doc__)
    parser.add_argument("--version", action="version", version=f"domiot {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="check that a project folder and its scenarios can run")
    check.add_argument("project", nargs="?", default=".", help="project folder (default: .)")
    check.add_argument("--strict", action="store_true", help="fail on warnings too")
    check.set_defaults(func=_cmd_check)
    run = sub.add_parser(
        "run",
        help="run the firmware in the emulator and play a scenario on the simulated clock",
        description="Run the project's firmware in the emulator (DomIOT-qemu) and play a "
        "scenario: deep sleeps are skipped, scenario actions happen at their simulated time, "
        "and every step goes to an event log.",
    )
    run.add_argument("project", nargs="?", default=".", help="project folder (default: .)")
    which = run.add_mutually_exclusive_group()
    which.add_argument(
        "--scenario", help="scenario name, the file name in scenarios/ without .yaml"
    )
    which.add_argument(
        "--free",
        action="store_true",
        help="no scenario: only what you do by hand (with --ui) happens to the parts; the "
        "default for a project without scenarios",
    )
    run.add_argument(
        "--days",
        type=_positive_days,
        metavar="N",
        help="simulate N days instead of the scenario's duration",
    )
    run.add_argument(
        "--qemu",
        metavar="PATH",
        help="qemu-system-riscv32 of DomIOT-qemu (default: $DOMIOT_QEMU, then the one "
        "domiot emulator install put in place, then PATH)",
    )
    run.add_argument(
        "--flash",
        metavar="FILE",
        help="a ready flash image instead of building: merged, up to 4 MB (esptool "
        "merge-bin, idf.py merge-bin, ESPHome's firmware.factory.bin)",
    )
    run.add_argument("--env", help="PlatformIO environment (default: default_envs)")
    run.add_argument(
        "--no-build", action="store_true", help="do not run PlatformIO, use the last build"
    )
    run.add_argument("--out", metavar="DIR", help="folder for the logs (default: .domiot/runs/...)")
    run.add_argument("--seed", type=int, help="seed of the emulator's random numbers")
    run.add_argument(
        "--details",
        action="store_true",
        help="print every step (serial [domiot] lines, sleeps, wake-ups, MQTT messages), "
        "not one line per awake period",
    )
    run.add_argument(
        "--serial",
        action="store_true",
        help="print every step and every serial line, not only [domiot] ones",
    )
    run.add_argument(
        "--broker",
        choices=("auto", "mosquitto", "builtin", "none"),
        default="auto",
        help="the run's MQTT broker: Mosquitto in Docker (mosquitto), domiot's small "
        "built-in broker (builtin), Mosquitto when Docker answers else built-in (auto, "
        "the default), or none (the firmware's connections are refused)",
    )
    run.add_argument("--no-broker", action="store_true", help="same as --broker none")
    run.add_argument(
        "--home-assistant",
        choices=("auto", "docker", "none"),
        default="auto",
        help="the run's Home Assistant, in Docker on the simulated clock, with the "
        "configuration of services.home_assistant in domiot.yaml: when the project has "
        "one and Mosquitto runs in Docker (auto, the default), always (docker: an error "
        "when it cannot), or never (none)",
    )
    run.add_argument(
        "--idle",
        choices=("fast", "real"),
        default="fast",
        help="idle firmware time passes at once while its network is quiet (fast, the "
        "default) or always in real time (real)",
    )
    run.add_argument(
        "--link",
        choices=("qmp", "bridge"),
        default="bridge",
        help="how domiot drives the emulator: DomIOT-qemu's bridge (the default; ADR "
        "0011, one JSON line per message) or QMP (for an emulator older than "
        "v9.2.2-domiot.3); both give the same log",
    )
    run.add_argument(
        "--stall",
        type=float,
        default=60.0,
        metavar="S",
        help="stop when the simulated clock has not moved for S seconds of real time "
        "(default: 60; 0 waits for ever)",
    )
    run.add_argument("--qemu-args", metavar="ARGS", help="extra QEMU arguments, in one string")
    run.add_argument(
        "--api",
        action="store_true",
        help="open the run's control API (a WebSocket on 127.0.0.1; ADR 0012) for "
        "domiot ctl and scripts",
    )
    run.add_argument(
        "--paused",
        action="store_true",
        help="with the API: wait for a client before the first step",
    )
    run.add_argument(
        "--actions",
        choices=("scenario", "api"),
        default="scenario",
        help="who plays the scenario's part actions: the scenario (the default) or the "
        "API's client (domiot ctl trigger); implies --api",
    )
    run.set_defaults(func=_cmd_run)
    run.add_argument(
        "--ui",
        action="store_true",
        help="the web UI (M5): open the run in your browser, paused until you press "
        "Play; implies --api",
    )
    run.add_argument(
        "--no-browser",
        action="store_true",
        help="with --ui: do not open the browser (domiot ctl ui prints the link)",
    )
    ctl = sub.add_parser(
        "ctl",
        help="drive a run started with --api: state, pause, resume, run-until, speed, "
        "trigger, type, stop, events",
        description="Drive a run that has its control API (domiot run --api): the "
        "project's latest one, or the one in --run DIR.",
    )
    ctl.add_argument(
        "command",
        choices=(
            "state",
            "pause",
            "resume",
            "run-until",
            "speed",
            "trigger",
            "type",
            "stop",
            "events",
            "ui",
        ),
        help="state: the run's time, chip, battery and next actions; run-until TIME "
        "('day 2 10:12', '+10min' or ns) then pause; speed X (simulated seconds per real "
        "second, or max); trigger PART.ACTION (reed_trappe.open, minitel.envoi); type PART TEXT "
        "(text typed on a Minitel's keyboard); events: follow the log; "
        "ui: the web UI's link, with its token",
    )
    ctl.add_argument("value", nargs="*", help="the command's value")
    ctl.add_argument("--project", default=".", help="project folder (default: .)")
    ctl.add_argument("--run", metavar="DIR", help="the run's folder instead of the latest")
    ctl.add_argument(
        "--wait", action="store_true", help="run-until: return once the run has paused there"
    )
    ctl.set_defaults(func=_cmd_ctl)
    wokwi = sub.add_parser(
        "import-wokwi",
        help="write a domiot.yaml from a Wokwi circuit (diagram.json)",
        description="Follows the diagram's wires from each part to the board's GPIO and "
        "writes the parts domiot knows; prints what it left out. The firmware next to "
        "the diagram (platformio.ini, CMakeLists.txt, an ESPHome YAML) becomes the "
        "project's firmware.",
    )
    wokwi.add_argument("diagram", help="Wokwi's diagram.json")
    wokwi.add_argument("dir", nargs="?", help="the project folder (default: the diagram's folder)")
    wokwi.add_argument("--force", action="store_true", help="replace an existing domiot.yaml")
    wokwi.set_defaults(func=_cmd_import_wokwi)
    new = sub.add_parser(
        "new",
        help="create a project to start from: a button and a LED, in ESPHome or in C++",
        description="Writes a small project that domiot check --strict takes: domiot.yaml, "
        "the firmware and, for ESPHome, a scenario and the Home Assistant configuration. "
        "Add your parts to it.",
    )
    new.add_argument("dir", help="the project folder (new, or empty)")
    new.add_argument(
        "--chip",
        choices=CHIPS,
        default="c3",
        help="c3: ESP32-C3-DevKitM-1 over Wi-Fi (the default); s3: ESP32-S3-DevKitC-1 "
        "over the emulated Ethernet; in C++, also esp32: ESP32-DevKitC V4, "
        "uno, nano, mega: Arduino's boards; pico: Raspberry Pi's; and esp8266: NodeMCU v2, "
        "which is not simulated: the studio sends the program to the real board",
    )
    new.add_argument(
        "--firmware",
        choices=("esphome", "arduino"),
        help="esphome: a YAML configuration and Home Assistant (the default on c3 and s3); arduino: "
        "C++ in firmware/src/main.cpp, built with PlatformIO",
    )
    new.add_argument("--name", help="the device's name (default: from the folder's name)")
    new.set_defaults(func=_cmd_new)
    edit = sub.add_parser(
        "edit",
        help="draw a project with the mouse in the browser; it writes domiot.yaml",
        description="Opens the editor in your browser: drag parts onto the board, wire "
        "them, set them up; domiot check runs as you draw. Saving writes domiot.yaml and "
        "editor.json (where the parts are on the sheet). Only the lines of domiot.yaml "
        "that changed are written: its comments stay.",
    )
    edit.add_argument("dir", nargs="?", default=".", help="the project folder (default: here)")
    edit.add_argument(
        "--board",
        default="esp32-c3-devkitm-1",
        help="the board of a new project (default: esp32-c3-devkitm-1)",
    )
    edit.add_argument("--port", type=int, default=0, help="the local port (default: any free one)")
    edit.add_argument("--no-browser", action="store_true", help="only print the editor's link")
    edit.add_argument(
        "--run-args",
        metavar="ARGS",
        help="more arguments for the runs started from the editor, in one string, like "
        "'--qemu path/qemu-system-riscv32 --no-build'",
    )
    edit.set_defaults(func=_cmd_edit)
    studio_cmd = sub.add_parser(
        "studio",
        help="a small server on a folder of projects: create, draw, code and run them in "
        "the browser",
        description="Opens the studio in your browser, on a folder whose sub-folders are "
        "projects: the page lists them, creates new ones, draws one's wiring (the editor), "
        "edits its code, its scenarios and Home Assistant's configuration, and runs it. It "
        "stays open until Ctrl+C.",
    )
    studio_cmd.add_argument(
        "dir", nargs="?", default=".", help="the folder of the projects (default: here)"
    )
    studio_cmd.add_argument(
        "--port", type=int, default=0, help="the local port (default: any free one)"
    )
    studio_cmd.add_argument("--no-browser", action="store_true", help="only print the link")
    studio_cmd.add_argument(
        "--run-args",
        metavar="ARGS",
        help="more arguments for the runs started from the studio, in one string",
    )
    studio_cmd.add_argument(
        "--public-url",
        metavar="URL",
        help="on a server: the HTTPS address a proxy serves the studio at "
        "(https://domiot.example.org). The studio still listens on 127.0.0.1 (--port), "
        "and asks for a password: DOMIOT_STUDIO_PASSWORD or --password-file",
    )
    studio_cmd.add_argument(
        "--password-file", metavar="FILE", help="a file holding the studio's password"
    )
    for command in (edit, studio_cmd):
        command.add_argument(
            "--no-build-ahead",
            action="store_true",
            help="build only when a run starts, not when a project is opened or saved",
        )
    studio_cmd.set_defaults(func=_cmd_studio)
    online = sub.add_parser(
        "online",
        help="on a server: the studio for anyone, one container each",
        description="Serves the studio to visitors: each gets a container of their own, "
        "without network, and nothing is kept when they leave unless they have an account "
        "(docs/en/online.md). It "
        "listens on 127.0.0.1, for an HTTPS proxy.",
    )
    online.add_argument("--public-url", required=True, metavar="URL",
                        help="the address the proxy serves (https://domiot.example.org)")  # fmt: skip
    online.add_argument("--port", type=int, default=8765, help="the local port (default: 8765)")
    online.add_argument("--image", default="domiot-visitor",
                        help="the visitors' Docker image (default: domiot-visitor)")  # fmt: skip
    online.add_argument("--visitors", type=int, default=4, help="at once (default: 4)")
    online.add_argument("--by-address", type=int, default=2,
                        help="visits at once from one address (default: 2)")  # fmt: skip
    online.add_argument("--memory", default="2g", help="of one visitor (default: 2g)")
    online.add_argument("--cpus", type=float, default=2.0, help="of one visitor (default: 2)")
    online.add_argument("--runtime", default="",
                        help="another container runtime, like gVisor's runsc")  # fmt: skip
    online.add_argument("--accounts", type=Path, metavar="FILE",
                        help="let people make an account, which keeps their projects in this "
                        "file (created if needed; default: no accounts)")  # fmt: skip
    online.add_argument("--without-container", default="", help=argparse.SUPPRESS)
    online.set_defaults(func=_cmd_online)
    visit = sub.add_parser("visitor", description="A visitor's studio, inside its container "
                           "(started by domiot online).")  # fmt: skip
    visit.add_argument("dir")
    visit.add_argument("--tools", type=Path, help="the image's tools")
    visit.add_argument("--run-args", metavar="ARGS")
    visit.set_defaults(func=_cmd_visitor)
    example = sub.add_parser(
        "example",
        help="copy an example project that comes with domIOT (without a name: list them)",
    )
    example.add_argument("name", nargs="?", help="the example, for example boite-aux-lettres")
    example.add_argument("dir", nargs="?", help="where to copy it (default: ./NAME)")
    example.set_defaults(func=_cmd_example)
    emulator = sub.add_parser(
        "emulator",
        help="install the emulator this domiot was tested with",
        description="DomIOT-qemu's pre-release that this domiot was tested with: install "
        "downloads its archive for this system from GitHub, checks its SHA-256 and unpacks "
        "it into domIOT's data folder, where domiot run finds it.",
    )
    actions = emulator.add_subparsers(dest="action", required=True)
    install = actions.add_parser("install", help="download, check and unpack the tested emulator")
    install.add_argument("--force", action="store_true", help="install it again")
    actions.add_parser("path", help="print the path of the installed emulator")
    emulator.set_defaults(func=_cmd_emulator)
    prepare = sub.add_parser(
        "prepare",
        help="download the emulator and the build tools now, before the first project",
        description="The first build of a computer downloads its compiler and libraries, "
        "about 4 GB. This does it ahead, by building a new project once, and keeps the "
        "Arduino core compiled for the next projects. The studio's first page has the same "
        "in a button.",
    )
    prepare.add_argument(
        "firmware",
        nargs="*",
        type=_firmware_kind,
        metavar="FIRMWARE",
        help="arduino (the default) or esphome, or both",
    )
    prepare.add_argument("--chip", choices=CHIPS, default="c3")
    prepare.set_defaults(func=_cmd_prepare)
    build = sub.add_parser(
        "build",
        help="build the firmware (PlatformIO, ESPHome or ESP-IDF) into one flash image",
        description="Build the project's firmware. PlatformIO: pio run, then its images "
        "merged into one 4 MB flash image at the addresses PlatformIO's upload uses "
        "(.domiot/build/<env>/flash.bin). ESPHome: esphome compile (the esphome command, "
        "else its Docker image), whose firmware.factory.bin is the flash image.",
    )
    build.add_argument("project", nargs="?", default=".", help="project folder (default: .)")
    build.add_argument("--env", help="PlatformIO environment (default: default_envs)")
    build.add_argument("--out", metavar="FILE", help="also copy the image to FILE")
    build.add_argument(
        "--if-changed",
        action="store_true",
        help="do nothing when the firmware is the one built last, as domiot run does",
    )
    build.set_defaults(func=_cmd_build)
    runs = sub.add_parser(
        "compare-runs",
        help="compare two runs of the same scenario (same events, same order, same times)",
    )
    runs.add_argument("first", help="log folder (or events.jsonl) of a run")
    runs.add_argument("second", help="log folder (or events.jsonl) of another run")
    runs.add_argument(
        "--tolerance",
        type=float,
        default=1.0,
        metavar="S",
        help="seconds of simulated time allowed between two matching events (default: 1)",
    )
    runs.set_defaults(func=_cmd_compare_runs)
    logs = sub.add_parser(
        "compare-logs", help="compare the [domiot] lines of a simulated and a real serial log"
    )
    logs.add_argument("simulated", help="serial log of the simulator")
    logs.add_argument("real", help="serial log of the real board")
    logs.add_argument(
        "--sleep-tolerance", type=int, default=1, metavar="S", help="seconds (default: 1)"
    )
    logs.set_defaults(func=_cmd_compare_logs)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    code: int = args.func(args)
    return code


if __name__ == "__main__":
    sys.exit(main())
