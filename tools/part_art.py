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
    "arduino-uno": ("arduino-uno", {}),
    "arduino-nano": ("arduino-nano", {}),
    "arduino-mega-2560": ("arduino-mega", {}),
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
    "relay_dpdt": {"COIL1": "pin", "COIL2": "gnd", "NO1": "out:no", "NC1": "out:nc"},
}  # fmt: skip


def arduino_pin(name: str) -> str | None:
    """What a pin of Wokwi's Arduino boards is wired to: "13", "A4.2" (its second place)."""
    text = name.split(".")[0] if name != "3.3V" else name
    if re.fullmatch(r"A?\d+", text):
        return text if text[0] == "A" else f"D{text}"
    # VIN is no 5 V output: it is where 7 to 12 V go in
    return {"5V": "5v", "3.3V": "3v3", "GND": "gnd"}.get(text)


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
            if name.startswith("arduino-"):  # its style sheet is not in the drawing
                svg = svg.replace(
                    "<svg ",
                    f'<svg font-size="{1 if "nano" in name else 2}px" font-family="monospace" ',
                    1,
                )
            if name == "potentiometer":  # its style sheet is not in the drawing
                svg = svg.replace("<text ", '<text font-size="1.1" fill="#fff" ')
                svg = re.sub(r'<rect id="rotating"[^>]*/>', "", svg)  # the page turns it
            credit = "<!-- Wokwi Elements 1.9.2, (c) 2020 Uri Shaked, MIT license -->"
            (OUT / f"{name}.svg").write_text(f"{credit}{svg}\n", encoding="utf-8", newline="\n")
            kind = "led" if name.startswith("led-") else name
            if name == "led-red" or kind != "led":
                wanted = WOKWI_PINS.get(kind) or {
                    n: to for n, _x, _y in r["pins"] if (to := arduino_pin(n))
                }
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
    d["breadboard"] = _breadboard()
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
        *[label(18.3 + 12.6 * i, 18.2, name, 3.4) for i, name in enumerate(("NO", "COM", "NC"))],
        holes=False).pin("NO", "out:no", 18.3, 2).pin("NC", "out:nc", 43.5, 2)  # fmt: skip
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
    _actuators(d)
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
    d["tp4056"] = _tp4056()
    d["cn3791"] = module(
        80, 74, "#1b6b45", [("SOL+", "port:in"), ("BAT+", "port:bat")], rect(8, 10, 18, 18, "#2b2f33", 2), disc(17, 19, 6, "#4a5057"), chip(34, 13, 16, 11, "CN3791", 5, 3.4),
        disc(64, 19, 8, "#1e2124"), disc(64, 19, 6.2, "#c2c7cb"), smd(36, 32), smd(46, 32, "c"), label(40, 6.6, "MPPT", 4.8, weight=600), holes=False, step=32)  # fmt: skip
    d |= _regulators()
    d |= _expanders()
    d |= _bench()
    d |= _more_sensors()
    d |= _answering()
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


IN2 = [("IN", "pin"), ("GND", "gnd")]


def _wired(w: float, h: float, *deco: str, pins: list[tuple[str, str]] = IN2,
           inks: tuple[str, ...] = ("#d6281e", "#33373b", "#2f9a55", "#e2b21d")) -> Drawing:  # fmt: skip
    """Something without a board: its wires come out at the bottom."""
    d = Drawing(w, h + 18)
    x0 = w / 2 - P * (len(pins) - 1)
    for i, (name, to) in enumerate(pins):
        x = x0 + 2 * P * i
        d.add(rect(x - 1.1, h - 4, 2.2, 22, inks[i])).pin(name, to, x, h + 18)
    return d.add(*deco)


def _blades(cx: float, cy: float, r: float, n: int, fill: str) -> str:
    blade = f"M{cx:g} {cy:g}Q{cx + r * 0.75:g} {cy - r * 0.2:g} {cx + r * 0.5:g} {cy - r * 0.84:g}"
    blade += f"Q{cx - r * 0.05:g} {cy - r * 0.95:g} {cx:g} {cy:g}z"
    return "".join(
        path(blade, fill, more=f"transform='rotate({360 / n * i:g} {cx:g} {cy:g})'")
        for i in range(n)
    )


