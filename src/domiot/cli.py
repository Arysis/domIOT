"""The domiot command."""

from __future__ import annotations

import argparse
import sys

from . import __version__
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="domiot", description=__doc__)
    parser.add_argument("--version", action="version", version=f"domiot {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="check that a project folder and its scenarios can run")
    check.add_argument("project", nargs="?", default=".", help="project folder (default: .)")
    check.add_argument("--strict", action="store_true", help="fail on warnings too")
    check.set_defaults(func=_cmd_check)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
