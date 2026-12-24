#!/usr/bin/env python3
"""The drawings of the studio's sheet: src/domiot/data/ui/art/*.svg and art.json.

Two sources:

- Wokwi Elements (MIT, Copyright (c) 2020 Uri Shaked) for the parts it has. Their SVG is
  taken from its bundle in a headless Chrome, so this step needs Playwright:

      npm pack @wokwi/elements@1.9.2 && tar xzf wokwi-elements-1.9.2.tgz
      python3 tools/part_art.py --wokwi package/dist/wokwi-elements.bundle.js

- the drawings of this file, for the others and for the boards.

Without --wokwi, only this file's drawings are made again. The unit is a CSS pixel, as in
Wokwi: 2.54 mm between two pins are 9.6. In art.json, each pin has its place and what it
is wired to: "pin", "role:<r>", "bus:<r>", "port:<p>" are the project's connectors; "3v3",
"5v", "gnd" and "rest" (a contact's other leg) are drawn by the page on their own.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "src" / "domiot" / "data" / "ui"
OUT = UI / "art"
FONT = "font-family='Geist,Segoe UI,Arial,sans-serif'"
P = 9.6

# --- Wokwi Elements ---------------------------------------------------------------------

# file: (element, its properties)
WOKWI = {
    **{f"led-{c}": ("led", {"color": c}) for c in
       ("red", "yellow", "orange", "green", "blue", "white")},
    **{f"led-{c}-on": ("led", {"color": c, "value": True, "brightness": 1}) for c in
       ("red", "yellow", "orange", "green", "blue", "white")},
    "rgb_led": ("rgb-led", {}),
    "push_button": ("pushbutton", {"color": "blue"}),
    "dht22": ("dht22", {}),
    "pir": ("pir-motion-sensor", {}),
    "flame_sensor": ("flame-sensor", {}),
    "sound_sensor": ("big-sound-sensor", {}),
    "tilt_switch": ("tilt-switch", {}),
    "servo": ("servo", {}),
    "buzzer": ("buzzer", {}),
    "ir_receiver": ("ir-receiver", {}),
    "lcd1602": ("lcd1602", {"pins": "i2c", "text": ""}),
    "ssd1306": ("ssd1306", {}),
    "tft": ("ili9341", {}),
    "mq2": ("gas-sensor", {}),
    "joystick": ("analog-joystick", {}),
    "dip_switch": ("dip-switch-8", {}),
    "ds1307": ("ds1307", {}),
    "rotary_encoder": ("ky-040", {}),
    "led_bar": ("led-bar-graph", {}),
    "mpu6050": ("mpu6050", {}),
    "ntc_thermistor": ("ntc-temperature-sensor", {}),
    "photoresistor": ("photoresistor-sensor", {}),
    "potentiometer": ("potentiometer", {}),
    "slide_potentiometer": ("slide-potentiometer", {}),
    "slide_switch": ("slide-switch", {}),
    "relay_dpdt": ("ks2e-m-dc5", {}),
}  # fmt: skip
# part type: {the element's pin: what it is wired to}
WOKWI_PINS = {
    "led": {"A": "pin", "C": "rest"},
    "rgb_led": {"R": "role:red", "G": "role:green", "B": "role:blue", "COM": "rest"},
    "push_button": {"1.l": "pin", "2.r": "rest"},
    "dht22": {"VCC": "3v3", "SDA": "pin", "GND": "gnd"},
    "pir": {"VCC": "5v", "OUT": "pin", "GND": "gnd"},
    "flame_sensor": {"VCC": "3v3", "GND": "gnd", "DOUT": "pin"},
    "sound_sensor": {"VCC": "3v3", "GND": "gnd", "DOUT": "pin"},
    "tilt_switch": {"VCC": "3v3", "GND": "gnd", "OUT": "pin"},
    "servo": {"GND": "gnd", "V+": "5v", "PWM": "pin"},
    "buzzer": {"1": "gnd", "2": "pin"},
    "ir_receiver": {"GND": "gnd", "VCC": "3v3", "DAT": "pin"},
    "lcd1602": {"GND": "gnd", "VCC": "5v", "SDA": "bus:sda", "SCL": "bus:scl"},
    "ssd1306": {"DATA": "bus:sda", "CLK": "bus:scl", "3V3": "3v3", "GND": "gnd"},
    "tft": {"VCC": "3v3", "GND": "gnd", "CS": "role:cs", "RST": "role:reset",
            "D/C": "role:dc", "MOSI": "bus:mosi", "SCK": "bus:sclk", "LED": "role:backlight",
            "MISO": "bus:miso"},
    "mq2": {"AOUT": "pin", "GND": "gnd", "VCC": "5v"},
    "joystick": {"VCC": "3v3", "VERT": "role:y", "HORZ": "role:x", "SEL": "role:sw", "GND": "gnd"},
    "dip_switch": {**{f"{n}a": f"role:sw{n}" for n in range(1, 9)},
                   **{f"{n}b": "rest" for n in range(1, 9)}},
    "ds1307": {"GND": "gnd", "5V": "5v", "SDA": "bus:sda", "SCL": "bus:scl"},
    "rotary_encoder": {"CLK": "role:clk", "DT": "role:dt", "SW": "role:sw", "VCC": "3v3",
                       "GND": "gnd"},
    "led_bar": {**{f"A{n}": f"role:led{n}" for n in range(1, 11)},
                **{f"C{n}": "rest" for n in range(1, 11)}},
    "mpu6050": {"SCL": "bus:scl", "SDA": "bus:sda", "GND": "gnd", "VCC": "3v3"},
    "ntc_thermistor": {"GND": "gnd", "VCC": "3v3", "OUT": "pin"},
    "photoresistor": {"VCC": "3v3", "GND": "gnd", "AO": "pin"},
    "potentiometer": {"GND": "gnd", "SIG": "pin", "VCC": "3v3"},
    "slide_potentiometer": {"VCC": "3v3", "SIG": "pin", "GND": "gnd"},
    "slide_switch": {"1": "rest", "2": "pin"},
    "relay_dpdt": {"COIL1": "pin", "COIL2": "gnd"},
}  # fmt: skip


def take_wokwi(bundle: Path, art: dict) -> None:
    from playwright.sync_api import sync_playwright

    script = """async ([tag, props]) => {
      document.body.replaceChildren();
      const e = document.createElement('wokwi-' + tag);
      Object.assign(e, props);
      e.style.cssText = 'display:inline-block;line-height:0';
      document.body.append(e);
      await e.updateComplete;
      const box = e.getBoundingClientRect(), svgs = [...e.shadowRoot.querySelectorAll('svg')];
      const area = (x) => x.getBoundingClientRect().width * x.getBoundingClientRect().height;
      const svg = svgs.sort((a, b) => area(b) - area(a))[0];
      const at = svg.getBoundingClientRect();
      for (const x of svg.querySelectorAll('foreignObject')) x.remove();
      return {w: box.width, h: box.height, dx: at.x - box.x, dy: at.y - box.y,
              sw: at.width, sh: at.height, box: svg.getAttribute('viewBox'),
              svg: new XMLSerializer().serializeToString(svg),
              pins: (e.pinInfo || []).map(p => [p.name, p.x, p.y])};
    }"""
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page()
        page.set_content("<body style='margin:0'></body>")
        page.add_script_tag(path=str(bundle))
        for name, (tag, props) in WOKWI.items():
            r = page.evaluate(script, [tag, props])
            svg = re.sub(r"<!--.*?-->", "", r["svg"], flags=re.DOTALL)
            svg = re.sub(r">\s+<", "><", re.sub(r"[ \t]*\n\s*", " ", svg))
            svg = re.sub(r"^<svg[^>]*>", lambda m, r=r: _sized(m[0], r["sw"], r["sh"]), svg)
            if name == "slide_potentiometer":  # the page draws its handle where it is
                svg = re.sub(r'<g id="tip".*?</g>', "", svg)
            if name == "potentiometer":  # its style sheet is not in the drawing
                svg = svg.replace("<text ", '<text font-size="1.1" fill="#fff" ')
                svg = re.sub(r'<rect id="rotating"[^>]*/>', "", svg)  # the page turns it
            credit = "<!-- Wokwi Elements 1.9.2, (c) 2020 Uri Shaked, MIT license -->"
            (OUT / f"{name}.svg").write_text(f"{credit}{svg}\n", encoding="utf-8", newline="\n")
            kind = "led" if name.startswith("led-") else name
            if name == "led-red" or kind != "led":
                wanted = WOKWI_PINS[kind]
                art[kind] = {
                    "w": round(r["w"], 1), "h": round(r["h"], 1),
                    "pins": [[n, wanted[n], round(x, 1), round(y, 1)]
                             for n, x, y in r["pins"] if n in wanted],
                }  # fmt: skip
        browser.close()


def _sized(tag: str, w: float, h: float) -> str:
    tag = re.sub(r"\s(width|height|class)=\"[^\"]*\"", "", tag)
    return tag.replace("<svg", f'<svg width="{w:.2f}" height="{h:.2f}"', 1)


# --- Ours: small shapes -----------------------------------------------------------------


def rect(x, y, w, h, fill, r=0.0, more=""):
    return (
        f"<rect x='{x:g}' y='{y:g}' width='{w:g}' height='{h:g}' rx='{r:g}' fill='{fill}' {more}/>"
    )


def disc(x, y, r, fill, more=""):
    return f"<circle cx='{x:g}' cy='{y:g}' r='{r:g}' fill='{fill}' {more}/>"


def path(d, fill="none", stroke="none", w=1.0, more=""):
    return f"<path d='{d}' fill='{fill}' stroke='{stroke}' stroke-width='{w:g}' {more}/>"


def label(x, y, text, size=5.0, fill="#fff", anchor="middle", weight=500, more=""):
    text = text.replace("&", "&amp;").replace("<", "&lt;")
    return (f"<text x='{x:g}' y='{y:g}' font-size='{size:g}' fill='{fill}' text-anchor='{anchor}' "
            f"font-weight='{weight}' {FONT} {more}>{text}</text>")  # fmt: skip


def hole(x, y, r=3.4):
    return disc(x, y, r, "#d8b45f") + disc(x, y, r * 0.62, "#f4f5f6")


def chip(x, y, w, h, text="", legs=0, size=4.2):
    """A black package, its legs above and below."""
    s = ""
    for i in range(legs):
        lx = x + w * (i + 0.5) / legs - 0.8
        s += rect(lx, y - 2, 1.6, h + 4, "#c9ccd0")
    s += rect(x, y, w, h, "#1d1f22", 0.8) + disc(x + 2.2, y + 2.2, 0.7, "#6a6f76")
    return s + (label(x + w / 2, y + h / 2 + size * 0.35, text, size, "#cfd3d7") if text else "")


def smd(x, y, kind="r", w=5.0, h=2.6):
    body = {"r": "#24272a", "c": "#b08a5a", "l": "#f2efe2"}[kind]
    return (rect(x, y, w, h, body, 0.3) + rect(x, y, 1.1, h, "#d9dcdf")
            + rect(x + w - 1.1, y, 1.1, h, "#d9dcdf"))  # fmt: skip


def metal(x, y, w, h, vent=True):
    s = rect(x, y, w, h, "#aeb4b9", 1.4) + rect(x + 0.8, y + 0.8, w - 1.6, h - 1.6, "#dfe3e6", 1)
    s += path(f"M{x + 0.8} {y + h - 0.8}L{x + w - 0.8} {y + 0.8}V{y + h - 0.8}z", "#cfd4d8")
    return s + (disc(x + w * 0.27, y + h * 0.3, min(w, h) * 0.08, "#33373b") if vent else "")


def pot(x, y, s=11.0):
    return (rect(x, y, s, s, "#2b63c4", 0.8) + disc(x + s / 2, y + s / 2, s * 0.32, "#d8dbde")
            + rect(x + s * 0.24, y + s * 0.44, s * 0.52, s * 0.12, "#6d737a"))  # fmt: skip


def terminals(x, y, n, step=11.0, color="#2f7ad1"):
    s = rect(x, y, n * step, 13, color, 1)
    for i in range(n):
        cx = x + step * (i + 0.5)
        s += disc(cx, y + 6, 3.6, "#c9ccd0") + rect(cx - 3, y + 5.4, 6, 1.2, "#6d737a")
    return s


class Drawing:
    def __init__(self, w: float, h: float):
        self.w, self.h, self.body, self.pins = w, h, "", []  # type: ignore[var-annotated]

    def add(self, *shapes: str) -> Drawing:
        self.body += "".join(shapes)
        return self

    def pin(self, name: str, to: str, x: float, y: float) -> Drawing:
        self.pins.append([name, to, round(x, 1), round(y, 1)])
        return self

    def write(self, name: str, art: dict) -> None:
        svg = (f"<svg xmlns='http://www.w3.org/2000/svg' width='{self.w:g}' height='{self.h:g}' "
               f"viewBox='0 0 {self.w:g} {self.h:g}'>{self.body}</svg>\n")  # fmt: skip
        svg = re.sub(r"\s+/>", "/>", svg)
        (OUT / f"{name}.svg").write_text(svg, encoding="utf-8", newline="\n")
        art[name] = {"w": self.w, "h": self.h, "pins": self.pins}


LEG = 11.0  # what the pins of a module stick out


def module(w: float, h: float, color: str, pins: list[tuple[str, str]], *deco: str,
           holes: bool = True, step: float = P, at: float | None = None,
           names: bool = True) -> Drawing:  # fmt: skip
    """A small board with a row of pins at the bottom, their names above them."""
    d = Drawing(w, h + LEG)
    x0 = at if at is not None else w / 2 - step * (len(pins) - 1) / 2
    for i in range(len(pins)):
        d.add(rect(x0 + i * step - 1.1, h - 4, 2.2, LEG + 4, "#c8a452"))
    d.add(rect(0, 0, w, h, color, 2.6),
          rect(0.4, 0.4, w - 0.8, h - 0.8, "none", 2.3, "stroke='#fff' stroke-opacity='.18' stroke-width='.8'"))  # fmt: skip
    if holes:
        d.add(hole(6.5, 6.5), hole(w - 6.5, 6.5))
    d.add(rect(x0 - 4.4, h - 8.4, step * (len(pins) - 1) + 8.8, 6.4, "#1b1d20", 0.6))
    for i, (name, to) in enumerate(pins):
        x = x0 + i * step
        d.add(rect(x - 1.1, h - 6.4, 2.2, 6.4, "#dcbb6c"))
        if names:
            d.add(label(0, 0, name, 4.6, "#fff", "start", 500,
                        f"transform='translate({x + 1.7:g} {h - 10.4:g}) rotate(-90)'"))  # fmt: skip
        d.pin(name, to, x, h + LEG)
    return d.add(*deco)


I2C = [("VCC", "3v3"), ("GND", "gnd"), ("SCL", "bus:scl"), ("SDA", "bus:sda")]
OUT3 = [("VCC", "3v3"), ("GND", "gnd"), ("OUT", "pin")]


def parts() -> dict[str, Drawing]:
    d: dict[str, Drawing] = {}
    # Contacts
    d["reed_switch"] = (
        Drawing(96, 26)
        .add(path("M0 13H96", stroke="#b7bcc1", w=2),
             rect(20, 5, 56, 16, "#cfe6e0", 8, "stroke='#7fa79c' stroke-width='.9' fill-opacity='.75'"),
             path("M18 13H52L55 11", stroke="#8d9399", w=2.6), path("M44 16L47 15H78", stroke="#8d9399", w=2.6),
             path("M28 8.4H66", stroke="#fff", w=1.6, more="stroke-linecap='round' opacity='.8'"))
        .pin("1", "rest", 0, 13).pin("2", "pin", 96, 13)
    )  # fmt: skip
    hall = Drawing(40, 62)
    for x in (10.4, 20, 29.6):
        hall.add(rect(x - 1.2, 26, 2.4, 36, "#b9bdc1"))
    hall.add(path("M4 30V8L9 2H31L36 8V30z", "#1f2124"), path("M9 2H31L36 8H4z", "#383c40"),
             label(20, 18, "A3144", 6, "#d0d4d8"), label(20, 25, "HALL", 4.4, "#9aa0a6"))  # fmt: skip
    d["hall_sensor"] = (
        hall.pin("VCC", "3v3", 10.4, 62).pin("GND", "gnd", 20, 62).pin("OUT", "pin", 29.6, 62)
    )
    d["touch_sensor"] = module(
        58, 62, "#b3262e", [("GND", "gnd"), ("OUT", "pin"), ("VCC", "3v3")],
        rect(11, 9, 36, 27, "none", 6, "stroke='#f6dcdc' stroke-width='1'"),
        disc(29, 22, 9.5, "none", "stroke='#f6dcdc' stroke-width='1.2'"),
        disc(29, 22, 5.4, "none", "stroke='#f6dcdc' stroke-width='1.2'"), disc(29, 22, 1.8, "#f6dcdc"),
        label(29, 6.6, "TOUCH", 4.6))  # fmt: skip
    d["vibration_sensor"] = module(
        62, 78, "#1c57a6", [("VCC", "3v3"), ("GND", "gnd"), ("DO", "pin")],
        rect(24, 4, 14, 24, "#c4932f", 6), rect(26, 6, 4, 20, "#e6bd61", 2),
        pot(8, 32), chip(26, 35, 14, 9, "LM393", 4, 3), smd(46, 33), smd(46, 39, "l"),
        label(49, 24, "SW-420", 4.6))  # fmt: skip
    # Temperature and air
    dht = Drawing(58, 92)
    for i, (n, to) in enumerate((("VCC", "3v3"), ("DATA", "pin"), ("NC", ""), ("GND", "gnd"))):
        x = 14.6 + i * P
        dht.add(rect(x - 1.2, 66, 2.4, 26, "#b9bdc1"))
        if to:
            dht.pin(n, to, x, 92)
    dht.add(rect(1, 1, 56, 70, "#2d86d8", 3), rect(1, 1, 56, 70, "none", 3, "stroke='#1b60a3' stroke-width='1.4'"),
            *[rect(8 + c * 11, 10 + r * 9.4, 8, 5.2, "#174f88", 1.4) for r in range(5) for c in range(4)],
            label(29, 66, "DHT11", 7, weight=600))  # fmt: skip
    d["dht11"] = dht
    ds = Drawing(42, 78)
    for i, (n, to) in enumerate((("GND", "gnd"), ("DQ", "pin"), ("VDD", "3v3"))):
        x = 21 + (i - 1) * P
        ds.add(rect(x - 1.1, 36, 2.2, 42, "#b9bdc1")).pin(n, to, x, 78)
    d["ds18b20"] = ds.add(
        path("M4 40V19A17 17 0 0 1 38 19V40z", "#1b1d1f"), path("M4 19A17 17 0 0 1 38 19V22H4z", "#34383b"),
        label(21, 29.5, "DALLAS", 5.4, "#d7dadd"), label(21, 36, "18B20", 5.4, "#d7dadd"))  # fmt: skip
    d["bme280"] = module(
        52,
        46,
        "#5b2d8e",
        I2C,
        metal(20, 7, 12, 11),
        smd(37, 14, "c"),
        label(26, 5, "BME280", 4.4, weight=600),
        smd(9, 14),
    )
    d["bmp180"] = module(
        52, 46, "#1d5aa8", [("VIN", "3v3"), ("GND", "gnd"), ("SCL", "bus:scl"), ("SDA", "bus:sda")],
        metal(19, 8, 14, 11), smd(38, 14, "c"), smd(8, 14), label(26, 5, "BMP180", 4.4, weight=600))  # fmt: skip
    d["aht20"] = module(
        52,
        46,
        "#1f4fa3",
        I2C,
        metal(20, 8, 12, 11),
        smd(37, 14),
        label(26, 5.4, "AHT20", 4.6, weight=600),
        smd(9, 14, "c"),
    )
    d["sht31"] = module(
        52,
        46,
        "#1b6b45",
        [*I2C, ("ADR", "")],
        metal(21, 9, 9.6, 9.6),
        smd(37, 13, "c"),
        smd(9, 13),
        label(26, 5.4, "SHT31", 4.6, weight=600),
    )
    d["scd40"] = module(
        64,
        62,
        "#17191c",
        I2C,
        metal(19, 10, 26, 24, vent=False),
        disc(32, 22, 6, "#f6f7f7"),
        disc(32, 22, 5, "#e3e6e8"),
        smd(50, 14, "c"),
        smd(50, 20),
        smd(9, 18),
        label(32, 6.6, "SCD41  CO₂", 4.8, weight=600),
    )
    d["bh1750"] = module(
        52,
        46,
        "#1d5aa8",
        [*I2C, ("ADD", "")],
        rect(19, 8, 14, 11, "#e9e4cf", 1),
        rect(22.5, 10, 7, 7, "#7a3b34", 0.6),
        smd(37, 12, "c"),
        smd(9, 12),
        label(26, 5.4, "BH1750", 4.6, weight=600),
    )
    # Garden and weather
    soil = Drawing(42, 172)
    for i, (n, to) in enumerate((("AOUT", "pin"), ("VCC", "3v3"), ("GND", "gnd"))):
        x = 21 + (i - 1) * P
        soil.add(rect(x - 1.1, 0, 2.2, 10, "#c8a452")).pin(n, to, x, 0)
    d["soil_moisture"] = soil.add(
        path("M3 7H39V146L33 162L21 171L9 162L3 146z", "#1e2124"), rect(7, 7, 28, 9, "#e9e9e4", 1),
        chip(14, 26, 14, 8, "555", 4, 3.4), smd(8, 42, "c"), smd(29, 42), smd(8, 26), smd(29, 27, "c"),
        path("M4 58H38", stroke="#e8eaec", w=0.8), label(21, 55, "CAPACITIVE", 4.6),
        label(0, 0, "SOIL MOISTURE v1.2", 6.6, "#d9dcdf", more="transform='translate(23.5 108) rotate(-90)'"),
        path("M8 64V144L13 156M34 64V144L29 156", stroke="#4d5359", w=2.4))  # fmt: skip
    rain = module(
        62,
        126,
        "#18181b",
        [("AO", "pin"), ("DO", ""), ("GND", "gnd"), ("VCC", "3v3")],
        pot(9, 92, 10),
        chip(26, 94, 13, 8, "LM393", 4, 2.8),
        smd(46, 92),
        smd(46, 98, "l"),
        holes=False,
    )
    rain.add(
        rect(0, 0, 62, 80, "#8b1f24", 2),
        "".join(
            path(
                f"M{6 + i * 6.4:g} {8 if i % 2 else 5}V{74 if i % 2 else 71}", stroke="#d9dcdf", w=3
            )
            for i in range(9)
        ),
        path("M5 5.5H58M5 73.5H58", stroke="#d9dcdf", w=2.4),
        rect(25, 78, 12, 10, "#c9ccd0", 1),
    )
    d["rain_sensor"] = rain
    # Outputs
    strip = Drawing(178, 34)
    strip.add(rect(8, 3, 170, 28, "#f4f4f1", 1.5, "stroke='#cdd0d2' stroke-width='.7'"))
    for i in range(8):
        x = 18 + i * 20
        strip.add(
            rect(x, 9.5, 14, 14, "#fbfbf9", 1.2, "stroke='#a9aeb3' stroke-width='.7'"),
            disc(x + 7, 16.5, 5.2, "#e6e2cf"),
            rect(x + 15.5, 14.8, 3, 3.4, "#2a2d30"),
        )
    for i, (n, to, c) in enumerate(
        (("5V", "5v", "#d6281e"), ("DIN", "pin", "#2f9a55"), ("GND", "gnd", "#33373b"))
    ):
        y = 7.4 + i * P
        strip.add(rect(0, y - 1.1, 12, 2.2, c)).pin(n, to, 0, y)
    d["ws2812"] = strip
    d["relay"] = module(
        62, 112, "#1b5fae", [("IN", "pin"), ("GND", "gnd"), ("VCC", "5v")],
        terminals(12, 2, 3, 12.6), rect(12, 19, 38, 46, "#2f7fd6", 1.6), rect(13.4, 20.4, 35.2, 43.2, "#3b8ce3", 1.2),
        label(31, 36, "RELAIS", 6, weight=600), label(31, 45, "SRD-05VDC", 5), label(31, 52, "10A 250VAC", 4.6),
        path("M18 70h8M42 70h4", stroke="#fff", w=0.7), chip(34, 72, 9, 8, "", 2), smd(16, 72), smd(16, 78, "l"), smd(49, 73),
        holes=False)  # fmt: skip
    a49 = module(
        62,
        60,
        "#7a1f8a",
        [
            ("STEP", "role:step"),
            ("DIR", "role:dir"),
            ("EN", "role:enable"),
            ("VDD", "3v3"),
            ("GND", "gnd"),
        ],
        chip(21, 12, 20, 16, "A4988", 6, 4.4),
        pot(47, 24, 8),
        smd(9, 16, "c"),
        smd(9, 22),
        smd(49, 14),
    )
    d["stepper_a4988"] = _motor(a49)
    d["stepper_uln2003"] = _motor(
        module(66, 66, "#22734a", [("IN1", "role:in1"), ("IN2", "role:in2"), ("IN3", "role:in3"), ("IN4", "role:in4"), ("GND", "gnd"), ("5V", "5v")],
               rect(20, 4, 26, 8, "#f3f3ee", 1), chip(16, 20, 32, 11, "ULN2003", 8, 4.6),
               *[disc(54, 18 + i * 6, 1.8, "#e0453a") for i in range(4)]), silver=True)  # fmt: skip
    d["dc_motor"] = _motor(
        module(66, 78, "#a3211f", [("ENA", "role:ena"), ("IN1", "role:in1"), ("IN2", "role:in2"), ("GND", "gnd")],
               rect(12, 5, 42, 24, "#17191b", 1), *[rect(15 + i * 6, 5, 2.4, 24, "#33373b") for i in range(7)],
               chip(20, 32, 26, 12, "L298N", 7, 4.8), disc(56, 40, 5, "#26292c"), disc(56, 40, 3.8, "#b9bdc1")),
        yellow=True)  # fmt: skip
    valve = Drawing(92, 98)
    valve.add(rect(24, 0, 44, 40, "#2a2d31", 4), rect(28, 4, 36, 32, "#3a3e43", 3), label(46, 18, "12 V", 7), label(46, 27, "DN15", 5, "#c0c4c8"),
              path("M0 52H18L26 44H66L74 52H92V76H74L66 84H26L18 76H0z", "#c9a24a"), path("M0 52H18L26 44H66L74 52H92V57H0z", "#e4c678"),
              rect(0, 49, 13, 30, "#b68c36", 1), rect(79, 49, 13, 30, "#b68c36", 1), path("M34 64H58M52 59L58 64L52 69", stroke="#6d5118", w=2.2),
              rect(35.2, 80, 2.2, 18, "#2f9a55"), rect(54.6, 80, 2.2, 18, "#33373b"))  # fmt: skip
    d["solenoid_valve"] = valve.pin("IN", "pin", 36.3, 98).pin("GND", "gnd", 55.7, 98)
    d["ir_transmitter"] = module(
        52, 58, "#1b1d20", [("DAT", "pin"), ("VCC", "3v3"), ("GND", "gnd")],
        path("M18 26V13A8 8 0 0 1 34 13V26z", "#8f7fc4", more="opacity='.9'"), rect(16, 24, 20, 4, "#7d6db3", 1),
        path("M22 24V13A4 4 0 0 1 26 9", stroke="#d8d0f2", w=1.4), smd(38, 30), smd(9, 30, "c"), label(26, 4.8, "IR LED", 4.4))  # fmt: skip
    ant = path("M8 40c-5-3-5-8 0-8s5 8 0 8-5-8 0-8 5-8 0-8-5-8 0-8", stroke="#c98b3b", w=1.6)
    d["rf_transmitter"] = module(
        60, 58, "#1d6e46", [("DATA", "pin"), ("VCC", "5v"), ("GND", "gnd")], disc(30, 19, 11, "#a9afb4"), disc(30, 19, 9.6, "#dde1e4"),
        label(30, 18, "433.92", 5, "#4a4f55"), label(30, 24, "MHz", 4.4, "#4a4f55"), ant, smd(46, 20), smd(46, 26, "c"), chip(44, 32, 8, 6), holes=False)  # fmt: skip
    d["rf_receiver"] = module(
        92, 48, "#1d6e46", [("GND", "gnd"), ("DATA", "pin"), ("VCC", "3v3")], chip(40, 10, 22, 11, "RXB6", 6, 4.4), rect(68, 8, 14, 9, "#c2c7cb", 2),
        label(75, 14.4, "6.7458", 3.2, "#4a4f55"), path("M6 8h10v5H6v5h10v5H6", stroke="#c98b3b", w=1.6), smd(26, 9), smd(26, 15, "c"), smd(68, 22, "c"), holes=False)  # fmt: skip
    rfid = module(
        96,
        124,
        "#1c55b0",
        [
            ("SDA", "role:cs"),
            ("SCK", "bus:sclk"),
            ("MOSI", "bus:mosi"),
            ("MISO", "bus:miso"),
            ("IRQ", "role:irq"),
            ("GND", "gnd"),
            ("RST", "role:reset"),
            ("3.3V", "3v3"),
        ],
        *[
            rect(
                10 + i * 3.4,
                10 + i * 3.4,
                76 - i * 6.8,
                58 - i * 6.8,
                "none",
                7 - i,
                "stroke='#9fc0f2' stroke-width='1.2'",
            )
            for i in range(4)
        ],
        label(48, 42, "RFID-RC522", 6.4, weight=600),
        chip(40, 78, 14, 14, "RC522", 5, 3.6),
        rect(62, 80, 16, 7, "#c2c7cb", 2),
        smd(16, 80),
        smd(16, 86, "c"),
        smd(26, 80, "c"),
    )
    d["rc522"] = rfid
    d["gps"] = module(
        72, 84, "#1d5fb5", [("VCC", "3v3"), ("RX", "role:tx"), ("TX", "role:rx"), ("GND", "gnd")],
        rect(14, 6, 44, 34, "#d9cdb0", 1.4), rect(17, 9, 38, 28, "#efe6cd", 1), rect(24, 14, 24, 18, "#c9ccd0", 1), disc(38, 24, 1.8, "#7d8288"),
        metal(20, 45, 32, 16, vent=False), label(36, 54.6, "NEO-6M", 5, "#3d4247"), smd(8, 48, "c"), smd(58, 48), holes=False)  # fmt: skip
    # Sound
    d["dfplayer"] = module(
        66, 72, "#1c4f9c", [("VCC", "5v"), ("RX", "role:tx"), ("TX", "role:rx"), ("SPK", ""), ("GND", "gnd")],
        rect(14, 0, 38, 28, "#b5babf", 1.4), rect(16, 2, 34, 24, "#d9dde0", 1), rect(22, -1, 22, 5, "#26292c"), label(33, 17, "microSD", 5.4, "#4a4f55"),
        chip(23, 34, 20, 11, "YX5200", 6, 4), smd(52, 36, "l"), smd(9, 36, "c"), holes=False)  # fmt: skip
    d["microphone"] = module(
        62, 52, "#20262b", [("SCK", "role:sck"), ("WS", "role:ws"), ("SD", "role:sd"), ("L/R", ""), ("VDD", "3v3"), ("GND", "gnd")],
        metal(22, 8, 18, 13, vent=False), disc(31, 14.5, 1.8, "#24272a"), smd(47, 14, "c"), smd(9, 14), label(31, 5.4, "INMP441", 4.4, weight=600), holes=False)  # fmt: skip
    amp = module(
        84,
        134,
        "#3b2a78",
        [
            ("LRC", "role:ws"),
            ("BCLK", "role:sck"),
            ("DIN", "role:din"),
            ("GND", "gnd"),
            ("VIN", "5v"),
        ],
        chip(32, 94, 14, 12, "98357", 4, 3.6),
        smd(56, 96, "c"),
        smd(14, 96),
        holes=False,
    )
    d["speaker"] = amp.add(
        rect(0, 0, 84, 84, "#ffffff", 0, "fill-opacity='0'"), disc(42, 41, 41, "#26292d"), disc(42, 41, 37, "#3a3f45"), disc(42, 41, 34, "#1f2225"),
        disc(42, 41, 26, "#2c3035"), disc(42, 41, 12, "#4a5057"), path("M34 35A10 10 0 0 1 44 31", stroke="#7d848b", w=1.8),
        *[disc(42 + 37 * c, 41 + 37 * s, 1.8, "#c4c8cc") for c, s in ((0.707, 0.707), (-0.707, 0.707), (0.707, -0.707), (-0.707, -0.707))])  # fmt: skip
    # Screens
    d["epaper"] = module(
        118, 134, "#1c4f9c", [("VCC", "3v3"), ("GND", "gnd"), ("DIN", "bus:mosi"), ("CLK", "bus:sclk"), ("CS", "role:cs"), ("DC", "role:dc"), ("RST", "role:reset"), ("BUSY", "role:busy")],
        rect(8, 7, 102, 100, "#e9e8e2", 2), rect(12, 11, 94, 94, "#f7f6f1", 1), label(59, 60, "e-paper", 9, "#a5a49c"), holes=False, names=False)  # fmt: skip
    nex = module(
        176,
        116,
        "#1d6e46",
        [("5V", "5v"), ("TX", "role:rx"), ("RX", "role:tx"), ("GND", "gnd")],
        rect(8, 6, 160, 94, "#17191b", 2),
        rect(16, 10, 144, 86, "#2c3f66", 1),
        label(88, 56, "NEXTION", 13, "#dfe7f6"),
        holes=False,
        names=False,
    )
    d["nextion"] = nex
    d["sh1107"] = module(
        112, 134, "#17191c", [("GND", "gnd"), ("VCC", "3v3"), ("SCL", "bus:scl"), ("SDA", "bus:sda")],
        rect(5, 13, 102, 106, "#26292c", 2), rect(8, 16, 96, 96, "#0a0c0e", 1),
        label(56, 8, "SH1107  128 × 128", 5))  # fmt: skip
    d["nokia5110"] = module(
        118, 122, "#b3262e", [("RST", "role:reset"), ("CE", "role:cs"), ("DC", "role:dc"), ("DIN", "bus:mosi"), ("CLK", "bus:sclk"), ("VCC", "3v3"), ("BL", "role:backlight"), ("GND", "gnd")],
        rect(6, 13, 106, 82, "#c9ccd0", 3), rect(10, 17, 98, 70, "#a9b79c", 1), rect(13, 24, 92, 54, "#b9c7ab", 0.5),
        label(59, 9, "NOKIA 5110", 5))  # fmt: skip
    matrix = module(
        96, 128, "#1c4f9c", [("VCC", "5v"), ("GND", "gnd"), ("DIN", "bus:mosi"), ("CS", "role:cs"), ("CLK", "bus:sclk")],
        rect(4, 4, 88, 88, "#1b1d20", 1.5), chip(12, 97, 26, 9, "MAX7219", 7, 4.4), smd(76, 98, "c"), smd(76, 104), holes=False)  # fmt: skip
    d["max7219"] = matrix.add(
        *[disc(9.5 + c * 11, 9.5 + r * 11, 4.4, "#4a2020") for r in range(8) for c in range(8)]
    )
    glass = Drawing(170, 270)
    for i, (n, to) in enumerate(
        (("VCC", "3v3"), ("GND", "gnd"), ("SCL", "bus:scl"), ("SDA", "bus:sda"))
    ):
        x = 85 + (i - 1.5) * P
        glass.add(rect(x - 1.1, 246, 2.2, 24, "#c8a452")).pin(n, to, x, 270)
    d["touch_ft6206"] = glass.add(
        rect(0, 0, 170, 242, "#20252b", 5), rect(5, 5, 160, 232 - 18.7, "#33414d", 2),
        path("M5 5H80L20 218H5z", "#fff", more="opacity='.07'"),
        *[path(f"M{5 + 20 * i} 5V218.3", stroke="#5d7484", w=0.4) for i in range(1, 8)],
        *[path(f"M5 {5 + 21.33 * i:.1f}H165", stroke="#5d7484", w=0.4) for i in range(1, 10)],
        label(85, 105, "Dalle tactile", 11, "#c3d2dc"), label(85, 119, "FT6206", 7, "#9fb2bf"),
        rect(62, 238, 46, 12, "#c98b3b", 1), label(85, 231, "à poser sur l'écran TFT", 6, "#9fb2bf"))  # fmt: skip
    mini = Drawing(190, 176)
    mini.add(path("M14 0H176L186 16V118H4V16z", "#c9b893"), path("M14 0H176L186 16H4z", "#ddceab"), rect(18, 14, 134, 92, "#4b4234", 8),
             rect(25, 20, 120, 80, "#15181a", 9), label(85, 63, "3615", 15, "#8fa39a"), rect(160, 24, 18, 4, "#8d7d5b"), rect(160, 34, 18, 4, "#8d7d5b"), disc(169, 94, 4, "#7a6b4b"),
             path("M4 118H186L190 164H0z", "#b7a57d"), path("M10 124H180L183 158H7z", "#8b7b58"))  # fmt: skip
    for r in range(3):
        for c in range(13):
            mini.add(
                rect(14 + c * 12.6, 127 + r * 10, 10, 7.4, "#efe6d0" if c < 10 else "#5c6f7c", 1.2)
            )
    for i, (n, to) in enumerate((("RX", "role:tx"), ("GND", "gnd"), ("TX", "role:rx"))):
        x = 85 + i * P
        mini.add(rect(x - 1.1, 162, 2.2, 14, ("#e8890c", "#33373b", "#2f6fdf")[i])).pin(
            n, to, x, 176
        )
    d["minitel"] = mini
    # Power
    cell = Drawing(54, 172)
    d["li_ion_18650"] = cell.add(
        rect(19, 0, 16, 7, "#d4d8db", 1.6), rect(3, 5, 48, 160, "#2a9b8f", 5), rect(3, 5, 12, 160, "#57beb2", 5), rect(40, 5, 11, 160, "#1c7168", 5),
        rect(3, 5, 48, 12, "#e9ecee", 4), label(0, 0, "18650  Li-ion  3,7 V", 10, more="transform='translate(31 92) rotate(-90)'", weight=600),
        label(27, 32, "+", 16, weight=600), rect(9, 164, 36, 5, "#c4c8cc", 1.5)).pin("+", "port:bat", 27, 0)  # fmt: skip
    sun = Drawing(150, 112)
    sun.add(rect(0, 0, 150, 100, "#cfd4d8", 3), rect(4, 4, 142, 92, "#12264f", 1.5))
    for r in range(3):
        for c in range(5):
            sun.add(
                rect(6 + c * 28, 6 + r * 30, 26, 28, "#1d3b78", 2),
                path(
                    f"M{14.6 + c * 28:g} {6 + r * 30}v28M{23.4 + c * 28:g} {6 + r * 30}v28",
                    stroke="#8fa9d8",
                    w=0.7,
                ),
            )
    d["solar_panel"] = sun.add(
        path("M4 4H70L20 96H4z", "#fff", more="opacity='.08'"), rect(73.9, 98, 2.2, 14, "#d6281e")
    ).pin("+", "port:out", 75, 112)
    usb = rect(20, -3, 22, 15, "#b5babf", 1.4) + rect(22, -1, 18, 11, "#d9dde0", 1)
    d["tp4056"] = module(
        62, 78, "#1c57a6", [("IN+", "port:in"), ("BAT+", "port:bat"), ("OUT+", "port:out")], usb, chip(20, 22, 18, 11, "4056", 4, 4.2), chip(44, 30, 9, 7), smd(8, 22), smd(8, 28, "l"), smd(8, 34, "l"), holes=False, step=17)  # fmt: skip
    d["cn3791"] = module(
        80, 74, "#1b6b45", [("SOL+", "port:in"), ("BAT+", "port:bat")], rect(8, 10, 18, 18, "#2b2f33", 2), disc(17, 19, 6, "#4a5057"), chip(34, 13, 16, 11, "CN3791", 5, 3.4),
        disc(64, 19, 8, "#1e2124"), disc(64, 19, 6.2, "#c2c7cb"), smd(36, 32), smd(46, 32, "c"), label(40, 6.6, "MPPT", 4.8, weight=600), holes=False, step=32)  # fmt: skip
    for name, text in (
        ("ldo_ht7333", "HT7333"),
        ("ldo_ams1117", "AMS1117"),
        ("ldo_me6211", "ME6211"),
    ):
        ldo = Drawing(46, 58)
        for i, (n, to) in enumerate((("IN", "port:in"), ("GND", "gnd"), ("OUT", "port:out"))):
            x = 23 + (i - 1) * 13
            ldo.add(rect(x - 2, 34, 4, 24, "#b9bdc1")).pin(n, to, x, 58)
        d[name] = ldo.add(
            rect(10, 0, 26, 9, "#b9bdc1", 1),
            rect(1, 7, 44, 30, "#1c1e21", 2),
            rect(1, 7, 44, 5, "#33373b", 2),
            label(23, 22, text, 7.4, "#dfe2e5"),
            label(23, 31, "3.3 V", 6, "#aab0b6"),
        )
    plug = Drawing(56, 92)
    d["usb_power"] = plug.add(
        rect(3, 0, 50, 58, "#f3f4f4", 9, "stroke='#c3c8cc' stroke-width='1'"), rect(16, 54, 24, 17, "#c2c7cb", 1), rect(19, 57, 18, 5, "#3a3f44"), label(28, 24, "5 V", 12, "#4a5057"), label(28, 36, "USB", 8, "#7d848b"),
        rect(26.9, 71, 2.2, 21, "#d6281e")).pin("5V", "port:out", 28, 92)  # fmt: skip
    d["max17048"] = module(
        60,
        48,
        "#17191c",
        [("BAT", "port:in"), ("GND", "gnd"), ("SCL", "bus:scl"), ("SDA", "bus:sda")],
        chip(23, 9, 14, 10, "17048", 4, 3.4),
        smd(44, 12, "c"),
        smd(11, 12),
        label(30, 5, "MAX17048", 4.2, weight=600),
    )
    d["dw01"] = module(
        56,
        48,
        "#1b6b45",
        [("B+", "port:cell"), ("P+", "port:out")],
        chip(8, 12, 14, 9, "DW01", 3, 3.4),
        chip(30, 11, 17, 11, "8205", 4, 3.8),
        label(28, 6, "PROTECTION", 4.2),
        holes=False,
        step=24,
    )
    d["ina219"] = module(
        60,
        62,
        "#1c4fa8",
        [*I2C],
        terminals(19, 1, 2, 11, "#2c8a4d"),
        rect(22, 19, 16, 8, "#26292c", 0.8),
        label(30, 24.6, "R100", 4.4, "#d7dadd"),
        chip(24, 31, 12, 7, "219", 4, 3.2),
    )
    div = Drawing(56, 84)
    div.add(path("M28 0V84M28 42H56", stroke="#a5abb1", w=2), _resistor(28, 6), _resistor(28, 48), disc(28, 42, 2.8, "#a5abb1"),
            path("M42 42V56M42 62V72H28", stroke="#a5abb1", w=1.6), path("M36.5 56H47.5M36.5 62H47.5", stroke="#c98b3b", w=2.4))  # fmt: skip
    d["voltage_divider"] = (
        div.pin("V", "port:in", 28, 0).pin("ADC", "pin", 56, 42).pin("GND", "gnd", 28, 84)
    )
    d["pzem004t"] = module(
        112, 78, "#1b6b45", [("5V", "5v"), ("RX", "role:tx"), ("TX", "role:rx"), ("GND", "gnd")], terminals(8, 3, 4, 13, "#2c8a4d"), disc(88, 22, 15, "#1f3f86"), disc(88, 22, 7, "#e9ecee"),
        chip(18, 26, 22, 12, "V9881D", 6, 4), rect(50, 24, 14, 18, "#24272a", 1), label(36, 50, "PZEM-004T", 6, weight=600), holes=False)  # fmt: skip
    return d


def _resistor(x: float, y: float) -> str:
    return rect(x - 3.6, y, 7.2, 26, "#dcc49a", 2.8) + "".join(
        rect(x - 3.6, y + k, 7.2, 2.2, c)
        for k, c in ((4, "#6b3d1c"), (8.6, "#1f2124"), (13.2, "#c9a227"), (20, "#c99a2e"))
    )


def _motor(base: Drawing, silver: bool = False, yellow: bool = False) -> Drawing:
    """The driver's board, its motor above it."""
    top = 74.0
    d = Drawing(base.w, base.h + top)
    cx = base.w / 2
    for i, c in enumerate(
        ("#e8890c", "#d63a8a", "#d8b52a", "#2f6fdf") if not yellow else ("#d6281e", "#33373b")
    ):
        d.add(rect(cx - 5.2 + i * 3, 56, 1.8, 26, c))
    if yellow:
        d.add(
            rect(cx - 27, 8, 54, 44, "#e2b21d", 4),
            rect(cx - 27, 8, 54, 10, "#f0cb4e", 4),
            disc(cx + 12, 30, 8, "#fbfbf8"),
            disc(cx + 12, 30, 3, "#b9bdc1"),
            rect(cx - 24, 48, 20, 12, "#aab0b6", 2),
        )
    elif silver:
        d.add(
            disc(cx, 30, 29, "#9ea5ab"),
            disc(cx, 30, 27, "#cfd4d8"),
            disc(cx, 20, 8, "#aab0b6"),
            disc(cx, 20, 4, "#d8b45f"),
            rect(cx - 1.4, 16, 2.8, 8, "#8a6a2a"),
            label(cx, 42, "28BYJ-48", 6, "#4a5057"),
            rect(cx - 12, 52, 24, 9, "#2f6fdf", 1),
        )
    else:
        d.add(
            rect(cx - 29, 0, 58, 58, "#33373b", 6),
            rect(cx - 26, 3, 52, 52, "#a9afb4", 5),
            disc(cx, 29, 15, "#c9ced2"),
            disc(cx, 29, 5, "#5b6167"),
            *[disc(cx + a * 20, 29 + b * 20, 2.6, "#3f444a") for a in (-1, 1) for b in (-1, 1)],
        )
    d.add(f"<g transform='translate(0 {top:g})'>{base.body}</g>")
    d.pins = [[n, to, x, y + top] for n, to, x, y in base.pins]
    return d


