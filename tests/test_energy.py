"""The energy model (M3b): the cell, the ADC, the weather, the regulator."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from domiot import energy

S = 10**9
H = 3600 * S

PROJECT = {
    "board": "esp32-c3-devkitm-1",
    "parts": [
        {"id": "reed", "type": "reed_switch", "pin": "GPIO5", "pull": "down",
         "pull_resistor": "100 kohm"},
        {"id": "pont", "type": "voltage_divider", "pin": "GPIO4", "r_top": "1 Mohm",
         "r_bottom": "1 Mohm"},
        {"id": "cell", "type": "li_ion_18650", "capacity": "1000 mAh", "soc_start": "50 %"},
        {"id": "pv", "type": "solar_panel", "power": "1 W"},
        {"id": "chg", "type": "cn3791"},
        {"id": "ldo", "type": "ldo_ht7333"},
    ],
    "power": [
        {"from": "pv", "to": "chg"}, {"from": "chg", "to": "cell"},
        {"from": "cell", "to": "ldo"}, {"from": "ldo", "to": "board.3v3"},
        {"from": "cell", "to": "pont"},
    ],
}  # fmt: skip


def _model(tmp_path: Path, weather: str | None = None) -> energy.Model:
    model = energy.build(PROJECT, tmp_path, {"weather": weather} if weather else {},
                         datetime(2027, 6, 1, tzinfo=UTC))  # fmt: skip
    assert model is not None
    return model


def test_the_cell_follows_its_charge(tmp_path: Path) -> None:
    model = _model(tmp_path)
    assert model.soc() == 50.0 and model.ocv() == pytest.approx(3.74)
    assert not model.calibrated  # datasheet values, no bench measurement
    model.power(0, "run", "on")  # Wi-Fi: 84 mA from the 3.3 V rail
    model.advance(10 * S)
    used = 1000 * 3600 * 0.5 - model.charge_mas
    assert used == pytest.approx(10 * (84 + 0.004 + 3.74 / 2e3), rel=1e-3)
    model.power(10 * S, "sleep", "off")
    model.advance(H + 10 * S)
    # Asleep: 5 uA for the chip, 4 uA for the LDO, 1.87 uA for the divider
    assert model.battery_current() == pytest.approx(5e-6 + 4e-6 + 3.74 / 2e6, rel=1e-2)
    assert model.wakes == [] and len(model.samples) == 2  # the start, then 1 h


def test_a_wake_up_is_counted_by_phase(tmp_path: Path) -> None:
    model = _model(tmp_path)
    model.power(0, "sleep", "off")
    model.power(10 * S, "run", "off")
    model.power(11 * S, "run", "on")
    model.power(13 * S, "sleep", "off")
    [wake] = model.wakes
    assert wake.charge_mas == pytest.approx(23 + 2 * 84, rel=1e-3)
    assert wake.phases == pytest.approx({"wake-up": 23, "Wi-Fi and MQTT": 168}, rel=1e-3)


def test_a_closed_switch_draws_through_its_pull_down(tmp_path: Path) -> None:
    model = _model(tmp_path)
    model.power(0, "sleep", "off")
    before = model.board_current()
    model.pin(S, 5, True)  # the flap holds GPIO5 high against its 100 kohm
    assert model.board_current() - before == pytest.approx(33e-6)


def test_the_divider_reaches_the_firmware_through_the_adc(tmp_path: Path) -> None:
    model = _model(tmp_path)
    [(channel, raw)] = model.adc_inputs()
    assert channel == 4
    assert energy.raw_to_mv(raw) == pytest.approx(3740 / 2, abs=1)
    assert energy.raw_to_mv(2048) == 1400.0  # measured on the emulated chip
    assert energy.mv_to_raw(-5) == 0 and energy.mv_to_raw(9999) == 4095


def test_pvgis_hours_and_the_weather(tmp_path: Path) -> None:
    (tmp_path / "weather").mkdir()
    (tmp_path / "weather" / "pvgis.csv").write_text(
        "Latitude (decimal degrees):\t45.000\nSlope: 30 deg. \nAzimuth: 0 deg. \n"
        "time,G(i),H_sun,T2m,WS10m,Int\n"
        "20200601:1110,800.0,60.0,20.0,1.0,0.0\n20200601:1210,500.0,62.0,21.0,1.0,0.0\n"
        " G(i): Global irradiance\n"
    )
    model = _model(tmp_path, "pvgis")
    assert model.weather is not None and model.weather.slope_deg == 30.0
    assert model.irradiance(11 * H) == 800.0 and model.irradiance(12 * H + 5 * S) == 500.0
    assert model.irradiance(13 * H) == 0.0
    # 1 W at 800 W/m², 85 % through the MPPT charger, at the cell's 3.74 V
    assert model.charge_current(800.0) == pytest.approx(0.8 * 0.85 / 3.74)
    model.schedule_weather([(12 * H, "overcast", 2 * H)])
    model.power(0, "sleep", "off")
    model.advance(15 * H)
    sky = {s.t_ns // H: s.irradiance for s in model.samples}
    assert sky[12] == 800.0 and sky[13] == pytest.approx(500 * 0.15) and sky[15] == 0.0


def test_a_low_cell_brings_the_rail_down(tmp_path: Path) -> None:
    model = _model(tmp_path)
    model.charge_mas = 0.0
    model.power(0, "sleep", "off")
    assert model.rail_voltage() == pytest.approx(3.0 - 0.09, abs=0.01)


def test_no_battery_no_model(tmp_path: Path) -> None:
    assert energy.build({"board": "esp32-c3-devkitm-1", "parts": []}, tmp_path, {}, None) is None
