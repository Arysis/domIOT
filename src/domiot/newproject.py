"""`domiot new DIR`: a small project to start from, that `domiot check --strict` takes.

A push button turns a LED on and off, on an emulated board. In ESPHome, Home Assistant
sees both; in C++ (firmware="arduino"), the code is firmware/src/main.cpp, built with
PlatformIO, and nothing else runs. The files say where to add parts, and what to change for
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

from . import catalogue, examples


class NewProjectError(Exception):
    pass


@dataclass(frozen=True)
class _Template:
    board: str
    chip: str
    button: str
    led: str
    network: str = "none"  # "wifi" or "openeth"
    pio_board: str = ""  # PlatformIO's name, when it differs


# The boards the firmware has been run on in the emulator (examples and CI)
TEMPLATES = {
    "c3": _Template("esp32-c3-devkitm-1", "ESP32-C3", "GPIO3", "GPIO10", "wifi"),
    "s3": _Template("esp32-s3-devkitc-1", "ESP32-S3", "GPIO4", "GPIO5", "openeth"),
    "esp32": _Template("esp32-devkitc-v4", "ESP32", "GPIO18", "GPIO19", "wifi", "esp32dev"),
    "uno": _Template("arduino-uno", "ATmega328P", "D7", "D8", pio_board="uno"),
    "nano": _Template("arduino-nano", "ATmega328P", "D7", "D8", pio_board="nanoatmega328"),
    "mega": _Template("arduino-mega-2560", "ATmega2560", "D7", "D8", pio_board="megaatmega2560"),
    "esp8266": _Template(
        "nodemcu-v2", "ESP8266", "GPIO14", "GPIO12", pio_board="nodemcuv2"
    ),  # built and sent, not simulated (ADR 0028)
    "pico": _Template("raspberry-pi-pico", "RP2040", "GPIO14", "GPIO15", pio_board="rpipico"),
}
FIRMWARES = {"esphome": ("c3", "s3"), "arduino": tuple(TEMPLATES)}

_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}[a-z0-9]$|^[a-z0-9]$")


def device_name(folder: Path) -> str:
    """The folder's name as ESPHome takes a device name: a-z, 0-9 and dashes."""
    name = folder.resolve().name.lower()
    name = re.sub(r"[^a-z0-9]+", "-", name).strip("-")[:32].strip("-")
    return name or "mon-projet"


def create(
    dest: Path, chip: str = "c3", name: str | None = None, firmware: str = "esphome"
) -> list[Path]:
    """Write the project in dest (new or empty). Returns the files written."""
    if firmware not in FIRMWARES:
        raise NewProjectError(f"no template for {firmware!r} ({', '.join(FIRMWARES)})")
    if chip not in FIRMWARES[firmware]:
        chips = ", ".join(FIRMWARES[firmware])
        raise NewProjectError(f"no {firmware} template for {chip!r} (chips: {chips})")
    if dest.exists() and any(dest.iterdir()):
        raise NewProjectError(f"{dest} already exists and is not empty")
    name = name or device_name(dest)
    if not _NAME.match(name):
        raise NewProjectError(
            f"{name!r} is not a device name ESPHome takes: lowercase letters, digits and "
            "dashes, 1 to 32 of them"
        )
    t = TEMPLATES[chip]
    if firmware == "arduino":
        files = {
            "domiot.yaml": _arduino_domiot_yaml(name, t),
            "firmware/platformio.ini": _platformio_ini(t),
            "firmware/src/main.cpp": _main_cpp(name, t),
            "README.md": _arduino_readme(name, t),
            ".gitignore": ".domiot/\n.pio/\n",
        }
    else:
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
    if firmware == "esphome" and t.network == "openeth":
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


# The projects' comments are in French, like the studio: they are for its users


def _domiot_yaml(name: str, t: _Template) -> str:
    return f"""\
# {name} : le schéma d'un appareil ESPHome sur un {t.chip}.
# Un bouton allume et éteint une LED ; Home Assistant voit les deux.
# Ajoute tes composants sous parts: (domiot check vérifie leurs types et réglages).
format: 1
name: {name}
board: {t.board}
firmware:
  esphome: {name}.yaml
parts:
  - id: bouton             # un bouton vers la masse, avec le pull-up de la puce
    type: push_button
    pin: {t.button}
    pull: up
  - id: voyant             # une LED et sa résistance de 330 ohms, de la broche à la masse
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
# Le Wi-Fi ouvert de l'émulateur. Sur la vraie carte : ton réseau et son mot de
# passe (dans secrets.yaml), et retire outgoing_connection: plus bas.
wifi:
  ssid: Espressif
  password: ""
  fast_connect: true
  reboot_timeout: 0s
"""
    else:
        network = """\
# L'ESP32-S3 du simulateur n'a pas de Wi-Fi : son réseau est l'Ethernet OpenCores
# émulé. Sur la vraie carte : remplace ethernet: et la ligne en dessous par wifi:
# (ton réseau et son mot de passe, dans secrets.yaml), retire aussi
# external_components:, openeth_s3: et outgoing_connection: plus bas.
ethernet:
  type: OPENETH

# Sans ceci, ESPHome 2026.11 ne compile pas OPENETH sur l'ESP32-S3
external_components:
  - source: {type: local, path: components}
    components: [openeth_s3]
openeth_s3:
"""
    return f"""\
# {name}, pour le simulateur : un bouton allume et éteint une LED.
esphome:
  name: {name}

esp32:
  board: {t.board}
  framework:
    type: esp-idf

# Le simulateur lit le journal sur UART0
logger:
  hardware_uart: UART0
  baud_rate: 115200

{network}
api:
  encryption:
    key: "{key}"   # créée par domiot new
  reboot_timeout: 0s
  # Le réseau simulé est fermé : c'est l'appareil qui appelle Home Assistant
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
description: Dix minutes ; à 8 h 05 on appuie sur le bouton, à 8 h 07 encore.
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
# Le Home Assistant de la simulation. L'intégration ESPHome n'est pas réglée ici :
# domIOT ajoute lui-même l'appareil, qui appelle Home Assistant.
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

Un appareil ESPHome sur la carte {t.board} ({t.chip}), créé par `domiot new`.
Un bouton sur {t.button} allume et éteint une LED sur {t.led} ; Home Assistant voit les deux.

```
domiot check            # vérifie le projet et son scénario
domiot run --ui         # compile, puis lance le scénario dans le navigateur
```

- `domiot.yaml` : la carte, les composants et leurs broches, les services.
- `{name}.yaml` : le programme, en ESPHome.
- `scenarios/essai.yaml` : ce qui se passe et quand, et ce qu'on vérifie.
- `home-assistant/` : la configuration du Home Assistant de la simulation.
"""


