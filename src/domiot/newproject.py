"""`domiot new DIR`: a small project to start from, that `domiot check --strict` takes.

An ESPHome device on an emulated board: a push button turns a LED on and off, and
Home Assistant sees both. The files say where to add parts, and what to change for
the real device. What it writes is under Apache-2.0, not domIOT's AGPL-3.0 (ADR 0021):
the project is its author's.
"""

from __future__ import annotations

import base64
import re
import secrets
import shutil
from dataclasses import dataclass
from pathlib import Path

from . import examples


class NewProjectError(Exception):
    pass


@dataclass(frozen=True)
class _Template:
    board: str
    chip: str
    button: str
    led: str
    network: str  # "wifi" or "openeth"


# The boards an ESPHome firmware has been run on in the emulator (examples and CI)
TEMPLATES = {
    "c3": _Template("esp32-c3-devkitm-1", "ESP32-C3", "GPIO3", "GPIO10", "wifi"),
    "s3": _Template("esp32-s3-devkitc-1", "ESP32-S3", "GPIO4", "GPIO5", "openeth"),
}

_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}[a-z0-9]$|^[a-z0-9]$")


def device_name(folder: Path) -> str:
    """The folder's name as ESPHome takes a device name: a-z, 0-9 and dashes."""
    name = folder.resolve().name.lower()
    name = re.sub(r"[^a-z0-9]+", "-", name).strip("-")[:32].strip("-")
    return name or "mon-projet"


def create(dest: Path, chip: str = "c3", name: str | None = None) -> list[Path]:
    """Write the project in dest (new or empty). Returns the files written."""
    if chip not in TEMPLATES:
        raise NewProjectError(f"no template for {chip!r} (chips: {', '.join(TEMPLATES)})")
    if dest.exists() and any(dest.iterdir()):
        raise NewProjectError(f"{dest} already exists and is not empty")
    name = name or device_name(dest)
    if not _NAME.match(name):
        raise NewProjectError(
            f"{name!r} is not a device name ESPHome takes: lowercase letters, digits and "
            "dashes, 1 to 32 of them"
        )
    t = TEMPLATES[chip]
    key = base64.b64encode(secrets.token_bytes(32)).decode()
    files = {
        "domiot.yaml": _domiot_yaml(name, t),
        f"{name}.yaml": _esphome_yaml(name, t, key),
        "scenarios/essai.yaml": _SCENARIO,
        "home-assistant/configuration.yaml": _HA,
        "README.md": _readme(name, t),
        ".gitignore": ".domiot/\n.esphome/\nsecrets.yaml\n",
    }
    written = []
    for rel, text in files.items():
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        written.append(path)
    if t.network == "openeth":
        written += _copy_openeth_component(dest)
    return written


def _copy_openeth_component(dest: Path) -> list[Path]:
    root = examples.folder()
    source = root / "assistant-vocal" / "components" / "openeth_s3" if root else None
    if source is None or not source.is_dir():
        raise NewProjectError("the openeth_s3 component of the examples is missing")
    target = dest / "components" / "openeth_s3"
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
    return sorted(p for p in target.rglob("*") if p.is_file())


def _domiot_yaml(name: str, t: _Template) -> str:
    return f"""\
# {name}: an ESPHome device on an {t.chip}, made by domiot new.
# A push button turns a LED on and off; Home Assistant sees both.
# Add parts under parts: (domiot check lists the types and what they take).
format: 1
name: {name}
board: {t.board}
firmware:
  esphome: {name}.yaml
parts:
  - id: bouton             # a push button to ground, with the chip's pull-up
    type: push_button
    pin: {t.button}
    pull: up
  - id: voyant             # a LED and its 330 ohm resistor, from the pin to ground
    type: led
    pin: {t.led}
    color: green
services:
  home_assistant:
    config: home-assistant
"""


def _esphome_yaml(name: str, t: _Template, key: str) -> str:
    if t.network == "wifi":
        network = """\
# The emulator's open access point. For the real device: your network and its
# password (from secrets.yaml), and remove outgoing_connection: below.
wifi:
  ssid: Espressif
  password: ""
  fast_connect: true
  reboot_timeout: 0s
"""
    else:
        network = """\
# The simulator's ESP32-S3 has no Wi-Fi: its network is the emulated OpenCores
# Ethernet. For the real device: replace ethernet: and the two lines under it
# with wifi: (your network and password, from secrets.yaml), and remove
# outgoing_connection: below.
ethernet:
  type: OPENETH

# ESPHome 2026.11 does not build OPENETH on the ESP32-S3 without this
external_components:
  - source: {type: local, path: components}
    components: [openeth_s3]
openeth_s3:
"""
    return f"""\
# {name}, for the simulator: a push button turns a LED on and off.
esphome:
  name: {name}

esp32:
  board: {t.board}
  framework:
    type: esp-idf

# The simulator reads the log on UART0
logger:
  hardware_uart: UART0
  baud_rate: 115200

{network}
api:
  encryption:
    key: "{key}"   # made by domiot new
  reboot_timeout: 0s
  # The simulated network is closed: the device dials the run's Home Assistant
  outgoing_connection:
    host: 192.168.4.2
    delay: 0s

binary_sensor:
  - platform: gpio
    id: bouton
    name: Bouton
    pin: {{number: {t.button}, mode: {{input: true, pullup: true}}, inverted: true}}
    on_press:
      - light.toggle: voyant

light:
  - platform: binary
    id: voyant
    name: Voyant
    output: sortie_voyant
    restore_mode: ALWAYS_OFF

output:
  - platform: gpio
    id: sortie_voyant
    pin: {t.led}
"""


_SCENARIO = """\
format: 1
description: Ten minutes; at 8:05 someone presses the button, at 8:07 again.
duration: 10min
start: "2027-01-11T08:00:00+01:00"
timezone: Europe/Paris
events:
  - at: day 1 08:05
    do: bouton.press
    for: 1s
  - at: day 1 08:07
    do: bouton.press
    for: 1s
checks:
  - output of voyant within 2s after bouton.press
  - ha_state within 30s after bouton.press
"""

_HA = """\
# Home Assistant of the simulation. The ESPHome integration is not set here: in
# the simulator, domIOT adds the device, which dials in.
default_config:

homeassistant:
  name: domIOT
  time_zone: Europe/Paris
  unit_system: metric
  country: FR
  language: fr

logger:
  default: warning
  logs:
    homeassistant.components.esphome: info
"""


def _readme(name: str, t: _Template) -> str:
    return f"""\
# {name}

Made by `domiot new`: an ESPHome device on an {t.board} ({t.chip}). A push
button on {t.button} turns a LED on {t.led} on and off, and Home Assistant sees both.

```
domiot check            # the project and its scenario
domiot run --ui         # build, then run the scenario in your browser
```

- `domiot.yaml`: the board, the parts and their pins, the services of the run.
- `{name}.yaml`: the firmware, in ESPHome.
- `scenarios/essai.yaml`: what happens and when, and what to check.
- `home-assistant/`: the configuration of the run's Home Assistant.
"""
