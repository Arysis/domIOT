"""Nextion HMI screen (Itead) on a UART: instructions in text, each ending with
FF FF FF. It answers "connect" as a NX4832T035 would and acknowledges every other
instruction (bkcmd=3); it keeps the page shown and what the firmware set on its
components (t0.txt="...", n0.val=...), which ``screen()`` lists."""

from __future__ import annotations

import re
from typing import Any

from . import Env, UartPart

END = b"\xff\xff\xff"
COMOK = b"comok 1,30601-0,NX4832T035_011R,163,61488,D264B8204F0E1828,16777216" + END
READY = b"\x88" + END  # "ready" once it has started
# ESPHome sends nonsense before "connect" and reads the first answer: a Nextion
# says "invalid variable" (0x1A), which ESPHome skips, not "done" (0x01)
BOGUS = (b"boguscommand=0" + END, b"DRAKJHSUYDGBNCJHGJKSHBDN" + END)
INVALID_VARIABLE = b"\x1a" + END
_SET = re.compile(r"^(?:(?:p\[\d+\]|[\w]+)\.)?([\w]+)\.(txt|val|pco|bco)=(.*)$")
_PAGE = re.compile(r"^page\s+(\w+)$")


class Model(UartPart):
    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.buffer = b""
        self.page = "0"
        self.values: dict[str, str] = {}
        self.changes = 0

    def device(self, t_ns: int) -> dict[str, Any]:
        return {
            "replies": {
                (b"connect" + END).hex(): (COMOK + READY).hex(),
                **{bogus.hex(): INVALID_VARIABLE.hex() for bogus in BOGUS},
                END.hex(): (b"\x01" + END).hex(),
            }
        }

    def _instruction(self, text: str) -> None:
        if m := _PAGE.match(text):
            self.page = m.group(1)
            return
        if m := _SET.match(text):
            name, attribute, value = m.groups()
            if attribute == "txt":
                value = value.strip('"').replace("\\r", "\n")
            elif attribute != "val":
                return
            self.values[name] = value

    def receive(self, t_ns: int, data: bytes) -> bool:
        super().receive(t_ns, data)
        before = self.screen()
        self.buffer += data
        while (end := self.buffer.find(END)) >= 0:
            text = self.buffer[:end].decode("latin-1").strip()
            self.buffer = self.buffer[end + 3 :]
            self._instruction(text)
        if len(self.buffer) > 4096:
            self.buffer = b""
        changed = self.screen() != before
        if changed:
            self.changes += 1
        return changed

    def screen(self) -> str:
        lines = [f"page {self.page}"]
        lines += [f"{name}: {value}" for name, value in sorted(self.values.items())]
        return "\n".join(lines)

    def state(self) -> dict[str, Any]:
        return {"page": self.page, "values": dict(self.values)}

    def text(self) -> str:
        shown = ", ".join(f"{n}={v}" for n, v in sorted(self.values.items()))
        return f"page {self.page}" + (f": {shown}" if shown else "")
