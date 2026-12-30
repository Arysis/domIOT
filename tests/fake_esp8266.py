"""An ESP8266 that waits for a program: what its boot ROM, then esptool's stub, answer on
the serial port. The stub is not run, only what it does to the flash. Espressif's esptool for
Python (5.7.0) was seen to write on it as on a real one, checks included.

    python3 tests/fake_esp8266.py flash.bin

It prints its TCP port, serves one connection and writes the flash to the file."""

from __future__ import annotations

import hashlib
import socket
import struct
import sys
import zlib
from pathlib import Path

FLASH_SIZE = 4 << 20
CHIP_MAGIC = 0xFFF0C101  # at 0x40001000, what tells an ESP8266
FLASH_ID = 0x1640EF  # Winbond, 4 MB
SPI = 0x60000200
REGISTERS = {
    0x40001000: CHIP_MAGIC,
    0x60000014: 2 * 26_000_000 // 115200,  # UART_CLKDIV: a 26 MHz crystal
    0x3FF00050: 0x12000000,  # the chip's own numbers: its MAC address
    0x3FF00054: 0x02003456,
    0x3FF00058: 0x0000B000,
    0x3FF0005C: 0x005CCF7F,
}


def frames(sock: socket.socket):  # type: ignore[no-untyped-def]
    """SLIP: the packets between two 0xC0."""
    packet, inside = bytearray(), False
    while data := sock.recv(65536):
        for byte in data:
            if byte == 0xC0:
                if inside and packet:
                    yield bytes(packet).replace(b"\xdb\xdc", b"\xc0").replace(b"\xdb\xdd", b"\xdb")
                packet.clear()
                inside = True
            elif inside:
                packet.append(byte)


class Chip:
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.flash = bytearray(b"\xff" * FLASH_SIZE)
        self.registers = dict(REGISTERS)
        self.stub = False
        self.at = 0
        self.inflate = zlib.decompressobj()

    def say(self, packet: bytes) -> None:
        escaped = packet.replace(b"\xdb", b"\xdb\xdd").replace(b"\xc0", b"\xdb\xdc")
        self.sock.sendall(b"\xc0" + escaped + b"\xc0")

    def answer(self, command: int, value: int = 0, data: bytes = b"", error: int = 0) -> None:
        data += bytes([1 if error else 0, error])
        self.say(struct.pack("<BBHI", 1, command, len(data), value) + data)

    def write_register(self, address: int, value: int) -> None:
        self.registers[address] = value
        if address == SPI and value & (1 << 18):  # SPI_CMD's USR: the flash answers
            command = self.registers.get(SPI + 0x24, 0) & 0xFF
            self.registers[SPI + 0x40] = FLASH_ID if command == 0x9F else 0
            self.registers[SPI] = 0

    def serve(self) -> None:
        for packet in frames(self.sock):
            if len(packet) < 8 or packet[0] != 0:
                continue
            command, size, checksum = struct.unpack("<xBHI", packet[:8])
            self.command(command, packet[8 : 8 + size], checksum)

    def command(self, command: int, body: bytes, checksum: int) -> None:
        words = struct.unpack(f"<{len(body) // 4}I", body[: len(body) // 4 * 4])
        if command in (0x07, 0x11):  # MEM_DATA, FLASH_DEFL_DATA: the data is checked
            data = body[16:]
            total = 0xEF
            for byte in data:
                total ^= byte
            if total != checksum & 0xFF or len(data) != words[0]:
                self.answer(command, error=7)
                return
        if command == 0x08:  # SYNC, answered eight times
            for _ in range(8):  # a value of 0 says that the stub runs
                self.answer(command, 0 if self.stub else 0x20120707)
        elif command == 0x0A:
            self.answer(command, self.registers.get(words[0], 0))
        elif command == 0x09:
            for i in range(0, len(words), 4):
                self.write_register(words[i], words[i + 1])
            self.answer(command)
        elif command in (0x05, 0x07):  # the stub, in RAM
            self.answer(command)
        elif command == 0x06:  # MEM_END: it starts
            self.answer(command)
            self.stub = True
            self.say(b"OHAI")
        elif not self.stub:
            self.answer(command, error=5)  # the ROM knows no compressed writes, no MD5
        elif command in (0x02, 0x04, 0x0B, 0x0F, 0x12):  # begin and end, flash size, speed
            self.answer(command)
        elif command == 0x10:
            self.at = words[3]
            self.inflate = zlib.decompressobj()
            erased = (words[0] + 0xFFF) & ~0xFFF
            self.flash[self.at : self.at + erased] = b"\xff" * erased
            self.answer(command)
        elif command == 0x11:
            plain = self.inflate.decompress(body[16:])
            self.flash[self.at : self.at + len(plain)] = plain
            self.at += len(plain)
            self.answer(command)
        elif command == 0x13:
            written = self.flash[words[0] : words[0] + words[1]]
            self.answer(command, data=hashlib.md5(written).digest())
        else:
            self.answer(command, error=5)


def main() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        print(server.getsockname()[1], flush=True)
        sock, _ = server.accept()
    chip = Chip(sock)
    try:
        chip.serve()
    except ConnectionError:
        pass
    finally:
        Path(sys.argv[1]).write_bytes(chip.flash)


if __name__ == "__main__":
    main()
