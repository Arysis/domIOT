#!/usr/bin/env python3
"""The studio (phase 4), from a person's side: in an empty folder, `domiot studio`
creates a project from the page, the firmware's code and a new scenario are written in
the page's code editor, a part is drawn and saved, and the list of projects opens it
again. Checks the files on disk. Needs `pip install playwright` and its Chromium (or
--chrome PATH).

    python3 tests/e2e/studio_flow.py [--screenshot FILE] [--chrome PATH]
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--chrome", help="a Chrome to use instead of Playwright's Chromium")
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    from domiot import yaml12

    root = Path(tempfile.mkdtemp()) / "projets"
    server = subprocess.Popen(
        [sys.executable, "-m", "domiot", "studio", str(root), "--no-browser"],
        stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        assert server.stdout is not None
        line = server.stdout.readline()
        if " at " not in line:
            print(f"domiot studio did not print its link: {line!r}")
            return 1
        url = line.split(" at ", 1)[1].strip()
        errors: list[str] = []
        with sync_playwright() as pw:
            browser = (
                pw.chromium.launch(executable_path=args.chrome)
                if args.chrome
                else pw.chromium.launch()
            )
            page = browser.new_page(viewport={"width": 1500, "height": 950})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: m.type == "error" and errors.append(m.text))
            page.goto(url)
            page.wait_for_selector("#home:not([hidden])")
            assert "No project yet" in page.locator("#projects").inner_text()

            # A new project, from the page
            page.fill("#new-name", "veilleuse")
            page.select_option("#new-chip", "c3")
            page.click("#new-form button[type=submit]")
            page.wait_for_selector("#wiring:not([hidden])")
            page.wait_for_selector("#state.saved")

            # Its firmware, in the code editor: the firmware's file opens first
            page.click("#tab-code")
            page.wait_for_selector("#file-name:text-is('veilleuse.yaml')")
            text = page.locator("#file-text")
            text.click()
            page.keyboard.press("Control+End")
            page.keyboard.type("\n# Written in the studio\n")
            page.wait_for_selector("#file-state.dirty")
            page.keyboard.press("Control+s")
            page.wait_for_selector("#file-state.saved")

            # A new scenario: it is in the run's list at once
            page.fill("#new-scenario-name", "soiree")
            page.click("#new-scenario button[type=submit]")
            page.wait_for_selector("#file-name:text-is('scenarios/soiree.yaml')")
            options = page.locator("#scenario option").all_inner_texts()
            assert options == ["scenario essai", "scenario soiree"], options

            # A part, drawn and saved
            page.click("#tab-wiring")
            page.locator("#types .type", has_text="buzzer").first.drag_to(
                page.locator("#canvas"), target_position={"x": 500, "y": 300}
            )
            page.wait_for_selector('[data-node="part:buzzer"]')
            page.keyboard.press("Control+s")
            page.wait_for_selector("#state.saved")

            # domiot.yaml in the code editor shows the drawn part
            page.click("#tab-code")
            page.locator("#files li", has_text="domiot.yaml").click()
            page.wait_for_selector("#file-name:text-is('domiot.yaml')")
            assert "type: buzzer" in text.input_value()

            # Back to the list, and the project opens again
            page.click("#go-home")
            page.wait_for_selector("#home:not([hidden])")
            page.locator("#projects li", has_text="veilleuse").click()
            page.wait_for_selector('[data-node="part:buzzer"]')
            # A system of two devices, from the page; a device opens as a project
            page.click("#go-home")
            page.wait_for_selector("#home:not([hidden])")
            page.fill("#system-name", "maison")
            page.fill("#system-devices", "detecteur, eclairage")
            page.click("#new-system button[type=submit]")
            page.wait_for_selector("#system:not([hidden])")
            assert page.locator("#system-devs li").count() == 2
            assert page.locator("#system-scenario option").all_inner_texts() == ["scenario essai"]
            assert not page.locator("#system-run").is_disabled()
            if args.screenshot:
                page.screenshot(path=str(args.screenshot.with_name("studio-system.png")))
            page.locator("#system-devs li", has_text="eclairage").click()
            page.wait_for_selector("#wiring:not([hidden])")
            assert page.locator("#name").input_value() == "eclairage"
            page.click("#go-home")
            page.locator("#projects li", has_text="veilleuse").click()
            page.wait_for_selector('[data-node="part:buzzer"]')
            if args.screenshot:
                args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                page.click("#tab-code")
                page.wait_for_selector("#file-name:text-is('veilleuse.yaml')")
                page.screenshot(path=str(args.screenshot))
            browser.close()
        folder = root / "veilleuse"
        firmware = (folder / "veilleuse.yaml").read_text(encoding="utf-8")
        assert firmware.endswith("# Written in the studio\n"), firmware[-80:]
        assert (folder / "scenarios" / "soiree.yaml").is_file()
        project = yaml12.load((folder / "domiot.yaml").read_text(encoding="utf-8"))
        assert any(p["type"] == "buzzer" for p in project["parts"]), project
        assert (root / "maison" / "system.yaml").is_file()
        assert (root / "maison" / "eclairage" / "eclairage.yaml").is_file()
        if errors:
            print("Errors in the page:", *errors, sep="\n  ")
            return 1
        print("The studio created, coded, drew and reopened a project.")
        return 0
    finally:
        server.terminate()
        server.wait(10)


if __name__ == "__main__":
    sys.exit(main())
