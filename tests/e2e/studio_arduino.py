"""An Arduino Uno, or a Raspberry Pi Pico, in the studio: created on the first page with a
light sensor, drawn with its own pins, compiled, run and played with the mouse. It needs
PlatformIO, and the board's emulator (DOMIOT_QEMU, or domiot emulator install).

    python3 tests/e2e/studio_arduino.py [--chip uno|pico] [--screenshot uno.png] [--chrome PATH]"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

BOARDS = {"uno": "arduino-uno", "pico": "raspberry-pi-pico"}


def play_the_button(page: Any) -> None:
    """The drawn button follows the mouse, as a real one follows the finger. The program
    turns the LED over at each press."""

    def wait_until(what: str, script: str, expected: Any) -> None:
        # Not wait_for_function: the page's security policy refuses its eval
        deadline = time.monotonic() + 10
        while (found := page.evaluate(script)) != expected:
            assert time.monotonic() < deadline, f"{what}: {found}, not {expected}"
            page.wait_for_timeout(50)

    def wait_for(state: str) -> None:
        script = "(live.parts || []).find((p) => p.id === 'bouton').state"
        wait_until("the button", script, state)

    def wait_for_presses(count: int) -> None:
        script = "document.querySelector('#serial').textContent.split('LED ').length - 1"
        wait_until("presses the program saw", script, count)

    button = page.locator('[data-node="part:bouton"] .grab')
    button.hover()
    page.mouse.down()
    wait_for_presses(1)
    page.wait_for_timeout(1000)
    wait_for("press")  # for as long as the mouse holds it
    page.mouse.up()
    wait_for("release")
    assert page.locator("#inspector").is_hidden(), "a press opened the button's settings"
    for count in (2, 3):  # a click too quick for a program that looks every 20 ms
        button.click()
        wait_for_presses(count)
        wait_for("release")
    # Let go beside the button
    button.hover()
    page.mouse.down()
    page.mouse.move(5, 5)
    page.mouse.up()
    wait_for_presses(4)
    wait_for("release")
    # The page's own button, with the mouse then the keyboard
    page.locator('#actions [data-action="bouton.press"]').click()
    wait_for_presses(5)
    wait_for("release")
    page.locator('#actions [data-action="bouton.press"]').press("Space")
    wait_for_presses(6)
    wait_for("release")
    # The name opens the settings, and presses nothing
    page.locator("g.tag").filter(has_text="bouton").click()
    page.wait_for_selector("#inspector:visible")
    page.wait_for_timeout(500)
    wait_for_presses(6)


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
            play_the_button(page)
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
