"""The studio in English: a browser that is not in French gets it, no French text is left on
the first page, the plan, a part's settings and a run, and the button goes from one
language to the other on the same project.

    python3 tests/e2e/studio_english.py [--screenshot english.png] [--chrome PATH]"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

FRENCH = re.compile(r"[éèêàçùœÉÀ«]|\b(?:le|la|les|des|une|est|pas|dans|avec)\b")
# What the person sees, less the program (its template is in French) and the build's lines
SEEN = """() => {
  const skip = "#editor-pane, #build, #serial, #lang, svg";
  const out = [];
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const e = walk.currentNode.parentElement;
    if (e.closest(skip) || !e.checkVisibility() && !e.closest("select")) continue;
    out.push(walk.currentNode.data.trim());
  }
  for (const e of document.querySelectorAll("[title], [placeholder], [aria-label]")) {
    if (!e.closest("svg, #lang")) out.push(e.title, e.placeholder || "", e.ariaLabel || "");
  }
  return out.filter(Boolean);
}"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--chrome", help="a Chrome to use instead of Playwright's Chromium")
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    where = Path(tempfile.mkdtemp())
    (where / "flash.bin").write_bytes(b"\xff" * 4194304)
    fake = Path(__file__).resolve().parents[1] / "fake_qemu.py"
    server = subprocess.Popen(
        [sys.executable, "-m", "domiot", "studio", str(where / "projets"), "--no-browser",
         "--run-args", f"--qemu {fake} --flash {where / 'flash.bin'}"],
        stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    errors: list[str] = []
    try:
        assert server.stdout is not None
        url = server.stdout.readline().split(" at ", 1)[1].strip()
        with sync_playwright() as pw:
            launch = {"executable_path": args.chrome} if args.chrome else {}
            browser = pw.chromium.launch(**launch)
            page = browser.new_page(locale="en-GB", viewport={"width": 1400, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(15000)

            def check(name: str) -> None:
                left = [t for t in page.evaluate(SEEN) if FRENCH.search(t)]
                assert not left, f"{name}: {left}"
                if args.screenshot:
                    args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(args.screenshot.with_name(f"english-{name}.png")))

            page.goto(url)
            page.wait_for_selector("h1:text-is('Welcome to the studio')")
            check("welcome")
            page.select_option("#new-starter", "servo")
            page.click("#new-form button[type=submit]")
            page.wait_for_selector("#problems:has-text('No error')")
            assert page.locator("#name").input_value() == "my-project"
            page.click("#add")
            for group in page.locator("#groups button").all():
                group.click()
                check("parts")
            page.keyboard.press("Escape")
            page.locator('[data-node="part:servo"] .grab').click()
            page.wait_for_selector("#inspector:has-text('What it is for')")
            check("part")
            page.keyboard.press("Escape")
            page.click("#run")
            page.wait_for_selector("#run-state[data-state=running]", state="attached")
            page.wait_for_selector("#events li", state="attached")
            page.click("[data-log=events]")
            check("run")
            page.click("#run-stop")
            page.wait_for_selector("#run:visible")

            # Not saved: it stays. Saved: the same project, in French, then back
            page.evaluate("code.view.dispatch({changes: {from: 0, insert: '// x\\n'}})")
            page.click("#lang")
            page.wait_for_selector("#message:has-text('Save first')")
            page.keyboard.press("Control+s")
            page.wait_for_selector("#state.saved")
            page.click("#lang")
            page.wait_for_selector("#save:text-is('Enregistrer')")
            page.wait_for_selector("#state:text-is('Enregistré')")
            assert page.locator("#name").input_value() == "my-project"
            assert page.evaluate("document.documentElement.lang") == "fr"
            page.click("#lang")
            page.wait_for_selector("#state:text-is('Saved')")
            page.click("#go-home")
            page.wait_for_selector("#projects strong")
            check("home")
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=30)
    if errors:
        print("Errors in the page:", *errors, sep="\n  ")
        return 1
    print("The studio speaks English, and French again.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
