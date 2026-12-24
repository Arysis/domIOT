#!/usr/bin/env python3
"""The criterion of M14: the ESPHome mailbox, redrawn with the mouse in the editor,
saves the same project.

Starts from the example's folder with only its firmware and services in domiot.yaml,
runs `domiot edit --no-browser`, then, in a headless browser, adds each part from the
+ button's list (the first by dragging it), names it, fills its settings, wires its pin
to the board and the power parts to each other, saves with Ctrl+S and compares the YAML
with the example's. Needs `pip install playwright` and its Chromium (or --chrome PATH).

    python3 tests/e2e/editor_draw.py [--screenshot FILE] [--chrome /usr/bin/google-chrome]
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "boite-aux-lettres-esphome"

# id, type, settings as typed in the form
PARTS = [
    ("reed_trappe", "reed_switch", {"pull": "down", "pull_resistor": "100 kohm", "wake": True}),
    ("reed_porte", "reed_switch", {"pull": "down", "pull_resistor": "100 kohm", "wake": True}),
    ("led", "led", {}),
    ("pont_batterie", "voltage_divider",
     {"r_top": "1 Mohm", "r_bottom": "1 Mohm", "capacitor": "100"}),  # 100 -> 100 nF
    ("batterie", "li_ion_18650", {"capacity": "3000"}),
    ("panneau", "solar_panel", {"power": "1 W", "tilt": "30"}),
    ("chargeur", "cn3791", {}),
    ("regulateur", "ldo_ht7333", {}),
]  # fmt: skip
PINS = [
    ("reed_trappe", "GPIO5"),
    ("reed_porte", "GPIO3"),
    ("led", "GPIO10"),
    ("pont_batterie", "GPIO4"),
]
POWER = [
    ("part:panneau:port:out", "part:chargeur:port:in"),
    ("part:chargeur:port:bat", "part:batterie:port:bat"),
    ("part:batterie:port:bat", "part:regulateur:port:in"),
    ("rail:3v3", "part:regulateur:port:out"),  # either way round
    ("part:batterie:port:bat", "part:pont_batterie:port:in"),
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--chrome", help="a Chrome to use instead of Playwright's Chromium")
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    from domiot import yaml12, yamltext

    folder = Path(tempfile.mkdtemp()) / "boite"
    shutil.copytree(EXAMPLE, folder)
    want = yaml12.load((EXAMPLE / "domiot.yaml").read_text(encoding="utf-8"))
    start = {k: want[k] for k in ("format", "name", "board", "firmware", "services")}
    (folder / "domiot.yaml").write_text(
        yamltext.to_yaml(start, "# drawn in the editor\n"), encoding="utf-8"
    )

    server = subprocess.Popen(
        [sys.executable, "-m", "domiot", "edit", str(folder), "--no-browser"],
        stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        assert server.stdout is not None
        line = server.stdout.readline()  # the CLI flushes its link
        if " at " not in line:
            print(f"domiot edit did not print its link: {line!r}")
            return 1
        url = line.split(" at ", 1)[1].strip()
        errors: list[str] = []
        with sync_playwright() as pw:
            browser = (
                pw.chromium.launch(executable_path=args.chrome)
                if args.chrome
                else pw.chromium.launch()
            )
            page = browser.new_page(locale="fr-FR", viewport={"width": 1700, "height": 1000})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: m.type == "error" and errors.append(m.text))
            page.goto(url)
            page.wait_for_selector("#state.saved")
            canvas = page.locator("#canvas")

            def center(key: str) -> tuple[float, float]:
                # In one step: each change draws the connectors anew, and a locator could
                # find one that is gone when its box is asked
                selector = f'[data-conn="{key}"] .hit'
                page.wait_for_selector(selector, state="attached")
                x, y = page.evaluate(
                    "(s) => { const b = document.querySelector(s).getBoundingClientRect();"
                    " return [b.x + b.width / 2, b.y + b.height / 2]; }",
                    selector,
                )
                return x, y

            def wire(a: str, b: str) -> None:
                page.mouse.move(*center(a))
                page.mouse.down()
                x, y = center(b)
                page.mouse.move(x - 20, y - 5, steps=5)
                page.mouse.move(x, y, steps=3)
                page.mouse.up()
                said = page.locator("#message-text").text_content()
                assert not said, said
                page.keyboard.press("Escape")

            for i, (pid, kind, settings) in enumerate(PARTS):
                page.click("#add")
                page.fill("#filter", kind)  # the types' own names are found too
                card = page.locator(f'#types [data-type="{kind}"]')
                if i == 0:
                    card.drag_to(canvas, target_position={"x": 900, "y": 300})
                else:
                    card.click()
                name = page.locator('#form [data-param="id"]')
                name.fill(pid)
                name.press("Enter")
                page.wait_for_selector(f'[data-node="part:{pid}"]')
                for key, value in settings.items():
                    box = page.locator(f'#form [data-param="{key}"]')
                    tag = box.evaluate("e => e.tagName + ':' + e.type")
                    if tag == "INPUT:checkbox":
                        box.check()
                    elif tag.startswith("SELECT"):
                        box.select_option(str(value))
                    else:
                        box.fill(str(value))
                        box.press("Enter")
            page.keyboard.press("Escape")  # the settings no longer cover the plan
            page.click("#fit")
            for pid, pin in PINS:
                wire(f"part:{pid}:pin", f"board:{pin}")
            for a, b in POWER:
                wire(a, b)
            page.keyboard.press("Control+s")
            page.wait_for_selector("#state.saved")
            page.wait_for_selector("#count:text-is('0')", state="attached")
            if args.screenshot:
                args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(args.screenshot))
            browser.close()
    finally:
        server.terminate()
        server.wait(10)
    text = (folder / "domiot.yaml").read_text(encoding="utf-8")
    print(text)
    if errors:
        print("Script errors in the page:", *errors, sep="\n  ")
        return 1
    if yaml12.load(text) != want:
        print("The drawn project is not the example's")
        return 1
    if not text.startswith("# drawn in the editor\n") or not (folder / "editor.json").exists():
        print("The header comment or editor.json is missing")
        return 1
    print("The mailbox drawn with the mouse is the example's project.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
