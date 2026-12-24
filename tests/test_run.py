"""domiot run: scenario expansion, flash image, MQTT broker, and the orchestrator
driving a stand-in for the emulator (tests/fake_qemu.py)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from domiot import broker as mqtt
from domiot import emulator, runcompare, services
from domiot.run import Options, _actions_text, later_by_need, plan, rest_levels, run
from domiot.scenario import DAY, MIN, H, S
from domiot.timeline import day_clock, expand, span

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "boite-aux-lettres"
SEMAINE = {
    "duration": "7d",
    "start": "2027-01-11T00:00:00+01:00",
    "events": [
        {"every": "day at 10:12", "do": "reed_trappe.open", "for": "3s"},
        {"every": "day at 18:30", "do": "reed_porte.open", "for": "10s"},
        {"at": "day 3 00:00", "do": "weather.overcast", "for": "72h"},
    ],
}
PROJECT = {
    "parts": [
        {"id": "reed_trappe", "type": "reed_switch", "pin": "GPIO5", "pull": "down"},
        {"id": "reed_porte", "type": "reed_switch", "pin": "GPIO3", "pull": "down"},
        {"id": "bouton", "type": "push_button", "pin": "GPIO9", "pull": "up"},
        {"id": "batterie", "type": "li_ion_18650"},
    ]
}


# --- Scenario --------------------------------------------------------------------------


def test_one_day_of_the_example() -> None:
    actions = expand(SEMAINE, DAY)
    assert [(a.t_ns, a.ref) for a in actions] == [
        (10 * H + 12 * MIN, "reed_trappe.open"),
        (10 * H + 12 * MIN + 3 * S, "reed_trappe.close"),
        (18 * H + 30 * MIN, "reed_porte.open"),
        (18 * H + 30 * MIN + 10 * S, "reed_porte.close"),
    ]


def test_a_week_keeps_the_weather_for_later() -> None:
    actions = expand(SEMAINE, 7 * DAY)
    assert len([a for a in actions if a.target != "weather"]) == 28
    assert [(a.t_ns, a.ref) for a in actions if a.target == "weather"] == [
        (2 * DAY, "weather.overcast")
    ]


def test_clock_times_count_from_midnight_of_day_one() -> None:
    scenario = {
        "start": "2027-01-11T09:00:00+01:00",  # a Monday, 9:00
        "events": [
            {"every": "day at 08:00", "do": "b.press"},  # first one tomorrow
            {"every": "wednesday at 07:30", "do": "b.press"},
            {"at": "day 2 09:00", "do": "b.release"},
            {"every": "8h", "do": "b.release"},
        ],
    }
    assert [(a.t_ns, a.ref) for a in expand(scenario, 2 * DAY)] == [
        (8 * H, "b.release"),
        (16 * H, "b.release"),
        (23 * H, "b.press"),
        (24 * H, "b.release"),
        (24 * H, "b.release"),
        (32 * H, "b.release"),
        (40 * H, "b.release"),
        (46 * H + 30 * MIN, "b.press"),  # Wednesday is day 3
        (47 * H, "b.press"),
    ]


def test_pin_levels_follow_the_pull_resistor() -> None:
    on_pins, later = plan(PROJECT, expand(SEMAINE, 3 * DAY))
    first = on_pins[:2]
    assert [(p.pin, p.level) for p in first] == [(5, True), (5, False)]
    assert [a.ref for a in later] == ["weather.overcast"]
    pressed = plan(PROJECT, expand({"events": [{"at": "1h", "do": "bouton.press"}]}, DAY))[0]
    assert [(p.pin, p.level) for p in pressed] == [(9, False)]  # pull-up: pressed is low
    assert rest_levels(PROJECT) == {5: False, 3: False, 9: True}


def test_times_for_people() -> None:
    start = datetime.fromisoformat("2027-01-11T22:00:00+01:00")
    assert day_clock(3 * H + 1500 * 10**6, start) == "day 2 01:00:01.500"
    assert day_clock(0, None) == "day 1 00:00:00.000"
    assert span(6 * H + 4 * S) == "6 h"
    assert span(10 * MIN) == "10 min"
    assert span(6 * H - 2 * 10**6) == "6 h"  # an alarm 2 ms short of 6 h
    assert span(5 * H + 49 * MIN + 58 * S) == "5 h 50 min"
    assert span(3 * S) == "3.0 s"


# --- Files for the emulator ----------------------------------------------------------------


def _metadata(build: Path, extra: dict) -> dict:
    """What ``pio project metadata --json-output`` gives for one environment."""
    return {"env_name": "esp32-c3", "prog_path": str(build / "firmware.elf"), "extra": extra}


def test_flash_layout_comes_from_platformio(tmp_path: Path) -> None:
    for name, byte in (
        ("bootloader.bin", 1),
        ("partitions.bin", 2),
        ("boot_app0.bin", 3),
        ("firmware.bin", 4),
    ):
        (tmp_path / name).write_bytes(bytes([byte]) * 16)
    arduino = _metadata(
        tmp_path,
        {
            "flash_images": [
                {"offset": "0x0000", "path": str(tmp_path / "bootloader.bin")},
                {"offset": "0x8000", "path": str(tmp_path / "partitions.bin")},
                {"offset": "0xe000", "path": str(tmp_path / "boot_app0.bin")},
            ],
            "application_offset": "0x10000",
        },
    )
    parts = emulator.flash_parts(arduino)
    assert [(o, p.name) for o, p in parts] == [
        (0x0, "bootloader.bin"),
        (0x8000, "partitions.bin"),
        (0xE000, "boot_app0.bin"),
        (0x10000, "firmware.bin"),
    ]
    out = tmp_path / "cache" / "flash.bin"
    emulator.merge_flash(parts, out)
    image = out.read_bytes()
    assert len(image) == 4 * 1024 * 1024
    assert image[0] == 1 and image[0x8000] == 2 and image[0xE000] == 3 and image[0x10000] == 4
    assert image[0x10010] == 0xFF
    # ESP-IDF without Arduino: no boot_app0.bin, the application where its partition is
    idf = _metadata(
        tmp_path,
        {
            "flash_images": [
                {"offset": "0x0", "path": str(tmp_path / "bootloader.bin")},
                {"offset": "0x9000", "path": str(tmp_path / "partitions.bin")},
            ],
            "application_offset": "0x20000",
        },
    )
    assert [o for o, _ in emulator.flash_parts(idf)] == [0x0, 0x9000, 0x20000]
    with pytest.raises(emulator.SetupError, match="missing.bin"):
        emulator.merge_flash([(0, tmp_path / "missing.bin")], out)


def test_platformio_metadata_is_read_from_its_json_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = {"esp32-c3": _metadata(tmp_path, {"application_offset": "0x10000"})}
    stdout = "Resolving esp32-c3 dependencies...\n" + json.dumps(data) + "\n"

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert cmd[1:4] == ["project", "metadata", "-e"] and cmd[5] == "--json-output"
        return subprocess.CompletedProcess(cmd, 0, stdout, "")

    monkeypatch.setattr(emulator.subprocess, "run", fake_run)
    assert emulator.pio_metadata("pio", tmp_path, "esp32-c3") == data["esp32-c3"]
    with pytest.raises(emulator.SetupError, match="no flash layout"):
        emulator.pio_metadata("pio", tmp_path, "other")


def test_a_smaller_merged_image_is_padded_to_4_mb(tmp_path: Path) -> None:
    factory = tmp_path / "firmware.factory.bin"  # what ESPHome builds
    factory.write_bytes(b"\xe9" + b"\x01" * 1000)
    ready = emulator.ready_flash(factory, tmp_path / "cache")
    assert ready != factory and ready.parent == tmp_path / "cache" / "images"
    image = ready.read_bytes()
    assert len(image) == 4 * 1024 * 1024 and image[:2] == b"\xe9\x01" and image[1001] == 0xFF
    assert emulator.ready_flash(ready, tmp_path / "cache") == ready  # already 4 MB
    big = tmp_path / "big.bin"
    big.write_bytes(b"\x00" * (4 * 1024 * 1024 + 1))
    with pytest.raises(emulator.SetupError, match="larger than"):
        emulator.ready_flash(big, tmp_path / "cache")


def test_efuse_matches_the_ci_tool(tmp_path: Path) -> None:
    emulator.make_efuse(tmp_path / "a.efuse")
    tool = ROOT / "tools" / "phase0" / "make_efuse_c3.py"
    # A list, not os.system: cmd.exe drops the outer quotes of a command line
    subprocess.run([sys.executable, str(tool), str(tmp_path / "b.efuse")], check=True)
    assert (tmp_path / "a.efuse").read_bytes() == (tmp_path / "b.efuse").read_bytes()
    # ESP-IDF reads MAC[0] from BLK1 bits 40 to 47: the firmware sees 02:d0:10:00:00:01
    raw = (tmp_path / "a.efuse").read_bytes()[0x44 - 0x2C : 0x44 - 0x2C + 6]
    assert raw[::-1] == emulator.DEVICE_MAC and not emulator.DEVICE_MAC[0] & 1


def test_default_platformio_env() -> None:
    assert emulator.default_env(EXAMPLE / "firmware") == "esp32-c3"


def test_rom_next_to_the_emulator_is_found(tmp_path: Path) -> None:
    qemu = tmp_path / "qemu-system-riscv32"
    qemu.write_bytes(b"")
    (tmp_path / "esp32c3-rom.bin").write_bytes(b"")
    cmd = emulator.qemu_command(qemu, Path("f.bin"), Path("e.efuse"), 4444)
    assert cmd[cmd.index("-L") + 1] == str(tmp_path)
    # QEMU connects to domiot's port and listens on nothing (finding 21)
    assert cmd[cmd.index("-qmp") + 1] == "tcp:127.0.0.1:4444,nodelay=on"
    assert cmd[cmd.index("-serial") + 1] == "null"  # lines come as QMP events
    assert emulator.find_qemu(str(tmp_path)) == qemu
    with pytest.raises(emulator.SetupError, match="not found"):
        emulator.find_qemu(str(tmp_path / "nothing"))


def test_rom_of_a_release_archive_is_found(tmp_path: Path) -> None:
    # qemu/bin/qemu-system-riscv32.exe and qemu/share/qemu/esp32c3-rom.bin
    (tmp_path / "bin").mkdir()
    (tmp_path / "share" / "qemu").mkdir(parents=True)
    qemu = tmp_path / "bin" / "qemu-system-riscv32.exe"
    qemu.write_bytes(b"")
    (tmp_path / "share" / "qemu" / "esp32c3-rom.bin").write_bytes(b"")
    assert emulator.rom_dir(qemu) == tmp_path / "share" / "qemu"
    assert emulator.find_qemu(str(tmp_path / "bin")) == qemu


# --- MQTT broker ---------------------------------------------------------------------------


def _mqtt_packet(kind: int, body: bytes) -> bytes:
    return bytes([kind, len(body)]) + body


def _string(text: str) -> bytes:
    return struct.pack("!H", len(text)) + text.encode()


def _read_packet(sock: socket.socket) -> tuple[int, bytes]:
    head = sock.recv(2)
    body = b""
    while len(body) < head[1]:
        body += sock.recv(head[1] - len(body))
    return head[0], body


def test_broker_hands_over_messages_and_keeps_retained_ones() -> None:
    received: list[mqtt.Message] = []
    b = mqtt.Broker(received.append)
    b.start(0)
    try:
        with socket.create_connection(("127.0.0.1", b.port)) as pub:
            pub.sendall(_mqtt_packet(0x10, _string("MQTT") + b"\x04\x02\x00\x3c" + _string("c3")))
            assert _read_packet(pub) == (0x20, b"\x00\x00")
            pub.sendall(_mqtt_packet(0x31, _string("bal/etat") + b'{"courriers":1}'))
            pub.sendall(_mqtt_packet(0x32, _string("bal/qos1") + b"\x00\x07" + b"x"))
            assert _read_packet(pub) == (0x40, b"\x00\x07")  # PUBACK
            pub.sendall(b"\xe0\x00")
        with socket.create_connection(("127.0.0.1", b.port)) as sub:
            sub.sendall(_mqtt_packet(0x10, _string("MQTT") + b"\x04\x02\x00\x3c" + _string("ha")))
            _read_packet(sub)
            sub.sendall(_mqtt_packet(0x82, b"\x00\x01" + _string("bal/#") + b"\x00"))
            kind, body = _read_packet(sub)
            assert kind == 0x31 and body.endswith(b'{"courriers":1}')  # the retained one
            assert _read_packet(sub) == (0x90, b"\x00\x01\x00")  # SUBACK
        assert [(m.client, m.topic, m.payload, m.retain) for m in received] == [
            ("c3", "bal/etat", b'{"courriers":1}', True),
            ("c3", "bal/qos1", b"x", False),
        ]
    finally:
        b.close()


def test_topic_filters() -> None:
    assert mqtt.topic_matches("a/+/c", "a/b/c")
    assert mqtt.topic_matches("a/#", "a/b/c")
    assert not mqtt.topic_matches("a/+", "a/b/c")
    assert not mqtt.topic_matches("a/b/c", "a/b")


# --- The orchestrator --------------------------------------------------------------------

FAKE_QEMU = ROOT / "tests" / "fake_qemu.py"


def _bind(port: int) -> socket.socket:
    """A socket on the port, as a broker would take it: on Linux and macOS, the
    connections that the last run closed (TIME_WAIT) do not keep it taken."""
    s = socket.socket()
    if not hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("127.0.0.1", port))
    except OSError:
        s.close()
        raise
    return s


def _port_free(port: int) -> bool:
    try:
        _bind(port).close()
        return True
    except OSError:
        return False


def _example(tmp_path: Path) -> tuple[Path, Path]:
    project = tmp_path / "boite"
    shutil.copytree(EXAMPLE, project, ignore=shutil.ignore_patterns("firmware"))
    (project / "firmware").mkdir()
    flash = tmp_path / "flash.bin"
    flash.write_bytes(b"\xff" * 4 * 1024 * 1024)
    return project, flash


def _events(folder: Path) -> list[dict]:
    lines = (folder / "events.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


@pytest.fixture(autouse=True)
def _no_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    """The built-in broker in these tests, Docker or not (test_mosquitto_in_docker
    is the one that uses it)."""
    monkeypatch.setattr(services, "docker", lambda: None)


def test_run_drives_the_machine_on_the_scenario(tmp_path: Path) -> None:
    project, flash = _example(tmp_path)
    out = io.StringIO()
    started = time.monotonic()
    code = run(
        Options(project=project, days=1, qemu=str(FAKE_QEMU), flash=flash, out=tmp_path / "log"),
        out=out,
    )
    text = out.getvalue()
    assert code == 0, text
    assert time.monotonic() - started < 30
    events = _events(tmp_path / "log")
    timeline = [(e["time"], e["kind"], e.get("action") or e.get("line")) for e in events]
    firmware = [(t, x) for t, k, x in timeline if k == "firmware" and "wake=" in x]
    # Boot, the 6 h reports, the mail at 10:12 and the door at 18:30, each with a
    # check 10 min later because the flap or the door was still open at bedtime
    assert firmware == [
        ("day 1 00:00:02.000", "[domiot] wake=demarrage"),
        ("day 1 06:00:02.000", "[domiot] wake=minuterie"),
        ("day 1 10:12:02.000", "[domiot] wake=gpio"),
        ("day 1 10:22:04.000", "[domiot] wake=minuterie"),
        ("day 1 12:00:04.000", "[domiot] wake=minuterie"),
        ("day 1 18:00:06.000", "[domiot] wake=minuterie"),
        ("day 1 18:30:02.000", "[domiot] wake=gpio"),
        ("day 1 18:40:04.000", "[domiot] wake=minuterie"),
    ]
    scenario = [(t, x) for t, k, x in timeline if k == "scenario"]
    assert scenario == [
        ("day 1 10:12:00.000", "reed_trappe.open"),
        ("day 1 10:12:03.000", "reed_trappe.close"),
        ("day 1 18:30:00.000", "reed_porte.open"),
        ("day 1 18:30:10.000", "reed_porte.close"),
    ]
    # A line sent in two parts (eol=false, then the end) is one line
    assert sum(1 for t, k, x in timeline if k == "firmware" and x == "[domiot] deep sleep") == 8
    assert events[-1]["kind"] == "end" and events[-1]["t_ns"] == DAY
    assert events[0]["wall"] == "2027-01-11T00:00:00.000+01:00"
    assert events[0]["format"] == 1 and events[0]["fast_idle"] is True
    assert events[0]["timezone"] == "Europe/Paris"
    # The wake-ups as the emulator saw them (finding 16): the cause and the pins
    assert [(e["time"], e["cause"], e["pins"]) for e in events if e["kind"] == "wake"] == [
        ("day 1 06:00:00.000", "timer", 0),
        ("day 1 10:12:00.000", "gpio", 1 << 5),
        ("day 1 10:22:02.000", "timer", 0),
        ("day 1 12:00:02.000", "timer", 0),
        ("day 1 18:00:04.000", "timer", 0),
        ("day 1 18:30:00.000", "gpio", 1 << 3),
        ("day 1 18:40:02.000", "timer", 0),
    ]
    # One line per awake period (suggestion 31), the action that woke the chip with it
    lines = text.splitlines()
    assert (
        "day 1 10:12:00.000  wake      GPIO5 (reed_trappe.open): awake 2.0 s, "
        "1 MQTT message (domiot/fake); deep-sleep, wakes in 10 min or when GPIO3 goes high"
    ) in lines, text
    assert "day 1 10:12:03.000  scenario  reed_trappe.close" in lines  # it woke nothing
    assert sum(" wake " in line for line in lines) == 8  # power-on and 7 wake-ups
    steps = [line.split()[3] for line in lines if line.startswith("day ")]
    assert set(steps) == {"wake", "scenario"}, steps  # the steps are in the log
    assert "later, with" not in text  # no weather on day 1
    # Each message at the time the firmware sent it, not when domiot read it (the
    # machine has gone on, even slept, by then)
    wakes = [e["t_ns"] for e in events if e["kind"] == "firmware" and "wake=" in e["line"]]
    assert [e["t_ns"] for e in events if e["kind"] == "mqtt"] == wakes
    assert "Done: 1 day(s) simulated" in text
    assert "wake-ups           7 (gpio 2, timer 5)" in text
    # The scenario's checks (suggestion 28): the MQTT ones; Home Assistant's needs
    # Docker (M2b), the battery the energy model (M3b)
    assert "  ok      mqtt_message within 30s after reed_trappe.open: 1 of 1" in lines
    assert (
        "  none    ha_notification within 30s after reed_trappe.open: "
        "not evaluated without Home Assistant" in lines
    )
    assert "  HA        none: it needs Mosquitto in Docker" in text
    # The battery: the energy model (M3b), over the bridge
    assert [(e["status"]) for e in events if e["kind"] == "check"] == ["ok", "ok", "none", "ok"]


def test_a_run_without_a_scenario(tmp_path: Path) -> None:
    """--free, or a project without scenarios: nothing happens to the parts."""
    project, flash = _example(tmp_path)
    opts = Options(project=project, qemu=str(FAKE_QEMU), flash=flash, out=tmp_path / "a", free=True)
    out = io.StringIO()
    assert run(opts, out=out) == 0, out.getvalue()
    events = _events(tmp_path / "a")
    assert not [e for e in events if e["kind"] in ("scenario", "check")]
    assert events[-1]["kind"] == "end" and events[-1]["time"].startswith("day 1 08:10")

    shutil.rmtree(project / "scenarios")
    opts = Options(project=project, qemu=str(FAKE_QEMU), flash=flash, out=tmp_path / "b")
    assert run(opts, out=io.StringIO()) == 0
    opts = Options(project=project, qemu=str(FAKE_QEMU), flash=flash, scenario="semaine")
    assert run(opts, out=io.StringIO()) == 1  # asked for, and not there


def test_the_bridge_gives_the_same_log_as_qmp(tmp_path: Path) -> None:
    """M3a's criterion on the fake: the same day over QMP and over the bridge."""
    project, flash = _example(tmp_path)
    texts = {}
    for link in ("qmp", "bridge"):
        out = io.StringIO()
        opts = Options(project=project, days=1, qemu=str(FAKE_QEMU), flash=flash,
                       out=tmp_path / link, link=link)  # fmt: skip
        assert run(opts, out=out) == 0, out.getvalue()
        texts[link] = out.getvalue()

    # The energy model needs the bridge's power states: its battery check is only
    # evaluated there (M3b); everything else is the same
    def without_energy(folder: Path) -> list[dict]:
        return [
            e for e in runcompare.load(folder)
            if not (e["kind"] == "check" and e["check"].startswith("batterie."))
        ]  # fmt: skip

    result = runcompare.compare(
        without_energy(tmp_path / "qmp"), without_energy(tmp_path / "bridge")
    )
    assert result.same, "\n".join(str(d) for d in result.differences)
    assert result.largest_ns == 0
    assert "  link      bridge (--link)" in texts["bridge"]
    events = _events(tmp_path / "bridge")
    assert events[0]["link"] == "bridge"
    # Power states come only over the bridge, in the log but not on screen
    power = [(e["time"], e["cpu"]) for e in events if e["kind"] == "power"]
    assert power[:3] == [
        ("day 1 00:00:02.000", "sleep"),
        ("day 1 06:00:00.000", "run"),
        ("day 1 06:00:02.000", "sleep"),
    ], power
    assert "CPU sleep" not in texts["bridge"]
    assert not [e for e in _events(tmp_path / "qmp") if e["kind"] == "power"]


