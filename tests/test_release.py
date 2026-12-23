"""What a release needs (M6): one version, a changelog entry, the example in the wheel."""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

import pytest

from domiot import __version__, examples
from domiot.cli import main

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests" / "e2e"))


def test_one_version_and_its_changelog() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["version"] == __version__
    assert f"## [{__version__}]" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")


def test_the_quick_start_installs_this_version() -> None:
    import quick_start

    steps = quick_start.commands((ROOT / "README.md").read_text(encoding="utf-8"))
    assert steps[0].startswith("python -m pip install ")
    wheel = re.search(r"download/v([^/]+)/domiot-([^-]+)-py3-none-any\.whl", steps[0])
    assert wheel is not None and wheel[1] == wheel[2] == __version__
    assert steps[1:] == [
        "domiot emulator install",
        "domiot example boite-aux-lettres",
        "domiot run boite-aux-lettres",
    ]


def test_domiot_example_copies_the_mailbox(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["example"]) == 0
    assert capsys.readouterr().out.split() == [
        "assistant-vocal",
        "atelier",
        "badge",
        "boite-aux-lettres",
        "boite-aux-lettres-esphome",
        "maison",
        "minitel",
        "salon",
        "serre-connectee",
        "station-meteo",
        "telecommande",
        "veilleuse",
        "veilleuse-idf",
    ]
    dest = tmp_path / "mine"
    (ROOT / "examples" / "boite-aux-lettres" / ".domiot").mkdir(exist_ok=True)
    assert main(["example", "boite-aux-lettres", str(dest)]) == 0
    assert (dest / "domiot.yaml").is_file() and (dest / "firmware" / "src" / "main.cpp").is_file()
    assert not (dest / ".domiot").exists()
    assert main(["check", str(dest)]) == 0
    assert main(["example", "boite-aux-lettres", str(dest)]) == 1
    assert main(["example", "nothing"]) == 1
    assert "examples: assistant-vocal, atelier, badge, boite-aux-lettres" in capsys.readouterr().err
    assert examples.folder() == ROOT / "examples"


def test_the_licenses() -> None:
    """ADR 0021: domIOT under the AGPL, the examples under Apache-2.0, and a link to the
    source code in each page (AGPL, section 13)."""
    root = Path(__file__).resolve().parents[1]
    assert "GNU AFFERO GENERAL PUBLIC LICENSE" in (root / "LICENSE").read_text("utf-8")
    assert "Apache License" in (root / "examples" / "LICENSE").read_text("utf-8")
    for page in ("index.html", "edit.html"):
        text = (root / "src" / "domiot" / "data" / "ui" / page).read_text("utf-8")
        assert 'href="https://github.com/Arysis/domIOT"' in text
