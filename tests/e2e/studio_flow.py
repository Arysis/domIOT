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
from typing import Any


def write(page: Any, text: str) -> None:
    """Replaces the text of the file in the code editor, at once (a paste)."""
    page.locator("#editor-pane .cm-content").click()
    page.keyboard.press("Control+a")
    page.keyboard.insert_text(text)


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
            # bypass_csp: the page forbids eval, which wait_for_function needs
            page = browser.new_page(
                locale="fr-FR", viewport={"width": 1500, "height": 950}, bypass_csp=True
            )
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: m.type == "error" and errors.append(m.text))
            page.goto(url)
            page.wait_for_selector("#home:not([hidden])")
            assert page.is_visible("#welcome") and page.locator("#projects li").count() == 0

            # A new project, from the page
            page.fill("#new-name", "veilleuse")
            page.select_option("#new-firmware", "esphome")
            page.select_option("#new-chip", "c3")
            page.click("#new-form button[type=submit]")
            page.wait_for_selector("#workshop:not([hidden])")
            page.wait_for_selector("#state.saved")

            # Its firmware, in the code editor: the firmware's file opens first
            page.wait_for_selector("#file-name:text-is('veilleuse.yaml')")
            text = page.locator("#editor-pane .cm-content")
            text.click()
            page.keyboard.press("Control+End")
            page.keyboard.type("\n# Written in the studio\n")
            page.wait_for_selector("#state.dirty")
            page.keyboard.press("Control+s")
            page.wait_for_selector("#state.saved")

            # A new scenario: it is in the run's list at once
            page.click('[data-tab=""]')
            page.fill("#new-scenario-name", "soiree")
            page.click("#new-scenario button[type=submit]")
            page.wait_for_selector("#file-name:text-is('scenarios/soiree.yaml')")
            options = page.locator("#scenario option").all_inner_texts()
            assert options == ["essai", "soiree", "Sans scénario"], options

            # A part, drawn and saved
            page.click("#add")
            page.click('[data-group="son"]')
            page.click('#types [data-type="buzzer"]')
            page.wait_for_selector('[data-node="part:buzzer"]')

            # domiot.yaml, next to the plan, shows the drawn part before it is saved
            page.click('[data-tab="domiot.yaml"]')
            page.wait_for_selector("#file-name:text-is('domiot.yaml')")
            page.wait_for_function("code.text().includes('type: buzzer')")
            page.keyboard.press("Control+s")
            page.wait_for_selector("#state.saved")
            # Undone, then done again
            page.locator('[data-node="part:buzzer"] .grab').click()
            page.keyboard.press("Delete")
            assert page.locator('[data-node="part:buzzer"]').count() == 0
            page.keyboard.press("Control+z")
            page.wait_for_selector('[data-node="part:buzzer"]')
            page.keyboard.press("Control+s")
            page.wait_for_selector("#state.saved")

            # Back to the list, and the project opens again
            page.click("#go-home")
            page.wait_for_selector("#home:not([hidden])")
            page.locator("#projects li", has_text="veilleuse").click()
            page.wait_for_selector('[data-node="part:buzzer"]')
            # A system of two devices, from the page; a device opens as a project
            page.click("#go-home")
            page.wait_for_selector("#home:not([hidden])")
            page.click("#home details.card summary")
            page.fill("#system-name", "maison")
            page.fill("#system-devices", "detecteur, eclairage")
            page.click("#new-system button[type=submit]")
            page.wait_for_selector("#system:not([hidden])")
            assert page.locator("#system-devs li").count() == 2
            assert page.locator("#system-scenario option").all_inner_texts() == ["essai"]
            assert not page.locator("#system-run").is_disabled()
            if args.screenshot:
                page.screenshot(path=str(args.screenshot.with_name("studio-system.png")))
            page.locator("#system-devs li", has_text="eclairage").click()
            page.wait_for_selector("#workshop:not([hidden])")
            assert page.locator("#name").input_value() == "eclairage"
            page.click("#go-home")
            page.locator("#projects li", has_text="veilleuse").click()
            page.wait_for_selector('[data-node="part:buzzer"]')
            # A second page on another project: the first one still saves to its own
            phone = browser.new_page(locale="fr-FR")
            phone.on("pageerror", lambda e: errors.append(str(e)))
            phone.goto(url)
            phone.locator("#projects li.device", has_text="maison/detecteur").click()
            phone.wait_for_selector("#workshop:not([hidden])")
            page.locator('[data-node="part:buzzer"] .grab').click()
            page.click("#remove")
            page.keyboard.press("Control+s")
            page.wait_for_selector("#state.saved")
            page.reload()  # and it opens its project again
            page.wait_for_selector("#workshop:not([hidden])")
            assert page.locator("#name").input_value() == "veilleuse"
            assert page.locator('[data-node="part:buzzer"]').count() == 0

            # domiot.yaml broken in Code: the studio still opens, on the file to fix
            page.click('[data-tab="domiot.yaml"]')
            page.wait_for_selector("#file-name:text-is('domiot.yaml')")
            good = page.evaluate("code.text()")
            write(page, "name: [oups\n")
            page.keyboard.press("Control+s")
            page.wait_for_selector("#state.failed")
            page.reload()
            page.wait_for_selector("#file-name:text-is('domiot.yaml')")
            assert "n'est pas un YAML valable" in page.locator("#message").inner_text()
            assert page.locator("#run").is_disabled()
            page.click("#add")  # nothing is drawn over a file that cannot be read
            assert page.locator("#picker").is_hidden()
            write(page, good)
            page.keyboard.press("Control+s")
            page.wait_for_selector("#state.saved")
            page.wait_for_selector('[data-node="part:voyant"]')
            if args.screenshot:
                args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                page.click('[data-tab="veilleuse.yaml"]')
                page.wait_for_selector("#file-name:text-is('veilleuse.yaml')")
                page.screenshot(path=str(args.screenshot))
            browser.close()
        folder = root / "veilleuse"
        firmware = (folder / "veilleuse.yaml").read_text(encoding="utf-8")
        assert firmware.endswith("# Written in the studio\n"), firmware[-80:]
        assert (folder / "scenarios" / "soiree.yaml").is_file()
        project = yaml12.load((folder / "domiot.yaml").read_text(encoding="utf-8"))
        assert [p["id"] for p in project["parts"]] == ["bouton", "voyant"], project
        other = yaml12.load((root / "maison" / "detecteur" / "domiot.yaml").read_text("utf-8"))
        assert other["name"] == "detecteur", other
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