# --- Boards -----------------------------------------------------------------------------

# Each side's pins from the antenna's end, as printed on the board; ESP-IDF's user guides
C3 = ("GND 3V3 3V3 2 3 GND RST GND 0 1 10 GND 5V 5V GND",
      "GND TX:21 RX:20 GND 9 8 GND 7 6 5 4 GND 18 19 GND")  # fmt: skip
S3 = ("3V3 3V3 RST 4 5 6 7 15 16 17 18 8 3 46 9 10 11 12 13 14 5V GND",
      "GND TX:43 RX:44 1 2 42 41 40 39 38 37 36 35 0 45 48 47 21 20 19 GND GND")  # fmt: skip
V4 = ("3V3 EN VP:36 VN:39 34 35 32 33 25 26 27 14 12 GND 13 D2:9 D3:10 CMD:11 5V",
      "GND 23 22 TX:1 RX:3 21 GND 19 18 5 17 16 4 0 2 15 D1:8 D0:7 CLK:6")  # fmt: skip
# The C6 cannot be simulated yet and its GPIOs are not in the catalogue: no pin to wire
BOARDS = {
    "esp32-c3-devkitm-1": (C3, "ESP32-C3-MINI-1", 50, 1),
    "esp32-s3-devkitc-1": (S3, "ESP32-S3-WROOM-1", 62, 2),
    "esp32-devkitc-v4": (V4, "ESP32-WROOM-32E", 62, 1),
    "esp32-c6-devkitc-1": (("3V3 RST GND 5V", "GND GND 3V3 5V"), "ESP32-C6-WROOM-1", 62, 2),
}


