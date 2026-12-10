#!/usr/bin/env python3
"""domIOT: what the firmware reads for each raw ADC value (M3b).

Boots the mailbox firmware once per raw value, with GPIO4's ADC channel (ADC1
channel 4) set over the bridge before it starts, and reads the battery voltage it
prints ("Batterie 3.71 V", twice the pin's millivolts: the 2 x 1 Mohm divider).
Prints raw -> pin mV as JSON lines, to fit the transfer that domiot's energy model
uses (src/domiot/energy.py, ADC_TRANSFER), and with --check compares it.

Usage: adc_transfer.py QEMU FLASH [--check] [RAW...]
"""

import argparse
import json
import queue
import re
import sys
import tempfile
from pathlib import Path

from domiot import emulator, energy

RAWS = [0, 512, 1024, 1536, 2048, 2560, 3072, 3584, 4095]
BATTERY = re.compile(r"^Batterie (-?[0-9.]+) V")


def read(qemu: Path, flash: Path, raw: int) -> float | None:
    inbox: queue.Queue = queue.Queue()
    listener = emulator.QmpListener("the bridge")
    with tempfile.TemporaryDirectory() as folder:
        efuse = Path(folder) / "esp32c3.efuse"
        emulator.make_efuse(efuse)
        cmd = emulator.qemu_command(qemu, flash, efuse, listener.port, seed=1, link="bridge")
        machine = emulator.Machine(cmd, inbox, listener, link="bridge")
        try:
            machine.setup(fast_idle=True)
            machine.set_adc(4, raw)
            machine.resume()
            while True:
                kind, value = inbox.get(timeout=120)
                if kind == "exit":
                    return None
                if kind != "qmp":
                    continue
                if value["event"] == "STOP":
                    return None
                line = value["data"].get("line", "")
                if value["event"] == "DOMIOT_SERIAL" and (m := BATTERY.match(line)):
                    return float(m.group(1))
        finally:
            machine.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("qemu", type=Path)
    parser.add_argument("flash", type=Path)
    parser.add_argument("--check", action="store_true", help="compare with energy.ADC_TRANSFER")
    parser.add_argument("raws", nargs="*", type=int)
    args = parser.parse_args()
    worst = 0.0
    for raw in args.raws or RAWS:
        volts = read(args.qemu, args.flash, raw)
        pin_mv = None if volts is None else volts / 2 * 1000
        model = energy.raw_to_mv(raw)
        print(json.dumps({"raw": raw, "pin_mv": pin_mv, "model_mv": round(model, 1)}), flush=True)
        if pin_mv is None:
            print("no battery line before the first sleep", file=sys.stderr)
            return 1
        worst = max(worst, abs(pin_mv - model))
    print(f"largest difference with the model: {worst:.0f} mV")
    # The firmware prints volts with 2 decimals for twice the pin: 5 mV of rounding
    if args.check and worst > 15:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
