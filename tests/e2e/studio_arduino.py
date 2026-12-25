"""An Arduino Uno, or a Raspberry Pi Pico, in the studio: created on the first page with a
light sensor, drawn with its own pins, compiled, run and played with the mouse. It needs
PlatformIO, and the board's emulator (DOMIOT_QEMU, or domiot emulator install).

    python3 tests/e2e/studio_arduino.py [--chip uno|pico] [--screenshot uno.png] [--chrome PATH]"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

BOARDS = {"uno": "arduino-uno", "pico": "raspberry-pi-pico"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--chip", choices=BOARDS, default="uno")
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--chrome", help="a Chrome to use instead of Playwright's Chromium")
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    root = Path(tempfile.mkdtemp()) / "projets"
    server = subprocess.Popen(
        [sys.executable, "-m", "domiot", "studio", str(root), "--no-browser", "--no-build-ahead"],
        stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    errors: list[str] = []
    try:
        assert server.stdout is not None
        url = server.stdout.readline().split(" at ", 1)[1].strip()
        with sync_playwright() as pw:
            launch = {"executable_path": args.chrome} if args.chrome else {}
            browser = pw.chromium.launch(**launch)
            page = browser.new_page(locale="fr-FR", viewport={"width": 1400, "height": 860})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(10000)
            page.goto(url)
            page.select_option("#new-chip", args.chip)
            page.select_option("#new-starter", "light")
            page.click("#new-form button[type=submit]")
            page.wait_for_selector("#problems:has-text('Aucune erreur')")
            assert page.locator("#board").input_value() == BOARDS[args.chip]
            wires = page.locator(".wire").count()
            assert wires >= 3, f"{wires} wires: the button's, the LED's and the sensor's"
            page.click("#run")
            page.wait_for_selector(
                "#run-state[data-state=running]", state="attached", timeout=600_000
            )
            page.wait_for_selector("#serial:has-text('lx')", state="attached", timeout=60_000)
            page.locator('[data-node="part:bouton"] .grab').hover()
            page.mouse.down()
            page.wait_for_selector("#serial:has-text('LED allumée')", state="attached")
            page.mouse.up()
            if args.screenshot:
                args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(args.screenshot))
            page.click("#run-stop")
            page.wait_for_selector("#run:visible")
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=30)
    if errors:
        print("Errors in the page:", *errors, sep="\n  ")
        return 1
    print(f"The studio makes and plays a project for {BOARDS[args.chip]}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
