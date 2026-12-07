#!/usr/bin/env python3
"""Check the Developer Certificate of Origin sign-off of the commits BASE..HEAD.

Usage: check_dco.py BASE HEAD

Each non-merge commit needs a ``Signed-off-by:`` trailer with its author's email.
Commits written by an AI assistant or a bot cannot be certified by their author:
they are reported as warnings, and the person who merges signs them off (see
CONTRIBUTING.md). Prints GitHub Actions annotations; exits 1 on a missing sign-off.
"""

from __future__ import annotations

import subprocess
import sys

# Authors who cannot certify the DCO themselves.
NON_HUMAN_EMAILS = {"noreply@anthropic.com"}


def is_non_human(name: str, email: str) -> bool:
    return email.lower() in NON_HUMAN_EMAILS or name.endswith("[bot]")


def commits(base: str, head: str) -> list[tuple[str, str, str, str]]:
    sep, end = "\x1f", "\x1e"
    out = subprocess.run(
        [
            "git",
            "log",
            "--no-merges",
            f"--format=%H{sep}%an{sep}%ae{sep}%B{end}",
            f"{base}..{head}",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    result = []
    for record in out.split(end):
        record = record.strip("\n")
        if record:
            sha, name, email, body = record.split(sep, 3)
            result.append((sha, name, email, body))
    return result


def signoff_emails(body: str) -> set[str]:
    emails = set()
    for line in body.splitlines():
        if (
            line.lower().startswith("signed-off-by:")
            and "<" in line
            and line.rstrip().endswith(">")
        ):
            emails.add(line.rsplit("<", 1)[1].rstrip().rstrip(">").strip().lower())
    return emails


def main(base: str, head: str) -> int:
    missing = 0
    for sha, name, email, body in commits(base, head):
        short = sha[:7]
        subject = body.splitlines()[0] if body else ""
        if email.lower() in signoff_emails(body):
            print(f"ok      {short} {subject}")
        elif is_non_human(name, email):
            print(
                f"::warning title=DCO::{short} ({name}) is not signed off by a person: "
                "squash-merge it with your own Signed-off-by line."
            )
        else:
            missing += 1
            print(
                f'::error title=DCO::{short} "{subject}" has no Signed-off-by for {email}. '
                "Fix: git rebase --signoff origin/main, then force-push."
            )
    return 1 if missing else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1], sys.argv[2]))
