#!/usr/bin/env python3
"""The web UI of a run, in a headless browser (M5): play the scenario from the page.

Start the run first (`domiot run ... --ui --no-browser --out RUN &`), then

    python3 tests/e2e/ui_check.py RUN [--screenshot FILE] [--post-a-letter "day 1 09:00"]

It opens the page with the run's link, checks what a newcomer sees (paused, the
parts, Play), optionally posts a letter by hand at a pause, presses Play, waits for
the end and checks that the page shows the run's check results, without a script
error. Needs `pip install playwright` and its Chromium.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--post-a-letter", metavar="TIME")
    parser.add_argument("--screen", action="store_true", help="a screen must show (M8)")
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
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(link)
        page.wait_for_selector("#status.paused", timeout=30_000)
        assert "#token" not in page.url, "the token stays in the address bar"
        parts = page.locator(".part .name").all_text_contents()
        print(f"paused at {page.text_content('#time')}, parts: {', '.join(parts)}")
        if args.post_a_letter:
            page.fill("#goto-time", args.post_a_letter)
            page.click("#goto-button")
            page.wait_for_function(
                "t => document.querySelector('#time').textContent.startsWith(t)",
                arg=args.post_a_letter,
                timeout=120_000,
            )
            page.wait_for_selector("#status.paused")
            flap = page.locator(".part", has_text="reed_trappe")
            flap.get_by_role("button", name="open").click()
            page.wait_for_selector("#timeline .k-you")
            flap.get_by_role("button", name="close").click()
            print(f"posted a letter by hand at {page.text_content('#time')}")
        page.click("#play")
        # The end of the scenario is a pause: the page offers more days, or the end
        page.wait_for_selector("#at-end:not([hidden])", timeout=args.timeout * 1000)
        print(f"end of the scenario at {page.text_content('#time')}")
        page.click("#finish")
        page.wait_for_selector("#status.ended, #status.failed", timeout=args.timeout * 1000)
        status = page.text_content("#status")
        checks = page.locator("#checks li").all_text_contents()
        samples = page.evaluate("samples.length")
        lit = page.evaluate(
            """() => [...document.querySelectorAll('canvas.screen')].map((c) => {
                const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
                let n = 0;
                for (let i = 0; i < d.length; i += 4) if (d[i + 2] > 128) n++;
                return n;
            })"""
        )
        if args.screenshot:
            page.screenshot(path=str(args.screenshot), full_page=True)
        browser.close()
    print(f"status: {status}; battery samples on the curve: {samples}; screens lit: {lit}")
    for check in checks:
        print(f"  {check}")
    # The page hears the end before the run has closed its log file
    events: list[dict] = []
    deadline = time.monotonic() + 60
    while not events or events[-1].get("kind") != "end":
        if time.monotonic() > deadline:
            print("the run's log has no end after 60 s")
            return 1
        time.sleep(0.2)
        lines = (args.run / "events.jsonl").read_text(encoding="utf-8").splitlines()
        events = [json.loads(x) for x in lines if x.endswith("}")]
    logged = [e for e in events if e["kind"] == "check"]
    ok = True
    if len(checks) != len(logged) or not checks:
        print(f"the page shows {len(checks)} checks, the log has {len(logged)}")
        ok = False
    if args.screen and not any(lit):
        print("no screen on the page shows anything")
        ok = False
    if errors:
        print(f"script errors: {errors}")
        ok = False
    if status != "done: all checks passed":
        ok = False
    if args.post_a_letter and not any(
        e["kind"] == "scenario" and e["time"].startswith(args.post_a_letter) for e in events
    ):
        print("the letter posted by hand is not in the log")
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
