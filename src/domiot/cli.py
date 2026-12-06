"""The domiot command."""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .project import check_project, parse_duration


def _cmd_check(args: argparse.Namespace) -> int:
    result = check_project(args.project)
    for issue in result.issues:
        print(f"error: {issue}", file=sys.stderr)
    if not result.ok:
        print(f"{len(result.issues)} problem(s) found.", file=sys.stderr)
        return 1
    project = result.project or {}
    print(
        f"Project {project.get('name')!r} on {project.get('board')}: "
        f"{len(project.get('parts', []))} parts, {len(result.scenarios)} scenario(s)."
    )
    for name, scenario in result.scenarios.items():
        days = parse_duration(scenario["duration"]) / 86400
        print(
            f"  - {name}: {days:g} day(s), {len(scenario.get('events', []))} event rule(s), "
            f"{len(scenario.get('checks', []))} check(s)"
        )
    print("OK")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="domiot", description=__doc__)
    parser.add_argument("--version", action="version", version=f"domiot {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="validate a project folder and its scenarios")
    check.add_argument("project", nargs="?", default=".", help="project folder (default: .)")
    check.set_defaults(func=_cmd_check)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
