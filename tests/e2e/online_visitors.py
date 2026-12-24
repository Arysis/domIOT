"""The studio for visitors, in the browser: a project without an account, which is not
saved, and the page says so; download it, leave, open it again; no place left.

The visitors' studios are plain processes here (tests/e2e/online_isolation.py has the
containers), with the stand-in emulator.

    python3 tests/e2e/online_visitors.py [--screenshot visitors.png] [--chrome PATH]"""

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

    from playwright.sync_api import Page, sync_playwright

    where = Path(tempfile.mkdtemp())
    (where / "flash.bin").write_bytes(b"\xff" * 4194304)
    fake = Path(__file__).resolve().parents[1] / "fake_qemu.py"
    visitor = (
        f"{sys.executable} -m domiot visitor {where}/{{name}} "
        f"--run-args '--qemu {fake} --flash {where / 'flash.bin'}'"
    )
    server = subprocess.Popen(
        [sys.executable, "-m", "domiot", "online", "--public-url", "https://studio.test",
         "--port", "0", "--visitors", "2", "--without-container", visitor],
        stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    errors: list[str] = []
    try:
        assert server.stdout is not None
        url = server.stdout.readline().split(" on ", 1)[1].split(" for ")[0]
        with sync_playwright() as pw:
            launch = {"executable_path": args.chrome} if args.chrome else {}
            browser = pw.chromium.launch(**launch)

            def visit(**options: object) -> Page:
                page = browser.new_context(
                    **{"locale": "fr-FR", "viewport": {"width": 1400, "height": 900}, **options}
                ).new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("dialog", lambda d: d.accept())  # "leave the page?"
                page.set_default_timeout(15000)
                page.goto(url)
                return page

            def shot(page: Page, name: str) -> None:
                if args.screenshot:
                    args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(args.screenshot.with_name(f"visitors-{name}.png")))

            one = visit()
            one.wait_for_selector("#visitor:has-text('Sans compte, rien n\\'est enregistré.')")
            one.wait_for_selector('h1:text-is("Bienvenue dans l\'atelier")')
            for hidden in ("#new-firmware", "#new-system-card", "#where", "#ahead"):
                assert not one.locator(hidden).is_visible(), hidden
            shot(one, "home")
            one.fill("#new-name", "Ma lampe")
            one.click("#new-form button[type=submit]")
            one.wait_for_selector("#state:text-is('Temporaire')")
            assert one.locator("#save").inner_text() == "Appliquer"
            one.wait_for_selector(".cm-content:has-text('void setup')")
            one.evaluate("code.view.dispatch({changes: {from: 0, insert: '// à moi\\n'}})")
            one.wait_for_selector("#state:text-is('Modifié')")

            # The program runs, on a server where nobody has an account
            one.click("#run")
            one.wait_for_selector("#run-state[data-state=running]", state="attached")
            shot(one, "run")
            one.click("#run-stop")
            one.wait_for_selector("#run:visible")

            # The page is reloaded: the project is still there. Then to a file
            one.reload()
            one.wait_for_selector("#state:text-is('Temporaire')")
            with one.expect_download() as download:
                one.click("#visitor-keep")
            packed = where / download.value.suggested_filename
            download.value.save_as(packed)
            assert packed.name == "ma-lampe.zip", packed

            # Someone else sees none of it; the third one waits for a place
            two = visit(locale="en-GB")
            two.wait_for_selector("#visitor:has-text('Without an account, nothing is saved.')")
            assert two.locator("#projects li").count() == 0
            three = visit(viewport={"width": 390, "height": 800})
            three.wait_for_selector("h1:text-is('Pas encore de place')")
            shot(three, "full")
            two.close()  # that one only looked: the place is free
            three.wait_for_selector('h1:text-is("Bienvenue dans l\'atelier")', timeout=20000)

            # The file opens again, as it was
            three.set_input_files("#bring-file", str(packed))
            three.wait_for_selector("#state:text-is('Temporaire')")
            assert three.locator("#name").input_value() == "ma-lampe"
            three.click("#side-code")
            three.wait_for_selector(".cm-content:has-text('// à moi')")
            shot(three, "phone")
            three.click("#go-home")
            three.wait_for_selector("#projects strong")
            shot(three, "phone-home")
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=30)
    if errors:
        print("Errors in the page:", *errors, sep="\n  ")
        return 1
    print("Visitors make projects without an account, and take them away.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