PVGIS_CSV = """Latitude (decimal degrees):\t45.000
Longitude (decimal degrees):\t0.500
Slope: 30 deg. 
Azimuth: 0 deg. 
time,G(i),H_sun,T2m,WS10m,Int
{rows}
 G(i): Global irradiance on the inclined plane (plane of the array) (W/m2)
"""


def _pvgis(folder: Path) -> None:
    """A year of hours: 600 W/m² from 08:00 to 16:00 UTC, night otherwise."""
    rows = []
    for day in range(366):
        date = datetime(2020, 1, 1, tzinfo=UTC) + timedelta(days=day)
        for hour in range(24):
            g = 600.0 if 8 <= hour < 16 else 0.0
            rows.append(f"{date:%Y%m%d}:{hour:02d}10,{g},10.0,5.0,2.0,0.0")
    (folder / "weather").mkdir(exist_ok=True)
    (folder / "weather" / "pvgis.csv").write_text(PVGIS_CSV.format(rows="\n".join(rows)))


def test_the_energy_model_follows_the_battery(tmp_path: Path) -> None:
    """M3b on the fake: the power states, the panel and the weather make the battery
    curve; the firmware reads the battery through the bridge's ADC."""
    project, flash = _example(tmp_path)
    _pvgis(project)
    out = io.StringIO()
    opts = Options(project=project, days=4, qemu=str(FAKE_QEMU), flash=flash,
                   out=tmp_path / "log", serial=True)  # fmt: skip
    assert run(opts, out=out) == 0, out.getvalue()
    text = out.getvalue()
    assert "  energy    batterie 100 %, panel 1 W (pvgis.csv), not calibrated" in text
    assert "  ok      batterie.voltage > 3.3 V always: lowest " in text
    assert "not calibrated: datasheet currents" in text
    curve = (tmp_path / "log" / "energy.csv").read_text().splitlines()
    assert curve[0].startswith("t_ns,time,soc_pct,voltage_v")
    assert len(curve) == 1 + 1 + 4 * 24  # the start, then hour by hour
    rows = [line.split(",") for line in curve[1:]]
    sun = {r[1][6:8]: float(r[6]) for r in rows if r[1].startswith("day 1 1")}
    assert sun["10"] == 600.0  # 09:00 UTC, before the overcast days
    # Overcast from day 3 00:00 (Paris) for 72 h: 15 % of the sunshine
    day3 = [float(r[6]) for r in rows if r[1].startswith("day 3 1")]
    assert max(day3) == 90.0
    events = _events(tmp_path / "log")
    summary = next(e for e in events if e["kind"] == "energy")
    assert summary["wakes"] >= 20 and summary["calibrated"] is False
    assert 3.9 < summary["min_voltage"] < 4.2
    # The firmware's reading (the fake prints it at each wake-up) is the cell's voltage
    batteries = [float(e["line"].split()[1]) for e in events
                 if e["kind"] == "firmware" and e["line"].startswith("Batterie")]  # fmt: skip
    assert batteries and all(abs(v - 4.2) < 0.06 for v in batteries), batteries
    assert not any("weather.overcast" in line for line in text.splitlines() if "later" in line)


