"""domiot.yaml as text: written the way a person writes it, or changed in place.

The studio's plan changes a project's data; its author also wrote comments, blank lines
and an order of their own in domiot.yaml. ``patch`` changes only the lines of what
changed. ``to_yaml`` writes the whole file, for a new project or when the file uses YAML
that cannot be changed in place (anchors, merge keys).
"""

from __future__ import annotations

import difflib
import json
import re
from typing import Any

import yaml

from . import yaml12

TOP_KEYS = ("format", "name", "board", "firmware", "buses", "parts", "power", "wifi", "services")
_PLAIN = re.compile(r"^[A-Za-z0-9_.+-][A-Za-z0-9_ .:/+%-]*$")  # and read back the same
_SPECIAL = {"true", "false", "null", "yes", "no", "on", "off", "~", ""}
PART_FIRST = ("id", "type", "bus", "pin", "pins", "through")


def _scalar(key: str | None, value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, int):
        return f"0x{value:02x}" if key == "address" else str(value)
    if isinstance(value, float):
        return repr(value)
    text = str(value)
    if _PLAIN.match(text) and text.lower() not in _SPECIAL and not text[-1] in ": ":
        try:
            if yaml12.load(text) == text:
                return text
        except yaml.YAMLError:
            pass
    return json.dumps(text, ensure_ascii=False)


def _flow(value: Any, key: str | None = None) -> str:
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k}: {_flow(v, k)}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_flow(v) for v in value) + "]"
    return _scalar(key, value)


def _small(value: Any) -> bool:
    """A value written on one line: a mapping or list of scalars."""
    if isinstance(value, dict):
        return all(not isinstance(v, (dict, list)) for v in value.values())
    if isinstance(value, list):
        return all(not isinstance(v, (dict, list)) for v in value)
    return True


def _block(value: Any, indent: int) -> list[str]:
    pad = " " * indent
    lines = []
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, (dict, list)) and v and not _small(v):
                lines.append(f"{pad}{k}:")
                lines += _block(v, indent + 2)
            else:
                lines.append(f"{pad}{k}: {_flow(v, k)}")
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict) and item and (not _small(item) or len(item) > 3):
                inner = _block(item, indent + 2)
                inner[0] = f"{pad}- " + inner[0].lstrip()
                lines += inner
            else:
                lines.append(f"{pad}- {_flow(item)}")
    return lines


def to_yaml(project: dict, header: str = "") -> str:
    """domiot.yaml from the editor's project: the usual key order, a part per block,
    small mappings (pins, buses, power links) on one line."""
    lines = [header.rstrip("\n")] if header.strip() else []
    for key in _ordered(list(project), TOP_KEYS):
        lines += _top(key, project[key])
    return "\n".join(lines) + "\n"


def _top(key: str, value: Any) -> list[str]:
    """One key of the file, with a part per block."""
    if not isinstance(value, (dict, list)) or not value:
        return [f"{key}: {_flow(value, key)}"]
    if key == "parts" and isinstance(value, list):
        return ["parts:", *(line for part in value for line in _item_lines(part))]
    return [f"{key}:", *_block(value, 2)]


def _item_lines(item: Any, indent: int = 2) -> list[str]:
    """One item of a list: a part always as a block, what a person writes first on top."""
    if not isinstance(item, dict) or "id" not in item:
        return _block([item], indent)
    item = {k: item[k] for k in _ordered(list(item), PART_FIRST)}
    inner = _block(item, indent + 2)
    return [" " * indent + "- " + inner[0].lstrip(), *inner[1:]]


def header_of(text: str) -> str:
    """The comment lines a domiot.yaml starts with, kept when the editor saves it."""
    kept = []
    for line in text.splitlines():
        if not line.startswith("#"):
            break
        kept.append(line)
    return "\n".join(kept) + "\n" if kept else ""


# --- Changing a file in place -----------------------------------------------------------


class _Rewrite(Exception):
    """This value cannot be changed in place: write it anew."""


def plain(value: Any) -> Any:
    """yaml12's mappings and lists as JSON's."""
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value


