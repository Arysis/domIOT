"""The memory card of a microSD reader: a FAT16 image made of a folder of the project, and
the files that the firmware left on it.

It is laid out as the SD Association's formatter does it: one partition, 512-byte sectors.
The Arduino, ESP32 and SdFat libraries read and write it as they would a real card.
"""

from __future__ import annotations

import re
import struct
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

SECTOR = 512
SECTORS = 64 * 1024 * 1024 // SECTOR
START = 2048  # of the partition
CLUSTER = 4  # sectors
ROOT_ENTRIES = 512
FATS = 2
_TOTAL = SECTORS - START
FAT_SECTORS = (_TOTAL // CLUSTER * 2 + SECTOR - 1) // SECTOR
ROOT = START + 1 + FATS * FAT_SECTORS
DATA = ROOT + ROOT_ENTRIES * 32 // SECTOR
CLUSTERS = (SECTORS - DATA) // CLUSTER
CLUSTER_BYTES = CLUSTER * SECTOR
END = 0xFFFF
DIRECTORY, VOLUME, LONG = 0x10, 0x08, 0x0F
DATE = (2027 - 1980) << 9 | 1 << 5 | 1  # each file's: a run is the same every time
MAX_DEPTH = 16
_SHORT = re.compile(r"[A-Z0-9_~!#$%&'()@^`{}-]{1,8}(\.[A-Z0-9_~!#$%&'()@^`{}-]{1,3})?")
_UNSAFE = re.compile(r'[\x00-\x1f<>:"/\\|?*]')
_RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.IGNORECASE)


class CardError(ValueError):
    """What does not fit on the card, or a card that is no longer readable."""


def _checksum(short: bytes) -> int:
    total = 0
    for byte in short:
        total = ((total & 1) << 7 | total >> 1) + byte & 0xFF
    return total


def _short_name(name: str, taken: set[bytes]) -> bytes:
    """The 8.3 name of a file, padded: NOTES   TXT, or LONGNA~1TXT."""
    stem, _, ext = (
        name.upper().rpartition(".") if "." in name.strip(".") else (name.upper(), "", "")
    )
    clean = [re.sub(r"[^A-Z0-9_~!#$%&'()@^`{}-]", "_", part.strip(".")) for part in (stem, ext)]
    short = f"{clean[0][:8]:<8}{clean[1][:3]:<3}".encode("ascii")
    number = 1
    if len(clean[0]) > 8 or len(clean[1]) > 3 or short in taken:
        while short in taken or number == 1:
            tail = f"~{number}"
            short = f"{clean[0][: 8 - len(tail)] + tail:<8}{clean[1][:3]:<3}".encode("ascii")
            number += 1
    taken.add(short)
    return short


def _entry(short: bytes, attributes: int, cluster: int, size: int) -> bytes:
    return struct.pack(
        "<11sBBBHHHHHHHI", short, attributes, 0, 0, 0, DATE, DATE, 0, 0, DATE, cluster, size
    )


def _long_entries(name: str, short: bytes) -> bytes:
    """The entries before a file's own that keep its name as written."""
    units = name.encode("utf-16-le")
    if len(units) % 26:
        units += b"\0\0"
        units += b"\xff" * (-len(units) % 26)
    parts = [units[i : i + 26] for i in range(0, len(units), 26)]
    found = b""
    for i in range(len(parts), 0, -1):
        order, p = i | (0x40 if i == len(parts) else 0), parts[i - 1]
        found += struct.pack("<B10sBBB12sH4s", order, p[:10], LONG, 0, _checksum(short),
                             p[10:22], 0, p[22:])  # fmt: skip
    return found


