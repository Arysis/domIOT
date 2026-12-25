#!/usr/bin/env python3
"""One project opened in two pages: the comments of domiot.yaml stay when the plan is
saved, the second page to save is asked which version to keep, and a domiot.yaml of the
wrong shape opens as text instead of an empty plan. Needs `pip install playwright` and
its Chromium (or --chrome).

    python3 tests/e2e/studio_two_pages.py [--screenshot FILE] [--chrome PATH]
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

    from domiot import newproject, yaml12

    folder = Path(tempfile.mkdtemp()) / "serre"
    newproject.create(folder, "c3", "serre", "arduino")
    file = folder / "domiot.yaml"
    text = file.read_text(encoding="utf-8").replace("parts:\n", "parts:\n  # la serre du fond\n")
    file.write_text(text, encoding="utf-8")
    comments = [line for line in text.splitlines() if "#" in line]
    server = subprocess.Popen(
        [sys.executable, "-m", "domiot", "edit", str(folder), "--no-browser"],
        stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    errors: list[str] = []
    try:
        assert server.stdout is not None
        url = server.stdout.readline().split(" at ", 1)[1].strip()
        with sync_playwright() as pw:
            launch = {"executable_path": args.chrome} if args.chrome else {}
            browser = pw.chromium.launch(**launch)

            def open_page():
                page = browser.new_page(locale="fr-FR", viewport={"width": 1500, "height": 900})
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.set_default_timeout(10000)
                page.goto(url)
                return page

            def add(page, kind: str) -> None:
                page.click("#add")
                page.fill("#filter", kind)
                page.click(f'#types [data-type="{kind}"]')
                page.keyboard.press("Escape")

            def save(page) -> None:
                page.keyboard.press("Control+s")

            def ids() -> list[str]:
                return [p["id"] for p in yaml12.load(file.read_text(encoding="utf-8"))["parts"]]

            one, two = open_page(), open_page()
            for page in (one, two):
                page.wait_for_selector("#state.saved")
            start = ids()
            add(one, "relay")
            save(one)
            one.wait_for_selector("#state.saved")
            assert ids() == [*start, "relay"]
            now = file.read_text(encoding="utf-8")
            assert all(c in now for c in comments), now

            # The other page still has the old plan: it does not save over the new one
            add(two, "buzzer")
            save(two)
            two.wait_for_selector("#message-choices button")
            assert "modifié ailleurs" in two.locator("#message-text").text_content()
            assert ids() == [*start, "relay"]
            if args.screenshot:
                args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                two.screenshot(path=str(args.screenshot))
            two.click("#message-choices button:has-text('autre version')")
            two.wait_for_selector("#state.saved")
            assert two.evaluate("project.parts.map((p) => p.id)") == [*start, "relay"]

            # What is drawn while the plan is being saved is still to save
            two.evaluate("""() => {
              const real = window.call;
              window.call = (cmd, args) => {
                const reply = real(cmd, args);
                if (cmd !== "save") return reply;
                window.call = real;
                return reply.then((r) => { project.name = "tardif"; changed(); return r; });
              };
              dirty = true;
              return save();
            }""")
            assert two.locator("#state").get_attribute("class") == "dirty"
            save(two)
            two.wait_for_selector("#state.saved")
            assert "name: tardif" in file.read_text(encoding="utf-8")

            # And keeping one's own, when that is what one wants
            add(two, "buzzer")
            save(two)
            two.wait_for_selector("#state.saved")
            add(one, "servo")
            save(one)
            one.click("#message-choices button:has-text('mienne')")
            one.wait_for_selector("#state.saved")
            assert ids() == [*start, "relay", "servo"]

            # Shapes that cannot be drawn: the text and why, never "no error"
            good = file.read_text(encoding="utf-8")
            for wrong in ("parts: {a: 1}", "parts: [1, 2]", "buses: {b: 3.5}", "power: 3"):
                bad = f"format: 1\nname: serre\nboard: esp32-c3-devkitm-1\n{wrong}\n"
                file.write_text(bad, encoding="utf-8")
                page = open_page()
                page.wait_for_selector("#state.failed")
                said = page.locator("#message-text").text_content()
                assert "ligne 4" in said, said
                assert page.evaluate("code.text()") == bad
                page.evaluate(
                    "(t) => code.view.dispatch({changes: "
                    "{from: 0, to: code.view.state.doc.length, insert: t}})",
                    good,
                )
                save(page)
                page.wait_for_selector("#state.saved")
                assert len(page.evaluate("project.parts")) == len(ids())
                page.close()
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=30)
    if errors:
        print("Errors in the page:", *errors, sep="\n  ")
        return 1
    print("Two pages, one project: nothing lost.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
