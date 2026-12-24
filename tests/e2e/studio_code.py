#!/usr/bin/env python3
"""The studio's code editor, from a person's side: a new C++ project opens on its
main.cpp, Arduino's functions are proposed, a mistake is shown on its line after the
build, then the corrected program runs without a scenario and the serial monitor shows
what it prints. Last, every board is drawn with its wires. PlatformIO and the emulator are stand-ins (this file and
tests/fake_qemu.py). Needs `pip install playwright` and its Chromium (or --chrome PATH).

    python3 tests/e2e/studio_code.py [--screenshot FILE] [--chrome PATH]
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# `pio run` refuses a main.cpp with a missing semicolon, like gcc; `pio project metadata`
# names the images of a build
PIO = """\
#!{python}
import json, pathlib, sys
source = pathlib.Path("src/main.cpp").read_text(encoding="utf-8").splitlines()
env = sys.argv[sys.argv.index("-e") + 1]
build = pathlib.Path(".pio/build").resolve() / env
if sys.argv[1] == "run":
    print("Compiling " + str(pathlib.Path(".pio/build") / env / "src/main.cpp.o"), flush=True)
    for n, line in enumerate(source, 1):
        if line.strip().startswith("delay(") and ";" not in line:
            column = line.index(")") + 2
            print("src/main.cpp: In function 'void loop()':")
            print(f"src/main.cpp:{{n}}:{{column}}: error: expected ';' before '}}}}' token")
            sys.exit(1)
    build.mkdir(parents=True, exist_ok=True)
    for name in ("bootloader", "partitions", "firmware"):
        (build / (name + ".bin")).write_bytes(b"x")
