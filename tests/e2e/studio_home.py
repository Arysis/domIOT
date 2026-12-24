"""The studio's first page: the welcome, a project named as a person types it and started
with a part, then renamed, copied, deleted, taken back, and deleted for good.

    python3 tests/e2e/studio_home.py [--screenshot home.png] [--chrome PATH]"""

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

    root = Path(tempfile.mkdtemp()) / "projets"
    server = subprocess.Popen(
        [sys.executable, "-m", "domiot", "studio", str(root), "--no-browser", "--no-build-ahead"],
        stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    errors: list[str] = []

    def shot(page, name: str) -> None:
        if args.screenshot:
            args.screenshot.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(args.screenshot.with_name(f"{name}.png")), full_page=True)

    try:
        assert server.stdout is not None
        url = server.stdout.readline().split(" at ", 1)[1].strip()
        with sync_playwright() as pw:
            launch = {"executable_path": args.chrome} if args.chrome else {}
            browser = pw.chromium.launch(**launch)
            page = browser.new_page(locale="fr-FR", viewport={"width": 1300, "height": 860})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(10000)
            page.goto(url)
            page.wait_for_selector("#welcome:visible")
            shot(page, "welcome")

            # Named as one types, with a part and its code
            page.fill("#new-name", "Ma Lampe d'été")
            page.select_option("#new-starter", "thermometer")
            page.click("#new-form button[type=submit]")
            page.wait_for_selector('[data-node="part:thermometre"]')
            page.wait_for_selector("#problems:has-text('Aucune erreur')")
            assert "thermometre" in page.evaluate("code.text()")
            shot(page, "starter")
            page.click("#go-home")
            # No name at all: the page finds one
            for _ in range(2):
                page.click("#new-form button[type=submit]")
                page.wait_for_selector("#workshop:visible")
                page.click("#go-home")
                page.wait_for_selector("#home:visible")
            names = page.locator("#projects strong")
            assert set(names.all_inner_texts()) == {"ma-lampe-d-ete", "mon-projet", "mon-projet-2"}

            def act(name: str, what: str) -> None:
                page.click(f"[aria-label='Actions sur {name}']")
                if what == "Renommer":
                    shot(page, "home")
                page.click(f".menu button:text-is('{what}')")

            act("mon-projet", "Renommer")
            page.fill(".rename input", "Garage")
            page.keyboard.press("Enter")
            page.wait_for_selector("#projects strong:text-is('garage')")
            assert "name: garage\n" in (root / "garage/domiot.yaml").read_text(encoding="utf-8")

            act("ma-lampe-d-ete", "Dupliquer")
            page.wait_for_selector("#projects strong:text-is('ma-lampe-d-ete-2')")

            # Deleted, then taken back at once; deleted again, and from the trash for good
            act("garage", "Supprimer")
            page.wait_for_selector("#home-note:has-text('corbeille')")
            assert not (root / "garage").exists()
            shot(page, "deleted")
            page.click("#home-note button")
            page.wait_for_selector("#projects strong:text-is('garage')")
            assert page.is_hidden("#trash")
            act("garage", "Supprimer")
            page.click("#trash summary")
            page.click("#trash-empty")
            assert len(list((root / ".trash").iterdir())) == 1
            page.click("#trash-empty")
            page.wait_for_selector("#trash", state="hidden")
            assert not list((root / ".trash").iterdir())

            # On a phone, nothing is wider than the screen
            page.set_viewport_size({"width": 390, "height": 800})
            page.click("[aria-label='Actions sur mon-projet-2']")
            shot(page, "home-phone")
            assert page.evaluate("document.documentElement.scrollWidth") <= 390
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=30)
    if errors:
        print("Errors in the page:", *errors, sep="\n  ")
        return 1
    print("The first page makes, renames, copies and deletes projects.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