def board(sides: tuple[str, str], name: str, shield: float, ports: int) -> Drawing:
    rows = [s.split() for s in sides]
    n = max(15, len(rows[0]))
    w, top, y0 = 100.0, 10.0, 36.0
    h = y0 + P * (n - 1) + 21
    d = Drawing(w, h + 4)
    x = (w - shield) / 2
    k = shield / 50
    d.add(rect(0, top, w, h - top, "#1b1d1f", 3), rect(0.4, top + 0.4, w - 0.8, h - top - 0.8, "none", 2.6, "stroke='#565b61' stroke-width='.8'"),
          rect(x, 0, shield, 17, "#15171a"), path(f"M{x + 4 * k:g} 13v-8h{7 * k:g}v6h{6 * k:g}v-6h{7 * k:g}v6h{6 * k:g}v-6h{7 * k:g}v6h{6 * k:g}v-7", stroke="#c9a45c", w=1.6),
          metal(x, 17, shield, 52, vent=False), label(50, 34, "ESPRESSIF", 6.4, "#4b5055", weight=600), label(50, 44, name, 4.8, "#4b5055"), label(50, 54, "FCC · CE · RoHS", 3.8, "#5d636a"))  # fmt: skip
    m = 76.0
    end = h - 26  # the USB sockets
    d.add(chip(42, m, 16, 13), chip(44, m + 22, 12, 12), *[smd(33, m + y, "c") for y in (1, 7, 23)], *[smd(62.6, m + y) for y in (1, 7, 23)],
          rect(45.5, end - 42, 9, 9, "#f1efe6", 1), disc(50, end - 37.5, 3, "#ffffff", "stroke='#c9c5b4' stroke-width='.6'"))  # fmt: skip
    for bx, text in ((28, "RST"), (61, "BOOT")):
        d.add(
            rect(bx, end - 26, 11, 9, "#d4d7d9", 1),
            disc(bx + 5.5, end - 21.5, 2.7, "#2a2c2f"),
            label(bx + 5.5, end - 11, text, 4.2, "#e6e6e6"),
        )
    for i in range(ports):
        ux = 50 - 11 + (i - (ports - 1) / 2) * 27
        d.add(
            rect(ux, h - 21, 22, 25, "#aeb4b9", 2.4),
            rect(ux + 1.2, h - 19.8, 19.6, 22.6, "#d5d8da", 1.8),
            rect(ux + 4, h - 1, 14, 3, "#8f959b", 1),
        )
    for side, row in enumerate(rows):
        for i, text in enumerate(row):
            text, _, gpio = text.partition(":")
            y = y0 + i * P
            px = 5.0 if side == 0 else w - 5
            to = {"3V3": "3v3", "5V": "5v", "GND": "gnd", "RST": "", "EN": ""}.get(
                text, f"GPIO{gpio or text}"
            )
            d.add(
                disc(px, y, 3.1, "#d3ac5a"),
                disc(px, y, 1.5, "#1b1d1f"),
                label(
                    11 if side == 0 else w - 11,
                    y + 1.9,
                    text,
                    5.4,
                    "#f1f1f1",
                    "start" if side == 0 else "end",
                ),
            )
            if to:
                d.pin(text, to, px, y)
    return d


