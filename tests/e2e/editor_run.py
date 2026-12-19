#!/usr/bin/env python3
"""The criterion of M15: run a project from the editor and watch it on the drawing.

Opens the mailbox (examples/boite-aux-lettres) in `domiot edit`, presses Run, checks
that the run starts paused with the parts' state on the drawing, posts a letter by
hand from the flap's form (open, then close), plays the day to its end and checks that the page saw the
letter's MQTT message and the run's checks pass. `--run-args` goes to `domiot edit`
(the emulator and the firmware). Needs `pip install playwright` and its Chromium.

    python3 tests/e2e/editor_run.py --run-args "--qemu Q --flash F --days 1" [--chrome PATH]

With the stand-in emulator (tests/fake_qemu.py), add --home-assistant none: it sends
no notification.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "boite-aux-lettres"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-args", required=True)
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--chrome", help="a Chrome to use instead of Playwright's Chromium")
    parser.add_argument("--timeout", type=float, default=600, help="seconds for the run")
    parser.add_argument(
        "--no-letter",
        action="store_true",
        help="no letter by hand at the start (Home Assistant is not ready to notify at "
        "day 1 00:00 yet, its check would miss it)",
    )
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    folder = Path(tempfile.mkdtemp()) / "boite"
    shutil.copytree(EXAMPLE, folder, ignore=shutil.ignore_patterns(".domiot", ".pio"))
    server = subprocess.Popen(
        [sys.executable, "-m", "domiot", "edit", str(folder), "--no-browser",
         "--run-args", args.run_args],
        stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    errors: list[str] = []
    try:
        assert server.stdout is not None
        line = server.stdout.readline()
        if " at " not in line:
            print(f"domiot edit did not print its link: {line!r}")
            return 1
        url = line.split(" at ", 1)[1].strip()
        with sync_playwright() as pw:
            launch = {"executable_path": args.chrome} if args.chrome else {}
            browser = pw.chromium.launch(**launch)
            # bypass_csp: the page forbids eval, which wait_for_function needs
            page = browser.new_page(viewport={"width": 1700, "height": 1000}, bypass_csp=True)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(args.timeout * 1000)
            page.goto(url)
            page.wait_for_selector("#state.saved")
            page.click("#run")
            page.wait_for_selector("#run-state.paused")
            # The parts' state on the drawing, before the first second
            page.wait_for_function(
                "[...document.querySelectorAll('text.live')].some(t => t.textContent.includes('%'))"
            )
            # A letter by hand, from the flap's form
            page.locator('[data-node="part:reed_trappe"] rect.grab').click()
            page.wait_for_selector("#form .actions-row button")
            if not args.no_letter:
                buttons = page.locator("#form .actions-row button")
                buttons.filter(has_text="open").click()
                page.wait_for_function(
                    "document.querySelector('#events').textContent.includes('reed_trappe.open')"
                )
                buttons.filter(has_text="close").click()  # the flap falls back
                page.wait_for_function(
                    "document.querySelector('#events').textContent.includes('reed_trappe.close')"
                )
            page.click("#run-play")
            page.wait_for_function(
                "document.querySelector('#run-state').textContent === 'at the end'"
            )
            if args.screenshot:
                args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(args.screenshot))
            events = page.locator("#events").inner_text()
            page.click("#run-play")  # the end of the scenario: Play ends the run
            page.wait_for_function(
                "document.querySelector('#run-note').textContent.startsWith('The run ended')"
            )
            note = page.locator("#run-note").inner_text()
            message = page.locator("#message").inner_text()
            browser.close()
    finally:
        server.terminate()
        server.wait(30)
    print(events[:1500])
    print("...")
    print(events[-1500:])
    print(note, message)
    if errors:
        print("Script errors in the page:", *errors, sep="\n  ")
        return 1
    if "mqtt" not in events or "checks passed" not in note:
        print("The run from the editor did not end as expected")
        return 1
    print("The mailbox ran from the editor, its state on the drawing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