else:
    images = [{{"offset": "0x0", "path": str(build / "bootloader.bin")}},
              {{"offset": "0x8000", "path": str(build / "partitions.bin")}}]
    print(json.dumps({{env: {{"prog_path": str(build / "firmware.elf"),
          "extra": {{"flash_images": images, "application_offset": "0x10000"}}}}}}))
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--chrome", help="a Chrome to use instead of Playwright's Chromium")
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    folder = Path(tempfile.mkdtemp())
    root, tools = folder / "projets", folder / "bin"
    tools.mkdir()
    (tools / "pio").write_text(PIO.format(python=sys.executable), encoding="utf-8")
    (tools / "pio").chmod(0o755)
    run_args = f"--qemu {ROOT / 'tests' / 'fake_qemu.py'} --broker builtin"
    server = subprocess.Popen(
        [sys.executable, "-m", "domiot", "studio", str(root), "--no-browser",
         "--run-args", run_args],
        stdout=subprocess.PIPE, text=True,
        env={**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"},
    )  # fmt: skip

    def shot(name: str) -> None:
        if args.screenshot:
            args.screenshot.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(args.screenshot.with_stem(f"{args.screenshot.stem}-{name}")))

    try:
        assert server.stdout is not None
        line = server.stdout.readline()
        if " at " not in line:
            print(f"domiot studio did not print its link: {line!r}")
            return 1
        errors: list[str] = []
        with sync_playwright() as pw:
            launch = {"executable_path": args.chrome} if args.chrome else {}
            browser = pw.chromium.launch(**launch)
            # The page's CSP stays on here: the code editor has to live with it
            page = browser.new_page(locale="fr-FR", viewport={"width": 1500, "height": 950})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: m.type == "error" and errors.append(m.text))
            page.set_default_timeout(10000)
            page.goto(line.split(" at ", 1)[1].strip())

            # A new project is in C++, and opens on main.cpp
            page.fill("#new-name", "lampe")
            page.click("#new-form button[type=submit]")
            page.wait_for_selector("#file-name:text-is('firmware/src/main.cpp')")
            tabs = page.locator("#code-tabs button").all_inner_texts()
            assert tabs == ["main.cpp", "platformio.ini", "Schéma", "Tous les fichiers"], tabs
            assert page.locator("#scenario").is_hidden()
            page.wait_for_selector("#state.saved")
            shot("main")

            # Arduino's functions are proposed as one types, brackets close themselves
            content = page.locator("#editor-pane .cm-content")
            content.click()
            page.keyboard.press("Control+End")
            page.keyboard.type("void test() {\ndigitalWr")
            option = page.locator(".cm-tooltip-autocomplete li", has_text="digitalWrite")
            option.wait_for()
            shot("complete")
            page.wait_for_timeout(150)  # the list takes Enter after a moment
            page.keyboard.press("Enter")
            text = page.evaluate("code.text()")
            assert text.endswith("void test() {\n  digitalWrite(broche, HIGH);\n}"), text[-80:]
            page.keyboard.press("Escape")

            # A part explains itself, and its example goes in the program with its library
            plain = page.evaluate("code.text()")
            page.evaluate(
                "project.parts.push({id: 'cave', type: 'dht22', pin: 'GPIO4'}); changed();"
                "selected = {kind: 'part', id: 'cave'}; showForm()"
            )
            guide = page.locator("#form .guide").inner_text()
            assert "température et d'humidité" in guide and "10 kΩ" in guide, guide
            page.locator("#insert-code").scroll_into_view_if_needed()
            shot("guide")
            page.click("#insert-code")
            page.wait_for_selector("#run-note:has-text('Code de cave ajouté')")
            text = page.evaluate("code.text()")
            assert "#include <DHT.h>" in text and "DHT cave(4, DHT22);" in text, text
            shot("inserted")
            page.click('[data-tab="firmware/platformio.ini"]')
            page.wait_for_selector("#file-name:text-is('firmware/platformio.ini')")
            assert "adafruit/DHT sensor library" in page.evaluate("code.text()")
            content.click()
            page.keyboard.press("Control+z")
            assert page.evaluate("code.text()").rstrip().endswith("lib_deps =")
            page.click('[data-tab="firmware/src/main.cpp"]')
            page.click("#insert-code")
            page.wait_for_selector("#message-text:has-text('Le programme s')")
            content.click()
            page.keyboard.press("Control+z")
            assert page.evaluate("code.text()") == plain
            page.evaluate("undo(); dirty = false; showState()")
            text = plain

            # Another file and back: the text and its undo history are still there
            page.click('[data-tab="domiot.yaml"]')
            page.wait_for_selector("#file-name:text-is('domiot.yaml')")
            page.click('[data-tab="firmware/src/main.cpp"]')
            assert page.evaluate("code.text()") == text
            content.click()
            for _ in range(12):
                page.keyboard.press("Control+z")
            assert "test()" not in page.evaluate("code.text()")
            page.wait_for_selector("#state.saved")

            # Search
            page.keyboard.press("Control+f")
            page.wait_for_selector(".cm-search input[name=search]")
            page.keyboard.type("delay(20)")
            page.keyboard.press("Enter")
            page.keyboard.press("Escape")
            # A mistake: the build's error is on its line, in French
            page.keyboard.insert_text("delay(20)")
            page.keyboard.press("Delete")  # the semicolon
            page.click("#run")
            page.wait_for_selector("#run-note.lost")
            assert "ne compile pas" in page.locator("#run-note").inner_text()
            page.wait_for_selector(".cm-lintRange-error")
            problem = page.locator("#issues li.error").inner_text()
            assert "il manque « ; » avant « } »" in problem and "ligne" in problem, problem
            shot("error")
            page.click('[data-log="build"]')
            assert "error: expected" in page.locator("#build").inner_text()

            # Corrected: it runs, without a scenario, and its prints are shown
            content.click()
            page.keyboard.press("Control+z")
            page.keyboard.press("Control+Enter")
            page.wait_for_selector("#run-pause:not([hidden])")
            assert page.locator(".cm-lintRange-error").count() == 0
            assert page.evaluate("code.text()").endswith("se stabiliser\n}\n")
            page.wait_for_selector('[data-node="part:bouton"]')
            page.wait_for_selector("#serial:not([hidden]):has-text('[domiot] wake=')")
            shot("serial")
            # The code can be saved during the run
            content.click()
            page.keyboard.press("Control+Home")
            page.keyboard.type("// v2\n")
            page.keyboard.press("Control+s")
            page.wait_for_selector("#run-note:has-text('Relance')")
            page.click("#run-stop")
            page.wait_for_selector("#run:not([hidden])")

            # Every board is drawn with a wire to each of its pins, whatever its edge
            lost = page.evaluate("""() => {
              const lost = [];
              for (const [id, b] of Object.entries(cat.boards)) {
                const pins = Object.keys(b.pins).filter((p) => !b.pins[p].reserved);
                project.board = id;
                project.buses = {};
                project.parts = pins.map((pin, i) => ({ id: `led${i}`, type: "led", pin }));
                layout.nodes = {};
                draw();
                const wires = document.querySelectorAll("#wires .wire-hit").length;
                if (wires !== pins.length) lost.push(`${id}: ${wires} of ${pins.length}`);
              }
              return lost;
            }""")
            assert lost == [], lost
            browser.close()
        saved = (root / "lampe" / "firmware" / "src" / "main.cpp").read_text(encoding="utf-8")
        assert saved.startswith("// v2\n") and "delay(20);" in saved, saved
        if errors:
            print("Errors in the page:", *errors, sep="\n  ")
            return 1
        print("The studio wrote, corrected and ran a C++ program.")
        return 0
    finally:
        server.terminate()
        server.wait(30)


if __name__ == "__main__":
    sys.exit(main())