# --- In C++: the usual Arduino project -------------------------------------------------


def _arduino_domiot_yaml(name: str, t: _Template) -> str:
    return f"""\
# {name} : le schéma. Les composants, et la broche de la carte où chacun est relié.
# Le programme est dans firmware/src/main.cpp.
format: 1
name: {name}
board: {t.board}
firmware:
  platformio: firmware
parts:
  - id: bouton
    type: push_button
    pin: {t.button}
    pull: up
  - id: voyant
    type: led
    pin: {t.led}
    color: green
"""


# Earle Philhower's Arduino core for the RP2040, the one most libraries are tried with. It is
# not in PlatformIO's registry; as archives, it comes without git
_PICO_PLATFORM = (
    "https://github.com/maxgerhardt/platform-raspberrypi/archive/"
    "b106a2793bfc7d17ad6914f17bc8c8e2ddafb723.zip"
)
_PICO_CORE = """\
board_build.core = earlephilhower
platform_packages =
  framework-arduinopico@https://github.com/earlephilhower/arduino-pico/releases/download/6.5.0/rp2040-6.5.0.zip
; Pour écrire et lire des nombres à virgule (%.1f), comme dans l'IDE Arduino
build_flags = -Wl,-u,_printf_float -Wl,-u,_scanf_float
"""


def _platformio_ini(t: _Template) -> str:
    if catalogue.boards()[t.board].arduino:
        env, platform, more = t.pio_board, "atmelavr@5.1.0", ""
    elif t.chip == "ESP8266":
        env, platform, more = t.pio_board, "espressif8266@4.2.1", ""
    elif t.chip == "RP2040":
        env, platform, more = t.pio_board, _PICO_PLATFORM, _PICO_CORE
    else:
        env, platform = t.chip.lower(), "espressif32@8.0.0"
        more = """\
; Le simulateur a 4 Mo de mémoire flash
board_upload.flash_size = 4MB
board_build.partitions = default.csv
"""
    return f"""\
; La carte et les bibliothèques du programme.
; Pour ajouter une bibliothèque, une ligne sous lib_deps, par exemple :
;   adafruit/DHT sensor library@^1.4.6
[env:{env}]
platform = {platform}
board = {t.pio_board or t.board}
framework = arduino
monitor_speed = 115200
{more}lib_deps =
"""


def _main_cpp(name: str, t: _Template) -> str:
    button, led = catalogue.in_code(t.button), catalogue.in_code(t.led)
    return f"""\
// {name} : un bouton allume et éteint une LED.
#include <Arduino.h>

const int BOUTON = {button};  // relié à la masse : il se lit LOW quand on appuie
const int VOYANT = {led};

bool allume = false;
int avant = HIGH;

void setup() {{
  Serial.begin(115200);
  pinMode(BOUTON, INPUT_PULLUP);
  pinMode(VOYANT, OUTPUT);
  Serial.println("Prêt : appuie sur le bouton");
}}

void loop() {{
  int etat = digitalRead(BOUTON);
  if (etat == LOW && avant == HIGH) {{
    allume = !allume;
    digitalWrite(VOYANT, allume ? HIGH : LOW);
    Serial.println(allume ? "LED allumée" : "LED éteinte");
  }}
  avant = etat;
  delay(20);  // laisse le bouton se stabiliser
}}
"""


_SIMULATED = """\
```
domiot run --ui         # compile, puis lance la simulation dans le navigateur
```

Un scénario (`scenarios/*.yaml`) est facultatif : il rejoue des actions et vérifie le résultat.
"""
_REAL = """\
Cette carte ne se simule pas. Ouvre le projet dans l'atelier (`domiot studio`), branche la
carte en USB et clique sur « Envoyer sur ma carte ».
"""


def _arduino_readme(name: str, t: _Template) -> str:
    return f"""\
# {name}

Un projet domIOT en C++ (Arduino) sur une carte {t.board} ({t.chip}) : un bouton sur
{t.button} allume et éteint une LED sur {t.led}.

- `firmware/src/main.cpp` : le programme, avec `setup()` et `loop()`.
- `firmware/platformio.ini` : la carte et les bibliothèques.
- `domiot.yaml` : le schéma, c'est-à-dire les composants et leurs broches.

{_REAL if t.chip == "ESP8266" else _SIMULATED}"""
