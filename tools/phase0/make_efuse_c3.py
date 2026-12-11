"""Create an ESP32-C3 eFuse file for QEMU: chip rev v0.3, block rev v1.3, MAC address.

The lcgamboa QEMU fork needs an eFuse file when networking is enabled; an all-zero file
reports chip rev v0.0, which ESP-IDF v5 refuses to boot.

Usage: python make_efuse_c3.py esp32c3.efuse [mac_hex as the firmware reads it, e.g. 02d010000001]
"""

import struct
import sys
from pathlib import Path

BASE = 0x2C  # EFUSE_RD_WR_DIS: first register stored in the file


def main() -> None:
    out = Path(sys.argv[1])
    mac = bytes.fromhex(sys.argv[2]) if len(sys.argv) > 2 else bytes([0x02, 0xD0, 0x10, 0, 0, 1])
    data = bytearray(1024)
    # EFUSE_RD_MAC_SPI_SYS_0/1: ESP-IDF reads the MAC's first byte from bits 40 to 47
    data[0x44 - BASE : 0x44 - BASE + 6] = mac[::-1]
    sys3 = (3 << 18) | (3 << 24)  # WAFER_VER_MINOR_LO = 3, BLK_VERSION_MINOR = 3
    struct.pack_into("<I", data, 0x50 - BASE, sys3)  # EFUSE_RD_MAC_SPI_SYS_3
    struct.pack_into("<I", data, 0x6C - BASE, 1)  # EFUSE_RD_SYS_PART1_DATA4: BLK_VERSION_MAJOR
    out.write_bytes(data)
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
