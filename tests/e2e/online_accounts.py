"""The accounts of the online studio, in the browser: a visitor makes a project, creates an
account without losing it, finds it on another device, and erases everything.

The visitors' studios are plain processes here (tests/e2e/online_isolation.py has the
containers), with the stand-in emulator.

    python3 tests/e2e/online_accounts.py [--screenshot accounts.png] [--chrome PATH]"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

PASSWORD = "lampe de chevet"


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
         "--port", "0", "--visitors", "2", "--accounts", str(where / "accounts.db"),
         "--without-container", visitor],
        stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    errors: list[str] = []
    try:
        assert server.stdout is not None
        url = server.stdout.readline().split(" on ", 1)[1].split(" for ")[0]
        with sync_playwright() as pw:
            launch = {"executable_path": args.chrome} if args.chrome else {}
            browser = pw.chromium.launch(**launch)

            def device(**options: object) -> Page:
                page = browser.new_context(
                    **{"locale": "fr-FR", "viewport": {"width": 1400, "height": 900}, **options}
                ).new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("dialog", lambda d: d.accept())
                page.set_default_timeout(15000)
                page.goto(url)
                return page

            def shot(page: Page, name: str) -> None:
                if args.screenshot:
                    args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(args.screenshot.with_name(f"accounts-{name}.png")))

            one = device()
            one.fill("#new-name", "Ma lampe")
            one.click("#new-form button[type=submit]")
            one.wait_for_selector("#state:text-is('Temporaire')")

            # An account, from the project: it stays on the page, and what is typed too
            one.wait_for_selector(".cm-content:has-text('void setup')")
            one.evaluate("code.view.dispatch({changes: {from: 0, insert: '// à moi\\n'}})")
            one.click("#visitor-account")
            shot(one, "sign-up")
            one.fill("#account-name", "Zoé")
            one.fill("#account-password", "court")
            one.click("#account-go")
            one.wait_for_selector("#account-error:has-text('10 caractères')")
            one.fill("#account-password", PASSWORD)
            one.click("#account-go")
            one.wait_for_selector("#account-secret:not(:empty)")
            code = one.locator("#account-secret").inner_text()
            shot(one, "code")
            one.click("#account-go")
            one.wait_for_selector("#account:text-is('Zoé')")
            one.wait_for_selector("#state:text-is('Enregistré')")
            assert one.locator("#name").input_value() == "ma-lampe"
            assert one.locator("#visitor").is_hidden()
            one.evaluate("code.view.dispatch({changes: {from: 0, insert: '// encore\\n'}})")
            one.wait_for_selector("#state:text-is('Non enregistré')")
            one.click("#save")
            one.wait_for_selector("#state:text-is('Enregistrement…')")
            one.wait_for_selector("#state:text-is('Enregistré')")
            shot(one, "saved")

            # The password is forgotten: on a phone, the code gives the account back
            phone = device(viewport={"width": 390, "height": 800})
            phone.wait_for_selector("#visitor-account:visible")
            phone.click("#account")
            phone.click("#account-links button:has-text('oublié')")
            phone.fill("#account-name", "zoé")
            phone.fill("#account-code", code)
            phone.fill("#account-new", PASSWORD + " 2")
            phone.click("#account-go")
            phone.wait_for_selector("#account-secret:not(:empty)")
            phone.click("#account-go")
            phone.wait_for_selector("#projects strong:text-is('ma-lampe')")
            shot(phone, "phone")
            phone.click("#projects button:has-text('ma-lampe')")
            phone.click("#side-code")
            phone.wait_for_selector(".cm-content:has-text('// encore')")

            # The first device was logged out by it: nothing of the account is left there
            one.wait_for_selector("#account:text-is('Se connecter')")
            assert one.locator("#projects strong:text-is('ma-lampe')").count() == 0
            one.click("#account")
            one.fill("#account-name", "Zoé")
            one.fill("#account-password", PASSWORD + " 2")
            one.click("#account-go")
            one.wait_for_selector("#projects strong:text-is('ma-lampe')")

            # Erased, from the server too
            one.click("#account")
            shot(one, "member")
            one.click("#account-links button:has-text('Effacer')")
            one.fill("#account-password", PASSWORD + " 2")
            one.click("#account-go")
            one.wait_for_selector("#account:text-is('Se connecter')")
            phone.wait_for_selector("#account:text-is('Se connecter')")
            browser.close()
            kept = b"".join(p.read_bytes() for p in where.glob("accounts.db*"))
            assert "Zoé".encode() not in kept and b"ma-lampe" not in kept
    finally:
        server.terminate()
        server.wait(timeout=60)
    if errors:
        print("Errors in the page:", *errors, sep="\n  ")
        return 1
    print("An account keeps its projects from one device to the next, until it is erased.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