def _actuators(d: dict[str, Drawing]) -> None:
    """Pumps, valves, heaters, locks, motors and what switches them (ADR 0022)."""
    zigzag = "M16 14H70V22H16V30H70V38H16V46H70"
    d["water_pump"] = _wired(
        78, 66, rect(8, 16, 50, 46, "#e9ecee", 6), rect(8, 16, 50, 12, "#fbfcfc", 6),
        rect(20, 2, 12, 18, "#d4d9dc", 2), rect(18, 1, 16, 4, "#bcc3c7", 1), rect(56, 32, 14, 13, "#d4d9dc", 2),
        disc(63, 38.5, 4, "#8b949a"), path("M33 34C27 42 26 45 26 48A7 7 0 0 0 40 48C40 45 39 42 33 34z", "#2f8fd6"),
        *[rect(12 + i * 5, 57, 2.6, 5, "#aab2b7") for i in range(9)])  # fmt: skip
    d["peristaltic_pump"] = _wired(
        78, 76, rect(27, 52, 24, 22, "#b9bec3", 3), disc(39, 30, 28, "#33373b"), disc(39, 30, 25, "#dfe6ea", "fill-opacity='.9'"),
        path("M22 2V24A17 17 0 1 0 56 24V2", stroke="#f0a24a", w=5, more="stroke-opacity='.85'"),
        disc(39, 30, 13, "#eceff1"), *[disc(39 + a, 30 + b, 4, "#5b6167") for a, b in ((0, -9), (8, 5), (-8, 5))], disc(39, 30, 2.6, "#9aa1a7"))  # fmt: skip
    d["heater"] = _wired(
        86, 58, rect(4, 2, 78, 56, "#d9822b", 5), rect(6, 4, 74, 52, "#e8973f", 4),
        path(zigzag, stroke="#8a3f10", w=2.4), label(43, 53.4, "12 V  24 W", 4.6, "#5d2a0a"))  # fmt: skip
    d["peltier"] = _wired(
        74, 64, rect(5, 4, 64, 58, "#e6e8e6", 1.5), rect(5, 4, 64, 5, "#f8f9f8", 1.5), rect(5, 57, 64, 5, "#c7cbc8", 1.5),
        *[rect(9 + i * 7.2, 9, 3.6, 48, "#d2d6d3") for i in range(8)], rect(14, 25, 46, 15, "#f5f6f5", 1),
        label(37, 34.6, "TEC1-12706", 6.4, "#3a3f44"))  # fmt: skip
    d["fan"] = _wired(
        84, 84, rect(2, 2, 80, 80, "#25282c", 6), disc(42, 42, 37, "#3b4046"), _blades(42, 42, 35, 7, "#15171a"),
        disc(42, 42, 12, "#2c3035"), label(42, 44, "12 V", 5.4, "#d6dade"),
        *[disc(x, y, 3, "#8d949b") for x in (8.6, 75.4) for y in (8.6, 75.4)])  # fmt: skip
    d["humidifier"] = module(
        60, 74, "#1d6b4f", [("IN", "pin"), ("GND", "gnd"), ("VCC", "5v")],
        disc(30, 27, 19, "#c9ced2"), disc(30, 27, 15.5, "#e8c66a"), disc(30, 27, 5, "#f6e3a8"),
        *[path(f"M{x} 14C{x - 4} 10 {x + 4} 7 {x} 2", stroke="#bfe2f5", w=2, more="stroke-linecap='round'") for x in (22, 30, 38)],
        chip(9, 48, 10, 7, "", 3), smd(42, 50, "l"), holes=False)  # fmt: skip
    d["led_strip"] = _wired(
        154, 30, rect(0, 4, 154, 24, "#f7f7f2", 2, "stroke='#d3d3ca' stroke-width='.8'"),
        *[rect(7 + i * 18.6, 9, 11, 11, "#fff3c4", 1.4, "stroke='#d9c98a' stroke-width='.8'") + disc(12.5 + i * 18.6, 14.5, 3.4, "#ffd95a") for i in range(8)],
        *[rect(20.2 + i * 37.2, 22, 6, 3, "#24272a") for i in range(4)])  # fmt: skip
    d["mosfet"] = module(
        66, 84, "#b3262e", [("SIG", "pin"), ("VCC", "3v3"), ("GND", "gnd")],
        terminals(4, 2, 2, 13), terminals(36, 2, 2, 13), rect(22, 20, 22, 11, "#b9bec3", 1), disc(33, 25, 3, "#7a8188"),
        rect(22, 30, 22, 17, "#1d1f22", 1), label(33, 40, "IRF520", 5, "#d6dade"), smd(8, 40), smd(52, 40, "l"),
        label(17, 20, "V+ V−", 4), label(49.4, 20, "VIN", 4), holes=False).pin("V−", "out:out", 23.5, 2)  # fmt: skip
    d["solid_state_relay"] = _wired(
        74, 92, rect(3, 2, 68, 88, "#eceae2", 4), rect(3, 2, 68, 88, "none", 4, "stroke='#c9c6ba' stroke-width='1'"),
        *[disc(x, y, 6.4, "#b9bec3") + rect(x - 4.4, y - 0.8, 8.8, 1.6, "#6d737a") for x in (17, 57) for y in (15, 77)],
        rect(12, 28, 50, 36, "#fff", 1), label(37, 39, "SSR-25 DA", 7, "#22262a", weight=700),
        label(37, 48, "24-380 V AC", 5, "#4a5057"), label(37, 57, "3-32 V DC", 5, "#4a5057"), disc(37, 71, 2.6, "#e0453a")).pin("LOAD", "out:out", 57, 6)  # fmt: skip
    pins8 = [("GND", "gnd"), *[(f"IN{n}", f"role:in{n}") for n in range(1, 9)], ("VCC", "5v")]
    d["relay_board"] = module(
        196, 92, "#1b5fae", pins8,  # type: ignore[arg-type]
        *[terminals(4 + i * 23.8, 2, 2, 10.6) + rect(4 + i * 23.8, 18, 21.2, 36, "#2f7fd6", 1.4)
          + rect(5 + i * 23.8, 19, 19.2, 34, "#3b8ce3", 1) + label(14.6 + i * 23.8, 39, f"K{i + 1}", 7, weight=700)
          + smd(12 + i * 23.8, 58, "l") for i in range(8)], holes=False)  # fmt: skip
    for i in range(8):
        d["relay_board"].pin(f"K{i + 1}", f"out:k{i + 1}", 19.9 + i * 23.8, 2)
    d["latching_valve"] = _wired(
        92, 80, rect(22, 0, 48, 36, "#1f5f9e", 4), rect(26, 4, 40, 28, "#2a74bd", 3), label(46, 16, "9 V", 7),
        label(46, 25, "impulsion", 5, "#d5e6f5"), path("M0 46H18L26 38H66L74 46H92V68H74L66 76H26L18 68H0z", "#33373b"),
        path("M34 57H58M52 52L58 57L52 62", stroke="#9aa1a7", w=2.2),
        pins=[("OPEN", "role:open"), ("GND", "gnd"), ("CLOSE", "role:close")], inks=("#d6281e", "#33373b", "#e2b21d"))  # fmt: skip
    d["motorized_valve"] = _wired(
        92, 86, rect(18, 0, 56, 40, "#33373b", 4), rect(22, 4, 48, 32, "#43494f", 3), label(46, 17, "12 V", 7),
        path("M36 27A10 5 0 0 1 56 27M53 23L56 27L51 28", stroke="#cfd4d8", w=1.4), rect(40, 40, 12, 8, "#8d949b"),
        path("M0 50H20L28 46H64L72 50H92V74H72L64 80H28L20 74H0z", "#c9a24a"), rect(0, 48, 12, 28, "#b68c36", 1),
        rect(80, 48, 12, 28, "#b68c36", 1), disc(46, 62, 10, "#e4c678"), rect(37, 60, 18, 4, "#8a6a2a"),
        pins=[("OPEN", "role:open"), ("GND", "gnd"), ("CLOSE", "role:close")], inks=("#d6281e", "#33373b", "#2f6fdf"))  # fmt: skip
    d["electric_strike"] = _wired(
        52, 110, rect(4, 0, 44, 108, "#c9ced2", 3), rect(6, 2, 40, 104, "#dfe3e6", 2), rect(15, 32, 24, 42, "#4a5057", 2),
        rect(27, 35, 10, 36, "#aeb4b9", 2), *[disc(26, y, 4, "#8d949b") + rect(23, y - 0.7, 6, 1.4, "#4a5057") for y in (14, 92)])  # fmt: skip
    d["magnetic_lock"] = _wired(
        150, 44, rect(0, 2, 150, 40, "#aeb4b9", 3), rect(2, 4, 146, 36, "#cfd4d8", 2), rect(16, 12, 118, 20, "#8d949b", 1),
        rect(16, 18, 118, 8, "#767d84"), disc(8, 22, 3, "#6d737a"), disc(142, 22, 3, "#6d737a"), label(75, 24.4, "280 kg", 6.4, "#f2f4f5"))  # fmt: skip
    d["cover_motor"] = _wired(
        160, 74, rect(2, 2, 156, 18, "#8d949b", 5), rect(2, 5, 156, 5, "#b9bec3", 2), rect(2, 4, 34, 14, "#eceff1", 4),
        label(19, 13.4, "MOTEUR", 5.4, "#33373b"),
        *[rect(12, 20 + i * 8, 136, 7.2, "#e6e2d6", 1.4, "stroke='#c2bdad' stroke-width='.6'") for i in range(6)],
        rect(12, 68, 136, 5, "#aeb4b9", 1),
        pins=[("UP", "role:up"), ("DOWN", "role:down"), ("GND", "gnd"), ("TOP", "role:top"), ("BOTTOM", "role:bottom")],
        inks=("#33373b", "#7a4a24", "#2f6fdf", "#e2b21d", "#2f9a55"))  # fmt: skip
    d["linear_actuator"] = _wired(
        160, 44, rect(94, 15, 54, 10, "#cfd4d8", 2), rect(94, 16, 54, 3, "#f2f4f5"), disc(151, 20, 7, "#8d949b"), disc(151, 20, 3, "#f4f5f6"),
        rect(16, 8, 80, 24, "#33373b", 4), rect(16, 10, 80, 5, "#4a5057"), rect(4, 14, 30, 28, "#24272a", 4), disc(9, 20, 3, "#8d949b"),
        label(62, 26, "12 V  100 mm", 5.4, "#d6dade"),
        pins=[("OUT", "role:extend"), ("IN", "role:retract"), ("GND", "gnd")], inks=("#d6281e", "#e2b21d", "#33373b"))  # fmt: skip
    d["servo_continuous"] = _wired(
        74, 84, rect(6, 34, 62, 48, "#1f4fa8", 3), rect(0, 44, 74, 7, "#2a62c9", 1.5), rect(10, 54, 54, 20, "#f2f4f5", 1),
        label(37, 63, "FS90R", 7, "#1f4fa8", weight=700), label(37, 70, "360°", 5, "#4a5057"), disc(37, 24, 23, "#25282c"),
        disc(37, 24, 19, "#eceff1"), *[disc(37 + a * 10, 24 + b * 10, 4, "#c3c9ce") for a, b in ((1, 0), (-1, 0), (0, 1), (0, -1))], disc(37, 24, 3.4, "#8d949b"),
        pins=[("GND", "gnd"), ("V+", "5v"), ("SIG", "pin")], inks=("#7a4a24", "#d6281e", "#e8890c"))  # fmt: skip
    drv = module(
        72, 60, "#5b2a86", [("AIN1", "role:ain1"), ("AIN2", "role:ain2"), ("BIN1", "role:bin1"), ("BIN2", "role:bin2"), ("GND", "gnd"), ("VM", "rest")],
        chip(25, 12, 22, 13, "DRV8833", 7, 4.4), smd(10, 18, "c"), smd(56, 18, "c"), holes=False)  # fmt: skip
    robot = Drawing(drv.w, drv.h + 64)
    for x in (2, 39):
        robot.add(rect(x + 8, 40, 2, 28, "#d6281e"), rect(x + 21, 40, 2, 28, "#33373b"), rect(x, 6, 31, 36, "#e2b21d", 4),
                  rect(x, 6, 31, 8, "#f0cb4e", 4), disc(x + 15.5, 28, 7, "#fbfbf8"), disc(x + 15.5, 28, 2.6, "#b9bdc1"))  # fmt: skip
    robot.add(label(17.5, 13, "A", 6, "#4a3a06", weight=700), label(54.5, 13, "B", 6, "#4a3a06", weight=700),
              f"<g transform='translate(0 64)'>{drv.body}</g>")  # fmt: skip
    robot.pins = [[n, to, x, y + 64] for n, to, x, y in drv.pins]
    d["drv8833"] = robot
    d["coreless_motor"] = _wired(
        70, 78, path("M35 10C22 2 8 2 3 8C8 15 24 14 35 10C46 6 62 5 67 12C62 18 48 18 35 10z", "#e8890c"), disc(35, 10, 4, "#33373b"),
        rect(33.6, 12, 2.8, 8, "#8d949b"), rect(24, 19, 22, 42, "#b9bec3", 3), rect(27, 19, 5, 42, "#e6e9eb", 2),
        rect(24, 58, 22, 6, "#2a2d31", 1), rect(18, 64, 34, 12, "#1d6b4f", 1.5), chip(30, 67, 9, 5, "", 2), smd(20.6, 69))  # fmt: skip
    d["brushless_esc"] = _wired(
        76, 122, *[rect(28 + i * 8, 46, 2.6, 26, c) for i, c in enumerate(("#d6281e", "#e2b21d", "#33373b"))],
        disc(38, 28, 27, "#25282c"), disc(38, 28, 23, "#3b4046"),
        *[path("M38 28L34 8H42z", "#b9772f", more=f"transform='rotate({i * 40} 38 28)'") for i in range(9)],
        disc(38, 28, 9, "#c9ced2"), disc(38, 28, 3, "#5b6167"), rect(14, 68, 48, 50, "#1f2124", 4), rect(17, 71, 42, 44, "#2c3035", 3),
        label(38, 90, "ESC", 9, "#f2f4f5", weight=700), label(38, 101, "30 A  2-4S", 5.4, "#c3c9ce"),
        pins=[("SIG", "pin"), ("GND", "gnd")], inks=("#e8890c", "#7a4a24"))  # fmt: skip
    d["siren"] = _wired(
        78, 74, path("M10 6L52 22V50L10 66z", "#d6281e"), path("M10 6L52 22V30L10 24z", "#ee5a4d"), rect(4, 4, 8, 64, "#a81d15", 3),
        rect(50, 18, 22, 36, "#33373b", 4), label(61, 38, "12 V", 6, "#d6dade"), rect(30, 62, 26, 10, "#8d949b", 2))  # fmt: skip
    d["warning_light"] = _wired(
        66, 78, path("M10 52V28A23 25 0 0 1 56 28V52z", "#e8790c", more="fill-opacity='.92'"), path("M17 48V28A14 17 0 0 1 28 12", stroke="#ffd08a", w=3.4, more="stroke-linecap='round'"),
        disc(33, 34, 9, "#ffe2a8", "fill-opacity='.8'"), rect(4, 51, 58, 12, "#2a2d31", 2), rect(10, 63, 46, 13, "#3b4046", 3))  # fmt: skip
    d["limit_switch"] = _wired(
        82, 54, path("M14 18L66 5", stroke="#c9ced2", w=3.2, more="stroke-linecap='round'"), disc(68, 6, 5.4, "#e8e4d8"), disc(68, 6, 1.8, "#8d949b"),
        rect(50, 13, 5, 6, "#d6281e", 1), rect(4, 17, 74, 35, "#1f2124", 2), *[disc(x, 28, 3.4, "#f4f5f6") for x in (16, 66)],
        label(41, 36, "5 A 250 V", 5.4, "#c3c9ce"), pins=[("COM", "rest"), ("NO", "pin")], inks=("#33373b", "#e2b21d"))  # fmt: skip
    d["float_switch"] = _wired(
        64, 92, rect(29, 2, 6, 88, "#c9ced2", 2), rect(18, 2, 28, 8, "#8d949b", 2), rect(20, 10, 24, 7, "#6d737a", 1),
        rect(10, 40, 44, 28, "#f2f4f5", 8, "stroke='#c3c9ce' stroke-width='1'"), rect(10, 40, 44, 9, "#fff", 6),
        rect(27, 86, 10, 4, "#6d737a", 1), path("M0 60Q8 56 16 60M48 60Q56 56 64 60", stroke="#2f8fd6", w=2),
        pins=[("1", "rest"), ("2", "pin")], inks=("#33373b", "#33373b"))  # fmt: skip


