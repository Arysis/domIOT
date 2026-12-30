"""The studio in English: every text of the page, of its scripts and of the catalogue has
its translation, with the same blanks to fill."""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser

import pytest

from domiot import editor

UI = editor.UI_FOLDER
FRENCH = re.compile(r"[éèêàçùœÉÀ«]| (?:le|la|les|des|un|une|ne|est|pas) ")
# Names, examples to type and marks: the same in both languages
SAME = {"domIOT", "Arduino Uno", "Arduino Nano", "Arduino Mega 2560", "Raspberry Pi Pico", "ESP32-C3", "ESP32-S3", "ESP32-C3 (Wi-Fi)", "Ctrl+S", "Ctrl+Z", "Ctrl+Y", "Ctrl+D", "R", "←", "↑", "↓", "→", "Code", "Plan", "Home Assistant",
        "system.yaml", "src/main.cpp", "⏸ Pause", "garage", "–", "0", ")"}  # fmt: skip


def _english() -> dict[str, str]:
    text = (UI / "lang.js").read_text(encoding="utf-8")
    lines = re.findall(r'^  (".*?(?<!\\)"): (".*"),$', text, re.MULTILINE)
    return {json.loads(k): json.loads(v) for k, v in lines}


def _template(text: str, at: int) -> tuple[str, int]:
    """The key of the template that starts at text[at], and where it ends."""
    key, blanks = "", 0
    while text[at] != "`":
        if text[at] == "\\":
            key += {"n": "\n"}.get(text[at + 1], text[at + 1])
            at += 2
        elif text.startswith("${", at):
            key += f"{{{blanks}}}"
            blanks, depth, at = blanks + 1, 1, at + 2
            while depth:
                if text[at] == "`":
                    at = _template(text, at + 1)[1]
                depth += {"{": 1, "}": -1}.get(text[at], 0)
                at += 1
        else:
            key += text[at]
            at += 1
    return key, at


def _script_texts(name: str) -> set[str]:
    text = (UI / name).read_text(encoding="utf-8")
    plain = {json.loads(t) for t in re.findall(r'\bT\(("(?:[^"\\]|\\.)*")\)', text)}
    return plain | {_template(text, m.end())[0] for m in re.finditer(r"\bT`", text)}


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.texts: set[str] = set()
        self.quiet = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.quiet = tag in ("script", "title")
        self.texts |= {v for k, v in attrs if k in ("title", "aria-label", "placeholder") and v}

    def handle_endtag(self, tag: str) -> None:
        self.quiet = False

    def handle_data(self, data: str) -> None:
        if data.strip() and not self.quiet:
            self.texts.add(data.strip())


def test_every_text_of_the_page_has_its_english() -> None:
    page = _Page()
    for name in ("edit.html", "index.html"):
        page.feed((UI / name).read_text(encoding="utf-8"))
    used = page.texts - SAME
    for name in (
        "app.js",
        "account.js",
        "edit.js",
        "code.js",
        "breadboard.js",
        "cables.js",
        "flash.js",
        "send.js",
    ):
        used |= _script_texts(name)
    english = _english()
    assert used - set(english) == set()
    assert set(english) - used == set(), "no longer used"
    for french, text in english.items():
        blanks = re.compile(r"\{\d\}")
        assert sorted(blanks.findall(french)) == sorted(blanks.findall(text)), french
        assert not FRENCH.search(text), text


@pytest.mark.parametrize("lang", ["fr", "en"])
def test_the_catalogue_has_the_words_of_the_language(lang: str) -> None:
    data = editor.catalogue_data(lang)
    french = editor.catalogue_data("fr")["words"]
    for part, spec in data["parts"].items():
        guide = spec["guide"]
        assert guide["use"] and guide["wiring"], part
        if lang == "en":
            assert not FRENCH.search(guide["use"] + guide["wiring"]), part
    words = data["words"]
    for group in ("groups", "parts", "params", "values", "actions", "world", "quantities"):
        assert set(words[group]) == set(french[group]), group
    if lang == "en":  # the numbers are the same: ranges, factors
        for group in ("world", "quantities"):
            assert {k: v[1:] for k, v in words[group].items()} == {
                k: v[1:] for k, v in french[group].items()
            }
        for part, spec in words["parts"].items():
            assert spec["group"] == french["parts"][part]["group"]
            assert not FRENCH.search(spec["name"] + spec["text"]), part


def test_the_scripts_of_a_page_do_not_name_a_thing_twice() -> None:
    """They share one scope: a second `const` of a name stops its whole script."""
    for page in ("edit.html", "index.html"):
        scripts = re.findall(r'src="/([\w-]+\.js)"', (UI / page).read_text(encoding="utf-8"))
        names = [
            name
            for script in scripts
            if script != "codemirror.js"
            for name in re.findall(
                r"^(?:let|const|(?:async )?function) (\w+)",
                (UI / script).read_text(encoding="utf-8"),
                re.MULTILINE,
            )
        ]
        assert len(names) > 50
        assert sorted(names) == sorted(set(names))
