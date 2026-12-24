#!/usr/bin/env python3
"""How long builds take once the tools are here, with the real compilers: `domiot prepare`,
then a new project (it finds the Arduino core compiled), a build with nothing changed, and
one with a line changed. Fails when a build does again what the last one did.

    python3 tests/e2e/build_again.py arduino|esphome [FOLDER]
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from pathlib import Path

RUN_BUILD = """
import sys
from pathlib import Path
from domiot import project, run
folder = Path(sys.argv[1])
class Log:
    say = staticmethod(lambda line: print(line, flush=True))
opts = run.Options(project=folder)
image, _ = run._firmware(opts, project.check_project(folder).project, folder, Log)
assert image.stat().st_size == 4 << 20, image
"""


def main() -> int:
    kind = sys.argv[1]
    where = Path(sys.argv[2] if len(sys.argv) > 2 else tempfile.mkdtemp()).resolve()
    times: dict[str, float] = {}

    def timed(name: str, *cmd: str) -> str:
        start = time.monotonic()
        done = subprocess.run([sys.executable, *cmd], check=False, capture_output=True, encoding="utf-8",
                              errors="replace")  # fmt: skip
        times[name] = time.monotonic() - start
        text = done.stdout + done.stderr
        print(f"{name}: {times[name]:.1f} s", flush=True)
        if done.returncode:
            print(text[-4000:])
            raise SystemExit(f"{name} failed")
        return text

    project = where / "neuf"
    source = project / ("neuf.yaml" if kind == "esphome" else "firmware/src/main.cpp")
    timed("domiot prepare", "-m", "domiot", "prepare", kind)
    timed("domiot new", "-m", "domiot", "new", str(project), "--firmware", kind)
    first = timed("a new project", "-m", "domiot", "build", str(project))
    timed("its first run's build", "-c", RUN_BUILD, str(project))
    again = timed("nothing changed", "-c", RUN_BUILD, str(project))
    assert "has not changed since its last build" in again, again[-2000:]
    text = source.read_text(encoding="utf-8")
    changed = text.replace("delay(20)", "delay(21)").replace("name: Bouton", "name: Poussoir")
    assert changed != text
    source.write_text(changed, encoding="utf-8")
    edited = timed("a line changed", "-c", RUN_BUILD, str(project))
    assert "Building the firmware" in edited
    if kind == "arduino":
        shared = first.count("Retrieved `")
        print(f"{shared} objects from the other projects")
        assert shared > 50, first[-3000:]
    owners = {p.stat().st_uid for p in project.rglob("*")}
    assert owners == {project.stat().st_uid}, f"files of another user in the project: {owners}"
    assert times["nothing changed"] < 5, times
    return 0


if __name__ == "__main__":
    sys.exit(main())