def _tp4056() -> Drawing:
    """The usual blue module with protection: USB at one end, the wires' holes at the other."""
    d = Drawing(66, 104)
    d.add(rect(0, 4, 66, 100, "#1c57a6", 2), usb(33, 0, 24, 15),
          chip(24, 34, 18, 12, "4056", 4, 4.2), chip(12, 62, 12, 9, "DW01", 3, 3), chip(34, 62, 18, 9, "8205A", 4, 3.4),
          smd(8, 34), smd(8, 40, "c"), smd(52, 34, "l"), smd(52, 40, "l"), smd(28, 53, "c"))  # fmt: skip
    for name, to, x, y in (("IN+", "port:in", 8, 14), ("IN-", "", 58, 14), ("OUT+", "port:out", 8, 97),
                           ("B+", "port:bat", 24.6, 97), ("B-", "", 41.4, 97), ("OUT-", "gnd", 58, 97)):  # fmt: skip
        d.add(hole(x, y), label(x, y + (9.5 if y < 50 else -6), name, 4.4)).pin(name, to, x, y)
    return d


def _regulators() -> dict[str, Drawing]:
    """Each in its own case, its legs in their real order, the text towards you."""

    def legs(d: Drawing, names: tuple[tuple[str, str], ...], step: float, width: float) -> None:
        for i, (name, to) in enumerate(names):
            x = d.w / 2 + (i - (len(names) - 1) / 2) * step
            d.add(rect(x - width / 2, 34, width, 24, "#b9bdc1")).pin(name, to, x, 58)

    # SOT-223: a flat black case, its wide tab behind is the output too
    ams = Drawing(46, 58)
    legs(ams, (("GND", "gnd"), ("OUT", "port:out"), ("IN", "port:in")), 13, 5)
    ams.add(rect(10, 0, 26, 9, "#b9bdc1", 1), rect(1, 7, 44, 30, "#1c1e21", 2), rect(1, 7, 44, 5, "#33373b", 2),
            label(23, 22, "AMS1117", 7.4, "#dfe2e5"), label(23, 31, "3.3", 6, "#aab0b6"))  # fmt: skip
    # TO-92: the small round case of a transistor, its flat side towards you
    ht = Drawing(46, 58)
    legs(ht, (("GND", "gnd"), ("IN", "port:in"), ("OUT", "port:out")), 9.6, 2.6)
    ht.add(path("M5 36V12a18 11 0 0 1 36 0V36z", "#1c1e21"), path("M5 14a18 11 0 0 1 36 0z", "#33373b"),
           label(23, 24, "HT7333", 7.4, "#dfe2e5"), label(23, 32, "3.3 V", 5.4, "#aab0b6"))  # fmt: skip
    # SOT-23-5: five legs, two of them on the other side; EN goes to the input
    me = Drawing(46, 58)
    legs(me, (("IN", "port:in"), ("GND", "gnd"), ("EN", "")), 13, 4)
    for x, name, to in ((10, "OUT", "port:out"), (36, "NC", "")):
        me.add(rect(x - 2, 0, 4, 14, "#b9bdc1")).pin(name, to, x, 0)
    me.add(rect(3, 11, 40, 26, "#1c1e21", 2), disc(8, 32, 1.4, "#6a6f76"),
           label(23, 24, "ME6211", 7.4, "#dfe2e5"), label(23, 32, "3.3 V", 5.4, "#aab0b6"))  # fmt: skip
    return {"ldo_ams1117": ams, "ldo_ht7333": ht, "ldo_me6211": me}


