#!/usr/bin/env python3
"""The criterion of M6: a new user runs the README's quick start, as it is written.

Takes the commands between the README's `<!-- quick-start` and `<!-- /quick-start -->`
markers and runs them one by one in a new virtual environment and an empty folder,
with nothing of this repository on the path. --wheel installs domiot from a built
wheel instead of the release's (before the release exists).

    python3 tests/e2e/quick_start.py [--wheel dist/domiot-0.1.0-py3-none-any.whl]
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import venv
from pathlib import Path

README = Path(__file__).resolve().parents[2] / "README.md"


def commands(readme: str) -> list[str]:
    block = re.search(r"<!-- quick-start.*?-->\s*```console\n(.*?)```\s*<!-- /quick-start -->",
                      readme, re.DOTALL)  # fmt: skip
    if block is None:
        raise SystemExit("no quick start block in the README")
    return [line[2:].strip() for line in block[1].splitlines() if line.startswith("$ ")]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wheel", type=Path, help="install this wheel, not the release's")
    args = parser.parse_args()
    steps = commands(README.read_text(encoding="utf-8"))
    work = Path(tempfile.mkdtemp(prefix="domiot-new-user-"))
    env_dir = work / ".venv"
    venv.create(env_dir, with_pip=True)
    bin_dir = env_dir / ("Scripts" if os.name == "nt" else "bin")
    env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    env.pop("PYTHONPATH", None)
    env["VIRTUAL_ENV"] = str(env_dir)
    home = work / "home"  # domiot's data (the emulator) starts empty too
    env["DOMIOT_HOME"] = str(home)
    for step in steps:
        argv = shlex.split(step)
        if args.wheel and argv[:4] == ["python", "-m", "pip", "install"]:
            argv = [str(args.wheel.resolve()) if a.endswith(".whl") else a for a in argv]
        # The venv's programs first, as after its activation
        argv[0] = shutil.which(argv[0], path=env["PATH"]) or argv[0]
        print(f"$ {' '.join(argv)}", flush=True)
        started = time.monotonic()
        code = subprocess.call(
            argv, cwd=work, env=env, shell=os.name == "nt" and argv[0] != str(bin_dir / "python")
        )
        print(f"  ({time.monotonic() - started:.0f} s, exit code {code})", flush=True)
        if code != 0:
            print(f"The quick start fails at: {step}")
            return 1
    print(f"The README's quick start works: {len(steps)} commands in {work}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
