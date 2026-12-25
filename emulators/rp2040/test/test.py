#!/usr/bin/env python3
"""Does this build of domiot-rp2040 play a sketch right? Plays probe.bin.gz (probe.cpp, for
the Pico) as domIOT does, and compares what the chip said with what it must say.

Usage: python test.py path/to/domiot-rp2040
"""

from __future__ import annotations

import gzip
import json
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

MS = 1_000_000


def main() -> int:
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(30)
    port = listener.getsockname()[1]
    program = [str(Path(sys.argv[1]).resolve()), "--port", str(port)]
    folder = tempfile.TemporaryDirectory()
    firmware = Path(folder.name) / "firmware.bin"
    firmware.write_bytes(gzip.decompress(Path(__file__).with_name("probe.bin.gz").read_bytes()))
    with folder, subprocess.Popen([*program, str(firmware)]) as chip:
        connection, _ = listener.accept()
        connection.settimeout(30)
        lines = connection.makefile("rw", encoding="utf-8", newline="\n")

        def send(msg: str, **values: object) -> None:
            lines.write(json.dumps({"msg": msg, **values}) + "\n")
            lines.flush()

        said: list[dict] = []

        def run_until(ms: int) -> None:
            send("run_until", t=ms * MS)
            while not said or said[-1]["msg"] != "stop":
                said.append(json.loads(lines.readline()))
            said.append({"msg": "went on"})

        print("hello:", lines.readline().strip())
        send("hello", version=1)
        send("setup", fast_idle=True)
        send("pin_in", gpio=2, level=1)
        send("i2c_dev", bus=0, addr=0x23, replies={})
        run_until(100)
        for press in range(1, 4):
            send("adc_in", channel=0, raw=press * 1000)
            send("pin_in", gpio=2, level=0)
            run_until(200 * press)
            send("pin_in", gpio=2, level=1)
            run_until(200 * press + 100)
        run_until(600_000)  # ten minutes of rest go fast
        connection.shutdown(socket.SHUT_RDWR)
        chip.wait(timeout=30)
    printed = [m["line"] for m in said if m["msg"] == "serial"]
    led = [m["level"] for m in said if m["msg"] == "pin" and m["gpio"] == 25]
    print("printed:", printed, "\nLED:", led)
    start = ["I2C: a sensor", "sum 2.256"]
    good = printed == [
        *("ready", *start, "press 1 A0 250", "press 2 A0 500", "press 3 A0 750"),
        *("two cores", "again", *start),
    ]
    good = good and led == [0, 1, 0, 1, 0]
    print("OK" if good else "WRONG")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