def _header(
    d: Drawing, pins: list[tuple[str, str]], x0: float, y: float = 5.0, step: float = P
) -> Drawing:
    """A row of holes along the top edge of a module, their names below them."""
    d.add(rect(x0 - 4.4, y - 3.2, step * (len(pins) - 1) + 8.8, 6.4, "#1b1d20", 0.6))
    for i, (name, to) in enumerate(pins):
        x = x0 + i * step
        d.add(disc(x, y, 2, "#dcbb6c"), disc(x, y, 0.9, "#5b4a1d"),
              label(0, 0, name, 4.6, "#fff", "end",
                    more=f"transform='translate({x + 1.7:g} {y + 5:g}) rotate(-90)'")).pin(name, to, x, y)  # fmt: skip
    return d


def _dip(top: list[tuple[str, str]], bottom: list[tuple[str, str]], text: str) -> Drawing:
    """A chip in its DIP case: the half-moon on the left, pin 1 under it."""
    w = P * len(bottom)
    d = Drawing(w, 50)
    for i in range(len(bottom)):
        x = P * (i + 0.5)
        d.add(rect(x - 1.6, 0, 3.2, 12, "#c3c7cb"), rect(x - 1.6, 38, 3.2, 12, "#c3c7cb"))
    d.add(rect(0, 9, w, 32, "#1f2124", 1.5), rect(0, 9, w, 3, "#33373b", 1.5),
          path("M0 21a4.4 4.4 0 0 1 0 8.8z", "#0c0d0e"), disc(5, 36, 1.3, "#6a6f76"))  # fmt: skip
    for names, y, ty in ((top, 0, 17), (bottom, 50, 37.4)):
        for i, (name, to) in enumerate(names):
            x = P * (i + 0.5)
            d.pin(name, to, x, y)
            if i or y == 0:
                d.add(label(x, ty, name, 3.2, "#aab0b6"))
    return d.add(label(w / 2, 27.6, text, 7, "#dfe2e5", weight=600))


def _expanders() -> dict[str, Drawing]:
    """The chips that give more pins; each channel has its hole."""
    q = [(f"Q{n}", f"out:q{n}") for n in range(8)]
    d = {
        "shift_register": _dip(
            [("VCC", "3v3"), q[0], ("DS", "role:data"), ("OE", "role:oe"), ("ST", "role:latch"),
             ("SH", "role:clock"), ("MR", "3v3"), ("Q7S", "out:q7s")],
            [*q[1:], ("GND", "gnd")], "74HC595")}  # fmt: skip
    mcp = module(172, 74, "#15324f", [*I2C, ("INTA", ""), ("INTB", "")],
                 chip(56, 30, 60, 14, "MCP23017", 14, 5), smd(20, 34, "c"), smd(144, 34), smd(144, 40), holes=False)  # fmt: skip
    ports = [(f"{p}{n}".upper(), f"out:{p}{n}") for p in "ab" for n in range(8)]
    d["mcp23017"] = _header(mcp, ports, 14)
    pcf = module(92, 70, "#1c57a6", [*I2C, ("INT", "")], chip(28, 28, 36, 13, "PCF8574", 8, 4.6),
                 smd(10, 32, "c"), smd(76, 32), holes=False)  # fmt: skip
    d["pcf8574"] = _header(pcf, [(f"P{n}", f"out:p{n}") for n in range(8)], 12.4)
    pca = module(176, 82, "#1b3f7a", [("GND", "gnd"), ("OE", ""), ("SCL", "bus:scl"), ("SDA", "bus:sda"), ("VCC", "3v3"), ("V+", "5v")],
                 chip(68, 36, 40, 14, "PCA9685", 14, 4.8), terminals(14, 42, 2, 11, "#2f9a55"),
                 disc(146, 48, 8, "#33373b"), disc(146, 48, 7, "#c9ced2"), smd(122, 44, "c"), holes=False)  # fmt: skip
    d["pca9685"] = _header(pca, [(str(n), f"out:ch{n}") for n in range(16)], 16)
    ads = module(66, 70, "#1d5aa8", [*I2C, ("ADDR", ""), ("ALRT", "")], chip(23, 28, 20, 13, "ADS1115", 5, 3.8),
                 smd(8, 32, "c"), smd(52, 32), holes=False)  # fmt: skip
    d["ads1115"] = _header(ads, [(f"A{n}", f"out:a{n}") for n in range(4)], 18.6)
    return d


