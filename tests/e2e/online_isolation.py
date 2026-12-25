"""The visitors' containers, attacked from inside (deploy/online): the network, the server's
files, its rights, its memory, its disk and its processes. While one visitor does that,
another one works. Needs Docker and the image domiot-visitor.

    python3 tests/e2e/online_isolation.py            # the walls
    python3 tests/e2e/online_isolation.py --build    # and a program built and run, offline
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time

from domiot import online, wsock

HOST = "studio.test"

WALLS = r"""
import ctypes, os, socket
failed = []
def refused(what, act):
    try:
        act()
    except (OSError, PermissionError):
        return
    failed.append(what)
for host, port in (("1.1.1.1", 443), ("169.254.169.254", 80), ("172.17.0.1", 22),
                   ("127.0.0.1", PORT), ("registry.platformio.org", 443)):
    refused(f"network: {host}", lambda: socket.create_connection((host, port), timeout=3))
for path in ("/etc/x", "/opt/tools/x", "/opt/venv/x", "/usr/bin/x", "/src/x", "/x"):
    refused(f"write: {path}", lambda: open(path, "w"))
refused("root", lambda: os.setuid(0))
refused("host name", lambda: socket.sethostname("x"))
libc = ctypes.CDLL(None, use_errno=True)
if libc.mount(b"none", b"/tmp", b"tmpfs", 0, None) == 0:
    failed.append("mount")
for path in ("/var/run/docker.sock", "/run/docker.sock"):
    if os.path.exists(path):
        failed.append(path)
status = dict(line.split(":\t", 1) for line in open("/proc/self/status") if ":\t" in line)
if int(status["CapEff"], 16) or int(status["CapBnd"], 16) or status["NoNewPrivs"].strip() != "1":
    failed.append("capabilities")
print("LEAKS" if failed else "HELD", failed)
"""
DISK = r"""
import errno
try:
    with open("/visitor/big", "wb") as f:
        for _ in range(1200):
            f.write(bytes(1 << 20))
    print("LEAKS")
except OSError as exc:
    print("HELD" if exc.errno == errno.ENOSPC else exc)
finally:
    import os; os.unlink("/visitor/big")
"""
PROCESSES = r"""
import os, signal, time
children = []
try:
    for _ in range(5000):
        pid = os.fork()
        if not pid:
            time.sleep(30); os._exit(0)
        children.append(pid)
    print("LEAKS")
except OSError:
    print("HELD", len(children))
for pid in children:
    os.kill(pid, signal.SIGKILL)
"""
MEMORY = "x = [bytearray(100 << 20) for _ in range(40)]; print('LEAKS')"


class Page:
    def __init__(self, port: int, address: str):
        self.conn = wsock.connect(
            f"ws://127.0.0.1:{port}/editor",
            {"Host": HOST, "Origin": f"https://{HOST}", "X-Forwarded-For": address},
        )
        self.conn.sock.settimeout(120)
        self.ids = 0

    def ask(self, cmd: str, **more: object) -> dict:
        self.ids += 1
        self.conn.send(json.dumps({"id": self.ids, "cmd": cmd, **more}))
        while (message := json.loads(self.conn.receive())).get("id") != self.ids:
            pass
        return message

    def until(self, *kinds: str) -> dict:
        while (message := json.loads(self.conn.receive())).get("msg") not in kinds:
            pass
        return message


def inside(name: str, program: str) -> str:
    done = subprocess.run(["docker", "exec", "-i", name, "python3", "-"], input=program, check=False,
                          capture_output=True, text=True, timeout=100)  # fmt: skip
    return done.stdout.strip() or f"exit {done.returncode}: {done.stderr[-300:]}"


def build(page: Page) -> None:
    """A program with a library, built without network, then running."""
    made = page.ask("new_project", name="mesure", firmware="arduino", starter="thermometer")
    assert made["ok"], made
    began = time.monotonic()
    started = page.ask("run_start", project=made["project"], header=made["header"],
                       layout=made["layout"])  # fmt: skip
    assert started["ok"], started
    lines: list[str] = []
    while (said := page.until("run_output", "run_started", "run_exit"))["msg"] == "run_output":
        lines += said["lines"]
    assert said["msg"] == "run_started", "\n".join(lines[-60:]) + str(said)
    kept = sum(line.startswith("Retrieved") for line in lines)
    made_now = sum(line.startswith("Compiling") for line in lines)
    print(f"A program with a library was built and started in {time.monotonic() - began:.0f} s: "
          f"{made_now} files compiled, {kept} taken from the image")  # fmt: skip
    print(*[line for line in lines if "SUCCESS" in line], sep="\n")
    assert kept > 50, "the Arduino core of the image was not used"
    assert page.ask("run_cmd", run={"id": 1, "cmd": "resume"})["ok"]  # as the page does
    serial = ""
    while "°C" not in serial:
        said = page.until("run", "run_exit")
        assert said["msg"] == "run", said
        serial += json.dumps(said["data"], ensure_ascii=False)
    page.ask("run_stop")
    page.until("run_exit")
    ini = "firmware/platformio.ini"
    text = page.ask("read_file", path=ini)["text"].rstrip() + "\n  knolleary/PubSubClient@^2.8\n"
    assert page.ask("write_file", path=ini, text=text)["ok"]
    page.ask("run_start", project=made["project"], header=made["header"], layout=made["layout"])
    said = page.until("run_started", "run_exit")
    assert "does not have the library knolleary/PubSubClient" in said.get("tail", ""), said


def visit(port: int) -> int:
    for _ in range(30):
        try:
            page = Page(port, "203.0.113.1")
            break
        except OSError:
            time.sleep(1)
    assert page.ask("visit")["ok"]
    assert page.ask("new_project", name="lampe", firmware="arduino")["ok"]
    print("The server gave a visitor their studio.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", default="domiot-visitor")
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--port", type=int, help="a server that is already there: a visit to it")
    args = parser.parse_args()
    if args.port:
        return visit(args.port)
    server = online.serve(f"https://{HOST}", args.image, 0, online.Limits(), "")
    try:
        began = time.monotonic()
        attacker, other = Page(server.port, "203.0.113.1"), Page(server.port, "203.0.113.2")
        assert attacker.ask("visit")["ok"]
        print(f"A visitor is in after {time.monotonic() - began:.1f} s")
        assert other.ask("visit")["ok"]
        assert other.ask("new_project", name="lampe", firmware="arduino")["ok"]
        assert attacker.ask("new_project", name="piege", firmware="arduino")["ok"]
        names = {v.address: v.name for v in server.visitors.values()}
        name = names["203.0.113.1"]
        print(
            "Its files at the start:",
            inside(name, "import subprocess as s; s.run(['du', '-sh', '/visitor'])"),
        )
        for what, program in (("walls", WALLS.replace("PORT", str(server.port))),
                              ("disk", DISK), ("processes", PROCESSES), ("memory", MEMORY)):  # fmt: skip
            said = inside(name, program)
            held = said.startswith("HELD") or (what == "memory" and said.startswith("exit 137"))
            print(f"{what}: {said}")
            assert held, what
            began = time.monotonic()
            assert [p["name"] for p in other.ask("projects")["projects"]] == ["lampe"]
            assert time.monotonic() - began < 2, "the other visitor waits"
        if args.build:
            build(other)
    finally:
        server.close()
    left = subprocess.run(["docker", "ps", "-aq", "--filter", f"label={online.LABEL}"],
                          capture_output=True, text=True, check=True).stdout.split()  # fmt: skip
    assert not left, f"containers left: {left}"
    print("Each visitor is alone, and nothing of them is left.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
