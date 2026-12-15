#!/usr/bin/env python3
"""The Minitel in the web UI (M10): type on its keyboard in the page.

Start the run first, its scenario's actions left to the page:

    domiot run examples/minitel --ui --no-browser --actions api --out RUN &
    python3 tests/e2e/minitel_ui.py RUN [--screenshot FILE] [--at "day 1 18:10"]

It opens the page, runs until --at, waits for the firmware's page on the Minitel,
types "1" and Envoi on the page's keyboard, plays to the end and checks that the
Minitel shows the lamp on, that the run's checks passed and that the page had no
script error. Needs `pip install playwright` and its Chromium.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

LABEL = "document.querySelector('canvas.minitel')?.getAttribute('aria-label') || ''"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--at", default="day 1 18:10", help="when to type (the page's time)")
    parser.add_argument("--timeout", type=float, default=600, help="seconds for the run")
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright

    file = args.run / "api.json"
    deadline = time.monotonic() + 600
    while not file.exists():
        if time.monotonic() > deadline:
            print("no api.json after 10 minutes")
            return 1
        time.sleep(0.2)
    link = json.loads(file.read_text(encoding="utf-8"))["ui"]
    errors: list[str] = []
    with sync_playwright() as pw:
        exe = os.environ.get("DOMIOT_CHROMIUM")
        browser = pw.chromium.launch(executable_path=exe) if exe else pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 1000})
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(link)
        page.wait_for_selector("#status.paused", timeout=60_000)
        page.fill("#goto-time", args.at)
        page.click("#goto-button")
        page.wait_for_function(
            "t => document.querySelector('#time').textContent.startsWith(t)",
            arg=args.at,
            timeout=args.timeout * 1000,
        )
        page.wait_for_selector("#status.paused")
        page.wait_for_function(f"({LABEL}).includes('Lampe du salon')", timeout=30_000)
        before = page.evaluate(LABEL)
        print(f"at {page.text_content('#time')}: {before}")
        page.fill(".keyboard input", "1")
        page.press(".keyboard input", "Enter")  # types 1, then Envoi
        page.wait_for_selector("#timeline .k-you")
        page.click("#play")
        page.wait_for_selector("#at-end:not([hidden])", timeout=args.timeout * 1000)
        after = page.evaluate(LABEL)
        print(f"end of the scenario at {page.text_content('#time')}: {after}")
        page.click("#finish")
        page.wait_for_selector("#status.ended, #status.failed", timeout=args.timeout * 1000)
        status = page.text_content("#status")
        checks = page.locator("#checks li").all_text_contents()
        if args.screenshot:
            page.screenshot(path=str(args.screenshot), full_page=True)
        browser.close()
    print(f"status: {status}")
    for check in checks:
        print(f"  {check}")
    ok = True
    if "allumée" not in after:
        print("the Minitel does not show the lamp on")
        ok = False
    if errors:
        print(f"script errors: {errors}")
        ok = False
    if status != "done: all checks passed":
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
