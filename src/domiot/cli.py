"""The domiot command."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .logcompare import compare, domiot_lines
from .project import check_project
from .scenario import DAY, parse_duration


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _cmd_check(args: argparse.Namespace) -> int:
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="domiot", description=__doc__)
    parser.add_argument("--version", action="version", version=f"domiot {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="check that a project folder and its scenarios can run")
    check.add_argument("project", nargs="?", default=".", help="project folder (default: .)")
    check.add_argument("--strict", action="store_true", help="fail on warnings too")
    check.set_defaults(func=_cmd_check)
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
