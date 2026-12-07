"""domiot run: scenario expansion, flash image, MQTT broker, and the orchestrator
driving a stand-in for the emulator (tests/fake_qemu.py)."""

from __future__ import annotations

import io
import json
import os
import shutil
import socket
import stat
import struct
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

from domiot import broker as mqtt
from domiot import emulator
from domiot.run import Options, plan, rest_levels, run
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


def test_flash_image_layout(tmp_path: Path) -> None:
    for name, byte in (("bootloader.bin", 1), ("partitions.bin", 2), ("firmware.bin", 4)):
        (tmp_path / name).write_bytes(bytes([byte]) * 16)
    (tmp_path / "boot_app0.bin").write_bytes(b"\x03" * 16)
    out = tmp_path / "flash.bin"
    emulator.merge_flash(tmp_path, out, tmp_path / "boot_app0.bin")
    image = out.read_bytes()
    assert len(image) == 4 * 1024 * 1024
    assert image[0] == 1 and image[0x8000] == 2 and image[0xE000] == 3 and image[0x10000] == 4
    assert image[0x10010] == 0xFF
    with pytest.raises(emulator.SetupError, match="boot_app0.bin"):
        emulator.merge_flash(tmp_path, out, None)


def test_efuse_matches_the_ci_tool(tmp_path: Path) -> None:
    emulator.make_efuse(tmp_path / "a.efuse")
    tool = ROOT / "tools" / "phase0" / "make_efuse_c3.py"
    os.system(f'"{sys.executable}" "{tool}" "{tmp_path / "b.efuse"}" > {os.devnull}')
    assert (tmp_path / "a.efuse").read_bytes() == (tmp_path / "b.efuse").read_bytes()


def test_default_platformio_env() -> None:
    assert emulator.default_env(EXAMPLE / "firmware") == "esp32-c3"


def test_rom_next_to_the_emulator_is_found(tmp_path: Path) -> None:
    qemu = tmp_path / "qemu-system-riscv32"
    qemu.write_bytes(b"")
    (tmp_path / "esp32c3-rom.bin").write_bytes(b"")
    cmd = emulator.qemu_command(qemu, Path("f.bin"), Path("e.efuse"), 4444)
    assert cmd[cmd.index("-L") + 1] == str(tmp_path)
    assert "tcp:127.0.0.1:4444,server=on,wait=off" in cmd
    assert emulator.find_qemu(str(tmp_path)) == qemu
    with pytest.raises(emulator.SetupError, match="not found"):
        emulator.find_qemu(str(tmp_path / "nothing"))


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


@pytest.mark.skipif(os.name == "nt", reason="the stand-in emulator is a shell script")
def test_run_drives_the_machine_on_the_scenario(tmp_path: Path) -> None:
    project = tmp_path / "boite"
    shutil.copytree(EXAMPLE, project, ignore=shutil.ignore_patterns("firmware"))
    (project / "firmware").mkdir()
    fake = tmp_path / "qemu-system-riscv32"
    fake.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "{ROOT / "tests" / "fake_qemu.py"}" "$@"\n'
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    flash = tmp_path / "flash.bin"
    flash.write_bytes(b"\xff")
    out = io.StringIO()
    started = time.monotonic()
    code = run(
        Options(project=project, days=1, qemu=str(fake), flash=flash, out=tmp_path / "log"),
        out=out,
    )
    text = out.getvalue()
    assert code == 0, text
    assert time.monotonic() - started < 30
    events = [
        json.loads(line)
        for line in (tmp_path / "log" / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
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
    assert events[-1]["kind"] == "end" and events[-1]["t_ns"] == DAY
    assert events[0]["wall"] == "2027-01-11T00:00:00.000+01:00"
    assert "deep-sleep, wakes in 6 h" in text
    assert "not simulated before the energy model (M3)" not in text  # no weather on day 1
    if "built-in broker" in text:  # port 1883 was free
        assert sum(1 for e in events if e["kind"] == "mqtt") == 8
    assert "Done: 1 day(s) simulated" in text
