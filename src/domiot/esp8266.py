"""The ESP8266 (ADR 0028): its programs are built and sent to the real board, not simulated.
``sketch`` turns the C++ of an example, written for an ESP32, into what its Arduino core takes."""

from __future__ import annotations

import re

from . import catalogue
from .avr import serial_ports

LIBRARIES = {"madhephaestus/ESP32Servo@^3.0.6": ""}  # the core has its own
HEADERS = {"ESP32Servo.h": "Servo.h", "HardwareSerial.h": "SoftwareSerial.h"}


def sketch(text: str, board: catalogue.Board) -> str:
    """The example's lines for this chip: SoftwareSerial plays the serial ports (its second
    UART only sends), and the ADC does not read in millivolts."""
    text = re.sub(r"^.*\.setPeriodHertz\(.*\n?", "", text, flags=re.MULTILINE)
    text = re.sub(r"\banalogWriteFrequency\(\w+, (\w+)\)", r"analogWriteFreq(\1)", text)
    text = re.sub(r"analogReadMilliVolts\((\w+)\)", r"analogRead(\1) * 3300L / 1023", text)
    # On this chip the library has no constructor that takes the SPI port: it is always SPI
    text = re.sub(r"(Adafruit_ILI9341 \w+)\(&SPI, (\w+), (\w+), ", r"\1(\3, \2, ", text)
    return serial_ports(text, board)
