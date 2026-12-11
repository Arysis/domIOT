from pathlib import Path

import pytest

from domiot import esphome
from domiot.project import check_project
from domiot.runchecks import evaluate

EXAMPLE = Path(__file__).parent.parent / "examples" / "boite-aux-lettres-esphome"
S = 1_000_000_000


def test_the_example_dials_the_run_home_assistant() -> None:
    config = esphome.read(EXAMPLE / "boite-aux-lettres.yaml")
    assert config.name == "boite-aux-lettres"
    assert config.friendly_name == "Boîte aux lettres"
    assert config.encryption_key.endswith("=")
    assert (config.outgoing_host, config.outgoing_port) == ("192.168.4.2", 6054)
    assert config.deep_sleep
    assert esphome.problems(config, "192.168.4.2") == []
    assert config.factory_bin.name == "firmware.factory.bin"
    assert {p.parent.name for p in config.factory_bins} == {"build", "boite-aux-lettres"}


def test_the_example_project_is_valid() -> None:
    result = check_project(EXAMPLE)
    assert result.ok, [str(i) for i in result.errors]
    assert not result.warnings, [str(i) for i in result.warnings]


def test_secrets_and_substitutions(tmp_path: Path) -> None:
    (tmp_path / "secrets.yaml").write_text("cle: abc=\n", encoding="utf-8")
    (tmp_path / "d.yaml").write_text(
        "substitutions:\n  nom: salon\n"
        "esphome:\n  name: capteur-${nom}\n"
        "api:\n  encryption:\n    key: !secret cle\n"
        "sensor:\n  - platform: template\n    lambda: !lambda return 1;\n",
        encoding="utf-8",
    )
    config = esphome.read(tmp_path / "d.yaml")
    assert config.name == "capteur-salon"
    assert config.encryption_key == "abc="
    assert config.outgoing_host is None
    (problem,) = esphome.problems(config, "192.168.4.2")
    assert "outgoing_connection" in problem and "192.168.4.2" in problem


def test_a_missing_secret_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "d.yaml").write_text(
        "esphome:\n  name: x\nwifi:\n  password: !secret mdp\n", encoding="utf-8"
    )
    with pytest.raises(esphome.EsphomeError, match="mdp"):
        esphome.read(tmp_path / "d.yaml")


def test_problems(tmp_path: Path) -> None:
    path = tmp_path / "d.yaml"
    path.write_text("esphome:\n  name: x\n", encoding="utf-8")
    assert "no api" in esphome.problems(esphome.read(path), "192.168.4.2")[0]
    path.write_text(
        "esphome:\n  name: x\napi:\n  outgoing_connection:\n    host: 10.0.0.5\n",
        encoding="utf-8",
    )
    assert "10.0.0.5" in esphome.problems(esphome.read(path), "192.168.4.2")[0]


def test_the_project_check_warns_about_a_device_that_cannot_dial(tmp_path: Path) -> None:
    (tmp_path / "ha").mkdir()
    (tmp_path / "ha" / "configuration.yaml").write_text("default_config:\n", encoding="utf-8")
    (tmp_path / "d.yaml").write_text("esphome:\n  name: x\napi:\n", encoding="utf-8")
    (tmp_path / "domiot.yaml").write_text(
        "format: 1\nname: p\nboard: esp32-c3-devkitm-1\nfirmware:\n  esphome: d.yaml\n"
        "services:\n  mosquitto: {}\n  home_assistant:\n    config: ha\n",
        encoding="utf-8",
    )
    result = check_project(tmp_path)
    assert result.ok
    assert any("outgoing_connection" in str(w) for w in result.warnings)


def test_ha_state_checks() -> None:
    applied = [(10 * S, "trappe.open"), (100 * S, "trappe.open")]
    checks = ["ha_state within 30s after trappe.open"]
    (ok,) = evaluate(
        checks, applied, [], 200 * S, True, str, ha_times=[], ha_state_times=[20 * S, 115 * S]
    )
    assert (ok.status, ok.passed, ok.total) == ("ok", 2, 2)
    (missed,) = evaluate(
        checks, applied, [], 200 * S, True, str, ha_times=[], ha_state_times=[20 * S]
    )
    assert missed.status == "failed"
    (none,) = evaluate(checks, applied, [], 200 * S, True, str)
    assert none.status == "none"
