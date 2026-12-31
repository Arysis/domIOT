"""microSD card reader on SPI, and its card: a copy of a folder of the project (``files``),
or an empty card. The emulator reads and writes the card's image by itself (``spi_dev``);
at the end of the run, the files on the card are copied in the run's folder."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .. import fat
from . import Env, SpiPart

INSERT, REMOVE = "insert", "remove"


class Model(SpiPart):
    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        if "cs" not in self.pins:
            raise ValueError("a microSD card reader needs its cs pin")
        self.image: Path | None = None
        self.inserted = True

    def prepare(self, project: Path, run: Path) -> None:
        """The card before the run: its image is in the run's folder."""
        files = self.part.get("files")
        self.image = (run / f"card-{self.id}.img").resolve()
        fat.create(self.image, project / str(files) if files else None)

    def place(self, position: Any) -> None:
        self.inserted = bool(position)

    def device(self, t_ns: int) -> dict[str, Any]:
        path = str(self.image) if self.inserted and self.image is not None else ""
        return {"type": "sd", "cs": self.pins["cs"], "path": path}

    def save(self, run: Path) -> tuple[Path, int]:
        """The card's files after the run: their folder, and how many. Raises CardError."""
        assert self.image is not None
        folder = run / f"card-{self.id}"
        found = fat.extract(self.image, folder)
        self.image.unlink()
        return folder, len(found)
