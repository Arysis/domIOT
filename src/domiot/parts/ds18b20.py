"""DS18B20 1-Wire thermometer (Maxim), family 0x28.

The emulator plays the 1-Wire protocol (reset, search, match, convert, read
scratchpad) from the virtual clock; domIOT gives it the part's ROM code and the
temperature in 1/16 degC. Without ``address``, the ROM's serial number comes from
the part's id, so it stays the same from run to run."""

from __future__ import annotations

import hashlib
from typing import Any

from . import WirePart, clamp, crc8_maxim

FAMILY = 0x28


def rom_code(part_id: str, address: str | None) -> bytes:
    """The 8 bytes of the ROM: family, 48-bit serial number, CRC."""
    if address:
        raw = bytes.fromhex(str(address).replace(":", "").replace("0x", ""))
        if len(raw) == 8:
            for rom in (raw, raw[::-1]):  # the ROM's order, or ESPHome's 0x... form
                if rom[0] == FAMILY and crc8_maxim(rom[:7]) == rom[7]:
                    return rom
            raise ValueError(f"{part_id}: address {address} is not a DS18B20's ROM code")
        if len(raw) != 6:
            raise ValueError(f"{part_id}: an address of 8 bytes, or its 6 serial bytes")
        body = bytes([FAMILY]) + raw[::-1]
    else:
        body = bytes([FAMILY]) + hashlib.sha256(part_id.encode()).digest()[:6]
    return body + bytes([crc8_maxim(body)])


class Model(WirePart):
    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.rom = rom_code(self.id, part.get("address"))

    def device(self, t_ns: int) -> dict[str, Any]:
        temp = self.env.world.at("temperature", t_ns)
        raw = clamp(temp * 16, -55 * 16, 125 * 16)
        return {"type": "ds18b20", "rom": self.rom.hex(), "temp_raw": raw}

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"temperature": self.env.world.at("temperature", t_ns)}

    def address(self) -> str:
        """As ESPHome writes it: 0x then the ROM, CRC first."""
        return "0x" + self.rom[::-1].hex()
