"""The Raspberry Pi Pico in the emulator domiot-rp2040 (ADR 0027): ``sketch`` turns the C++
of an example, written for an ESP32, into what Earle Philhower's Arduino core takes."""

from __future__ import annotations

import re

from . import catalogue

LIBRARIES = {"madhephaestus/ESP32Servo@^3.0.6": ""}  # the core has its own
HEADERS = {"ESP32Servo.h": "Servo.h", "HardwareSerial.h": ""}


def sketch(text: str, board: catalogue.Board) -> str:
    """The example's lines for this chip: its serial ports are named, and are told their pins
    before begin(); it does not read in millivolts."""
    text = re.sub(r"^.*\.setPeriodHertz\(.*\n?", "", text, flags=re.MULTILINE)
    text = re.sub(r"\banalogWriteFrequency\(\w+, (\w+)\)", r"analogWriteFreq(\1)", text)
    text = text.replace("IRAM_ATTR ", "")
    text = re.sub(r"analogReadMilliVolts\((\w+)\)", r"analogRead(\1) * 3300L / 1023", text)
    text = re.sub(r"HardwareSerial (\w+)\((\d)\);", r"SerialUART& \1 = Serial\2;", text)
    return re.sub(
        r"^(\s*)(\w+)\.begin\((\d+), SERIAL_8N1, (\w+), (\w+)\);",
        r"\1\2.setRX(\4);\n\1\2.setTX(\5);\n\1\2.begin(\3);",
        text,
        flags=re.MULTILINE,
    )