MM = P / 2.54
RAILS = {"3V3": "3v3", "3V": "3v3", "5V": "5v", "VIN": "5v", "VBUS": "5v", "GND": "gnd"}
UNWIRED = {"RST", "EN", "NC", "BAT", "BAT+"}


def pads(d: Drawing, names: str, x: float, y: float, side: str, step: float = P,
         ink: str = "#f1f1f1", gap: float = 5.6) -> Drawing:  # fmt: skip
    """A header of a board: its names from ``x``, ``y`` on. ``side``: which edge it is
    on (l, r: a column; t, b: a row), so its names go on the other side. ``D2:5`` is the
    GPIO5; ``IO8:-`` is a pin that is drawn elsewhere too, and not wired here."""
    for i, name in enumerate(names.split()):
        text, _, gpio = name.partition(":")
        px, py = (x, y + i * step) if side in "lr" else (x + i * step, y)
        d.add(disc(px, py, 3.1, "#d3ac5a"), disc(px, py, 1.5, "#1b1d1f"))
        if side in "lr":
            d.add(label(px + (6 if side == "l" else -6), py + 1.9, text, 5.2, ink,
                        "start" if side == "l" else "end"))  # fmt: skip
        else:
            to = py + (-gap if side == "b" else gap)
            d.add(label(0, 0, text, 5.2, ink, "end" if side == "b" else "start", 500,
                        f"transform='translate({px - 1.9:g} {to:g}) rotate(90)'"))  # fmt: skip
        if text not in UNWIRED and gpio != "-":
            d.pin(text, RAILS.get(text) or f"GPIO{gpio or text}", px, py)
    return d


