"""A YAML loader with YAML 1.2 core schema rules and line numbers.

PyYAML implements YAML 1.1, where ``at: 10:12`` is the number 612 (base 60),
``2027-01-11`` becomes a date object and ``on``/``off``/``yes``/``no`` become
booleans. This loader keeps only the YAML 1.2 core schema: ``true``/``false``,
``null``, decimal, ``0o`` octal and ``0x`` hexadecimal integers and plain floats.
Everything else stays a string. Duplicate keys are an error, as the YAML spec
says (PyYAML silently keeps the last one).

Mappings and sequences come back as :class:`Map` and :class:`Seq`, which are a
plain ``dict`` and ``list`` that also remember the line of each entry, so that
error messages can point at the right line.
"""

from __future__ import annotations

import re
from typing import Any

import yaml
from yaml.constructor import ConstructorError

_REMOVED = {
    "tag:yaml.org,2002:bool",
    "tag:yaml.org,2002:int",
    "tag:yaml.org,2002:float",
    "tag:yaml.org,2002:timestamp",
    "tag:yaml.org,2002:null",
}


class Map(dict):
    """A dict that remembers the 1-based line of each key."""

    lines: dict[Any, int]
    line: int


class Seq(list):
    """A list that remembers the 1-based line of each item."""

    lines: list[int]
    line: int


class Loader(yaml.SafeLoader):
    """SafeLoader restricted to the YAML 1.2 core schema, with line numbers."""


Loader.yaml_implicit_resolvers = {
    first: [(tag, regexp) for tag, regexp in resolvers if tag not in _REMOVED]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
Loader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)
Loader.add_implicit_resolver(
    "tag:yaml.org,2002:null", re.compile(r"^(?:~|null|Null|NULL|)$"), ["~", "n", "N", ""]
)
Loader.add_implicit_resolver(
    "tag:yaml.org,2002:int",
    re.compile(r"^(?:[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+)$"),
    list("-+0123456789"),
)
Loader.add_implicit_resolver(
    "tag:yaml.org,2002:float",
    re.compile(
        r"^(?:[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?"
        r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$"
    ),
    list("-+.0123456789"),
)


def _construct_int(loader: Loader, node: yaml.ScalarNode) -> int:
    text = loader.construct_scalar(node)
    # Base 0 reads the 0o and 0x prefixes; plain decimals keep base 10, because
    # base 0 refuses leading zeros and YAML 1.2 reads 010 as ten.
    return int(text, 0) if text.startswith(("0o", "0x")) else int(text, 10)


def _construct_map(loader: Loader, node: yaml.MappingNode) -> Map:
    result = Map()
    result.lines = {}
    result.line = node.start_mark.line + 1
    loader.flatten_mapping(node)
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        if key in result.lines:
            raise ConstructorError(
                None,
                None,
                f"duplicate key {key!r} (first on line {result.lines[key]})",
                key_node.start_mark,
            )
        result[key] = loader.construct_object(value_node, deep=True)
        result.lines[key] = key_node.start_mark.line + 1
    return result


def _construct_seq(loader: Loader, node: yaml.SequenceNode) -> Seq:
    result = Seq(loader.construct_object(child, deep=True) for child in node.value)
    result.lines = [child.start_mark.line + 1 for child in node.value]
    result.line = node.start_mark.line + 1
    return result


Loader.add_constructor("tag:yaml.org,2002:int", _construct_int)
Loader.add_constructor("tag:yaml.org,2002:map", _construct_map)
Loader.add_constructor("tag:yaml.org,2002:seq", _construct_seq)


def load(text: str) -> Any:
    """Parse one YAML document with the YAML 1.2 core schema."""
    return yaml.load(text, Loader=Loader)  # Loader derives from SafeLoader


def line_of(data: Any, path: list) -> int | None:
    """Line of the deepest entry of ``path`` that is known, or None."""
    line = getattr(data, "line", None)
    node = data
    for key in path:
        if isinstance(node, Map) and key in node:
            line = node.lines.get(key, line)
            node = node[key]
        elif isinstance(node, Seq) and isinstance(key, int) and 0 <= key < len(node):
            line = node.lines[key]
            node = node[key]
        else:
            break
    return line
