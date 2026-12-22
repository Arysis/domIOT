"""Remote control receivers on the RMT (M17): an infrared receiver (``ir_receiver``,
a TSOP38238: its output idles high and pulls low for a mark) or a 433 MHz receiver
module (``rf_receiver``: high for a mark). The scenario's ``receive_<name>`` plays
the code ``name`` of the part's ``codes`` on its pin; the emulator's RMT records it
(DomIOT-qemu's ``rmt_in``)."""

from __future__ import annotations

from .remote import parse_code

RECEIVE = "receive_"


def pulses(part: dict, action: str) -> list[int] | None:
    """The line's pulses (ns; positive high) for an action; None when it is not one of
    the part's."""
    if not action.startswith(RECEIVE):
        return None
    code = (part.get("codes") or {}).get(action.removeprefix(RECEIVE))
    if code is None:
        return None
    marks = parse_code(str(part.get("type")), code)
    return [-p for p in marks] if part.get("type") == "ir_receiver" else marks
