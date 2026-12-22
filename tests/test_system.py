"""Several devices on one clock (M17): system.yaml, the conductor and the checks
on another device's actions."""

from __future__ import annotations

import io
import json
import shutil
import threading
from pathlib import Path

import pytest

from domiot import scenario as grammar
from domiot import services, system
from domiot.run import Options, run

ROOT = Path(__file__).resolve().parent.parent
FAKE_QEMU = ROOT / "tests" / "fake_qemu.py"
MAISON = ROOT / "examples" / "maison"
BOITE = ROOT / "examples" / "boite-aux-lettres"


@pytest.fixture(autouse=True)
def _no_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(services, "docker", lambda: None)


def test_the_example_system_loads() -> None:
    data, devices, errors = system.load(MAISON)
    assert errors == []
    assert data["name"] == "maison"
    assert [d.name for d in devices] == ["detecteur", "eclairage"]
    assert system.common_scenario(devices, None) == ("soiree", [])


def test_a_check_on_another_devices_action() -> None:
    check = grammar.parse_check("output of couloir within 5s after detecteur/pir.motion")
    assert isinstance(check, grammar.EventCheck)
    assert (check.after_part, check.after_action) == ("detecteur/pir", "motion")


def test_the_system_checks_the_other_devices_refs(tmp_path: Path) -> None:
    folder = tmp_path / "maison"
    shutil.copytree(MAISON, folder)
    scenario = folder / "eclairage" / "scenarios" / "soiree.yaml"
    text = scenario.read_text(encoding="utf-8")
    scenario.write_text(text.replace("detecteur/pir.motion", "detecteur/porte.open"), "utf-8")
    _, _, errors = system.load(folder)
    assert errors == ["eclairage: scenario soiree: detecteur has no 'porte'"]
    scenario.write_text(text.replace("detecteur/pir.motion", "garage/pir.motion"), "utf-8")
    assert system.load(folder)[2] == ["eclairage: scenario soiree: no device 'garage'"]


def test_the_devices_share_a_start(tmp_path: Path) -> None:
    folder = tmp_path / "maison"
    shutil.copytree(MAISON, folder)
    scenario = folder / "eclairage" / "scenarios" / "soiree.yaml"
    scenario.write_text(scenario.read_text("utf-8").replace("20:00:00", "21:00:00"), "utf-8")
    _, devices, errors = system.load(folder)
    assert errors == []
    _, errors = system.common_scenario(devices, None)
    assert errors == ["eclairage: scenario soiree: the same start as detecteur's"]


class _Player:
    """Stands in for run._Player: where it wants to go, and the conductor's calls."""

    def __init__(self, wants: int, awake: bool = False):
        self.wants, self.kicked, self.chip = wants, False, "awake" if awake else "sleep"
        self.applied: list = []
        self.others: list = []
        self.conductor = None


def test_the_conductor_waits_for_every_device() -> None:
    conductor = system.Conductor(None, None, 100 * system.SLICE_NS)
    a, b = _Player(5 * system.SLICE_NS), _Player(3 * system.SLICE_NS)
    conductor.add(a, "a")
    conductor.add(b, "b")
    conductor.start()
    assert conductor.limit == system.SLICE_NS
    waiting = threading.Thread(target=conductor.reached, args=(a, conductor.limit))
    waiting.start()
    waiting.join(0.3)
    assert waiting.is_alive()  # a waits for b
    conductor.reached(b, conductor.limit)
    waiting.join(2)
    assert not waiting.is_alive()
    assert conductor.limit == 3 * system.SLICE_NS  # where the first one wants to stop
    b.chip, b.wants = "awake", 9 * system.SLICE_NS  # awake: one slice at a time
    conductor.done(a)
    conductor.reached(b, conductor.limit)
    assert conductor.limit == 4 * system.SLICE_NS


def test_two_devices_on_one_clock(tmp_path: Path) -> None:
    folder = tmp_path / "maison"
    folder.mkdir()
    for name in ("gauche", "droite"):
        shutil.copytree(BOITE, folder / name, ignore=shutil.ignore_patterns("firmware"))
        (folder / name / "firmware").mkdir()
        project = folder / name / "domiot.yaml"
        text = project.read_text("utf-8").replace("name: boite-aux-lettres", f"name: {name}")
        project.write_text(text, "utf-8")
    (folder / "system.yaml").write_text("format: 1\nname: maison\ndevices: [gauche, droite]\n")
    flash = tmp_path / "flash.bin"
    flash.write_bytes(b"\xff" * 4 * 1024 * 1024)
    out = io.StringIO()
    code = run(
        Options(project=folder, days=1, qemu=str(FAKE_QEMU), flash=flash, out=tmp_path / "log"),
        out=out,
    )
    text = out.getvalue()
    assert code == 0, text
    assert "System maison: 2 devices, all their checks passed." in text
    for name in ("gauche", "droite"):
        assert f"[{name}] " in text
        lines = (tmp_path / "log" / name / "events.jsonl").read_text("utf-8").splitlines()
        events = [json.loads(line) for line in lines]
        assert events[-1]["kind"] == "end"
        wakes = [e["time"] for e in events if e["kind"] == "firmware" and "wake=" in e["line"]]
        assert wakes[:3] == ["day 1 00:00:02.000", "day 1 06:00:02.000", "day 1 10:12:02.000"]


def test_a_system_takes_no_api(tmp_path: Path) -> None:
    assert run(Options(project=MAISON, api=True)) == 1