def inner(d: Drawing, title: str, pins: str, x: float, y: float, ink: str = "#f1f1f1") -> Drawing:
    """What the board wires itself (its screen, its LED): small pads, with a name."""
    d.add(label(x - 6, y + 1.8, title, 4.8, ink, "end", 600))
    ring = "#d3ac5a" if ink == "#f1f1f1" else ink
    for i, gpio in enumerate(pins.split()):
        px = x + i * P
        d.add(disc(px, y, 2.6, "none", f"stroke='{ring}' stroke-width='1.1'"))
        d.add(label(px, y + 7.4, gpio, 3.9, ink))
        d.pin(gpio, f"GPIO{gpio}", px, y)
    return d


def pcb(w: float, h: float, color: str, r: float = 4.0) -> Drawing:
    """A bare board, in millimetres."""
    d = Drawing(round(w * MM, 1), round(h * MM, 1))
    return d.add(
        rect(0, 0, d.w, d.h, color, r),
        rect(0.4, 0.4, d.w - 0.8, d.h - 0.8, "none", r, "stroke='#fff' stroke-opacity='.25' stroke-width='.8'"),
    )  # fmt: skip


def usb(cx: float, y: float, w: float = 22.0, h: float = 17.0) -> str:
    return rect(cx - w / 2, y, w, h, "#aeb4b9", 2.4) + rect(
        cx - w / 2 + 1.2, y + 1.2, w - 2.4, h - 2.4, "#d5d8da", 1.8
    )


