#!/usr/bin/env python3
"""What the studio shows while it builds: the tools installed ahead from its first page,
then a run that says what it is doing and for how long. PlatformIO is a stand-in that
prints its lines slowly. Needs `pip install playwright` and its Chromium (or --chrome).
Not for Windows (the stand-in is a script on the PATH).

    python3 tests/e2e/studio_build.py [--screenshot FILE] [--chrome PATH]
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PIO = f"""#!{sys.executable}
import json, os, pathlib, sys, time
build = pathlib.Path(".pio/build/esp32-c3").resolve()
if sys.argv[1] == "run":
    lines = ["Tool Manager: Installing espressif/toolchain-riscv32-esp @ 14.2.0"]
    lines += [f"Compiling .pio/build/esp32-c3/FrameworkArduino/{{i}}.cpp.o" for i in range(1, 8)]
    for line in lines + ["Linking .pio/build/esp32-c3/firmware.elf"]:
        print(line, flush=True)
        time.sleep(3 if "Manager" in line else 0.7)
    build.mkdir(parents=True, exist_ok=True)
    (build / "firmware.bin").write_bytes(b"x")
    if "prepare" not in os.getcwd():
        sys.exit("src/main.cpp:3:1: error: the stand-in builds nothing")
else:
    print(json.dumps({{"esp32-c3": {{"prog_path": str(build / "firmware.elf"), "extra": {{}}}}}}))
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshot", type=Path, help="the note of a run being built")
    parser.add_argument("--home-screenshot", type=Path, help="the tools being installed")
    parser.add_argument("--chrome", help="a Chrome to use instead of Playwright's Chromium")
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    where = Path(tempfile.mkdtemp())
    (where / "bin").mkdir()
    pio = where / "bin" / "pio"
    pio.write_text(PIO, encoding="utf-8")
    pio.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{pio.parent}{os.pathsep}{os.environ['PATH']}",
        "PLATFORMIO_CORE_DIR": str(where / "core"),
    }
    env.setdefault("DOMIOT_HOME", str(where / "home"))
    server = subprocess.Popen(
        [sys.executable, "-m", "domiot", "studio", str(where / "projets"), "--no-browser"],
        stdout=subprocess.PIPE, text=True, env=env,
    )  # fmt: skip
    errors: list[str] = []

    def shot(page, path: Path | None) -> None:
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(path))

    try:
        assert server.stdout is not None
        url = server.stdout.readline().split(" at ", 1)[1].strip()
        with sync_playwright() as pw:
            launch = {"executable_path": args.chrome} if args.chrome else {}
            page = pw.chromium.launch(**launch).new_page(viewport={"width": 1400, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(20000)
            page.goto(url)
            # The tools, from the first page. The emulator comes first: a download
            page.click("#ahead-arduino")
            text = "#ahead-text:has-text('{}')"
            started = text.format("téléchargement des outils")
            page.wait_for_selector(f"{started}, #message-text:not(:empty)", timeout=300_000)
            said = page.locator("#message-text").text_content()
            assert not said, said
            shot(page, args.home_screenshot)
            page.reload()  # it goes on without the page
            page.wait_for_selector(text.format("Installation des outils"))
            page.wait_for_selector(text.format("fichiers"))
            page.wait_for_selector(text.format("Les outils C++ sont prêts"))
            assert page.is_hidden("#ahead-arduino") and page.is_visible("#ahead-esphome")

            # A run: the stage, the count and the time, then the compiler's error
            page.fill("#new-name", "essai")
            page.click("#new-form button[type=submit]")
            page.click("#run")
            note = "#run-note:has-text('{}')"
            page.wait_for_selector(note.format("téléchargement des outils"))
            page.wait_for_selector(note.format("compilation, 3 fichiers"))
            shot(page, args.screenshot)
            page.wait_for_selector(note.format("assemblage du programme"))
            page.wait_for_selector(note.format("Le programme ne compile pas"))
            page.wait_for_timeout(1500)  # the clock has stopped
            assert "ne compile pas" in (page.locator("#run-note").text_content() or "")
    finally:
        server.terminate()
        server.wait(timeout=60)
    if errors:
        print("Errors in the page:", *errors, sep="\n  ")
        return 1
    print("The studio says what it builds.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
