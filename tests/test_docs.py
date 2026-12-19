"""The project of the French guide (docs/fr/creer-un-projet.md) passes the strict check."""

import re
from pathlib import Path

from domiot.project import check_project

GUIDE = Path(__file__).resolve().parents[1] / "docs" / "fr" / "creer-un-projet.md"


def _checked_blocks() -> list[str]:
    text = GUIDE.read_text(encoding="utf-8")
    return re.findall(r"<!-- [^>]*tests/test_docs\.py -->\n```yaml\n(.*?)```", text, re.DOTALL)


def test_the_guides_living_room_sensor_passes_the_strict_check(tmp_path: Path) -> None:
    project, scenario = _checked_blocks()
    (tmp_path / "domiot.yaml").write_text(project, encoding="utf-8")
    (tmp_path / "scenarios").mkdir()
    (tmp_path / "scenarios" / "semaine.yaml").write_text(scenario, encoding="utf-8")
    (tmp_path / "home-assistant").mkdir()
    (tmp_path / "home-assistant" / "configuration.yaml").write_text(
        "default_config:\n", encoding="utf-8"
    )
    (tmp_path / "capteur-salon.yaml").write_text(
        "esphome:\n  name: capteur-salon\napi:\n  outgoing_connection:\n    host: 192.168.4.2\n",
        encoding="utf-8",
    )
    result = check_project(tmp_path)
    assert not result.issues, [str(i) for i in result.issues]
    assert list(result.scenarios) == ["semaine"]
