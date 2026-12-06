"""Convert a UF2 file (format of Wokwi's test binaries) into a raw ESP32 flash image.

Usage: python uf2_to_flash.py firmware.uf2 flash.bin [size_in_bytes]
"""

import struct
import sys
from pathlib import Path

UF2_MAGIC = (0x0A324655, 0x9E5D5157)


def main() -> None:
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    size = int(sys.argv[3]) if len(sys.argv) > 3 else 4 * 1024 * 1024
    flash = bytearray(b"\xff" * size)
    data = src.read_bytes()
    for off in range(0, len(data), 512):
        block = data[off : off + 512]
        magic0, magic1, _flags, addr, nbytes = struct.unpack_from("<IIIII", block, 0)
        if (magic0, magic1) == UF2_MAGIC:
            flash[addr : addr + nbytes] = block[32 : 32 + nbytes]
    dst.write_bytes(flash)
    print(f"wrote {dst} ({size} bytes)")


if __name__ == "__main__":
    main()
