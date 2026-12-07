"""Builds the JSON Schema of domiot.yaml from the part catalogue.

The catalogue is the single source of truth: run ``python tools/gen_schemas.py``
after changing it; a test fails when schemas/project.schema.json is out of date.
"""

from __future__ import annotations

from . import catalogue

_PIN = {"type": "string", "pattern": "^GPIO[0-9]{1,2}$"}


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
                    "idf": {"type": "string", "description": "Path to an ESP-IDF build folder."},
                    "arduino": {
                        "type": "string",
                        "description": "Path to an Arduino sketch folder.",
                    },
                    "binary": {"type": "string", "description": "Path to a merged flash image."},
                },
            },
            "buses": {
                "type": "object",
                "description": "Shared buses, for example i2c0: {type: i2c, sda: GPIO6, scl: GPIO7}.",
                "propertyNames": {"pattern": "^[a-z][a-z0-9_]*$"},
                "additionalProperties": {
                    "type": "object",
                    "required": ["type", "sda", "scl"],
                    "additionalProperties": False,
                    "properties": {
                        "type": {"const": "i2c"},
                        "sda": _PIN,
                        "scl": _PIN,
                        "frequency_hz": {"type": "integer", "minimum": 1000, "default": 100000},
                    },
                },
            },
            "parts": {"type": "array", "items": {"$ref": "#/$defs/part"}},
            "power": {
                "type": "array",
                "description": "Power chains, for example 'panneau -> chargeur -> batterie -> board.3v3'.",
                "items": {
                    "type": "string",
                    "pattern": "^\\s*[A-Za-z0-9_.]+(\\s*->\\s*[A-Za-z0-9_.]+)+\\s*$",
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
                        },
                    },
                },
            },
        },
        "$defs": defs,
    }