def _bench() -> dict[str, Drawing]:
    """What one puts on a breadboard oneself, and the converters' modules."""
    res = Drawing(76, 18)
    res.add(path("M0 9H76", stroke="#b7bcc1", w=2), rect(17, 2.5, 42, 13, "#dcc49a", 5), rect(16, 1, 11, 16, "#dcc49a", 4),
            rect(49, 1, 11, 16, "#dcc49a", 4),
            *[rect(x, y, 3.2, 18 - 2 * y, c) for x, y, c in ((20, 1, "#e8790c"), (29.5, 2.5, "#e8790c"), (36.5, 2.5, "#6b3d1c"), (52.5, 1, "#c9a227"))])  # fmt: skip
    res.pin("1", "pin", 0, 9).pin("2", "out:out", 76, 9)
    npn = Drawing(46, 58)
    for x, name, to in ((13.4, "E", "rest"), (23, "B", "pin"), (32.6, "C", "out:out")):
        npn.add(rect(x - 1.3, 34, 2.6, 24, "#b9bdc1"), label(x, 33, name, 5, "#aab0b6"))
        npn.pin(name, to, x, 58)
    npn.add(path("M5 36V12a18 11 0 0 1 36 0V36z", "#1c1e21"), path("M5 14a18 11 0 0 1 36 0z", "#33373b"),
            label(23, 24, "2N2222", 7, "#dfe2e5"),
            *[label(x, 33, name, 5, "#aab0b6") for x, name in ((13.4, "E"), (23, "B"), (32.6, "C"))])  # fmt: skip
    top = [
        ("D1", "role:d1"),
        ("A", "role:a"),
        ("F", "role:f"),
        ("D2", "role:d2"),
        ("D3", "role:d3"),
        ("B", "role:b"),
    ]
    bottom = [("E", "role:e"), ("D", "role:d"), ("DP", "role:dp"), ("C", "role:c"), ("G", "role:g"), ("D4", "role:d4")]  # fmt: skip
    seven = Drawing(136, 78)
    for names, y in ((top, 0), (bottom, 78)):
        for i, (name, to) in enumerate(names):
            x = 44 + i * P
            seven.add(rect(x - 1.2, 0 if y == 0 else 66, 2.4, 12, "#b9bdc1")).pin(name, to, x, y)
    seven.add(rect(0, 9, 136, 60, "#1c1e21", 2), rect(2, 11, 132, 56, "#101214", 1.5),
              *[path(p, "#33302f") for n in range(4) for p in _segments(8 + n * 32, 16)],
              *[disc(31.5 + n * 32, 60, 2, "#33302f") for n in range(4)])  # fmt: skip
    out: dict[str, Drawing] = {"resistor": res, "transistor": npn, "seven_segment": seven}
    for kind, text, color in (("lm2596", "LM2596S", "#1c57a6"), ("mt3608", "MT3608", "#17448a")):
        d = Drawing(112, 56).add(rect(0, 0, 112, 56, color, 2))
        if kind == "lm2596":
            d.add(chip(40, 24, 24, 16, text, 0, 4.4), rect(40, 40, 24, 6, "#c9ccd0", 0.6), pot(42, 6, 12),
                  disc(26, 28, 9, "#33373b"), disc(26, 28, 8, "#c9ced2"), disc(84, 28, 9, "#33373b"), disc(84, 28, 8, "#c9ced2"))  # fmt: skip
        else:
            d.add(
                chip(56, 32, 14, 9, text, 3, 2.9),
                pot(54, 8, 14),
                smd(78, 34, "c"),
                smd(78, 40, "c"),
            )
        d.add(
            rect(
                68 if kind == "lm2596" else 26,
                14,
                8 if kind == "lm2596" else 20,
                28 if kind == "lm2596" else 20,
                "#2a2d31",
                2,
            )
        )
        for name, to, x, y in (
            ("IN+", "port:in", 6, 8),
            ("IN-", "gnd", 6, 48),
            ("OUT+", "port:out", 106, 8),
            ("OUT-", "gnd", 106, 48),
        ):
            d.add(
                hole(x, y),
                label(
                    x + (6 if x < 50 else -6),
                    y + 1.7,
                    name,
                    4.8,
                    anchor="start" if x < 50 else "end",
                ),
            )
            d.pin(name, to, x, y)
        out[kind] = d
    return out


def _segments(x: float, y: float) -> list[str]:
    """The seven segments of a digit, a to g, as edit.js lights them (SEGMENTS there)."""
    w, h, t = 20.0, 46.0, 4.0
    m = y + h / 2
    across = "M{0:g} {1:g}l2 -2h{2:g}l2 2l-2 2h-{2:g}z"
    down = "M{0:g} {1:g}l2 2v{2:g}l-2 2l-2 -2v-{2:g}z"
    long, tall = w - t - 1, h / 2 - t - 1
    return [across.format(x + 0.5, y, long), down.format(x + w, y + 0.5, tall), down.format(x + w, m + 0.5, tall),
            across.format(x + 0.5, y + h, long), down.format(x, m + 0.5, tall), down.format(x, y + 0.5, tall),
            across.format(x + 0.5, m, long)]  # fmt: skip


def _more_sensors() -> dict[str, Drawing]:
    d = {}
    d["ds3231"] = module(
        74, 62, "#1c57a6", [("SQW", ""), ("SCL", "bus:scl"), ("SDA", "bus:sda"), ("VCC", "3v3"), ("GND", "gnd")],
        disc(24, 17, 13, "#8d949b"), disc(24, 17, 11.8, "#d3d7da"), label(24, 16, "CR2032", 4.2, "#5b6167"), label(24, 22, "+", 6, "#5b6167"),
        chip(47, 16, 20, 12, "DS3231", 6, 4), smd(54, 34, "c"), holes=False)  # fmt: skip
    d["sht40"] = module(
        52, 46, "#17191c", I2C, metal(22, 9, 8, 8), smd(37, 12, "c"), smd(9, 12),
        label(26, 5.4, "SHT40", 4.6, weight=600))  # fmt: skip
    d["bme680"] = module(
        62, 50, "#5b2d8e", [*I2C, ("SDO", ""), ("CS", "")], metal(24, 8, 14, 13), smd(44, 14, "c"), smd(12, 14),
        label(31, 5.2, "BME680", 4.6, weight=600))  # fmt: skip
    d["vl53l0x"] = module(
        62, 46, "#1d5aa8", [*I2C, ("GPIO", ""), ("XSHUT", "")], rect(21, 8, 20, 9, "#1b1d20", 1.4),
        disc(26, 12.5, 2.4, "#4a1f2a"), disc(35.6, 12.5, 1.7, "#6b2130"), smd(46, 13, "c"),
        label(31, 5.4, "VL53L0X", 4.4, weight=600))  # fmt: skip
    d["ld2410"] = module(
        70, 74, "#14532d", [("OUT", "role:out"), ("TX", "role:rx"), ("RX", "role:tx"), ("GND", "gnd"), ("VCC", "5v")],
        *[rect(12 + c * 15, 7 + r * 13, 9, 9, "#d8b45f", 0.6) for r in range(2) for c in range(2)],
        path("M16 32V38M31 32V38", stroke="#d8b45f", w=1.4), chip(44, 12, 14, 14, "S5", 4, 4.6), smd(44, 34, "c"), smd(54, 34),
        label(35, 45, "HLK-LD2410", 4.8, weight=600), holes=False)  # fmt: skip
    finger = _wired(
        74, 88, rect(2, 14, 70, 72, "#26292c", 5), rect(12, 0, 50, 64, "#33373b", 6), rect(18, 6, 38, 48, "#0f2f4a", 3),
        rect(20, 8, 34, 44, "#17507d", 3), *[path(f"M{37 - r:g} 34a{r} {r * 1.25:g} 0 0 1 {2 * r} 0v{6 - r / 4:g}", stroke="#5fb4ea", w=1.3) for r in (3, 6.4, 9.8, 13.2)],
        label(37, 76, "R307", 6, "#aab0b6"),
        pins=[("TX", "role:rx"), ("RX", "role:tx"), ("GND", "gnd"), ("VCC", "3v3")], inks=("#e2b21d", "#2f9a55", "#33373b", "#d6281e"))  # fmt: skip
    d["fingerprint"] = finger
    d["linky"] = _wired(
        84, 116, rect(2, 0, 80, 112, "#c4d600", 6), rect(6, 4, 72, 60, "#eef0e4", 4), rect(14, 12, 56, 22, "#a9b89a", 1.5),
        label(42, 27, "012345", 11, "#2a3024", weight=600), label(42, 45, "Linky", 9, "#5c6a00", weight=700),
        disc(66, 54, 2, "#d6281e"), rect(10, 70, 64, 18, "#9dab00", 3), terminals(25, 73, 3, 11, "#5c6a00"),
        *[label(30.5 + i * 11, 95.6, t, 4.8, "#3d4600") for i, t in enumerate(("I1", "I2", "A"))],
        label(42, 105, "TIC + optocoupleur", 5, "#3d4600"),
        pins=[("VCC", "3v3"), ("RX", "role:rx"), ("GND", "gnd")], inks=("#d6281e", "#e2b21d", "#33373b"))  # fmt: skip
    return d