def patch(text: str, project: dict, header: str = "") -> str:
    """``text``, a domiot.yaml, changed to say ``project``: what did not change keeps its
    lines, with its comments. The result is read back; when it does not say exactly
    ``project``, the whole file is written by ``to_yaml``."""
    if text and not text.endswith("\n"):
        text += "\n"
    try:
        old = plain(yaml12.load(text))
        root = yaml.compose(text, Loader=yaml12.Loader)
        if not isinstance(old, dict) or not isinstance(root, yaml.MappingNode):
            raise _Rewrite
        out = _Patcher(text).run(root, old, project)
        if header != header_of(text):
            out = header + out[len(header_of(out)) :]
        if plain(yaml12.load(out)) == project:
            return out
    except (yaml.YAMLError, ValueError, KeyError, _Rewrite):
        pass
    return to_yaml(project, header)


def _kind(item: Any) -> Any:
    """A part's type; None for the other lists' items."""
    return item.get("type") if isinstance(item, dict) else None


def _ordered(keys: list[str], first: tuple[str, ...]) -> list[str]:
    return [k for k in first if k in keys] + [k for k in keys if k not in first]


def _in_place(node: yaml.Node, old: Any, new: Any) -> bool:
    """Both are the same kind of collection, written on several lines."""
    if not isinstance(node, yaml.CollectionNode) or node.flow_style or not old or not new:
        return False
    kind = dict if isinstance(node, yaml.MappingNode) else list
    return isinstance(old, kind) and isinstance(new, kind)


