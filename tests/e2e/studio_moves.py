#!/usr/bin/env python3
"""Several parts of the plan together, and a cable's end pulled to another pin, with the
mouse. A frame or Shift and clicks choose parts, which are dragged, nudged, duplicated and
deleted as one, their breadboard with them or not. Then the ends of a signal cable, of a bus,
of a supply and of a jumper wire change of pin: domiot.yaml follows, the cable keeps its
colour, one Ctrl+Z takes it back. Needs `pip install playwright` and its Chromium (or
--chrome).

    python3 tests/e2e/studio_moves.py [--screenshot FILE] [--chrome PATH]
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

from domiot import newproject

LED = "part:voyant:pin|board:GPIO10"
Point = tuple[float, float]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--chrome", help="a Chrome to use instead of Playwright's Chromium")
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    folder = Path(tempfile.mkdtemp()) / "moves"
    newproject.create(folder, "c3", "moves", "arduino")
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
            js = page.evaluate

            def screen(x: float, y: float) -> Point:
                box = page.locator("#canvas").bounding_box()
                assert box
                v = js("layout.view")
                return box["x"] + (x - v["x"]) * v["zoom"], box["y"] + (y - v["y"]) * v["zoom"]

            def node(key: str) -> Point:
                n = js("k => layout.nodes[k]", key)
                return n["x"], n["y"]

            def body(key: str) -> Point:
                """A point of a part away from its pins and its cables."""
                at = js(
                    """k => { const n = layout.nodes[k], s = sizeOf(k);
                    for (let y = 3; y < s.h; y += 3) for (let x = 3; x < s.w; x += 3) {
                      const r = $("canvas").getBoundingClientRect(), v = layout.view;
                      const e = document.elementFromPoint(r.left + (n.x + x - v.x) * v.zoom,
                        r.top + (n.y + y - v.y) * v.zoom);
                      if (e && e.matches(".grab") && e.closest("[data-node]").dataset.node === k
                        && !(isBreadboard(k) && holeAt({x: n.x + x, y: n.y + y}, 5)))
                        return [n.x + x, n.y + y];
                    } }""",
                    key,
                )
                assert at, f"{key} is hidden"
                return screen(*at)

            def pin(key: str) -> Point:
                p = js("k => HOLE.test(k) ? holeConn(k) : conns.get(k)", key)
                return screen(p["x"], p["y"])

            def drag(start: Point, end: Point) -> None:
                page.mouse.move(*start)
                page.mouse.down()
                page.mouse.move(*end, steps=8)
                page.mouse.up()

            def by(start: Point, dx: float, dy: float) -> Point:
                zoom = js("layout.view.zoom")
                return start[0] + dx * zoom, start[1] + dy * zoom

            def shift_click(at: Point) -> None:
                page.keyboard.down("Shift")
                page.mouse.click(*at)
                page.keyboard.up("Shift")

            def add(name: str, **at: float) -> str:
                js("([t, at]) => addPart(t, at)", [name, at])
                page.keyboard.press("Escape")
                return str(js("project.parts.at(-1)?.id"))

            def cables() -> list[str]:
                return js("[...drawn.keys()]")

            def pull(key: str, end: str, target: str) -> None:
                """Selects the cable, then pulls its end."""
                js("k => selectCable(k)", key)
                page.wait_for_selector(f'.cable-end[data-end="{end}"]')
                p = js("([k, e]) => drawn.get(k)[e]", [key, end])
                drag(screen(p["x"], p["y"]), pin(target))

            # --- Several parts ---
            parts = [f"part:{p['id']}" for p in js("project.parts")]
            assert len(parts) >= 2 and "part:voyant" in parts, parts
            one, two = parts[:2]
            page.mouse.click(*body(one))
            assert js("selected") == {"kind": "part", "id": one[5:]}
            shift_click(body(two))
            assert js("selected") == {"kind": "group", "keys": [one, two]}
            assert page.locator(".node.selected").count() == 2
            assert page.inner_text("#form-title") == "2 éléments choisis"
            assert page.is_hidden("#turn") and page.is_visible("#copy")
            if args.screenshot:
                args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(args.screenshot))

            # Dragged by one of them: both move as much, one Ctrl+Z for the whole
            before = [node(one), node(two)]
            start = body(two)
            drag(start, by(start, 40, 24))
            assert [node(one), node(two)] == [(x + 40, y + 24) for x, y in before]
            assert js("selected.keys.length") == 2 and page.is_disabled("#redo")
            page.keyboard.press("Control+z")
            assert [node(one), node(two)] == before
            page.keyboard.press("ArrowDown")
            assert [node(one), node(two)] == [(x, y + 8) for x, y in before]
            page.keyboard.press("Control+z")

            # Shift and a click take one out; a plain click keeps only that one
            shift_click(body(one))
            assert js("selected") == {"kind": "part", "id": two[5:]}
            shift_click(body(one))
            page.mouse.click(*body(one))
            assert js("selected") == {"kind": "part", "id": one[5:]}
            page.keyboard.press("Escape")

            # A frame around them, with Shift or with the button; without, the plan moves
            def frame(keys: list[str]) -> tuple[Point, Point]:
                boxes = js("ks => ks.map(k => ({...layout.nodes[k], ...sizeOf(k)}))", keys)
                x1, y1 = (min(b[k] for b in boxes) - 14 for k in "xy")
                x2 = max(b["x"] + b["w"] for b in boxes) + 6
                y2 = max(b["y"] + b["h"] for b in boxes) + 6
                return screen(x1, y1 - 16), screen(x2, y2)

            page.keyboard.down("Shift")
            drag(*frame(parts))
            page.keyboard.up("Shift")
            assert set(js("chosen()")) >= set(parts) and js("$('frame').getAttribute('d')") == ""
            page.keyboard.press("Escape")
            assert js("selected") is None
            page.click("#pick")
            view = js("({...layout.view})")
            drag(*frame(parts))
            assert set(js("chosen()")) >= set(parts)
            now = js("layout.view")
            assert (now["x"], now["y"]) == (view["x"], view["y"])
            page.keyboard.press("Escape")
            assert page.get_attribute("#pick", "aria-pressed") == "false"
            corner = frame(parts)[0]
            drag(corner, (corner[0] + 30, corner[1] + 10))
            assert js("selected") is None and js("layout.view.x") != view["x"]
            page.click("#fit")

            # Duplicated and deleted together
            count = js("project.parts.length")
            js("ks => { choose(ks); draw(); showForm(); }", [one, two])
            page.locator("#canvas").focus()
            page.keyboard.press("Control+d")
            assert js("project.parts.length") == count + 2
            copies = js("chosen()")
            assert len(copies) == 2 and not set(copies) & set(parts)
            page.keyboard.press("Delete")
            assert js("project.parts.length") == count and js("selected") is None
            page.keyboard.press("Control+z")
            page.keyboard.press("Control+z")
            page.keyboard.press("Control+a")
            assert "board" in js("chosen()") and len(js("chosen()")) == count + 1
            page.keyboard.press("Escape")

            # --- The end of a cable ---
            js("k => { selectCable(k); layout.wires[k] = {colour: '#8a4fd0'}; draw(); }", LED)
            pull(LED, "to", "board:GPIO5")
            now_led = "part:voyant:pin|board:GPIO5"
            assert js("partById('voyant').pin") == "GPIO5" and LED not in cables()
            assert js("selected.wire.key") == now_led
            assert js("k => layout.wires[k].colour", now_led) == "#8a4fd0"
            page.keyboard.press("Control+z")
            assert js("partById('voyant').pin") == "GPIO10" and LED in cables()

            # Pulled straight away, near its pin, without selecting it first
            page.keyboard.press("Escape")
            near = js(
                """k => { const i = drawn.get(k), p = i.points, a = p.at(-1), b = p.at(-2);
                const d = Math.hypot(b[0] - a[0], b[1] - a[1]), t = Math.min(9, .4 * d) / d;
                return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]; }""",
                LED,
            )
            drag(screen(*near), pin("board:GPIO5"))
            assert js("partById('voyant').pin") == "GPIO5"
            page.keyboard.press("Control+z")

            # Let go beside, or on a pin that cannot take it: nothing changes
            state = js("snapshot()")
            js("k => selectCable(k)", LED)
            p = js("k => drawn.get(k).to", LED)
            drag(screen(p["x"], p["y"]), screen(p["x"] + 70, p["y"] - 41))
            assert js("snapshot()") == state
            pull(LED, "to", "rail:gnd")
            assert js("snapshot()") == state and page.is_visible("#message")
            js("fail('')")

            # The part's end, to another part
            other = add("buzzer", x=420, y=420)
            page.click("#fit")
            pull(LED, "from", f"part:{other}:pin")
            assert js("id => partById(id).pin", other) == "GPIO10"
            assert js("'pin' in partById('voyant')") is False
            page.keyboard.press("Control+z")
            assert js("partById('voyant').pin") == "GPIO10"

            # A supply cable goes to another GND of the board, in the drawing only
            supply = next(
                k for k in cables()
                if k.endswith("|rail") and js("k => drawn.get(k).to.rail", k) == "gnd"
            )  # fmt: skip
            had = js("k => drawn.get(k).to.key", supply)
            free = js(
                "k => [...conns.values()].find(c => c.rail === 'gnd' && c.key !== k).key", had
            )
            said = js("JSON.stringify(project)")
            pull(supply, "to", free)
            assert js("k => drawn.get(k).to.key", supply) == free
            assert js("JSON.stringify(project)") == said
            pull(supply, "to", "rail:3v3")
            assert js("k => drawn.get(k).to.key", supply) == free and page.is_visible("#message")

            # A bus: its line changes of pin for all its parts
            js("""() => { for (const t of ['bme280', 'ssd1306']) addPart(t);
              const [a, b] = project.parts.slice(-2).map(p => p.id);
              const c = k => conns.get(k);
              for (const id of [a, b]) for (const [r, g] of [['sda', 'GPIO6'], ['scl', 'GPIO7']])
                { wireUp(c(`part:${id}:bus:${r}`), c(`board:${g}`)); draw(); }
              selected = null; changed(); showForm(); }""")
            page.click("#fit")
            a, b = (p["id"] for p in js("project.parts.slice(-2)"))
            bus = js("id => partById(id).bus", a)
            assert js("id => partById(id).bus", b) == bus
            pull(f"part:{a}:bus:sda|board:GPIO6", "to", "board:GPIO4")
            assert js("b => project.buses[b]", bus) == {
                "type": "i2c",
                "sda": "GPIO4",
                "scl": "GPIO7",
            }
            assert f"part:{b}:bus:sda|board:GPIO4" in cables()

            # --- With a breadboard ---
            page.keyboard.press("Escape")
            js("addPart('breadboard'); selected = null; showForm(); draw()")
            page.click("#fit")
            js("k => selectCable(k)", LED)
            pull(LED, "to", "bb:1:a5")
            assert js("'pin' in partById('voyant')") is False
            jumper = "part:voyant:pin|bb:1:a5"
            assert jumper in cables(), cables()
            # From the hole back to the board: a direct wire again
            pull(jumper, "to", "board:GPIO10")
            assert js("partById('voyant').pin") == "GPIO10" and jumper not in cables()
            assert LED in cables()
            js("addJumper(conns.get('board:GPIO3'), holeConn('bb:1:b9')); changed()")
            wire = next(k for k in cables() if "bb:1:b9" in k)
            hole_end = "from" if js("k => drawn.get(k).from.kind", wire) == "hole" else "to"
            pull(wire, hole_end, "bb:1:c12")
            assert any("bb:1:c12" in k for k in cables()) and wire not in cables()

            # Two parts in the holes move there together, hole by hole, then with the breadboard
            js("""() => { for (const n of [15, 21]) { const h = holePlace(`bb:1:a${n}`);
              addPart('push_button', {x: h.x + 10, y: h.y + 40}); }
              selected = null; showForm(); draw(); }""")
            page.click("#fit")
            pair = [f"part:{p['id']}" for p in js("project.parts.slice(-2)")]
            holes = js("Object.fromEntries(pluggedIn())")
            assert all(holes.get(k) == "bb:1" for k in pair), holes
            js("ks => { choose(ks); draw(); showForm(); }", pair)
            was = [node(k) for k in pair]
            start = body(pair[0])
            drag(start, by(start, 19, 1))
            moved = [node(k) for k in pair]
            for (x, y), (nx, ny) in zip(was, moved, strict=True):
                assert abs(nx - x - 19.2) < 0.01 and abs(ny - y) < 0.01, (was, moved)
            assert set(js("Object.fromEntries(pluggedIn())")) >= set(pair)
            page.locator("#canvas").focus()
            page.keyboard.press("ArrowLeft")
            assert abs(node(pair[1])[0] - moved[1][0] + 9.6) < 0.01

            js("choose([...chosen(), 'bb:1']); draw(); showForm()")
            was = [node(k) for k in [*pair, "bb:1"]]
            plugged = js("[...nets().plugged].join()")
            start = body(pair[0])
            drag(start, by(start, -40, 32))
            now3 = [node(k) for k in [*pair, "bb:1"]]
            for (x, y), (nx, ny) in zip(was, now3, strict=True):
                assert abs(nx - x + 40) < 0.01 and abs(ny - y - 32) < 0.01, (was, now3)
            assert js("[...nets().plugged].join()") == plugged

            # What is saved is what was drawn
            page.keyboard.press("Control+s")
            page.wait_for_selector("#state.saved")
            saved = yaml.safe_load((folder / "domiot.yaml").read_text(encoding="utf-8"))
            assert saved["buses"][bus]["sda"] == "GPIO4"
            page.reload()
            page.wait_for_selector("#state.saved")
            assert js("k => drawn.get(k).to.key", supply) == free
            browser.close()
    finally:
        server.terminate()
        server.wait(10)
    if errors:
        print("Script errors in the page:", *errors, sep="\n  ")
        return 1
    print("Several parts move as one, and a cable's end goes to the pin it is pulled to.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
