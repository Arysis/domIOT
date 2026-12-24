"""What a running simulation costs a server: CPU and memory (a measurement, not a test)."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from domiot import api

TICK = os.sysconf("SC_CLK_TCK")


def tree(root):
    kids, out = {}, []
    for p in Path("/proc").iterdir():
        if p.name.isdigit():
            try:
                f = (p / "stat").read_text().rsplit(")", 1)[1].split()
            except OSError:
                continue
            kids.setdefault(int(f[1]), []).append((int(p.name), (int(f[11]) + int(f[12])) / TICK, int(f[21]) * 4096 / 1e6))
            if int(p.name) == root:
                out.append((root, (int(f[11]) + int(f[12])) / TICK, int(f[21]) * 4096 / 1e6))
    todo = [root]
    while todo:
        for k in kids.get(todo.pop(), []):
            out.append(k)
            todo.append(k[0])
    return sum(x[1] for x in out), sum(x[2] for x in out)


def begin(n):
    out = Path(f"mesure/run{n}").resolve()
    t = time.monotonic()
    p = subprocess.Popen([sys.executable, "-m", "domiot", "run", "mesure/a", "--ui", "--no-browser", "--free",
                          "--no-build", "--broker", "builtin", "--home-assistant", "none", "--out", str(out)],
                         stdout=open(f"mesure/run{n}.txt", "w"), stderr=subprocess.STDOUT)
    while not (out / api.FILE).exists():
        time.sleep(0.05)
        assert p.poll() is None, Path(f"mesure/run{n}.txt").read_text()
    time.sleep(0.5)
    c = api.Client.from_file(out / api.FILE)
    c.call("state")
    return p, c, time.monotonic() - t


def now_ns(c):
    return int(c.call("state")["state"].get("t_ns", 0))


subprocess.run([sys.executable, "-m", "domiot", "new", "mesure/a", "--firmware", "arduino"], check=True)
subprocess.run([sys.executable, "-m", "domiot", "build", "mesure/a"], check=True, stdout=subprocess.DEVNULL)
print("MESURE coeurs", os.cpu_count())
for speed in (1, None):
    for count in (1, 4, 10) if speed == 1 else (1,):
        runs = [begin(f"-{speed}-{count}-{i}") for i in range(count)]
        for _, c, _ in runs:
            c.call("speed", x=speed)
            c.call("resume")
        time.sleep(4)
        a = [tree(p.pid) for p, _, _ in runs]
        s0, t0 = [now_ns(c) for _, c, _ in runs], time.monotonic()
        time.sleep(10)
        b = [tree(p.pid) for p, _, _ in runs]
        s1, dt = [now_ns(c) for _, c, _ in runs], time.monotonic() - t0
        cpu = sum(y[0] - x[0] for x, y in zip(a, b)) / dt / count * 100
        x = sum(q - p for p, q in zip(s0, s1)) / count / 1e9 / dt
        print(f"MESURE vitesse {speed or 'max'} | {count} simulations | {cpu:.0f} % d'un coeur chacune | "
              f"{sum(y[1] for y in b) / count:.0f} Mo chacune | avance x{x:.2f} | prete en {max(r[2] for r in runs):.1f} s", flush=True)
        for p, c, _ in runs:
            p.terminate()
        for p, _, _ in runs:
            try:
                p.wait(20)
            except subprocess.TimeoutExpired:
                p.kill()
