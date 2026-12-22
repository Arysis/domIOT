"""An RC522 RFID reader (MFRC522) on SPI (M17), and the cards held to it.

The emulator answers the firmware for it (DomIOT-qemu's ``spi_dev``): the
registers its drivers use and an ISO 14443-A card with a 4-byte UID, or none.
The scenario's ``present_<name>`` holds the card ``name`` of ``cards`` to the
reader, ``remove`` takes it away.
"""

from __future__ import annotations

from typing import Any

from . import Env, SpiPart

PRESENT = "present_"
REMOVE = "remove"


def uid_hex(text: Any) -> str:
    """The UID of a card as the bridge takes it: 8 hex digits, from "DE-AD-BE-EF",
    "de:ad:be:ef" or "DEADBEEF"."""
    digits = "".join(c for c in str(text) if c not in " -:").upper()
    if len(digits) != 8 or any(c not in "0123456789ABCDEF" for c in digits):
        raise ValueError(f"card UID {text!r}: 4 bytes in hex, such as DE-AD-BE-EF")
    return digits


class Model(SpiPart):
    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        if "cs" not in self.pins:
            raise ValueError("an RC522 needs its cs pin")
        cards = part.get("cards") or {}
        self.cards = {str(name): uid_hex(uid) for name, uid in cards.items()}
        self.uid = ""  # the card on the reader now; "" for none

    @classmethod
    def card(cls, part: dict, action: str) -> str | None:
        """The UID an action puts on the reader ("" takes the card away); None when it
        is not one of the reader's actions."""
        if action == REMOVE:
            return ""
        if action.startswith(PRESENT):
            uid = (part.get("cards") or {}).get(action.removeprefix(PRESENT))
            return None if uid is None else uid_hex(uid)
        return None

    def device(self, t_ns: int) -> dict[str, Any]:
        return {"type": "rc522", "cs": self.pins["cs"], "uid": self.uid}

    def readings(self, t_ns: int) -> dict[str, float]:
        return {}

    def text(self) -> str:
        name = next((n for n, u in self.cards.items() if u == self.uid), None)
        if not self.uid:
            return "no card"
        return f"card {name} ({self.uid})" if name else f"card {self.uid}"