def test_a_stuck_emulator_is_stopped_over_the_bridge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, flash = _example(tmp_path)
    monkeypatch.setenv("FAKE_QEMU_STALL", "3")
    out = io.StringIO()
    opts = Options(project=project, days=1, qemu=str(FAKE_QEMU), flash=flash,
                   out=tmp_path / "l", link="bridge", stall_s=1.0)  # fmt: skip
    assert run(opts, out=out) == 1
    assert "The simulation is stuck at day 1 06:00:02.000" in out.getvalue()


def test_a_broker_on_this_computer_sees_nothing(tmp_path: Path) -> None:
    """Critical finding 2, now with a closed network (M2a): a broker on 1883 of this
    computer (Mosquitto, Home Assistant...) no longer stops the run, and gets nothing."""
    project, flash = _example(tmp_path)
    seen: list[mqtt.Message] = []
    pc_broker = mqtt.Broker(seen.append)
    try:
        pc_broker.start(1883)
    except OSError:
        pytest.skip("port 1883 is taken on this computer")
    try:
        out = io.StringIO()
        opts = Options(
            project=project, days=0.3, qemu=str(FAKE_QEMU), flash=flash, out=tmp_path / "l"
        )
        assert run(opts, out=out) == 0, out.getvalue()
        assert "domiot's built-in broker, Docker not found, at 192.168.4.2:1883" in out.getvalue()
        assert sum(e["kind"] == "mqtt" for e in _events(tmp_path / "l")) == 2
        assert seen == []
    finally:
        pc_broker.close()