def _answering() -> dict[str, Drawing]:
    """The parts that the emulators play by themselves: an echo, a scale, a keypad."""
    d = {}
    eye = lambda x: [disc(x, 25, 16, "#9aa1a7"), disc(x, 25, 14.4, "#c9ced2"), disc(x, 25, 11.4, "#5d646b"),
                     *[path(f"M{x - 10:g} {25 + k:g}h20", stroke="#8a9198", w=0.7) for k in (-6, -3, 0, 3, 6)]]  # fmt: skip
    d["hcsr04"] = module(
        118, 60, "#1c57a6", [("VCC", "5v"), ("TRIG", "role:trig"), ("ECHO", "role:echo"), ("GND", "gnd")],
        *eye(24), *eye(94), label(59, 14, "HC-SR04", 5.6, weight=600), rect(52, 20, 14, 6, "#c9ced2", 3), holes=False)  # fmt: skip
    cell = Drawing(150, 101)
    cell.add(rect(0, 8, 92, 22, "#c3c8cc", 2), rect(0, 8, 92, 5, "#d9dde0", 2), disc(38, 19, 6.4, "#8d949b"), disc(52, 19, 6.4, "#8d949b"),
             rect(38, 15.8, 14, 6.4, "#8d949b"), *[disc(x, 19, 2.6, "#6a7177") for x in (8, 20, 72, 84)],
             label(28, 40, "5 kg", 7, "#7d848b"),
             *[path(f"M92 {13 + k * 4}C112 {13 + k * 4} {104 + k * 5} 30 {101 + k * 9.6:g} 44", stroke=c, w=1.8)
               for k, c in enumerate(("#d6281e", "#33373b", "#e9ebec", "#2f9a55"))])  # fmt: skip
    amp = module(
        58, 50, "#14532d", [("GND", "gnd"), ("DT", "role:dout"), ("SCK", "role:sck"), ("VCC", "3v3")],
        chip(18, 14, 22, 12, "HX711", 6, 4.2), smd(6, 18, "c"), smd(46, 18, "c"),
        *[disc(14.6 + k * 9.6, 5, 1.9, "#dcbb6c") for k in range(4)], holes=False)  # fmt: skip
    cell.add(f"<g transform='translate(86.4 40)'>{amp.body}</g>")
    for name, to, x, y in amp.pins:
        cell.pin(name, to, x + 86.4, y + 40)
    d["hx711"] = cell
    d["yf_s201"] = _wired(
        112, 66, rect(0, 16, 112, 30, "#26292c", 3), *[rect(x, 14, 2.4, 34, "#3a3f44") for x in (3, 8, 13, 18, 91, 96, 101, 106)],
        disc(56, 31, 30, "#1c1e21"), disc(56, 31, 26, "#33373b"), path("M42 31h24m-8 -7l8 7l-8 7", stroke="#e9ebec", w=3),
        label(56, 52, "YF-S201", 5.4, "#c9ced2", weight=600),
        pins=[("5V", "5v"), ("GND", "gnd"), ("OUT", "pin")], inks=("#d6281e", "#33373b", "#e2b21d"))  # fmt: skip
    pad = Drawing(140, 170).add(
        rect(0, 0, 140, 146, "#1f2226", 6), rect(3, 3, 134, 140, "#2b2f34", 5)
    )
    for r, line in enumerate(("123A", "456B", "789C", "*0#D")):
        for c, key in enumerate(line):
            x, y = 9 + c * 32, 9 + r * 33
            blue = key.isdigit()
            pad.add(
                rect(x, y, 26, 27, "#2f6fdf" if blue else "#c9342b", 3),
                label(x + 13, y + 18.4, key, 13, "#fff", weight=700),
            )
    pad.add(rect(28, 146, 84, 14, "#c9ced2"))
    names = [*(f"r{n}" for n in range(1, 5)), *(f"c{n}" for n in range(1, 5))]
    for i, role in enumerate(names):
        x = 70 - 3.5 * P + i * P
        pad.add(rect(x - 1.1, 146, 2.2, 24, "#5a6067"), label(x, 142, role.upper(), 3.6, "#c9ced2"))
        pad.pin(role.upper(), f"role:{role}", x, 170)
    d["keypad"] = pad
    d["tm1637"] = module(
        152, 96, "#1c57a6", [("CLK", "role:clk"), ("DIO", "role:dio"), ("VCC", "3v3"), ("GND", "gnd")],
        rect(5, 9, 142, 62, "#1c1e21", 2), rect(7, 11, 138, 58, "#101214", 1.5),
        *[path(p, "#33302f") for x in TM_DIGITS for p in _segments(x, 17)],
        disc(76, 32, 2.6, "#33302f"), disc(76, 48, 2.6, "#33302f"), holes=False)  # fmt: skip
    d["sd_card"] = module(
        74, 74, "#1c57a6", [("3V3", "3v3"), ("CS", "role:cs"), ("MOSI", "bus:mosi"), ("CLK", "bus:sclk"), ("MISO", "bus:miso"), ("GND", "gnd")],
        rect(17, 3, 40, 36, "#aeb5bb", 1.5), rect(19, 5, 36, 6, "#c9ced2", 1), rect(23, 0, 28, 26, "#1c1e21", 1.6),
        label(37, 13, "micro", 5, "#e9ebec"), label(37, 20, "SD", 7, "#e9ebec", weight=700), smd(8, 36), smd(62, 36, "c"),
        holes=False)  # fmt: skip
    d["sct013"] = _wired(
        96, 116, path("M20 50V22a28 20 0 0 1 56 0V50", stroke="#1c57a6", w=16), rect(8, 38, 80, 40, "#1c57a6", 5), rect(12, 42, 72, 4, "#17448a", 1),
        rect(38, 10, 20, 24, "#f4f5f6", 9), path("M48 -2V36", stroke="#8a5a2b", w=8), label(48, 58, "SCT-013", 8, "#fff", weight=700), label(48, 69, "30A / 1V", 6, "#cfe0f7"),
        path("M48 78V88", stroke="#26292c", w=5), rect(20, 86, 56, 26, "#14532d", 2), smd(28, 94), smd(44, 94), disc(62, 98, 6, "#33373b"), disc(62, 98, 5, "#c9ced2"),
        pins=[("VCC", "3v3"), ("OUT", "pin"), ("GND", "gnd")], inks=("#d6281e", "#2f9a55", "#33373b"))  # fmt: skip
    return d