def antenna(x: float, y: float, w: float) -> str:
    """The antenna's end of an ESP32 module."""
    n = 5
    s = w / (n + 0.5)
    d = f"M{x + 3:g} {y + 12:g}v-8" + "".join(f"h{s / 2:g}v7h{s / 2:g}v-7" for _ in range(n - 1))
    return rect(x, y, w, 15, "#15171a") + path(d, stroke="#c9a45c", w=1.4)


def esp_module(x: float, y: float, w: float, h: float, name: str) -> str:
    return (antenna(x, y, w) + metal(x, y + 15, w, h - 15, vent=False)
            + label(x + w / 2, y + 15 + (h - 15) / 2, name, 4.6, "#4b5055"))  # fmt: skip


def button(x: float, y: float, text: str = "", ink: str = "#e6e6e6") -> str:
    s = rect(x - 5.5, y - 4.5, 11, 9, "#d4d7d9", 1) + disc(x, y, 2.7, "#2a2c2f")
    return s + (label(x, y + 10, text, 4.2, ink) if text else "")


def screen(x: float, y: float, w: float, h: float, text: str) -> str:
    return (rect(x, y, w, h, "#0c0d0f", 2) + rect(x + 4, y + 4, w - 8, h - 8, "#1d2833", 1)
            + path(f"M{x + 4:g} {y + h - 4:g}L{x + w - 4:g} {y + 4:g}V{y + h - 4:g}z", "#243341")
            + label(x + w / 2, y + h / 2 + 2, text, 7, "#7f93a6"))  # fmt: skip


