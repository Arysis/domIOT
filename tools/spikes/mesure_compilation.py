"""How long a build takes, step by step (a measurement, not a test)."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

KIND = sys.argv[1]
WORK = Path("mesure").resolve()
rows = []


def timed(name, cmd, cwd=None, env=None):
    t = time.monotonic()
    done = subprocess.run(cmd, cwd=cwd, env={**os.environ, **(env or {})}, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    s = time.monotonic() - t
    rows.append(f"MESURE {KIND} {sys.platform} | {name} | {s:.1f} s | rc {done.returncode}")
    print(rows[-1], flush=True)
    if done.returncode:
        print((done.stdout + done.stderr)[-2500:])


def domiot(*a):
    return [sys.executable, "-m", "domiot", *map(str, a)]


def new(n):
    timed(f"new {n}", domiot("new", WORK / n, "--firmware", KIND))


def edit(n):
    p = WORK / n / ("firmware/src/main.cpp" if KIND == "arduino" else f"{n}.yaml")
    t = p.read_text(encoding="utf-8")
    p.write_text(t.replace("delay(20)", "delay(21)").replace("name: Bouton", "name: Bouton2"), encoding="utf-8")


WORK.mkdir(exist_ok=True)
new("a")
timed("1er projet, outils à télécharger", domiot("build", WORK / "a"))
timed("rien de changé", domiot("build", WORK / "a"))
edit("a")
timed("une ligne changée", domiot("build", WORK / "a"))
if KIND == "arduino":
    fw = WORK / "a" / "firmware"
    timed("  dont pio run seul (rien de changé)", ["pio", "run"], cwd=fw)
    timed("  dont pio project metadata", ["pio", "project", "metadata", "-e", "esp32-c3", "--json-output"], cwd=fw)
new("b")
timed("2e projet neuf, outils déjà là", domiot("build", WORK / "b"))
if KIND == "arduino":
    cache = {"PLATFORMIO_BUILD_CACHE_DIR": str(WORK / "cache")}
    new("c")
    timed("projet neuf, cache partagé vide", domiot("build", WORK / "c"), env=cache)
    new("d")
    timed("projet neuf, cache partagé rempli", domiot("build", WORK / "d"), env=cache)
home = Path(os.environ.get("PLATFORMIO_CORE_DIR") or Path.home() / ".platformio")
if (home / "packages").is_dir():
    for p in sorted((home / "packages").iterdir()):
        files = [f for f in p.rglob("*") if f.is_file()]
        print(f"TAILLE {p.name}: {sum(f.stat().st_size for f in files) / 1e6:.0f} Mo, {len(files)} fichiers")
print("\n".join(rows))