class _Writer:
    def __init__(self, file: BinaryIO):
        self.file = file
        self.fat = [0xFFF8, END]

    def store(self, data: bytes, first: int | None = None) -> int:
        """The first cluster of the data (0 without any)."""
        count = (len(data) + CLUSTER_BYTES - 1) // CLUSTER_BYTES
        if not count:
            return 0
        start = len(self.fat)
        if start + count > CLUSTERS + 2:
            raise CardError(f"the files do not fit on its {SECTORS * SECTOR >> 20} MB")
        self.fat += [*range(start + 1, start + count), END]
        self.put(start, data)
        return start

    def put(self, cluster: int, data: bytes) -> None:
        self.file.seek((DATA + (cluster - 2) * CLUSTER) * SECTOR)
        self.file.write(data)

    def folder(self, path: Path, parent: int | None) -> bytes:
        """The entries of a folder, its files stored; parent: the cluster of the one above,
        None for the root."""
        found, taken = b"", set[bytes]()
        for child in sorted(path.iterdir(), key=lambda p: p.name):
            if child.is_symlink() or not (child.is_file() or child.is_dir()):
                continue
            short = _short_name(child.name, taken)
            if not _SHORT.fullmatch(child.name):
                found += _long_entries(child.name, short)
            if child.is_file():
                data = child.read_bytes()
                found += _entry(short, 0x20, self.store(data), len(data))
            else:
                found += _entry(short, DIRECTORY, self.directory(child, parent or 0), 0)
        return found

    def directory(self, path: Path, parent: int) -> int:
        names = [c.name for c in path.iterdir()]
        room = 64 + sum(32 * (2 + len(n.encode("utf-16-le")) // 26) for n in names)
        own = self.store(bytes(max(room, 1)))  # its clusters first: its children name it
        dots = [
            _entry(n.ljust(11).encode(), DIRECTORY, c, 0) for n, c in ((".", own), ("..", parent))
        ]
        self.put(own, b"".join(dots) + self.folder(path, own))
        return own


def create(image: Path, folder: Path | None) -> None:
    """A card with the files of the folder, or an empty one."""
    boot = struct.pack(
        "<3s8sHBHBHHBHHHIIBBBI11s8s", b"\xeb\x3c\x90", b"DOMIOT  ", SECTOR, CLUSTER, 1, FATS,
        ROOT_ENTRIES, 0, 0xF8, FAT_SECTORS, 63, 255, START, _TOTAL, 0x80, 0, 0x29, 0xD0310720,
        b"DOMIOT     ", b"FAT16   ",
    )  # fmt: skip
    table = struct.pack("<BBBBBBBBII", 0, 0, 2, 0, 0x06, 0xFE, 0xFF, 0xFF, START, _TOTAL)
    with image.open("wb") as file:
        file.truncate(SECTORS * SECTOR)
        file.seek(446)
        file.write(table)
        file.seek(510)
        file.write(b"\x55\xaa")
        file.seek(START * SECTOR)
        file.write(boot)
        file.seek(START * SECTOR + 510)
        file.write(b"\x55\xaa")
        writer = _Writer(file)
        root = _entry(b"DOMIOT     ", VOLUME, 0, 0)
        if folder is not None:
            root += writer.folder(folder, None)
        if len(root) > ROOT_ENTRIES * 32:
            raise CardError("too many files at the top of the card: put them in folders")
        file.seek(ROOT * SECTOR)
        file.write(root)
        fat = struct.pack(f"<{len(writer.fat)}H", *writer.fat)
        for n in range(FATS):
            file.seek((START + 1 + n * FAT_SECTORS) * SECTOR)
            file.write(fat)


@dataclass(frozen=True)
class Stored:
    path: str  # its folders and its name, with /
    data: bytes


class _Reader:
    """Whatever the firmware wrote: nothing in it is trusted."""

    def __init__(self, file: BinaryIO):
        self.file = file
        boot = self.at(self._start(), SECTOR)
        size, self.per_cluster, reserved, fats, entries, small = struct.unpack(
            "<HBHBHH", boot[11:21]
        )
        fat_sectors = struct.unpack("<H", boot[22:24])[0]
        total = small or struct.unpack("<I", boot[32:36])[0]
        if size != SECTOR or not self.per_cluster or not fats or not fat_sectors or not entries:
            raise CardError("the card has no FAT16 file system any more")
        self.root = self.start + reserved + fats * fat_sectors
        self.entries = entries
        self.data = self.root + (entries * 32 + SECTOR - 1) // SECTOR
        clusters = max(0, (self.start + total - self.data) // self.per_cluster)
        raw = self.at(self.start + reserved, fat_sectors * SECTOR)
        self.fat = struct.unpack(f"<{len(raw) // 2}H", raw)[: clusters + 2]

    def _start(self) -> int:
        first = self.at(0, SECTOR)
        if first[510:] != b"\x55\xaa":
            raise CardError("the card has no FAT16 file system any more")
        # A card may also begin with the file system itself
        self.start = 0 if first[0] in (0xEB, 0xE9) else struct.unpack("<I", first[454:458])[0]
        return int(self.start)

    def at(self, sector: int, size: int) -> bytes:
        self.file.seek(sector * SECTOR)
        data = self.file.read(size)
        if len(data) != size:
            raise CardError("the card's file system names a place that it has not")
        return data

    def chain(self, cluster: int, size: int | None = None) -> bytes:
        """The data of a file or a folder, from its first cluster."""
        found, seen = bytearray(), set[int]()
        while 2 <= cluster < len(self.fat) and cluster not in seen:
            seen.add(cluster)
            where = self.data + (cluster - 2) * self.per_cluster
            found += self.at(where, self.per_cluster * SECTOR)
            if size is not None and len(found) >= size:
                break
            cluster = self.fat[cluster]
        return bytes(found if size is None else found[:size])

    def files(self, raw: bytes, above: str = "", depth: int = 0) -> Iterator[Stored]:
        long: dict[int, bytes] = {}
        for i in range(0, len(raw) - 31, 32):
            entry = raw[i : i + 32]
            if entry[0] == 0:
                return
            if entry[0] == 0xE5:
                long = {}
                continue
            attributes = entry[11]
            if attributes == LONG:
                long[entry[0] & 0x3F] = entry[1:11] + entry[14:26] + entry[28:32]
                continue
            name = self._name(entry, long)
            long = {}
            if attributes & VOLUME or entry[0:1] == b".":
                continue
            cluster, size = struct.unpack("<HI", entry[26:32])
            if attributes & DIRECTORY:
                if depth < MAX_DEPTH:
                    yield from self.files(self.chain(cluster), f"{above}{name}/", depth + 1)
            else:
                yield Stored(above + name, self.chain(cluster, size) if size else b"")

    @staticmethod
    def _name(entry: bytes, long: dict[int, bytes]) -> str:
        if long:
            units = b"".join(long[k] for k in sorted(long))
            text = units.decode("utf-16-le", "replace").split("\0")[0]
        else:
            stem = entry[:8].decode("cp437").rstrip()
            ext = entry[8:11].decode("cp437").rstrip()
            stem = stem.lower() if entry[12] & 0x08 else stem
            ext = ext.lower() if entry[12] & 0x10 else ext
            text = f"{stem}.{ext}" if ext else stem
        text = _UNSAFE.sub("_", text).rstrip(". ")
        return f"_{text}" if not text or _RESERVED.fullmatch(text) else text


def read(image: Path) -> list[Stored]:
    """The files on the card, in the order of its folders."""
    with image.open("rb") as file:
        reader = _Reader(file)
        return list(reader.files(reader.at(reader.root, reader.entries * 32)))


def extract(image: Path, folder: Path) -> list[Path]:
    """Copies the files of the card in the folder; where each one is."""
    found = []
    for stored in read(image):
        path = folder.joinpath(*stored.path.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(stored.data)
        found.append(path)
    return found