# The left of each digit; edit.js lights them there
TM_DIGITS = (13, 43, 89, 119)


def _breadboard() -> Drawing:
    """400 points; its holes are where breadboard.js has them, a tenth of an inch apart."""
    d = Drawing(308, 184).add(
        rect(0, 0, 308, 184, "#f4f2ea", 4, "stroke='#cfcbbd' stroke-width='1'"),
        rect(6, 88.5, 296, 6.5, "#dedacb", 1),
        path("M10 5H298M10 158.6H298", stroke="#e0453a", w=0.9),
        path("M10 24.4H298M10 178H298", stroke="#2f6fdf", w=0.9),
    )  # fmt: skip
    rows = {"a": 38.8, "b": 48.4, "c": 58, "d": 67.6, "e": 77.2,
            "f": 106, "g": 115.6, "h": 125.2, "i": 134.8, "j": 144.4}  # fmt: skip
    dots = ""
    for y in (10, 19.6, *rows.values(), 163.6, 173.2):
        dots += "".join(f"M{14.8 + P * n - 1.5:.1f} {y - 1.5:.1f}h3v3h-3z" for n in range(30))
    d.add(path(dots, "#4a4d50"))
    for name, y in rows.items():
        d.add(label(6, y + 1.6, name, 4.6, "#8d8a7d"), label(302, y + 1.6, name, 4.6, "#8d8a7d"))
    for n in (1, *range(5, 31, 5)):
        x = 14.8 + P * (n - 1)
        d.add(label(x, 33, str(n), 4.2, "#8d8a7d"), label(x, 153.4, str(n), 4.2, "#8d8a7d"))
    for y in (10, 163.6):
        d.add(label(5.4, y + 1.8, "+", 6, "#e0453a"), label(5.4, y + 11.4, "−", 6, "#2f6fdf"))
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
RAILS = {
    "VCC": "5v",
    "3V3": "3v3",
    "3V": "3v3",
    "5V": "5v",
    "VIN": "5v",
    "VBUS": "5v",
    "GND": "gnd",
}
UNWIRED = {"RST", "EN", "NC", "BAT", "BAT+"}


def _gpio(text: str) -> str:
    return text if re.fullmatch(r"[DA]\d+", text) else f"GPIO{text}"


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
            d.pin(text, RAILS.get(text) or _gpio(gpio or text), px, py)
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


