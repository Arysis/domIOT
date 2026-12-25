#!/usr/bin/env python3
"""The plan's cables, arranged with the mouse: a stretch and a corner of a cable are dragged,
a double click adds and removes a point, the corners follow a part that moves, a colour is
chosen, and the automatic path comes back. A cable is also made with clicks, a point at each.
Then redo, duplicate, the arrow keys, the settings' place, and what is saved opens again the
same. Needs `pip install playwright` and its Chromium (or --chrome).

    python3 tests/e2e/studio_cables.py [--screenshot FILE] [--chrome PATH]
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from itertools import pairwise
from pathlib import Path

LED = "part:voyant:pin|board:GPIO10"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--chrome", help="a Chrome to use instead of Playwright's Chromium")
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    from domiot import newproject

    folder = Path(tempfile.mkdtemp()) / "cables"
    newproject.create(folder, "c3", "cables", "arduino")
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
            yaml = (folder / "domiot.yaml").read_text(encoding="utf-8")

            def screen(x: float, y: float) -> tuple[float, float]:
                box = page.locator("#canvas").bounding_box()
                assert box
                v = page.evaluate("layout.view")
                return box["x"] + (x - v["x"]) * v["zoom"], box["y"] + (y - v["y"]) * v["zoom"]

            def path(key: str) -> list[list[float]]:
                """The cable's ends and corners."""
                return page.evaluate("k => drawn.get(k).points", key)

            def at(key: str) -> tuple[float, float]:
                p = page.evaluate("k => conns.get(k)", key)
                return screen(p["x"], p["y"])

            def drag(start: tuple[float, float], dx: float, dy: float) -> None:
                """Moves by dx, dy on the plan."""
                zoom = page.evaluate("layout.view.zoom")
                page.mouse.move(*start)
                page.mouse.down()
                page.mouse.move(start[0] + dx * zoom, start[1] + dy * zoom, steps=6)
                page.mouse.up()

            def middle(key: str, i: int) -> tuple[float, float]:
                (x1, y1), (x2, y2) = path(key)[i : i + 2]
                return screen((x1 + x2) / 2, (y1 + y2) / 2)

            def straight(key: str) -> bool:
                p = path(key)
                return all(abs(a[0] - b[0]) < 0.1 or abs(a[1] - b[1]) < 0.1 for a, b in pairwise(p))

            def upright(key: str) -> int:
                """A vertical stretch between two corners."""
                p = path(key)
                return next(i for i in range(1, len(p) - 2) if abs(p[i][0] - p[i + 1][0]) < 0.1)

            keys = page.evaluate("[...drawn.keys()]")
            assert LED in keys, keys
            first = path(LED)

            # A click selects and changes nothing; a drag moves the whole stretch sideways
            page.mouse.click(*middle(LED, upright(LED)))
            assert page.evaluate("selected.wire.key") == LED
            assert page.evaluate("layout.wires") == {} and page.is_disabled("#undo")
            assert page.locator(".cable-point").count() == len(first) - 2
            i = upright(LED)
            drag(middle(LED, i), -30, 7)
            moved = path(LED)
            assert 20 < first[i][0] - moved[i][0] < 40, (first, moved)
            assert moved[i][0] == moved[i + 1][0] and straight(LED), moved

            # The stretch at a pin bends beside it: the cable still leaves the pin straight
            drag(middle(LED, 0), *((0, 24) if first[0][1] == first[1][1] else (24, 0)))
            assert straight(LED) and path(LED)[0] == first[0] and len(path(LED)) > len(moved)
            page.keyboard.press("Control+z")
            assert path(LED) == moved
            page.keyboard.press("Control+y")
            assert len(path(LED)) > len(moved)
            page.click("#undo")
            assert path(LED) == moved

            # A double click adds a point, dragged on its own; Delete takes it away, not the cable
            page.mouse.click(*middle(LED, i))
            page.wait_for_timeout(500)
            page.mouse.dblclick(*middle(LED, i))
            assert len(path(LED)) == len(moved) + 1, path(LED)
            x, y = path(LED)[i + 1]
            drag(screen(x, y), 34, 1)
            assert path(LED)[i + 1][0] > x + 20 and not straight(LED)
            page.mouse.click(*screen(*path(LED)[i + 1]))
            page.keyboard.press("Delete")
            assert path(LED) == moved and LED in page.evaluate("[...drawn.keys()]")

            # The part moves: the corners beside it follow, the rest stays
            n = page.evaluate("layout.nodes['part:voyant']")
            drag(screen(n["x"] + 14, n["y"] + 14), 24, 16)
            after = path(LED)
            assert after[0] != moved[0] and after[-1] == moved[-1] and straight(LED), after
            page.keyboard.press("Control+z")
            assert path(LED) == moved

            # Its colour, and a supply's own way
            page.mouse.click(*middle(LED, i))
            page.click("#form [aria-label=Violet]")
            assert page.locator(f'.wire[data-key="{LED}"]').evaluate("e => e.style.stroke")
            assert page.evaluate("k => layout.wires[k].colour", LED) == "#8a4fd0"
            supply = page.evaluate(
                "[...drawn.keys()].find(k => /^part:voyant:leg:.*rail$/.test(k))"
            )
            page.evaluate("k => selectCable(k)", supply)
            assert page.is_hidden("#remove")
            before = path(supply)
            s = upright(supply)
            drag(middle(supply, s), 17, 0)
            assert path(supply) != before and straight(supply)

            # Nothing of it is in domiot.yaml; it is there again when the project opens
            page.keyboard.press("Control+s")
            page.wait_for_selector("#state.saved")
            assert (folder / "domiot.yaml").read_text(encoding="utf-8") == yaml
            kept = [path(LED), path(supply)]
            page.reload()
            page.wait_for_selector("#state.saved")
            assert [path(LED), path(supply)] == kept
            page.evaluate("k => selectCable(k)", LED)
            page.click("#cable-auto")
            assert path(LED) == first
            assert page.evaluate("k => layout.wires[k].colour", LED) == "#8a4fd0"

            # A cable in clicks: a pin, two points, a pin. Esc lets go of it
            page.keyboard.press("Escape")
            page.click("#add")
            page.fill("#filter", "buzzer")
            page.click('#types [data-type="buzzer"]')
            page.keyboard.press("Escape")
            page.click("#fit")
            new = page.evaluate("project.parts.at(-1).id")
            pin = page.evaluate(
                "id => [...conns.keys()].find(k => k.startsWith(`part:${id}:`))", new
            )
            page.mouse.click(*at(pin))
            page.wait_for_selector("#hint:has-text('clique sur la broche')")
            page.keyboard.press("Escape")
            assert page.is_hidden("#hint") and not page.evaluate("pulling")
            page.mouse.click(*at(pin))
            p = page.evaluate("k => conns.get(k)", pin)
            page.mouse.click(*screen(p["x"] + 2, p["y"] + 60))
            page.mouse.click(*screen(p["x"] + 40, p["y"] + 61))
            page.mouse.move(*at("board:GPIO5"), steps=4)
            page.wait_for_selector("#hint:has-text('GPIO5')")
            page.mouse.click(*at("board:GPIO5"))
            made = path(f"{pin}|board:GPIO5")
            assert len(made) == 5 and made[1][0] == p["x"] and made[2][1] == made[1][1], made
            assert straight(f"{pin}|board:GPIO5"), made
            assert page.evaluate("id => partById(id).pin", new) == "GPIO5"
            if args.screenshot:
                page.evaluate("k => selectCable(k)", f"{pin}|board:GPIO5")
                args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(args.screenshot))

            # The selected part's cables stand out; a renamed part keeps the way of its cable
            page.evaluate("id => { selected = {kind: 'part', id}; showForm(); draw(); }", new)
            assert page.locator(".wire.far").count() > 0
            assert "far" not in (
                page.locator(f'.wire[data-key="{pin}|board:GPIO5"]').get_attribute("class") or ""
            )
            page.fill('#form [data-param="id"]', "sonnette")
            page.keyboard.press("Tab")
            assert path("part:sonnette:pin|board:GPIO5") == made

            # Duplicate, then the arrows: one Ctrl+Z for the whole move
            page.evaluate("selected = {kind: 'part', id: 'voyant'}; showForm(); draw()")
            page.locator("#canvas").focus()
            page.keyboard.press("Control+d")
            copy = page.evaluate("project.parts.at(-1)")
            assert copy["type"] == "led" and copy["id"] == "voyant_2" and "pin" not in copy
            place = page.evaluate("id => layout.nodes[`part:${id}`]", copy["id"])
            page.locator("#canvas").focus()
            page.keyboard.down("ArrowRight")
            page.keyboard.down("ArrowRight")
            page.keyboard.up("ArrowRight")
            now = page.evaluate("id => layout.nodes[`part:${id}`]", copy["id"])
            assert now["x"] == place["x"] + 16 and now["y"] == place["y"]
            page.keyboard.press("Control+z")
            assert page.evaluate("id => layout.nodes[`part:${id}`]", copy["id"]) == place

            # The settings never cover what they are about
            page.evaluate(
                "id => { const r = $('sheet').getBoundingClientRect(), v = layout.view;"
                " Object.assign(layout.nodes[`part:${id}`], {x: v.x + (r.width - 200) / v.zoom,"
                " y: v.y + (r.height - 200) / v.zoom}); selected = {kind: 'part', id};"
                " draw(); showForm(); }",
                copy["id"],
            )
            assert page.locator("#inspector.left").count() == 1

            page.locator("#canvas").focus()
            page.keyboard.press("?")
            page.wait_for_selector("#keys-box[open]")
            page.click("#keys-box button")
            page.evaluate("dirty = false; showState()")
            browser.close()
    finally:
        server.terminate()
        server.wait(10)
    if errors:
        print("Script errors in the page:", *errors, sep="\n  ")
        return 1
    print("The cables go where they are put, and domiot.yaml does not change for it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
