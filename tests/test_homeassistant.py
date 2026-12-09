"""The run's Home Assistant (M2b, domiot/homeassistant.py) without Docker: what
domiot gives it and how it reads its answers. The run itself, with Docker, is in
test_run.py (test_home_assistant_on_the_simulated_clock)."""

from __future__ import annotations

from pathlib import Path

from domiot import homeassistant as hass

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_HA = ROOT / "examples" / "boite-aux-lettres" / "home-assistant"


def test_the_run_gets_a_copy_with_the_clock(tmp_path: Path) -> None:
    source = tmp_path / "ha"
    source.mkdir()
    (source / "configuration.yaml").write_text("default_config:\n", encoding="utf-8")
    (source / "automations.yaml").write_text("[]\n", encoding="utf-8")
    (source / "home-assistant_v2.db").write_bytes(b"x")  # a database left there: not copied
    (source / ".storage").mkdir()
    target = tmp_path / "run"
    hass.run_config(source, target)
    text = (target / "configuration.yaml").read_text(encoding="utf-8")
    assert text.startswith("default_config:\n") and text.rstrip().endswith("domiot_clock:")
    assert (target / "automations.yaml").exists()
    assert not (target / "home-assistant_v2.db").exists() and not (target / ".storage").exists()
    assert (source / "configuration.yaml").read_text(encoding="utf-8") == "default_config:\n"
    # Once only
    again = tmp_path / "again"
    hass.run_config(target, again)
    assert (again / "configuration.yaml").read_text(encoding="utf-8").count("domiot_clock:") == 1


def test_the_image_tag_follows_what_domiot_adds(tmp_path: Path) -> None:
    tag = hass.image_tag()
    assert tag.startswith(f"domiot-home-assistant:{hass.HA_VERSION}-") and tag == hass.image_tag()
    context = tmp_path / "context"
    context.mkdir()
    (context / "Dockerfile").write_text("FROM x\n", encoding="utf-8")
    first = hass.image_tag(context)
    (context / "Dockerfile").write_bytes(b"FROM x\r\n")  # a Windows checkout: same image
    assert hass.image_tag(context) == first
    (context / "Dockerfile").write_text("FROM y\n", encoding="utf-8")
    assert hass.image_tag(context) != first


def test_the_mqtt_form_is_filled() -> None:
    """Home Assistant 2026.12's MQTT form, shortened: the broker, the defaults, and
    the keep-alive in the "other settings" section."""
    schema = [
        {"name": "broker", "required": True, "selector": {"text": {}}},
        {"name": "port", "required": True, "default": 1883},
        {"name": "protocol", "required": True, "default": "5"},
        {"name": "username", "required": False, "optional": True},
        {
            "type": "expandable",
            "name": "other_settings",
            "schema": [
                {"name": "keepalive", "required": False, "optional": True},
                {"name": "set_client_cert", "required": True, "selector": {"boolean": {}}},
                {
                    "name": "set_ca_cert",
                    "required": True,
                    "selector": {"select": {"options": ["off", "auto", "custom"]}},
                },
                {
                    "name": "transport",
                    "required": True,
                    "selector": {"select": {"options": [{"value": "tcp", "label": "TCP"}]}},
                },
            ],
        },
    ]
    assert hass._fill(schema, hass.MQTT_SETTINGS) == {
        "broker": "mosquitto",
        "port": 1883,
        "protocol": "5",
        "other_settings": {
            "keepalive": 65535,
            "set_client_cert": False,
            "set_ca_cert": "off",
            "transport": "tcp",
        },
    }


def test_the_example_has_a_configuration() -> None:
    assert (EXAMPLE_HA / "configuration.yaml").exists()
    assert "default_config:" in (EXAMPLE_HA / "configuration.yaml").read_text(encoding="utf-8")