def kits() -> dict[str, Drawing]:
    """The boards other than Espressif's DevKits."""
    k: dict[str, Drawing] = {}

    d = k["esp32-devkit-v1"] = pcb(28.2, 53, "#17191b")
    x = d.w / 2
    d.add(hole(6, 6), hole(d.w - 6, 6), hole(6, d.h - 6), hole(d.w - 6, d.h - 6),
          esp_module(x - 25, 2, 50, 82, "ESP32-WROOM-32"), usb(x, d.h - 15, 24, 16),
          chip(x - 9, 100, 18, 18, "CP2102"), chip(x - 8, 128, 16, 9), smd(x - 16, 142, "l"),
          smd(x + 11, 142, "l"), button(x - 23, 172, "EN"), button(x + 23, 172, "BOOT"))  # fmt: skip
    pads(d, "EN VN:39 VP:36 D34:34 D35:35 D32:32 D33:33 D25:25 D26:26 D27:27 D14:14 D12:12 "
            "D13:13 GND VIN", 5, 22, "l")  # fmt: skip
    pads(d, "D23:23 D22:22 TX0:1 RX0:3 D21:21 D19:19 D18:18 D5:5 TX2:17 RX2:16 D4:4 D2:2 "
            "D15:15 GND 3V3", d.w - 5, 22, "r")  # fmt: skip

    d = k["esp32-cam"] = pcb(27.2, 40.4, "#17191b")
    x = d.w / 2
    d.add(rect(x - 22, 12, 44, 42, "#24272b", 2), disc(x, 33, 15, "#3a3e43"), disc(x, 33, 9, "#101113"),
          disc(x - 3, 30, 2.4, "#5a86c4"), rect(x - 20, 62, 40, 34, "#c3c8cc", 1.5),
          label(x, 82, "microSD", 5, "#565b61"), rect(d.w - 20, 106, 13, 13, "#f7f2cf", 1),
          disc(d.w - 13.5, 112.5, 4, "#fffbe0"), smd(8, 112, "l"))  # fmt: skip
    pads(d, "5V GND 12 13 15 14 2 4", 5.6, 18.7, "l")
    pads(d, "3V3 16 0 GND 5V RX:3 TX:1 GND", d.w - 5.6, 18.7, "r")
    inner(d, "LED", "33", 34, 136)

    d = k["esp32-2432s028r"] = pcb(86, 58, "#d9b62c")
    ink = "#2b2408"
    d.add(hole(8, 8), hole(d.w - 8, 8), hole(8, d.h - 8), hole(d.w - 8, d.h - 8),
          screen(62, 6, 218, 160, "2,8 pouces, 320 x 240"))  # fmt: skip
    for y, n in ((20, 4), (72, 4), (124, 3)):
        d.add(rect(3, y - 6, 8, n * P + 2, "#f3efe2", 1))
    pads(d, "VIN TX:1 RX:3 GND", 7, 21, "l", ink=ink)
    pads(d, "GND IO35:35 IO22:22 IO21:21", 7, 73, "l", ink=ink)
    pads(d, "3V3 IO27:27 GND", 7, 125, "l", ink=ink)
    inner(d, "ÉCRAN", "12 13 14 15 2", 94, 178, ink)
    inner(d, "TACTILE", "25 32 33 36 39", 94, 197, ink)
    inner(d, "LED RVB", "4 16 17", 198, 178, ink)
    inner(d, "MICROSD", "5 18 19 23", 198, 197, ink)
    inner(d, "LUMIÈRE", "34", 280, 178, ink)
    inner(d, "SON", "26", 280, 197, ink)

    d = k["wemos-lolin32-lite"] = pcb(25.6, 50, "#1d3f73")
    x = d.w / 2
    d.add(antenna(x - 20, 1, 40), metal(x - 16, 18, 32, 30, vent=False), label(x, 35, "ESP32", 5, "#4b5055"),
          label(x, 62, "LOLIN32", 6, "#fff", weight=700), label(x, 69, "Lite", 5),
          chip(x - 7, 80, 14, 14), smd(x - 12, 100), smd(x + 6, 100), chip(x - 5, 110, 10, 8),
          button(x, 134, "RESET"), rect(x - 21, d.h - 23, 16, 20, "#f3efe2", 1),
          label(x - 13, d.h - 11, "LiPo", 4.4, "#5b5647"), usb(x + 11, d.h - 14, 17, 14))  # fmt: skip
    pads(d, "VP:36 VN:39 EN 34 35 32 33 25 26 27 14 12 GND", 5, 24, "l")
    pads(d, "3V 22 19 23 18 5 17 16 4 0 2 15 13", d.w - 5, 24, "r")

    d = k["mch2022-badge"] = Drawing(400, 262)
    d.add(path("M60 6H340L394 60V202L340 256H60L6 202V60z", "#1c2b52", "#5b77b8", 1.2),
          path("M84 24l34 26-34 44-34-44z", "none", "#8fb0ff", 1.6), screen(140, 40, 190, 146, "2 pouces, 320 x 240"),
          label(235, 26, "MCH2022", 10, "#cfe0ff", weight=700), *[disc(cx, cy, 3.6, "#f4f6fb", "stroke='#8fb0ff'")
          for cx, cy in ((84, 24), (118, 50), (84, 94), (50, 50), (84, 56))],
          disc(72, 150, 19, "#10182f"), rect(66, 134, 12, 32, "#2c3a63", 2), rect(56, 144, 32, 12, "#2c3a63", 2),
          disc(352, 134, 8, "#c94f4f"), disc(370, 154, 8, "#4f8fc9"))  # fmt: skip
    pads(d, "3V3 GND SDA:22 SCL:21 TX:1 RX:3 5V", 24 + 60, 250 - 6, "b")
    inner(d, "ÉCRAN", "18 23 35 32 33 25 26", 212, 200)
    inner(d, "LED", "5 19", 212, 220)
    inner(d, "MICROSD", "2 14 15", 282, 220)

    d = k["esp32-c3-rust-1"] = pcb(22.9, 63.7, "#17191b")
    x = d.w / 2
    d.add(antenna(x - 24, 2, 48), metal(x - 18, 18, 36, 34, vent=False), label(x, 36, "ESP32-C3", 5, "#4b5055"),
          chip(x - 5, 64, 10, 10), chip(x - 6, 86, 12, 12), label(x, 118, "RUST", 8, "#e07b3c", weight=700),
          rect(x - 4, 130, 8, 8, "#f1efe6", 1), button(x - 13, 196, "RST"), button(x + 13, 196, "BOOT"),
          smd(x - 13, 152, "l"), chip(x - 5, 164, 10, 9), usb(x, d.h - 19, 22, 20))  # fmt: skip
    pads(d, "RST 3V3 NC GND IO0:0 IO1:1 IO2:2 IO3:3 IO4:4 IO5:5 IO6:6 IO7:7 IO8:8 IO21:21 IO20:20 "
            "IO9:9", 5, 42, "l")  # fmt: skip
    pads(d, "BAT EN 5V NC NC NC NC NC IO19:19 IO18:18 IO8:- IO10:10", d.w - 5, 80, "r")

    for name, text, left, right in (
        ("xiao-esp32-c3", "ESP32-C3", "D0:2 D1:3 D2:4 D3:5 D4:6 D5:7 D6:21",
         "5V GND 3V3 D10:10 D9:9 D8:8 D7:20"),
        ("xiao-esp32-s3", "ESP32-S3", "D0:1 D1:2 D2:3 D3:4 D4:5 D5:6 D6:43",
         "5V GND 3V3 D10:9 D9:8 D8:7 D7:44"),
    ):  # fmt: skip
        d = k[name] = pcb(18.1, 23.4, "#17191b")
        x = d.w / 2
        d.add(usb(x, -4, 26, 22), metal(x - 12, 27, 24, 30, vent=False), label(x, 41, "XIAO", 5.4, "#4b5055", weight=700),
              label(x, 48, text, 4, "#4b5055"), button(x - 8, 82), button(x + 8, 82))  # fmt: skip
        pads(d, left, 5, 21, "l")
        pads(d, right, d.w - 5, 21, "r")
    inner(k["xiao-esp32-s3"], "LED", "21", 38, 65)

    d = k["aitewinrobot-esp32c3-supermini"] = pcb(18, 24.6, "#17191b")
    x = d.w / 2
    d.add(usb(x, -4, 26, 21), chip(x - 9, 34, 18, 18, "C3"), button(x - 10, 64), button(x + 10, 64),
          antenna(x - 14, d.h - 16, 28))  # fmt: skip
    pads(d, "5 6 7 8 9 10 RX:20 TX:21", 5, 15, "l")
    pads(d, "5V GND 3V3 4 3 2 1 0", d.w - 5, 15, "r")

    d = k["arduino-nano-esp32"] = pcb(43.3, 18, "#14323a")
    y = d.h / 2
    d.add(rect(-4, y - 13, 22, 26, "#aeb4b9", 2.4), rect(-2.8, y - 11.8, 19.6, 23.6, "#d5d8da", 1.8),
          button(34, y), metal(98, y - 12, 44, 24, vent=False), label(120, y + 2, "NORA-W106", 4.8, "#4b5055"),
          label(65, y - 1, "ARDUINO", 5.2, "#fff", weight=700), label(65, y + 6, "NANO ESP32", 4.2),
          rect(142, y - 11, 12, 22, "#15171a"))  # fmt: skip
    pads(d, "D12:47 D11:38 D10:21 D9:18 D8:17 D7:10 D6:9 D5:8 D4:7 D3:6 D2:5 GND RST RX0:44 TX1:43",
         14, 5, "t")  # fmt: skip
    pads(d, "D13:48 3V3 B0:46 A0:1 A1:2 A2:3 A3:4 A4:11 A5:12 A6:13 A7:14 VBUS B1:0 GND VIN",
         14, d.h - 5, "b")  # fmt: skip
    inner(d, "", "45", 89, y - 2)

    for name, text, one, two, light in (
        ("esp32-s3-box", "ESP32-S3-BOX", ("9 43 44 14 GND 3V3", "10 11 13 12 GND 3V3"),
         ("38 39 40 41 GND 3V3", "42 21 19 20 GND 3V3"), "45"),
        ("esp32-s3-box-3", "ESP32-S3-BOX-3", ("10 14 11 43 GND 3V3", "13 9 12 44 GND 3V3"),
         ("21 19 38 41 GND 3V3", "42 20 39 40 GND 3V3"), "47"),
    ):  # fmt: skip
        d = k[name] = Drawing(240, 246)
        d.add(rect(0, 0, 240, 246, "#e9ebed", 16), rect(0.5, 0.5, 239, 245, "none", 15.5, "stroke='#b9bec3'"),
              screen(14, 14, 212, 152, "2,4 pouces, 320 x 240"),
              label(120, 178, text, 6.4, "#5d646b", weight=700))  # fmt: skip
        inner(d, "ÉCRAN", f"4 5 6 7 48 {light}", 42, 187, "#4b5157")
        inner(d, "TACTILE", "3 8 18", 160, 187, "#4b5157")
        for x, (top, bottom) in ((20, one), (134, two)):
            d.add(rect(x - 8, 214, 5 * P + 16, 22, "#1b1d1f", 2))
            pads(d, top, x, 220, "b", ink="#4b5157", gap=7.5)
            for i, n in enumerate(bottom.split()):
                px = x + i * P
                d.add(disc(px, 230, 3.1, "#d3ac5a"), disc(px, 230, 1.5, "#1b1d1f"))
                d.add(label(px, 242, n, 3.8, "#4b5157"))
                d.pin(n, RAILS.get(n) or f"GPIO{n}", px, 230)

    d = k["m5stack-core-s3"] = Drawing(262, 250)
    d.add(rect(0, 0, 204, 204, "#3a3f45", 12), rect(3, 3, 198, 198, "#23272b", 10),
          screen(10, 14, 184, 142, "2 pouces, 320 x 240"), label(102, 168, "M5Stack CoreS3", 6.4, "#c9ced3", weight=700),
          rect(214, 0, 48, 204, "#1b1d1f", 4), label(238, 10, "M-BUS", 5.4, "#c9ced3", weight=700),
          rect(8, 208, 44, 38, "#d24b45", 3), rect(66, 208, 44, 38, "#2c2f33", 3), rect(124, 208, 44, 38, "#3b6fc9", 3))  # fmt: skip
    pads(d, "GND 37 35 36 44 12 6 13", 220, 26, "l", 20)
    pads(d, "10 3V3 5 43 11 7 0 14 5V", 256, 26, "r", 20)
    inner(d, "ÉCRAN", "3", 62, 184, "#c9ced3")
    inner(d, "MICROSD", "4", 130, 184, "#c9ced3")
    for x, port, names in (
        (16, "A", "1 2 5V GND"),
        (74, "B", "8 9 5V GND"),
        (132, "C", "18 17 5V GND"),
    ):
        d.add(label(x + 14.4, 216, f"PORT {port}", 5, weight=700))
        pads(d, names, x, 241, "b")

    d = k["deneyap-kart-v2"] = pcb(25.4, 63.5, "#a8262b")
    x = d.w / 2
    d.add(antenna(x - 24, 1, 48), metal(x - 21, 17, 42, 58, vent=False), label(x, 46, "ESP32-S3", 5, "#4b5055"),
          label(x, 90, "DENEYAP", 6.2, "#fff", weight=700), label(x, 98, "KART v2", 5), chip(x - 7, 112, 14, 14),
          rect(x - 3.5, 140, 7, 7, "#f1efe6", 1), button(x - 14, 176, "RST"), button(x + 14, 176, "GP0"),
          usb(x, d.h - 16, 24, 18))  # fmt: skip
    pads(
        d,
        "EN A0:4 A1:5 A2:6 A3:7 A4:15 A5:16 A6:17 A7:18 D15:8 D14:9 D13:10 D12:11 BAT 5V GND",
        5,
        40,
        "l",
    )
    pads(d, "GND D0:1 D1:2 TX:43 RX:44 D4:42 D5:41 D6:40 D7:39 D8:38 D9:48 SDA:47 SCL:21 3V3 3V3 GND",
         d.w - 5, 40, "r")  # fmt: skip
    inner(d, "LED", "46", x + 4, 158)
    return k


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--wokwi", type=Path, help="wokwi-elements.bundle.js of @wokwi/elements")
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    index = OUT / "art.json"
    art = json.loads(index.read_text(encoding="utf-8")) if index.exists() else {}
    if args.wokwi:
        take_wokwi(args.wokwi, art)
    for name, drawing in parts().items():
        drawing.write(name, art)
    art["mq135"] = art["mq2"]  # the same module, with another gas sensor in it
    (OUT / "mq135.svg").write_bytes((OUT / "mq2.svg").read_bytes())
    for name, spec in BOARDS.items():
        board(*spec).write(name, art)
    for name, drawing in kits().items():
        drawing.write(name, art)
    lines = ",\n".join(
        f" {json.dumps(k)}: {json.dumps(art[k], ensure_ascii=False)}" for k in sorted(art)
    )
    index.write_text(f"{{\n{lines}\n}}\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