class _Patcher:
    """The edits (start, end, new text) that turn one text into another."""

    def __init__(self, text: str):
        self.text = text
        self.lines = [f"{line}\n" for line in text.split("\n")[:-1]]
        self.starts = [0]
        for line in self.lines:
            self.starts.append(self.starts[-1] + len(line))
        self.edits: list[tuple[int, int, str]] = []

    def run(self, root: yaml.MappingNode, old: dict, new: dict) -> str:
        self._mapping(root, old, new, TOP_KEYS)
        out, at = [], 0
        for start, end, text in sorted(self.edits, key=lambda e: e[:2]):
            if start < at:
                raise _Rewrite
            out += [self.text[at:start], text]
            at = end
        return "".join(out) + self.text[at:]

    # Where things are

    def _end(self, node: yaml.Node) -> int:
        """Where a value ends: a block collection's own mark is past the comments and
        blank lines that follow it."""
        if isinstance(node, (yaml.MappingNode, yaml.SequenceNode)) and not node.flow_style:
            if not node.value:
                raise _Rewrite
            last = node.value[-1]
            return self._end(last[1] if isinstance(last, tuple) else last)
        start, end = node.start_mark.index, node.end_mark.index
        return start + len(self.text[start:end].rstrip())

    def _line(self, index: int) -> int:
        return self.text.count("\n", 0, index)

    def _after(self, node: yaml.Node) -> int:
        """The start of the line after a value."""
        return self.starts[self._line(max(self._end(node) - 1, 0)) + 1]

    def _own_line(self, mark: yaml.Mark, dash: bool = False) -> bool:
        """Only spaces before it on its line (and a list item's dash)."""
        before = self.text[self.starts[mark.line] : mark.index]
        return before.replace("-", "", 1).isspace() if dash else not before.strip()

    def _above(self, mark: yaml.Mark) -> int:
        """The first line of an entry, with the comment written just above it."""
        first, line = mark.line, self.lines[mark.line]
        comment = " " * (len(line) - len(line.lstrip())) + "#"
        top = len(header_of(self.text).splitlines())
        while first > top and self.lines[first - 1].startswith(comment):
            first -= 1
        return first

    def _remove(self, mark: yaml.Mark, node: yaml.Node, first_item: bool = False) -> None:
        """An entry's lines, and its comment."""
        first, end = self._above(mark), self._after(node)
        if first and not self.lines[first - 1].strip() and self.text[end : end + 1] in ("", "\n"):
            first -= 1  # not two blank lines where it was
        elif first_item and self.text[end : end + 1] == "\n":
            end += 1
        self.edits.append((self.starts[first], end, ""))

    # The changes

    def _value(self, key: str, node: yaml.Node, key_node: yaml.Node, old: Any, new: Any) -> None:
        """One key's value."""
        saved = len(self.edits)
        if _in_place(node, old, new):
            try:
                if isinstance(node, yaml.MappingNode):
                    self._mapping(node, old, new)
                elif isinstance(node, yaml.SequenceNode):
                    self._sequence(node, old, new)
                return
            except _Rewrite:
                del self.edits[saved:]
        pad = key_node.start_mark.column
        lines = _block({key: new}, pad) if pad else _top(key, new)
        if len(lines) == 1 and self._end(node) > node.start_mark.index:
            self.edits.append((node.start_mark.index, self._end(node), _flow(new, key)))
            return
        self.edits.append((key_node.start_mark.index, max(self._end(node), key_node.end_mark.index + 1),
                           "\n".join(lines).lstrip()))  # fmt: skip

    def _mapping(
        self, node: yaml.MappingNode, old: dict, new: dict, first: tuple[str, ...] = ()
    ) -> None:
        nodes = {k.value: (k, v) for k, v in node.value}
        if set(nodes) != set(old):  # a merge key, or a key that is not text
            raise _Rewrite
        kept = [k for k in nodes if k in new]
        if not kept:
            raise _Rewrite
        for key, (key_node, value) in nodes.items():
            if key not in new:
                if not self._own_line(key_node.start_mark):
                    raise _Rewrite  # the first key of a list's item, after its dash
                self._remove(key_node.start_mark, value)
            elif old[key] != new[key] or type(old[key]) is not type(new[key]):
                self._value(key, value, key_node, old[key], new[key])
        pad = node.start_mark.column
        order = _ordered(list(new), first)
        for i, key in enumerate(order):
            if key in nodes:
                continue
            # After the nearest key that comes before it; the first one stays the first
            before = next((k for k in reversed(order[:i]) if k in kept), kept[0])
            lines = _block({key: new[key]}, pad) if pad else _top(key, new[key])
            at = self._after(nodes[before][1])
            self.edits.append((at, at, "\n".join(lines) + "\n"))

    def _sequence(self, node: yaml.SequenceNode, old: list, new: list) -> None:
        def name(item: Any) -> str:
            own = item.get("id") if isinstance(item, dict) else None
            return str(own) if own else json.dumps(item, sort_keys=True, ensure_ascii=False)

        items = node.value
        if not all(self._own_line(i.start_mark, dash=True) for i in items):
            raise _Rewrite
        # The dash's column: a list may sit under its key or be indented
        pad = self.text[self.starts[items[0].start_mark.line] :].index("-")
        spaced = len(items) > 1 and not self.lines[self._above(items[1].start_mark) - 1].strip()
        names, after = [name(i) for i in old], [name(i) for i in new]
        for n, item in enumerate(old):  # a part given another name, the rest the same
            if isinstance(item, dict) and "id" in item and names[n] not in after:
                for m, other in enumerate(new):
                    if after[m] not in names and {**item, "id": 0} == {**other, "id": 0}:
                        names[n] = after[m]
                        break
        match = difflib.SequenceMatcher(None, names, after, autojunk=False)
        for what, a, b, c, d in match.get_opcodes():
            pairs = list(zip(old[a:b], new[c:d], strict=False))
            # As many on both sides: the same ones, changed (a part given another name)
            if what == "equal" or (b - a == d - c and all(_kind(o) == _kind(n) for o, n in pairs)):
                for item, was, now in zip(items[a:b], *zip(*pairs, strict=True), strict=True):
                    if was != now:
                        self._item(item, was, now, pad)
                continue
            for item in items[a:b]:
                self._remove(item.start_mark, item, item is items[0])
            if c == d:
                continue
            text = "\n".join(line for i in new[c:d] for line in _item_lines(i, pad)) + "\n"
            if a:
                at = self._after(items[a - 1])
                text = "\n" + text if spaced else text
            else:
                at = self.edits[-(b - a)][0] if b else self.starts[self._above(items[0].start_mark)]
                text = text + "\n" if spaced else text
            self.edits.append((at, at, text))

    def _item(self, node: yaml.Node, old: Any, new: Any, pad: int) -> None:
        saved = len(self.edits)
        if _in_place(node, old, new):
            try:
                if isinstance(node, yaml.MappingNode):
                    first = PART_FIRST if "id" in new else ()
                    self._mapping(node, old, new, first)
                elif isinstance(node, yaml.SequenceNode):
                    self._sequence(node, old, new)
                return
            except _Rewrite:
                del self.edits[saved:]
        flow = isinstance(node, yaml.CollectionNode) and node.flow_style and new
        text = _flow(new) if flow else "\n".join(_item_lines(new, pad)).lstrip()[2:]
        self.edits.append((node.start_mark.index, self._end(node), text))
