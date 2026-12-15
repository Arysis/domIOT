"""Minitel (Minitel 1B and later) on a UART of the board, in Vidéotex mode (M10).

The firmware talks to the Minitel through its DIN socket: 1200 baud, 7 bits, even
parity by default. The emulator hands the bytes the firmware sends on that UART
(raw, not cut into lines); this model plays them on a 40 x 25 screen: row 0 is the
status line, rows 1 to 24 the page. The keys typed on the Minitel go the other way:
a scenario action (``minitel.envoi``, ``minitel.key_1``) or the web page's keyboard
sends their codes to the UART's receiver.

What the model plays, from the STUM 1B (Spécifications Techniques d'Utilisation du
Minitel 1B, France Télécom): the C0 controls (BS, HT, LF, VT, FF, CR, RS, US, CAN,
REP, SO/SI, SS2 and its accents, CON/COFF), the ESC attributes (colours, sizes,
inverse, blink, underline), the protocol sequences PRO1/PRO2/PRO3 (skipped) and
the G1 mosaic set (shown as Unicode sextants). The firmware's speed and parity are
not checked: the bytes are taken on 7 bits, as a Minitel does.
"""

from __future__ import annotations

from typing import Any

from . import Env, OutputPart

COLUMNS, ROWS = 40, 25  # row 0: the status line
COLORS = ("black", "red", "green", "yellow", "blue", "magenta", "cyan", "white")

# The function keys: SEP (0x13) then this code
FUNCTION_KEYS = {
    "envoi": 0x41,
    "retour": 0x42,
    "repetition": 0x43,
    "guide": 0x44,
    "annulation": 0x45,
    "sommaire": 0x46,
    "correction": 0x47,
    "suite": 0x48,
    "connexion_fin": 0x49,
}
# Other keys a scenario can press
CHAR_KEYS = {**{f"key_{d}": ord(str(d)) for d in range(10)}, "key_star": 0x2A, "key_hash": 0x23}

# SS2 then a diacritic, then the letter
ACCENTS = {
    0x41: {"a": "à", "e": "è", "u": "ù"},
    0x42: {"e": "é"},
    0x43: {"a": "â", "e": "ê", "i": "î", "o": "ô", "u": "û"},
    0x48: {"a": "ä", "e": "ë", "i": "ï", "o": "ö", "u": "ü"},
    0x4B: {"c": "ç"},
}
G2 = {0x23: "£", 0x24: "$", 0x26: "#", 0x27: "§", 0x2C: "←", 0x2D: "↑", 0x2E: "→",
      0x2F: "↓", 0x30: "°", 0x31: "±", 0x38: "÷", 0x3C: "¼", 0x3D: "½", 0x3E: "¾",
      0x6A: "Œ", 0x7A: "œ", 0x7B: "ß"}  # fmt: skip
# G0 differs from ASCII on a few codes (STUM 1B, jeu G0)
G0 = {0x5E: "↑", 0x60: "—", 0x7B: "¦", 0x7D: "¦", 0x7E: "‾", 0x7F: "█"}


def mosaic(code: int) -> str:
    """A G1 character (2 x 3 blocks; bit 5 of the code is fixed) as a Unicode sextant."""
    bits = (code & 0x1F) | ((code & 0x40) >> 1)  # b0..b4, then b6 as the sixth block
    if bits == 0:
        return " "
    if bits == 0x3F:
        return "█"
    if bits == 0x15:  # the left column
        return "▌"
    if bits == 0x2A:  # the right column
        return "▐"
    # U+1FB00..U+1FB3B skip the two column patterns above (and empty and full)
    index = bits - 1
    if bits > 0x15:
        index -= 1
    if bits > 0x2A:
        index -= 1
    return chr(0x1FB00 + index)


class Cell:
    __slots__ = ("bg", "big", "blink", "char", "fg", "inverse")

    def __init__(self, char: str = " ", fg: int = 7, bg: int = 0):
        self.char, self.fg, self.bg = char, fg, bg
        self.big = ""  # "", "h" (double height), "w" (double width), "s" (both)
        self.inverse = self.blink = False


