"""Builds the JSON Schema of domiot.yaml from the part catalogue.

The catalogue is the single source of truth: run ``python tools/gen_schemas.py``
after changing it; a test fails when schemas/project.schema.json is out of date.
"""

from __future__ import annotations

from . import catalogue

_PIN = {"type": "string", "pattern": catalogue.PIN_PATTERN}
_ENDPOINT = {
    "type": "string",
    "pattern": "^[a-z][a-z0-9_]*(\\.[a-z0-9_]+)?$",
    "description": "A part (panneau), a port of a part (chargeur.bat) or a rail (board.3v3).",
}


def project_schema() -> dict:
    defs = {"part": catalogue.parts_schema()}
    for name, part_type in catalogue.part_types().items():
        defs[f"part_{name}"] = catalogue.part_schema(part_type)
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://github.com/Arysis/domIOT/schemas/project.schema.json",
        "title": "domIOT project (domiot.yaml), format 1",
        "description": "Generated from src/domiot/data/parts.yaml by tools/gen_schemas.py.",
        "type": "object",
        "required": ["format", "name", "board", "firmware"],
        "additionalProperties": False,
        "properties": {
            "format": {"const": 1, "description": "File format version."},
            "name": {
                "type": "string",
                "pattern": "^[a-z0-9][a-z0-9-]*$",
                "description": "Project name, lowercase with dashes.",
            },
            "board": {
                "type": "string",
                "description": "Board identifier: " + ", ".join(sorted(catalogue.boards())) + ".",
            },
            "firmware": {
                "type": "object",
                "description": "Where the firmware comes from. Exactly one source.",
                "minProperties": 1,
                "maxProperties": 1,
                "additionalProperties": False,
                "properties": {
                    "esphome": {
                        "type": "string",
                        "description": "Path to an ESPHome YAML configuration.",
                    },
                    "platformio": {
                        "type": "string",
                        "description": "Path to a PlatformIO project folder.",
                    },
                    "idf": {
                        "type": "string",
                        "description": "Path to an ESP-IDF project folder (idf.py build).",
                    },
                    "arduino": {
                        "type": "string",
                        "description": "Path to an Arduino sketch folder.",
                    },
                    "binary": {"type": "string", "description": "Path to a merged flash image."},
                },
            },
            "buses": {
                "type": "object",
                "description": "Shared buses, for example i2c0: {type: i2c, sda: GPIO6, scl: GPIO7} or "
                "spi0: {type: spi, mosi: GPIO7, sclk: GPIO6}.",
                "propertyNames": {"pattern": "^[a-z][a-z0-9_]*$"},
                "additionalProperties": {
                    "oneOf": [
                        {
                            "type": "object",
                            "required": ["type", "sda", "scl"],
                            "additionalProperties": False,
                            "properties": {
                                "type": {"const": "i2c"},
                                "sda": _PIN,
                                "scl": _PIN,
                                "frequency": catalogue.quantity_schema(
                                    {"unit": "kHz", "minimum": 1, "default": "100 kHz"}
                                ),
                            },
                        },
                        {
                            "type": "object",
                            "required": ["type", "mosi", "sclk"],
                            "additionalProperties": False,
                            "properties": {
                                "type": {"const": "spi"},
                                "mosi": _PIN,
                                "miso": _PIN,
                                "sclk": _PIN,
                                "frequency": catalogue.quantity_schema(
                                    {"unit": "MHz", "minimum": 0.01, "default": "10 MHz"}
                                ),
                            },
                        },
                    ]
                },
            },
            "parts": {"type": "array", "items": {"$ref": "#/$defs/part"}},
            "power": {
                "type": "array",
                "description": (
                    "Power links, from an output to an input, for example "
                    "{from: panneau, to: chargeur.in} or {from: regulateur, to: board.3v3}. "
                    "Name the port (chargeur.bat) when a part has several."
                ),
                "items": {
                    "type": "object",
                    "required": ["from", "to"],
                    "additionalProperties": False,
                    "properties": {
                        "from": _ENDPOINT,
                        "to": _ENDPOINT,
                        "limit": catalogue.quantity_schema(
                            {"unit": "mA", "description": "Highest current the link carries."}
                        ),
                    },
                },
            },
            "wifi": {
                "type": "object",
                "description": (
                    "The Wi-Fi network the simulated firmware joins: the emulator's access "
                    "point takes this name. Without it, the emulator's own open access points "
                    "are there (Espressif, PICSimLabWifi, MasseyWifi)."
                ),
                "required": ["ssid"],
                "additionalProperties": False,
                "properties": {
                    "ssid": {"type": "string", "minLength": 1, "maxLength": 32},
                    "channel": {"type": "integer", "minimum": 1, "maximum": 13, "default": 1},
                    "security": {
                        "enum": ["open", "wpa2"],
                        "default": "open",
                        "description": "Only open for now: WPA2 is not emulated yet.",
                    },
                },
            },
            "services": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "mosquitto": {"type": "object"},
                    "home_assistant": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "config": {
                                "type": "string",
                                "description": "Folder with Home Assistant configuration to load.",
                            },
                            "version": {"type": "string", "default": "stable"},
                            "watch": {
                                "type": "array",
                                "items": {"type": "string", "pattern": "^[a-z_]+\\.[a-z0-9_]+$"},
                                "description": "Entities whose state changes count for "
                                "ha_state checks, besides those of an ESPHome device "
                                "(light.salon).",
                            },
                            "assist": {
                                "type": "object",
                                "additionalProperties": False,
                                "description": "Speech for Home Assistant's Assist (M11): "
                                "Whisper and Piper in Docker, and the preferred pipeline on "
                                "them. Its models are downloaded on the first run.",
                                "properties": {
                                    "language": {
                                        "type": "string",
                                        "default": "en",
                                        "description": "Language of the pipeline: fr, en...",
                                    },
                                    "voice": {
                                        "type": "string",
                                        "description": "Piper voice (fr_FR-siwis-low); "
                                        "one per language by default.",
                                    },
                                    "model": {
                                        "type": "string",
                                        "default": "tiny-int8",
                                        "description": "Whisper model.",
                                    },
                                },
                            },
                        },
                    },
                },
            },
        },
        "$defs": defs,
    }
