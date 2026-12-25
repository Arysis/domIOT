"""M8: the world, the I2C part models and the follows check."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from domiot import runchecks, sensors
from domiot import scenario as grammar
from domiot.parts import Env, aht20, bh1750, bme280, crc8, ina219, sht31, ssd1306
from domiot.sensors import Sensors
from domiot.world import World, WorldError

H = grammar.H


def env(spec: dict | None = None, **kw) -> Env:
    return Env(World(spec), **kw)


# --- The world --------------------------------------------------------------------------


def test_world_defaults_and_constants():
    world = World({"pressure": "1000 hPa"})
    assert world.at("temperature", 0) == 20.0
    assert world.at("humidity", 5 * H) == 50.0
    assert world.at("pressure", 0) == 100000.0
    assert world.at("light", 12 * H) == 0.0


def test_world_wave_peaks_at_its_time_of_day():
    start = datetime(2027, 1, 11, 6, 0, tzinfo=UTC)  # the scenario starts at 06:00
    world = World({"temperature": {"mean": "10 °C", "swing": "5 °C", "peak": "15:00"}}, start)
    assert world.at("temperature", 9 * H) == pytest.approx(15.0)  # 15:00
    assert world.at("temperature", 21 * H) == pytest.approx(5.0)  # 03:00
    assert world.at("temperature", 33 * H) == pytest.approx(15.0)  # the next day


def test_world_points_are_joined_by_lines():
    world = World(
        {"light": {"points": {"06:00": "0 lx", "12:00": "600 lx", "day 2 00:00": "0 lx"}}}
    )
    assert world.at("light", 0) == 0.0
    assert world.at("light", 9 * H) == pytest.approx(300.0)
    assert world.at("light", 18 * H) == pytest.approx(300.0)
    assert world.at("light", 40 * H) == 0.0


def test_world_light_follows_the_sun():
    world = World(None, sun=lambda t: 500.0)
    assert world.at("light", 0) == 500.0 * 110


@pytest.mark.parametrize(
    "spec, message",
    [
        ({"wind": "3 m"}, "unknown quantity 'wind'"),
        ({"temperature": "20 V"}, "a voltage, it cannot be written in degC"),
        ({"temperature": {"swing": "3 °C"}}, "{mean, swing, peak}"),
        ({"temperature": {"mean": "3 °C", "peak": "25:00"}}, "a time of day"),
    ],
)
def test_world_errors(spec, message):
    with pytest.raises(WorldError, match=message.replace("{", r"\{").replace("}", r"\}")):
        World(spec)


# --- The models, read the way the drivers read them --------------------------------------


def test_bme280_reads_back_the_world():
    part = bme280.Model({"id": "b", "type": "bme280"}, env({"temperature": "-7.25 °C",
                        "humidity": "83 %", "pressure": "987 hPa"}))  # fmt: skip
    regs = bytes.fromhex(part.device(0)["regs"])
    assert regs[0xD0] == 0x60 and part.address == 0x76
    # The calibration as a driver reads it
    t1 = int.from_bytes(regs[0x88:0x8A], "little")
    t2 = int.from_bytes(regs[0x8A:0x8C], "little", signed=True)
    assert (t1, t2) == bme280.T[:2]
    h4 = regs[0xE4] << 4 | regs[0xE5] & 0x0F
    h5 = regs[0xE6] << 4 | regs[0xE5] >> 4
    assert (h4, h5) == bme280.H[3:5]
    data = regs[0xF7:0xFF]
    adc_p = int.from_bytes(data[0:3], "big") >> 4
    adc_t = int.from_bytes(data[3:6], "big") >> 4
    adc_h = int.from_bytes(data[6:8], "big")
    fine = bme280.t_fine(adc_t)
    assert bme280.temperature(adc_t) == pytest.approx(-7.25, abs=0.005)
    assert bme280.pressure(adc_p, fine) == pytest.approx(98700, abs=2)
    assert bme280.humidity(adc_h, fine) == pytest.approx(83, abs=0.01)


def test_bme280_keeps_what_the_firmware_wrote():
    part = bme280.Model({"id": "b", "type": "bme280", "address": 0x77}, env())
    part.write(0, bytes([0xF2, 0x05]))
    part.write(0, bytes([0xF4, 0xB7, 0x10]))  # ctrl_meas, then config
    regs = bytes.fromhex(part.device(0)["regs"])
    assert (regs[0xF2], regs[0xF4], regs[0xF5]) == (0x05, 0xB7, 0x10)
    assert part.address == 0x77


def test_aht20_measurement_decodes_like_esphome():
    part = aht20.Model({"id": "a", "type": "aht20"}, env({"temperature": "21.5 °C",
                       "humidity": "40 %"}))  # fmt: skip
    device = part.device(0)
    data = bytes.fromhex(device["replies"]["ac3300"])
    assert device["default"] == "1c" and data[0] & 0x68 == 0x08 and not data[0] & 0x80
    assert crc8(data[:6]) == data[6]
    raw_h = data[1] << 12 | data[2] << 4 | data[3] >> 4
    raw_t = (data[3] & 0xF) << 16 | data[4] << 8 | data[5]
    assert 200 * raw_t / 2**20 - 50 == pytest.approx(21.5, abs=0.001)
    assert 100 * raw_h / 2**20 == pytest.approx(40, abs=0.001)


def test_sht31_measurement_has_crcs():
    part = sht31.Model({"id": "s", "type": "sht31"}, env({"temperature": "-3 °C"}))
    data = bytes.fromhex(part.device(0)["replies"]["2400"])
    assert crc8(data[0:2]) == data[2] and crc8(data[3:5]) == data[5]
    t = int.from_bytes(data[0:2], "big")
    assert 175 * t / 65535 - 45 == pytest.approx(-3, abs=0.002)
    assert crc8(b"\xbe\xef") == 0x92  # the datasheet's example


def test_bh1750_answers_for_each_mtreg():
    part = bh1750.Model({"id": "l", "type": "bh1750"}, env({"light": "1000 lx"}))
    device = part.device(0)
    assert device["latch"] == ["e0:40:42", "e0:60:65"]
    replies = device["replies"]

    def lux(key: str, mtreg: int, h2: bool) -> float:
        counts = int(replies[key], 16)
        return counts / 1.2 * 69 / mtreg / (2 if h2 else 1)

    assert lux("42.65.20", 69, False) == pytest.approx(1000, abs=1)
    assert lux("41.7f.21", 63, True) == pytest.approx(1000, abs=0.5)  # 0b00111111
    assert lux("47.7e.21", 254, True) == pytest.approx(1000, abs=0.2)
    assert "40.60.20" not in replies  # MTreg 0 is not valid


def test_ina219_follows_the_calibration():
    part = ina219.Model({"id": "i", "type": "ina219", "measures": "fixed", "voltage": "4.2 V",
                         "current": "250 mA"}, env())  # fmt: skip
    lsb_ua = 100
    cal = int(0.04096 / (lsb_ua * 1e-6 * 0.1))
    part.write(0, bytes([0x05, cal >> 8, cal & 0xFF]))
    regs = bytes.fromhex(part.device(0)["regs"])
    reg = [int.from_bytes(regs[i : i + 2], "big") for i in range(0, 12, 2)]
    assert reg[5] == cal
    assert (reg[2] >> 3) * 4e-3 == pytest.approx(4.2, abs=0.004)
    assert reg[1] * 10e-6 / 0.1 == pytest.approx(0.25, abs=1e-4)
    assert reg[4] * lsb_ua / 1000 == pytest.approx(250, abs=0.2)  # mA
    assert reg[3] * lsb_ua * 20 / 1000 == pytest.approx(4.2 * 250, rel=0.01)  # mW


def test_ina219_reads_the_battery():
    part = ina219.Model({"id": "i", "type": "ina219"}, env(electric=lambda: (3.9, 0.08)))
    assert part.readings(0) == {"voltage": 3.9, "current": 0.08}


def test_ssd1306_draws_esphome_style_writes():
    part = ssd1306.Model({"id": "o", "type": "ssd1306"}, env())
    for cmd in (0xAE, 0x20, 0x00, 0xA1, 0xC8, 0xAF, 0x21, 0, 127, 0x22, 0, 7):
        part.write(0, bytes([0x00, cmd]))  # one command per write, as ESPHome does
    picture = bytes(1024)
    picture = picture[:130] + b"\xff" + picture[131:]  # page 1, column 2: rows 8 to 15
    for i in range(0, 1024, 16):
        part.write(0, b"\x40" + picture[i : i + 16])
    rows = part.pixels()
    assert [rows[y][2] for y in range(6, 17)] == [0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 0]
    assert sum(map(sum, rows)) == 8
    frame = part.frame()
    assert frame["on"] and len(bytes.fromhex(frame["bits"])) == 1024
    png = sensors.png(frame)
    assert png.startswith(b"\x89PNG") and b"IEND" in png


def test_ssd1306_page_mode_and_continuation_bytes():
    part = ssd1306.Model({"id": "o", "type": "ssd1306", "height": 32}, env())
    part.write(0, bytes([0x80, 0xAF, 0x80, 0xB2, 0x80, 0x05, 0x80, 0x10, 0x40, 0x01, 0x03]))
    rows = part.pixels()
    assert len(rows) == 32 and rows[16][5] == 1 and rows[16][6] == 1 and rows[17][6] == 1


def test_sensors_send_only_what_changed():
    project = {"parts": [{"id": "t", "type": "aht20", "bus": "i2c0"},
                         {"id": "led", "type": "led", "pin": "GPIO10"}]}  # fmt: skip
    world = World({"temperature": {"points": {"0h": "10 °C", "10h": "20 °C"}}})
    parts = sensors.Sensors(project, world)
    sent = []

    class Machine:
        def i2c_dev(self, **fields):
            sent.append(fields)

    parts.feed(Machine(), 0)
    parts.feed(Machine(), 0)
    parts.feed(Machine(), H)
    assert [f["addr"] for f in sent] == [0x38, 0x38] and sent[0]["report"] is True
    assert parts.text() == "t (aht20 0x38)"


# --- The follows check ------------------------------------------------------------------


def test_follows_check():
    world = World({"temperature": {"points": {"0h": "10 °C", "10h": "20 °C"}}})
    values = {"sensor.t": [(0, "10.04"), (5 * H, "15.0"), (6 * H, "unavailable")]}
    check = "sensor.t follows world.temperature within 0.1 °C"
    label = str
    [ok] = runchecks.evaluate([check], [], [], 10 * H, False, label, ha_times=[],
                              ha_values=values, world=world.at)  # fmt: skip
    assert ok.status == "ok" and ok.detail == "2 values, at most 0.04 °C off"
    values["sensor.t"].append((10 * H, "20.3"))
    [bad] = runchecks.evaluate([check], [], [], 10 * H, False, label, ha_times=[],
                               ha_values=values, world=world.at)  # fmt: skip
    assert bad.status == "failed" and bad.detail.startswith("2 of 3, off by 0.3 °C")
    [none] = runchecks.evaluate([check], [], [], 10 * H, False, label)
    assert none.status == "none"


def test_follows_check_in_hpa():
    world = World({"pressure": "1013 hPa"})
    [ok] = runchecks.evaluate(
        ["sensor.p follows world.pressure within 0.5 hPa"], [], [], H, False, str,
        ha_times=[], ha_values={"sensor.p": [(0, "1012.6")]}, world=world.at,
    )  # fmt: skip
    assert ok.status == "ok"


def test_domiot_check_on_the_station(tmp_path):
    import shutil
    from pathlib import Path

    from domiot.project import check_project

    source = Path(__file__).resolve().parents[1] / "examples" / "station-meteo"
    project = tmp_path / "station"
    shutil.copytree(source, project)
    assert check_project(project).ok
    text = (project / "domiot.yaml").read_text(encoding="utf-8")
    text = text.replace(
        "    type: sht31\n    bus: i2c0\n    address: 0x44",
        "    type: sht31\n    bus: i2c0\n    address: 0x38",
    )
    (project / "domiot.yaml").write_text(text, encoding="utf-8")
    scenario = project / "scenarios" / "journee.yaml"
    scenario.write_text(scenario.read_text(encoding="utf-8").replace(
        "within 0.5 hPa", "within 0.5 V"), encoding="utf-8")  # fmt: skip
    messages = [issue.message for issue in check_project(project).issues]
    assert "0x38 on bus 'i2c0' is already 'aht20''s" in messages
    assert "a sht31 answers at 0x44, 0x45, not 0x38" in messages
    assert "world.pressure is in Pa, not V" in messages


def test_ds18b20_rom_and_reading() -> None:
    from domiot.parts import crc8_maxim
    from domiot.parts.ds18b20 import Model as Ds
    from domiot.parts.ds18b20 import rom_code

    rom = rom_code("cuve", None)
    assert rom[0] == 0x28 and crc8_maxim(rom[:7]) == rom[7] and rom == rom_code("cuve", None)
    assert rom_code("x", "28ff641e0f000034") == bytes.fromhex("28ff641e0f000034")
    # ESPHome's form: 0x, then the ROM's bytes from the CRC to the family
    assert rom_code("x", "0x3400000f1e64ff28") == bytes.fromhex("28ff641e0f000034")
    with pytest.raises(ValueError, match="not a DS18B20"):
        rom_code("x", "28ff641e0f000035")
    # The 6 serial bytes, as printed on a label (most significant first)
    assert rom_code("x", "00000f1e64ff")[:7] == bytes.fromhex("28ff641e0f0000")
    world = World({"temperature": "21.4 °C"}, None, None)
    ds = Ds({"id": "cuve", "type": "ds18b20", "pin": "GPIO4"}, Env(world))
    assert ds.gpio == 4
    assert ds.device(0) == {"type": "ds18b20", "rom": rom.hex(), "temp_raw": 342}
    assert ds.address() == "0x" + rom[::-1].hex()
    cold = Ds({"id": "c", "type": "ds18b20", "pin": "GPIO4"},
              Env(World({"temperature": "-10.125 °C"}, None, None)))  # fmt: skip
    assert cold.device(0)["temp_raw"] == -162


def test_dht_bytes() -> None:
    from domiot.parts.dht import Model as Dht
    from domiot.parts.dht import dht11_bytes, dht22_bytes

    # The datasheet's example: 65.2 %RH, 35.1 degC
    assert dht22_bytes(35.1, 65.2) == bytes([0x02, 0x8C, 0x01, 0x5F, 0xEE])
    assert dht22_bytes(-10.1, 50.0)[2:4] == bytes([0x80, 0x65])
    assert dht11_bytes(23.4, 45.0) == bytes([45, 0, 23, 4, 72])
    world = World({"temperature": "35.1 °C", "humidity": "65.2 %"}, None, None)
    dht = Dht({"id": "d", "type": "dht22", "pin": "GPIO5"}, Env(world))
    assert dht.device(0) == {"type": "dht", "data": "028c015fee"}


def test_wire_parts_go_to_the_bridge() -> None:
    project = {"parts": [
        {"id": "a", "type": "ds18b20", "pin": "GPIO4"},
        {"id": "b", "type": "ds18b20", "pin": "GPIO4"},
        {"id": "d", "type": "dht22", "pin": "GPIO5"},
    ]}  # fmt: skip
    world = World({"temperature": "20 °C", "humidity": "50 %"}, None, None)
    parts = Sensors(project, world)
    assert parts.text() == "a (ds18b20 GPIO4), b (ds18b20 GPIO4), d (dht22 GPIO5)"
    sent = []

    class Machine:
        def wire_dev(self, **fields: object) -> None:
            sent.append(fields)

    parts.feed(Machine(), 0)
    parts.feed(Machine(), 10**9)  # nothing changed: nothing sent again
    assert [(f["gpio"], f["type"]) for f in sent] == [(4, "ds18b20"), (4, "ds18b20"), (5, "dht")]
    assert sent[0]["rom"] != sent[1]["rom"]


def test_an_epaper_on_spi_shows_its_ram_at_activation() -> None:
    project = {"parts": [
        {"id": "papier", "type": "epaper", "bus": "spi0", "width": 16, "height": 4,
         "pins": {"cs": "GPIO10", "dc": "GPIO3"}},
    ]}  # fmt: skip
    parts = Sensors(project, World(None, None, None))
    assert parts.text() == "papier (epaper SPI, CS GPIO10)"
    cmd = {10: False, 3: False}
    data = {10: False, 3: True}

    def send(levels: dict[int, bool], *payload: int):
        return parts.spi(0, bytes(payload), levels)

    assert send({10: True, 3: False}, 0x12) is None  # not selected
    send(cmd, 0x11)
    send(data, 0x03)
    send(cmd, 0x44)
    send(data, 0x00, 0x01)
    send(cmd, 0x45)
    send(data, 0x00, 0x00, 0x03, 0x00)
    send(cmd, 0x4E)
    send(data, 0x00)
    send(cmd, 0x4F)
    send(data, 0x00, 0x00)
    send(cmd, 0x24)
    # Row 0 black on its left half, the rest white (a 1 is white)
    send(data, 0x00, 0xFF, *([0xFF] * 6))
    assert parts.displays() == {}  # nothing shown before the update
    send(cmd, 0x22)
    send(data, 0xF7)
    shown = send(cmd, 0x20)
    assert shown is not None and shown.id == "papier"
    frame = parts.displays()["papier"]
    assert frame["ink"] and frame["bits"] == "ff00" + "0000" * 3
    png = sensors.png(frame)
    assert png.startswith(b"\x89PNG")


def test_a_tft_keeps_what_the_firmware_draws_and_shows_it_once_a_second() -> None:
    import base64
    import zlib

    project = {"parts": [
        {"id": "ecran", "type": "tft", "bus": "spi0", "width": 4, "height": 3,
         "pins": {"cs": "GPIO5", "dc": "GPIO4"}},
    ]}  # fmt: skip
    parts = Sensors(project, World(None, None, None))
    assert parts.text() == "ecran (tft SPI, CS GPIO5)"
    cmd, data = {5: False, 4: False}, {5: False, 4: True}
    second = 10**9

    def send(t: int, levels: dict[int, bool], *payload: int):
        return parts.spi(t, bytes(payload), levels)

    send(0, cmd, 0x01)  # software reset
    send(0, cmd, 0x3A)
    send(0, data, 0x55)  # 16-bit pixels
    send(0, cmd, 0x29)  # display on
    # A red 2 x 2 square at column 1, row 1, sent in two transfers
    send(0, cmd, 0x2A)
    send(0, data, 0, 1, 0, 2)
    send(0, cmd, 0x2B)
    send(0, data, 0, 1, 0, 2)
    send(0, cmd, 0x2C)
    send(0, data, 0xF8, 0x00, 0xF8, 0x00, 0xF8)
    send(0, data, 0x00, 0xF8, 0x00, 0xAA, 0xAA)  # the last pixel is past the window
    shown = send(second, cmd, 0x2A)  # the burst ends: a new picture
    assert shown is not None and shown.id == "ecran"
    frame = shown.frame()
    assert frame["format"] == "png" and (frame["width"], frame["height"]) == (4, 3)
    png = base64.b64decode(frame["png"])
    raw = zlib.decompress(png[png.index(b"IDAT") + 4 : png.index(b"IEND") - 8])
    rows = [raw[i * 13 + 1 : (i + 1) * 13] for i in range(3)]
    red, black = b"\xff\x00\x00", b"\x00\x00\x00"
    assert rows[0] == black * 4
    assert rows[1] == black + red + red + black
    assert rows[2] == black + red + red + black
    # A change within a second of the last picture waits for a burst after it
    half = second // 2
    send(second + half, data, 0, 0, 0, 0)
    send(second + half, cmd, 0x2B)
    send(second + half, data, 0, 0, 0, 0)
    send(second + half, cmd, 0x2C)
    send(second + half, data, 0xFF, 0xFF)
    assert send(second + half, cmd, 0x2A) is None
    assert send(2 * second + half, cmd, 0x29) is not None  # the next command, a second on
    # The same picture drawn again later: not shown again
    send(5 * second, cmd, 0x2C)
    send(5 * second, data, 0xFF, 0xFF)
    assert send(5 * second, cmd, 0x2A) is None


# --- M16: analog parts and the SCD40 ------------------------------------------------------


def _model(type_name: str, world: World, **fields: object):
    from domiot import catalogue
    from domiot.parts import model

    part_type = catalogue.part_types()[type_name]
    assert part_type.model is not None
    return model(part_type.model)({"id": "p", "type": type_name, **fields}, Env(world))


def test_soil_moisture_falls_from_dry_to_wet() -> None:
    for moisture, volts in [("0 %", 2.5), ("50 %", 1.8), ("100 %", 1.1), ("120 %", 1.1)]:
        part = _model("soil_moisture", World({"soil_moisture": moisture}), pin="GPIO2")
        assert part.volts(0) == pytest.approx(volts)
    part = _model("soil_moisture", World({"soil_moisture": "40 %"}), pin="GPIO2")
    assert part.readings(0) == {"soil_moisture": 40.0, "voltage": pytest.approx(1.94)}


def test_rain_sensor_pulls_its_output_down() -> None:
    dry = _model("rain_sensor", World({"rain": "0 %"}), pin="GPIO3")
    wet = _model("rain_sensor", World({"rain": "100 %"}), pin="GPIO3")
    assert dry.volts(0) == pytest.approx(3.3) and wet.volts(0) == pytest.approx(0.66)


def test_mq_sensors_rise_with_their_gas() -> None:
    clean = _model("mq2", World(None), pin="GPIO4").volts(0)
    smoke = _model("mq2", World({"gas": "1000 ppm"}), pin="GPIO4").volts(0)
    assert clean == pytest.approx(5 / 10.8 * 0.6667, rel=1e-3) and smoke > 2 * clean
    outdoor = _model("mq135", World(None), pin="GPIO4").volts(0)  # 420 ppm
    stuffy = _model("mq135", World({"co2": "2000 ppm"}), pin="GPIO4").volts(0)
    assert 0.5 < outdoor < stuffy < 3.1


def test_scd40_answers_like_esphome_reads_it() -> None:
    world = World({"co2": "800 ppm", "temperature": "21.5 °C", "humidity": "40 %"})
    scd = _model("scd40", world, bus="i2c0")
    replies = scd.device(0)["replies"]
    data = bytes.fromhex(replies["ec05"])
    assert len(data) == 9 and all(crc8(data[i : i + 2]) == data[i + 2] for i in (0, 3, 6))
    co2, temp, rh = (int.from_bytes(data[i : i + 2], "big") for i in (0, 3, 6))
    assert co2 == 800
    assert -45 + 175 * temp / 65535 == pytest.approx(21.5, abs=0.01)
    assert 100 * rh / 65535 == pytest.approx(40, abs=0.01)
    assert int.from_bytes(bytes.fromhex(replies["e4b8"])[:2], "big") & 0x07FF  # ready


def test_analog_parts_set_their_adc_pin() -> None:
    project = {"parts": [{"id": "sol", "type": "soil_moisture", "pin": "GPIO2"},
                         {"id": "co2", "type": "scd40", "bus": "i2c0"}]}  # fmt: skip
    world = World({"soil_moisture": {"points": {"0h": "20 %", "10h": "80 %"}}})
    parts = Sensors(project, world)
    assert parts.text() == "sol (soil_moisture ADC GPIO2), co2 (scd40 0x62)"
    adc, i2c = [], []

    class Machine:
        def set_adc(self, gpio: int, raw: int) -> None:
            adc.append((gpio, raw))

        def i2c_dev(self, **fields: object) -> None:
            i2c.append(fields)

    parts.feed(Machine(), 0)
    parts.feed(Machine(), 0)
    parts.feed(Machine(), 5 * H)
    assert [c for c, _ in adc] == [2, 2] and adc[1][1] < adc[0][1]  # wetter: lower
    assert len(i2c) == 1  # its world did not change


def test_a_person_sets_the_world_during_the_run() -> None:
    world = World({"temperature": {"points": {"0h": "10 °C", "10h": "20 °C"}}})
    hour = grammar.H
    world.set("temperature", 30.0, 2 * hour)
    assert world.is_set("temperature") and not world.is_set("humidity")
    # From then on only: what was read before does not change
    assert world.at("temperature", hour) == pytest.approx(11.0)
    assert world.at("temperature", 5 * hour) == 30.0
    world.set("temperature", None, 6 * hour)
    assert not world.is_set("temperature")
    assert world.at("temperature", 8 * hour) == pytest.approx(18.0)
    with pytest.raises(WorldError, match="out of range"):
        world.set("humidity", 120.0, 0)
    with pytest.raises(WorldError, match="unknown quantity"):
        world.set("colour", 1.0, 0)


def test_the_max17048_gives_the_battery_of_the_energy_model() -> None:
    from domiot.parts.max17048 import Model

    part = {"id": "j", "type": "max17048"}
    gauge = Model(part, _env({}, electric=lambda: (3.7, 0.1), soc=lambda: 42.5))
    regs = bytes.fromhex(gauge.device(0)["regs"])
    assert round((regs[2] << 8 | regs[3]) * 78.125e-6, 3) == 3.7
    assert regs[4:6] == bytes([42, 128])
    assert regs[9] & 0xF0 == 0x10  # the version a library looks for
    assert Model(part, _env({})).device(0) == {"replies": {}}  # no battery, no answer