def _small_boards(k: dict[str, Drawing]) -> None:
    """Boards the size of a stamp, and two more classic ESP32 ones."""
    for name, text, left, right in (
        ("xiao-rp2040", "RP2040", "D0:26 D1:27 D2:28 D3:29 D4:6 D5:7 D6:0",
         "5V GND 3V3 D10:3 D9:4 D8:2 D7:1"),
        ("adafruit-qtpy-esp32-c3", "QT Py C3", "A0:4 A1:3 A2:1 A3:0 SDA:5 SCL:6 TX:21",
         "5V GND 3V3 MO:7 MI:8 SCK:10 RX:20"),
    ):  # fmt: skip
        d = k[name] = pcb(18.1, 23.4, "#17191b")
        x = d.w / 2
        d.add(
            usb(x, -4, 26, 20),
            chip(x - 9, 20, 18, 18, text, 0, 3.6),
            button(x - 8, 82),
            button(x + 8, 82),
        )
        pads(d, left, 5, 21, "l")
        pads(d, right, d.w - 5, 21, "r")
    inner(k["xiao-rp2040"], "", "12 17", 29.5, 48)
    inner(k["xiao-rp2040"], "", "16 25", 29.5, 63)
    inner(k["adafruit-qtpy-esp32-c3"], "", "2 9", 29.5, 58)

    for name, text, size, left, right in (
        ("waveshare-rp2040-zero", "RP2040", (18, 23.5), "5V GND 3V3 29 28 27 26 15 14", "0 1 2 3 4 5 6 7 8"),
        ("waveshare-esp32-s3-zero", "S3", (18, 23.5), "5V GND 3V3 1 2 3 4 5 6", "TX:43 RX:44 13 12 11 10 9 8 7"),
        ("waveshare-esp32-c3-zero", "C3", (18, 23.5), "5V GND 3V3 0 1 2 3 4 5", "TX:21 RX:20 19 18 10 9 8 7 6"),
    ):  # fmt: skip
        d = k[name] = pcb(size[0], size[1], "#17191b")
        x = d.w / 2
        d.add(
            usb(x, -4, 26, 14),
            chip(x - 8, 22, 16, 16, text, 0, 3.6),
            button(x - 8, 48),
            button(x + 8, 48),
        )
        pads(d, left, 5, 6, "l")
        pads(d, right, d.w - 5, 6, "r")
    pads(
        k["waveshare-rp2040-zero"],
        "9 10 11 12 13",
        14.8,
        k["waveshare-rp2040-zero"].h - 5,
        "b",
        gap=4.6,
    )
    inner(k["waveshare-rp2040-zero"], "", "16", 34, 63)
    inner(k["waveshare-esp32-s3-zero"], "", "0 21", 29.5, 66)

    d = k["nodemcu-32s"] = pcb(25.4, 51.5, "#17191b")
    x = d.w / 2
    d.add(esp_module(x - 24, 1, 48, 80, "ESP32-S"), chip(x - 7, 100, 14, 14, "CP2102", 0, 3.4),
          label(x, 134, "NodeMCU-32S", 4.6), button(x - 15, d.h - 26, "EN"), button(x + 15, d.h - 26, "IO0"),
          usb(x, d.h - 14, 22, 15))  # fmt: skip
    pads(d, "3V3 EN VP:36 VN:39 34 35 32 33 25 26 27 14 12 GND 13 D2:- D3:- CMD:- 5V", 5, 11, "l")
    pads(d, "GND 23 22 TX:1 RX:3 21 GND 19 18 5 17 16 4 0 2 15 D1:- D0:- CLK:-", d.w - 5, 11, "r")

    d = k["nodemcu-v2"] = pcb(25.6, 48.6, "#17191b")
    x = d.w / 2
    d.add(esp_module(x - 24, 1, 48, 66, "ESP-12E"), chip(x - 7, 92, 14, 14, "CP2102", 0, 3.4),
          label(x, 82, "NodeMCU", 5, "#fff", weight=700), label(x, 120, "ESP8266", 4.6),
          button(x - 15, d.h - 24, "RST"), button(x + 15, d.h - 24, "FLASH"), usb(x, d.h - 14, 22, 15))  # fmt: skip
    pads(d, "A0:A0 RSV:- RSV:- SD3:- SD2:- SD1:- CMD:- SD0:- CLK:- GND 3V3 EN RST GND VIN", 5, 18, "l")  # fmt: skip
    pads(d, "D0:16 D1:5 D2:4 D3:0 D4:2 3V3 GND D5:14 D6:12 D7:13 D8:15 RX:3 TX:1 GND 3V3", d.w - 5, 18, "r")  # fmt: skip

    d = k["wemos-d1-mini"] = pcb(25.6, 34.2, "#1d3f73")
    x = d.w / 2
    d.add(antenna(x - 20, 1, 40), metal(x - 18, 16, 36, 40, vent=False), label(x, 38, "ESP8266", 5, "#4b5055"),
          label(x, 74, "D1 mini", 6, "#fff", weight=700), chip(x - 5, 84, 10, 10), button(5.6, d.h - 9),
          usb(x, d.h - 12, 20, 13))  # fmt: skip
    pads(d, "RST A0:A0 D0:16 D5:14 D6:12 D7:13 D8:15 3V3", 5, 30, "l")
    pads(d, "TX:1 RX:3 D1:5 D2:4 D3:0 D4:2 GND 5V", d.w - 5, 30, "r")

    d = k["wemos-d1-mini32"] = pcb(31, 39, "#1d3f73")
    x = d.w / 2
    d.add(antenna(x - 19, 1, 38), metal(x - 17, 16, 34, 24, vent=False), label(x, 30, "ESP32", 5, "#4b5055"),
          label(x, 58, "D1", 5.6, "#fff", weight=700), label(x, 65, "mini", 5), chip(x - 6, 84, 12, 12),
          button(x, 114), usb(x, d.h - 12, 20, 13))  # fmt: skip
    # Two rows on each side, drawn further apart than they are, for their names
    pads(d, "GND NC SVN:39 35 33 34 14 NC D2:- CMD:-", 5, 49, "l")
    pads(d, "RST SVP:36 26 18 19 23 5 3V3 13 D3:-", 27, 49, "l")
    pads(d, "TXD:1 RXD:3 22 21 17 16 GND 5V 15 D0:-", d.w - 27, 49, "r")
    pads(d, "GND 27 25 32 12 4 0 2 D1:- CLK:-", d.w - 5, 49, "r")

    d = k["lilygo-t-display"] = pcb(25.2, 51.4, "#17191b")
    x = d.w / 2
    d.add(rect(x - 23, 10, 46, 118, "#0c0d0f", 2), rect(x - 19, 15, 38, 104, "#1d2833", 1),
          label(x, 60, "1,14 pouce", 5, "#7f93a6"), label(x, 68, "135 x 240", 5, "#7f93a6"),
          button(x - 26, d.h - 12), button(x + 26, d.h - 12), usb(x, d.h - 14, 22, 15))  # fmt: skip
    pads(d, "GND GND 21 22 17 2 15 13 12 GND GND 3V3", 5, 16, "l")
    pads(d, "3V3 36 37:- 38:- 39 32 33 25 26 27 GND 5V", d.w - 5, 16, "r")
    inner(d, "ÉCRAN", "4 5 16 18 19 23", 32, 139)
    inner(d, "BOUTONS", "0 35", 32, 155)
    inner(d, "PILE", "34", 80, 155)

    d = k["arduino-nano-rp2040-connect"] = pcb(43.3, 18, "#14323a")
    y = d.h / 2
    d.add(rect(-4, y - 10, 20, 20, "#aeb4b9", 2.4), rect(-2.8, y - 8.8, 17.6, 17.6, "#d5d8da", 1.8),
          chip(84, y - 8, 16, 16, "RP2040", 0, 3.4), metal(108, y - 11, 36, 22, vent=False),
          label(126, y + 2, "NINA", 4.8, "#4b5055"), label(50, y - 1, "ARDUINO", 5.2, "#fff", weight=700),
          label(50, y + 6, "NANO RP2040", 4.2), button(27, y), rect(144, y - 11, 12, 22, "#15171a"))  # fmt: skip
    pads(d, "D12:4 D11:7 D10:5 D9:21 D8:20 D7:19 D6:18 D5:17 D4:16 D3:15 D2:25 GND RST RX0:1 TX1:0",
         14, 5, "t")  # fmt: skip
    pads(d, "D13:6 3V3 REF:- A0:26 A1:27 A2:28 A3:29 A4:12 A5:13 A6:- A7:- 5V RST GND VIN:-",
         14, d.h - 5, "b")  # fmt: skip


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

    for name, title, light in (
        ("raspberry-pi-pico", "Pico", True),
        ("raspberry-pi-pico-w", "Pico W", False),
    ):
        d = k[name] = pcb(21, 51, "#1f7a4d")
        x = d.w / 2
        d.add(usb(x, -5, 30, 22), rect(x - 12, 24, 5, 3, "#8fd36a", 0.6), label(x + 2, 27, "LED", 4),
              button(x, 48, "BOOTSEL"), chip(x - 12, 78, 24, 24, "RP2040", 0, 3.8))  # fmt: skip
        if light:
            d.add(chip(x - 7, 118, 14, 11, "FLASH", 0, 3),
                  disc(x, 176, 2.6, "none", "stroke='#d3ac5a' stroke-width='1.1'"),
                  label(x, 184, "LED 25", 3.9))  # fmt: skip
            d.pin("25", "GPIO25", x, 176)
        else:
            d.add(metal(x - 14, 110, 28, 26, vent=False), antenna(x - 14, d.h - 15, 28))
        d.add(label(x, 146, "Pi", 6), label(x, 153, title, 6))
        pads(d, "GP0:0 GP1:1 GND GP2:2 GP3:3 GP4:4 GP5:5 GND GP6:6 GP7:7 GP8:8 GP9:9 GND GP10:10 "
                "GP11:11 GP12:12 GP13:13 GND GP14:14 GP15:15", 5, 5.2, "l")  # fmt: skip
        pads(d, "VBUS:- VSYS:- GND EN 3V3 VREF:- GP28:28 GND GP27:27 GP26:26 RST GP22:22 GND GP21:21 "
                "GP20:20 GP19:19 GP18:18 GND GP17:17 GP16:16", d.w - 5, 5.2, "r")  # fmt: skip
        d.pin("VBUS", "5v", d.w - 5, 5.2)
    _small_boards(k)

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

    d = k["arduino-pro-mini"] = pcb(18, 40, "#1d5fa8")
    x = d.w / 2
    d.add(chip(x - 12, 58, 24, 24, "328P", 5), label(x, 98, "PRO MINI", 5.6, weight=700),
          label(x, 105, "5V 16 MHz", 4.2), button(x, 119), smd(x - 8, 44, "c"), smd(x + 3, 44))  # fmt: skip
    pads(d, "TXO:D1 RXI:D0 RST GND 2:D2 3:D3 4:D4 5:D5 6:D6 7:D7 8:D8 9:D9", 5, 24, "l")
    pads(d, "RAW:- GND RST VCC A3:A3 A2:A2 A1:A1 A0:A0 13:D13 12:D12 11:D11 10:D10", d.w - 5, 24, "r")  # fmt: skip
    for i, name in enumerate(("A4", "A5", "A6", "A7")):
        px = x + (i - 1.5) * P
        d.pin(name, name, px, 144)
        d.add(
            disc(px, 144, 3.1, "#d3ac5a"), disc(px, 144, 1.5, "#1b1d1f"), label(px, 139, name, 4.2)
        )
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
