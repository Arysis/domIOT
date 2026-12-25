#!/usr/bin/env python3
"""Wires between parts and the breadboard, with the mouse (ADR 0023): a pump goes behind
a relay and its example takes the relay's pin; an LED dropped on a breadboard gets the
GPIO its column is wired to, loses it when it moves away, and Ctrl+Z puts it back; what is
saved opens again the same. Needs `pip install playwright` and its Chromium (or --chrome).

    python3 tests/e2e/studio_wires.py [--screenshot FILE] [--chrome PATH]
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
            page = browser.new_page(locale="fr-FR", viewport={"width": 1700, "height": 1000})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: m.type == "error" and errors.append(m.text))
            page.set_default_timeout(10000)
            page.goto(url)
            page.wait_for_selector("#state.saved")

            def screen(x: float, y: float) -> tuple[float, float]:
                box = page.locator("#canvas").bounding_box()
                assert box
                v = page.evaluate("layout.view")
                return box["x"] + (x - v["x"]) * v["zoom"], box["y"] + (y - v["y"]) * v["zoom"]

            def at(key: str) -> tuple[float, float]:
                """Where a connector or a hole is on the screen."""
                p = page.evaluate("k => HOLE.test(k) ? holePlace(k) : conns.get(k)", key)
                return screen(p["x"], p["y"])

            def drag(start: tuple[float, float], end: tuple[float, float]) -> None:
                page.mouse.move(*start)
                page.mouse.down()
                page.mouse.move(end[0] - 9, end[1] - 6, steps=4)
                page.mouse.move(*end, steps=3)
                page.mouse.up()

            def wire(a: str, b: str) -> None:
                drag(at(a), at(b))
                said = page.locator("#message-text").text_content()
                assert not said, f"{a} to {b}: {said}"
                page.keyboard.press("Escape")

            def add(kind: str, name: str = "") -> None:
                page.click("#add")
                page.fill("#filter", name or kind)
                page.click(f'#types [data-type="{kind}"]')
                page.keyboard.press("Escape")
                page.click("#fit")

            def part(pid: str) -> dict:
                return page.evaluate("id => partById(id)", pid)

            # The board drives the relay, the relay feeds the pump
            add("relay")
            add("water_pump")
            wire("part:relay:pin", "board:GPIO4")
            wire("part:water_pump:pin", "part:relay:out:no")
            assert part("water_pump") == {
                "id": "water_pump", "type": "water_pump", "through": "relay.no",
            }  # fmt: skip
            page.wait_for_selector("#count:text-is('0')", state="attached")
            page.evaluate("selected = {kind: 'part', id: 'water_pump'}; showForm()")
            page.click("#insert-code")
            page.wait_for_selector("#run-note:has-text('Code de water_pump ajouté')")
            assert "const int BROCHE_WATER_PUMP = 4;" in page.evaluate("code.text()")
            page.keyboard.press("Escape")

            # A breadboard, a LED in it, a wire from its column to the board
            add("breadboard", "plaque")
            add("led")
            page.evaluate("selected = null; showForm()")
            grip = page.evaluate(
                "() => { const n = layout.nodes['part:led'], c = conns.get('part:led:pin');"
                " return { dx: c.x - n.x, dy: c.y - n.y, x: n.x + 20, y: n.y + 14 } }"
            )

            def drop(hole: str) -> None:
                n = page.evaluate("layout.nodes['part:led']")
                p = page.evaluate("k => holePlace(k)", hole)
                move = (p["x"] - grip["dx"] - n["x"], p["y"] - grip["dy"] - n["y"])
                drag(screen(n["x"] + 20, n["y"] + 14),
                     screen(n["x"] + 20 + move[0] + 1.5, n["y"] + 14 + move[1] - 1.2))  # fmt: skip

            drop("bb:1:d12")
            assert page.evaluate("nets().plugged.get('part:led:pin')") == "bb:1:d12"
            wire("bb:1:e12", "board:GPIO5")
            assert part("led")["pin"] == "GPIO5"
            if args.screenshot:
                args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(args.screenshot))
            drop("bb:1:d20")
            assert "pin" not in part("led"), part("led")
            page.keyboard.press("Control+z")
            assert part("led")["pin"] == "GPIO5"
            # Through another column, by a wire between two holes
            drop("bb:1:d20")
            page.keyboard.press("Escape")  # its settings are over the holes
            wire("bb:1:a12", "bb:1:e20")
            assert part("led")["pin"] == "GPIO5"
            # The + line on the LED's column is a short circuit, said at once
            drag(at("bb:1:tp9"), at("bb:1:e20"))
            assert "se touchent" in page.locator("#message-text").text_content()
            page.keyboard.press("Escape")
            page.locator("#canvas").focus()
            page.keyboard.press("Control+z")
            page.wait_for_selector("#count:text-is('0')", state="attached")

            page.keyboard.press("Control+s")
            page.wait_for_selector("#state.saved")
            saved = yaml12.load((folder / "domiot.yaml").read_text(encoding="utf-8"))
            page.reload()
            page.wait_for_selector("#state.saved")
            assert page.evaluate("layout.jumpers.length") == 6
            assert page.evaluate("project.parts") == saved["parts"]
            assert page.evaluate("[...netWires()]") == [["part:led:pin", "board:GPIO5"]]

            # Without the breadboard, the wires that went through it are gone
            page.evaluate("selected = {kind: 'breadboard', id: 'bb:1'}; removeSelected()")
            assert "pin" not in part("led") and part("water_pump")["through"] == "relay.no"
            page.evaluate("undo(); dirty = false; showState()")
            browser.close()
    finally:
        server.terminate()
        server.wait(10)
    if errors:
        print("Script errors in the page:", *errors, sep="\n  ")
        return 1
    print("The relay feeds the pump, and the breadboard's holes make the wires.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