def test_two_runs_at_once_each_see_their_own_messages(tmp_path: Path) -> None:
    import threading

    results: dict[str, tuple[int, str]] = {}

    def one(name: str) -> None:
        project, flash = _example(tmp_path / name)
        out = io.StringIO()
        opts = Options(
            project=project, days=0.3, qemu=str(FAKE_QEMU), flash=flash, out=tmp_path / name / "l"
        )
        results[name] = (run(opts, out=out), out.getvalue())

    threads = [threading.Thread(target=one, args=(n,)) for n in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    for name in ("a", "b"):
        code, text = results[name]
        assert code == 0, text
        mqtt_events = [e for e in _events(tmp_path / name / "l") if e["kind"] == "mqtt"]
        assert len(mqtt_events) == 2, mqtt_events  # its own two wake-ups, not the other's


def test_ntp_gives_the_simulated_date(tmp_path: Path) -> None:
    project, flash = _example(tmp_path)
    out = io.StringIO()
    opts = Options(project=project, days=0.3, qemu=str(FAKE_QEMU), flash=flash, out=tmp_path / "l")
    assert run(opts, out=out) == 0, out.getvalue()
    assert "  NTP       192.168.4.2:123 answers with the simulated date" in out.getvalue()
    events = _events(tmp_path / "l")
    lines = [e["line"] for e in events if e["kind"] == "firmware"]
    # The scenario starts on 2027-01-11 at midnight in Paris; the request left 2 s later
    assert "[domiot] ntp=2027-01-10T23:00:02Z" in lines, lines
    assert [e["t_ns"] for e in events if e["kind"] == "ntp"] == [2 * S]


@pytest.mark.skipif(services.docker() is None, reason="Docker does not answer")
def test_mosquitto_in_docker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()  # the real services.docker()
    project, flash = _example(tmp_path)
    out = io.StringIO()
    opts = Options(
        project=project,
        days=0.3,
        qemu=str(FAKE_QEMU),
        flash=flash,
        out=tmp_path / "l",
        broker="mosquitto",
        home_assistant="none",
    )
    assert run(opts, out=out) == 0, out.getvalue()
    assert "Mosquitto in Docker (domiot-" in out.getvalue()
    mqtt_events = [e for e in _events(tmp_path / "l") if e["kind"] == "mqtt"]
    assert len(mqtt_events) == 2, out.getvalue()
    assert mqtt_events[0]["payload"] == '{"evenement": "demarrage", "reveils": 1}'
    # Every container and network of the run is gone
    left = subprocess.run(
        ["docker", "ps", "-a", "-q", "--filter", "label=domiot"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert left.stdout.strip() == ""


@pytest.mark.skipif(
    services.docker() is None or not (os.environ.get("DOMIOT_HA_IMAGE") or os.environ.get("CI")),
    reason="Docker does not answer, or no Home Assistant image (DOMIOT_HA_IMAGE, or CI builds it)",
)
def test_home_assistant_on_the_simulated_clock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M2b: the run's Home Assistant, in Docker on the simulated clock, gets the
    firmware's messages through the run's Mosquitto and notifies the new mail at the
    simulated time of the flap."""
    monkeypatch.undo()  # the real services.docker()
    monkeypatch.setenv("FAKE_QEMU_MAILBOX", "1")  # the real firmware's messages
    project, flash = _example(tmp_path)
    out = io.StringIO()
    opts = Options(project=project, days=0.5, qemu=str(FAKE_QEMU), flash=flash, out=tmp_path / "l")
    assert run(opts, out=out) == 0, out.getvalue()
    text = out.getvalue()
    assert "  HA        2026.12.1 in Docker (domiot-" in text, text
    assert "  ok      ha_notification within 30s after reed_trappe.open: 1 of 1" in text, text
    notes = [e for e in _events(tmp_path / "l") if e["kind"] == "ha"]
    assert [n["notification_id"] for n in notes] == ["domiot_nouveau_courrier"], notes
    flap = 10 * 3600 + 12 * 60  # day 1 10:12, when the flap opens
    assert flap * S <= notes[0]["t_ns"] < (flap + 3) * S, notes
    assert notes[0]["message"] == "Du courrier vient d'arriver (1 en attente)."
    assert (tmp_path / "l" / "home-assistant.log").exists()
    left = subprocess.run(
        ["docker", "ps", "-a", "-q", "--filter", "label=domiot"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert left.stdout.strip() == ""


def test_no_broker_refuses_the_connections(tmp_path: Path) -> None:
    project, flash = _example(tmp_path)
    out = io.StringIO()
    opts = Options(
        project=project,
        days=0.3,
        qemu=str(FAKE_QEMU),
        flash=flash,
        out=tmp_path / "log",
        broker="none",
    )
    assert run(opts, out=out) == 0, out.getvalue()
    lines = [e["line"] for e in _events(tmp_path / "log") if e["kind"] == "firmware"]
    assert "[domiot] mqtt=echec broker" in lines and "[domiot] mqtt=ok" not in lines
    assert "connections to 192.168.4.2:1883 are refused" in out.getvalue()


def test_qemu_messages_are_shown_when_it_does_not_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, flash = _example(tmp_path)
    monkeypatch.setenv(
        "FAKE_QEMU_FAIL", "qemu-system-riscv32: -M esp32c3-picsimlab: unsupported machine type"
    )
    err = io.StringIO()
    opts = Options(project=project, days=1, qemu=str(FAKE_QEMU), flash=flash, out=tmp_path / "l")
    with contextlib.redirect_stderr(err):
        assert run(opts, out=io.StringIO()) == 1
    assert "Cannot start: the emulator stopped at start-up (exit code 1)" in err.getvalue()
    assert "| qemu-system-riscv32: -M esp32c3-picsimlab: unsupported machine type" in (
        err.getvalue()
    )
    assert "unsupported machine type" in (tmp_path / "l" / "qemu.log").read_text("utf-8")


def test_a_missing_library_comes_with_the_packages_to_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, flash = _example(tmp_path)
    monkeypatch.setenv(
        "FAKE_QEMU_FAIL",
        "qemu-system-riscv32: error while loading shared libraries: libSDL2-2.0.so.0: "
        "cannot open shared object file: No such file or directory",
    )
    err = io.StringIO()
    opts = Options(project=project, days=1, qemu=str(FAKE_QEMU), flash=flash, out=tmp_path / "l")
    with contextlib.redirect_stderr(err):
        assert run(opts, out=io.StringIO()) == 1
    assert "| qemu-system-riscv32: error while loading shared libraries: libSDL2" in (
        err.getvalue()
    )
    assert "sudo apt install libpixman-1-0 libgcrypt20 libsdl2-2.0-0" in err.getvalue()


def test_a_crash_shows_qemu_messages_and_the_last_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, flash = _example(tmp_path)
    monkeypatch.setenv("FAKE_QEMU_CRASH", "3")
    out = io.StringIO()
    opts = Options(project=project, days=1, qemu=str(FAKE_QEMU), flash=flash, out=tmp_path / "l")
    assert run(opts, out=out) == 1
    text = out.getvalue()
    assert "The emulator stopped (exit code 3). Its last messages:" in text, text
    assert "| fake QEMU: guest crash" in text
    assert "Last serial lines:" in text and "| [domiot] deep sleep" in text


def test_details_show_every_step(tmp_path: Path) -> None:
    project, flash = _example(tmp_path)
    out = io.StringIO()
    opts = Options(project=project, days=0.3, qemu=str(FAKE_QEMU), flash=flash, out=tmp_path / "l")
    opts.details = True
    assert run(opts, out=out) == 0, out.getvalue()
    lines = out.getvalue().splitlines()
    assert "day 1 00:00:02.000  firmware  wake=demarrage" in lines
    assert (
        "day 1 00:00:02.000  chip      deep-sleep, wakes in 6 h (day 1 06:00:00.000) "
        "or when GPIO3/GPIO5 goes high"
    ) in lines
    assert "day 1 06:00:00.000  wake      timer, from deep sleep" in lines


def test_a_stuck_emulator_is_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The watchdog (finding 20): QEMU answers but its clock no longer moves."""
    project, flash = _example(tmp_path)
    monkeypatch.setenv("FAKE_QEMU_STALL", "3")  # the third resume runs nothing
    out = io.StringIO()
    opts = Options(project=project, days=1, qemu=str(FAKE_QEMU), flash=flash, out=tmp_path / "l")
    opts.stall_s = 1.0
    started = time.monotonic()
    assert run(opts, out=out) == 1
    assert time.monotonic() - started < 20
    text = out.getvalue()
    assert "The simulation is stuck at day 1 06:00:02.000: the virtual clock has not " in text
    assert "--stall sets how long to wait" in text
    assert "Last serial lines:" in text
    stall = [e for e in _events(tmp_path / "l") if e["kind"] == "stall"]
    assert len(stall) == 1 and stall[0]["time"] == "day 1 06:00:02.000"


def test_the_project_network_names_the_access_point(tmp_path: Path) -> None:
    project, flash = _example(tmp_path)
    config = project / "domiot.yaml"
    config.write_text(
        config.read_text("utf-8") + "wifi: {ssid: MaBox, channel: 6}\n", encoding="utf-8"
    )
    out = io.StringIO()
    opts = Options(project=project, days=0.1, qemu=str(FAKE_QEMU), flash=flash, out=tmp_path / "l")
    assert run(opts, out=out) == 0, out.getvalue()
    assert "  Wi-Fi     access point 'MaBox', open, channel 6" in out.getvalue()
    events = _events(tmp_path / "l")
    assert events[0]["wifi_ssid"] == "MaBox"
    # The emulator got it (the stand-in prints what the firmware would see)
    assert "[domiot] ssid=MaBox" in [e.get("line") for e in events]


def test_a_failed_check_fails_the_run(tmp_path: Path) -> None:
    project, flash = _example(tmp_path)
    scenario = project / "scenarios" / "semaine.yaml"
    text = scenario.read_text("utf-8").replace(
        "mqtt_message within 30s after reed_porte.open",
        "mqtt_message within 1s after reed_porte.open",  # the stand-in takes 2 s
    )
    scenario.write_text(text, encoding="utf-8")
    out = io.StringIO()
    opts = Options(project=project, days=1, qemu=str(FAKE_QEMU), flash=flash, out=tmp_path / "l")
    assert run(opts, out=out) == 1
    lines = out.getvalue().splitlines()
    assert (
        "  FAILED  mqtt_message within 1s after reed_porte.open: "
        "0 of 1, the first miss at day 1 18:30:00.000"
    ) in lines
    assert lines[-1] == "1 check failed."
    events = _events(tmp_path / "l")
    assert events[-1]["kind"] == "end"  # the checks come before the end
    failed = [e for e in events if e["kind"] == "check" and e["status"] == "failed"]
    assert [e["check"] for e in failed] == ["mqtt_message within 1s after reed_porte.open"]


def test_actions_that_wait_say_for_what() -> None:
    project = {
        "parts": [
            *PROJECT["parts"],
            {"id": "secteur", "type": "usb_power"},
            {"id": "sonde", "type": "ma_sonde"},  # a custom part of parts/
        ]
    }
    scenario = {
        "events": [
            *SEMAINE["events"],
            {"at": "day 2 12:00", "do": "secteur.unplug"},
            {"at": "day 2 13:00", "do": "sonde.heat"},
        ]
    }
    _, later = plan(project, expand(scenario, 3 * DAY))
    assert {
        need: [a.ref for a in actions] for need, actions in later_by_need(project, later).items()
    } == {
        "the energy model (M3b)": ["secteur.unplug", "weather.overcast"],
        "the sensor bridge (M3a)": ["sonde.heat"],
    }
    weather = [a for a in later if a.target == "weather"]
    assert _actions_text(weather) == "weather.overcast (for 72 h)"


def test_i2c_parts_ride_the_bridge(tmp_path: Path) -> None:
    """M8: a project with I2C parts sends their tables over the bridge, and says so."""
    project, flash = _example(tmp_path)
    yaml_path = project / "domiot.yaml"
    text = yaml_path.read_text(encoding="utf-8")
    text = text.replace("parts:\n", "buses:\n  i2c0: {type: i2c, sda: GPIO6, scl: GPIO7}\n"
                        "parts:\n  - {id: thermo, type: aht20, bus: i2c0}\n"
                        "  - {id: ecran, type: ssd1306, bus: i2c0}\n", 1)  # fmt: skip
    yaml_path.write_text(text, encoding="utf-8")
    out = io.StringIO()
    opts = Options(project=project, days=1, qemu=str(FAKE_QEMU), flash=flash,
                   out=tmp_path / "run")  # fmt: skip
    assert run(opts, out=out) == 0, out.getvalue()
    assert "  sensors   thermo (aht20 0x38), ecran (ssd1306 0x3c)" in out.getvalue()
    assert (tmp_path / "run" / "display-ecran.png").read_bytes().startswith(b"\x89PNG")
    # The stand-in lit the screen and drew its top row
    [frame] = [e for e in _events(tmp_path / "run") if e["kind"] == "display"][-1:]
    assert frame["part"] == "ecran" and frame["on"] and frame["bits"].startswith("ff" * 16)
    # Over QMP the parts are not played, and the header says why
    out = io.StringIO()
    opts = Options(project=project, days=1, qemu=str(FAKE_QEMU), flash=flash,
                   out=tmp_path / "qmp", link="qmp")  # fmt: skip
    assert run(opts, out=out) == 0, out.getvalue()
    assert "  sensors   none: the sensors are played over the bridge" in out.getvalue()


def test_outputs_ride_the_bridge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """M9: the firmware's GPIO, PWM and RMT outputs reach the parts on those pins, the
    timeline says what changed and the LCD's text is kept."""
    monkeypatch.setenv("FAKE_QEMU_OUTPUTS", "1")
    project, flash = _example(tmp_path)
    yaml_path = project / "domiot.yaml"
    text = yaml_path.read_text(encoding="utf-8")
    text = text.replace("parts:\n", "buses:\n  i2c0: {type: i2c, sda: GPIO6, scl: GPIO7}\n"
                        "parts:\n  - {id: veilleuse, type: led, pin: GPIO1}\n"
                        "  - {id: ruban, type: ws2812, pin: GPIO0, count: 3}\n"
                        "  - {id: afficheur, type: lcd1602, bus: i2c0}\n", 1)  # fmt: skip
    yaml_path.write_text(text, encoding="utf-8")
    out = io.StringIO()
    opts = Options(project=project, days=1, qemu=str(FAKE_QEMU), flash=flash,
                   out=tmp_path / "run", details=True)  # fmt: skip
    assert run(opts, out=out) == 0, out.getvalue()
    shown = out.getvalue()
    assert "  outputs   veilleuse (led GPIO1), ruban (ws2812 GPIO0), led (led GPIO10)" in shown
    changes = {e["part"]: e for e in _events(tmp_path / "run") if e["kind"] == "output"}
    assert changes["led"]["shows"] == "on"  # the example's own LED
    assert changes["veilleuse"]["shows"] == "25 %"
    assert changes["ruban"]["leds"] == ["#ff0000", "#0000ff", "#000000"]
    assert "output    ruban 2 of 3 lit, #ff0000 and others" in shown
    lcd = (tmp_path / "run" / "display-afficheur.txt").read_text(encoding="utf-8")
    assert lcd.splitlines()[0].rstrip() == "Hi"