class Model(OutputPart):
    RAIL = "none"  # the Minitel has its own mains supply

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.uart = int(part.get("uart", 2))
        self.cells = [[Cell() for _ in range(COLUMNS)] for _ in range(ROWS)]
        self.row, self.col = 1, 0
        self.cursor = False
        self._reset_attributes()
        self.last = " "
        self.pending: list[int] = []  # an unfinished sequence: ESC, US, REP, SS2...
        self.changes = 0
        self.received = 0

    def _reset_attributes(self) -> None:
        self.fg, self.bg, self.big = 7, 0, ""
        self.inverse = self.blink = False
        self.graphic = False  # G1 (SO) or G0 (SI)

    def pins(self) -> dict[int, str]:
        return {}  # it listens to a UART, not to GPIO levels

    # --- What the firmware sends --------------------------------------------------

    def receive(self, t_ns: int, data: bytes) -> bool:
        """Bytes from the firmware; True if the screen changed."""
        before = self.text()
        for byte in data:
            self.received += 1
            self._byte(byte & 0x7F)
        if self.text() != before:
            self.changes += 1
            return True
        return False

    def _byte(self, b: int) -> None:
        if self.pending:
            self.pending.append(b)
            self._sequence()
            return
        if b in (0x1B, 0x1F, 0x12, 0x19, 0x13):  # ESC, US, REP, SS2, SEP: more follows
            self.pending = [b]
        elif b < 0x20:
            self._control(b)
        else:
            self._put(self._char(b))

    def _sequence(self) -> None:
        seq = self.pending
        head = seq[0]
        if head == 0x1B:
            if len(seq) < 2:
                return
            code = seq[1]
            if code == 0x39 and len(seq) < 3:  # PRO1 x
                return
            if code == 0x3A and len(seq) < 4:  # PRO2 x y
                return
            if code == 0x3B and len(seq) < 5:  # PRO3 x y z
                return
            # CSI: up to a final byte (the ANSI mode's sequences)
            if code == 0x5B and (len(seq) < 3 or not 0x40 <= seq[-1] <= 0x7E):
                return
            if code == 0x23 and len(seq) < 4:  # ESC # SP/sp attribute: whole screen or row
                return
            self.pending = []
            self._escape(code)
        elif head == 0x1F:
            if len(seq) < 3:
                return
            self.pending = []
            if seq[1] >= 0x40:
                row, col = seq[1] - 0x40, seq[2] - 0x40
            else:  # the decimal form: two digits of the row, the column comes after
                row, col = (seq[1] - 0x30) * 10 + (seq[2] - 0x30), 1
            self.row = min(max(row, 0), ROWS - 1)
            self.col = min(max(col - 1, 0), COLUMNS - 1)
            self._reset_attributes()
        elif head == 0x12:
            if len(seq) < 2:
                return
            self.pending = []
            for _ in range(seq[1] & 0x3F):
                self._put(self.last)
        elif head == 0x19:
            if len(seq) < 2:
                return
            code = seq[1]
            if code in ACCENTS:
                if len(seq) < 3:
                    return
                self.pending = []
                letter = chr(seq[2])
                self._put(ACCENTS[code].get(letter, letter))
            else:
                self.pending = []
                self._put(G2.get(code, " "))
        else:  # SEP and a code: a key code, meaningless towards the screen
            if len(seq) < 2:
                return
            self.pending = []

    def _escape(self, code: int) -> None:
        if 0x40 <= code <= 0x47:
            self.fg = code - 0x40
        elif 0x50 <= code <= 0x57:
            self.bg = code - 0x50
        elif code == 0x48:
            self.blink = True
        elif code == 0x49:
            self.blink = False
        elif code in (0x4C, 0x4D, 0x4E, 0x4F):
            self.big = {0x4C: "", 0x4D: "h", 0x4E: "w", 0x4F: "s"}[code]
        elif code == 0x5C:
            self.inverse = False
        elif code == 0x5D:
            self.inverse = True

    def _control(self, b: int) -> None:
        if b == 0x08:  # BS
            if self.col > 0:
                self.col -= 1
            elif self.row > 1:
                self.row, self.col = self.row - 1, COLUMNS - 1
        elif b == 0x09:  # HT
            self._advance(1)
        elif b == 0x0A:  # LF
            self.row = 1 if self.row >= ROWS - 1 else self.row + 1
        elif b == 0x0B:  # VT
            self.row = ROWS - 1 if self.row <= 1 else self.row - 1
        elif b == 0x0C:  # FF: clear the page
            for row in self.cells[1:]:
                for i in range(COLUMNS):
                    row[i] = Cell()
            self.row, self.col = 1, 0
            self._reset_attributes()
        elif b == 0x0D:  # CR
            self.col = 0
        elif b == 0x0E:  # SO: mosaic
            self.graphic = True
        elif b == 0x0F:  # SI: text
            self.graphic = False
        elif b == 0x11:  # CON
            self.cursor = True
        elif b == 0x14:  # COFF
            self.cursor = False
        elif b == 0x18:  # CAN: clear to the end of the row
            for i in range(self.col, COLUMNS):
                self.cells[self.row][i] = Cell()
        elif b == 0x1E:  # RS: home
            self.row, self.col = 1, 0
            self._reset_attributes()

    def _char(self, b: int) -> str:
        if self.graphic and (b < 0x40 or b >= 0x60):
            return mosaic(b)
        return G0.get(b, chr(b))

    def _put(self, char: str) -> None:
        width = 2 if self.big in ("w", "s") else 1
        cell = Cell(char, self.fg, self.bg)
        cell.big, cell.inverse, cell.blink = self.big, self.inverse, self.blink
        self.cells[self.row][self.col] = cell
        if width == 2 and self.col + 1 < COLUMNS:
            # The right half of a wide character: no character of its own, so that the
            # text of a wide title reads as it is written ("DOMOTIQUE", not "D O M…")
            self.cells[self.row][self.col + 1] = Cell("", self.fg, self.bg)
        if self.big in ("h", "s") and self.row > 1:
            self.cells[self.row - 1][self.col] = Cell(" ", self.fg, self.bg)
        self.last = char
        self._advance(width)

    def _advance(self, n: int) -> None:
        self.col += n
        if self.col >= COLUMNS:
            self.col = 0
            if self.row == 0:
                return  # the status line does not wrap onto the page
            self.row = 1 if self.row >= ROWS - 1 else self.row + 1

    # --- What the person sees and types ---------------------------------------------

    @staticmethod
    def key(action: str) -> bytes | None:
        """The codes the Minitel sends for a scenario action, None if it has none."""
        if action in FUNCTION_KEYS:
            return bytes([0x13, FUNCTION_KEYS[action]])
        if action in CHAR_KEYS:
            return bytes([CHAR_KEYS[action]])
        return None

    @staticmethod
    def typed(text: str) -> bytes:
        """Text typed on the keyboard: its accents as SS2 sequences, on 7 bits."""
        out = bytearray()
        for char in text:
            for code, letters in ACCENTS.items():
                base = next((b for b, accented in letters.items() if accented == char), None)
                if base is not None:
                    out += bytes([0x19, code, ord(base)])
                    break
            else:
                out.append(ord(char) & 0x7F if ord(char) < 0x80 else 0x3F)
        return bytes(out)

    def lines(self) -> list[str]:
        """Rows 1 to 24 as text, without their trailing spaces."""
        return ["".join(c.char for c in row).rstrip() for row in self.cells[1:]]

    def text(self) -> str | None:
        shown = [line for line in self.lines() if line]
        if not shown:
            return "blank"
        return " / ".join(" ".join(line.split()) for line in shown)[:160]

    def frame(self) -> dict[str, Any]:
        """The screen for the web page, row by row: the characters, then one character
        per cell for its colours (0 black to 7 white), its size (. normal, h double
        height, w double width, s both) and its polarity (1 inverse)."""
        rows = self.cells
        return {
            "format": "videotex",
            "columns": COLUMNS,
            "chars": ["".join(c.char or " " for c in row) for row in rows],
            "lines": self.lines(),  # the page as text (rows 1 to 24), for screen readers
            "fg": ["".join(str(c.fg) for c in row) for row in rows],
            "bg": ["".join(str(c.bg) for c in row) for row in rows],
            "size": ["".join(c.big or "." for c in row) for row in rows],
            "inverse": ["".join("1" if c.inverse else "0" for c in row) for row in rows],
            "cursor": [self.row, self.col] if self.cursor else None,
        }

    def state(self) -> dict[str, Any]:
        return {"uart": self.uart}

    def screen(self) -> str:
        """The whole page as text, 24 rows of 40 columns (display-<id>.txt)."""
        return "\n".join("".join(c.char for c in row) for row in self.cells[1:]) + "\n"
