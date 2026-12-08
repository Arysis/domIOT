"""domiot run: scenario expansion, flash image, MQTT broker, and the orchestrator
driving a stand-in for the emulator (tests/fake_qemu.py)."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import socket
import struct
import subprocess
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


def test_default_platformio_env() -> None:
    assert emulator.default_env(EXAMPLE / "firmware") == "esp32-c3"


def test_rom_next_to_the_emulator_is_found(tmp_path: Path) -> None:
    qemu = tmp_path / "qemu-system-riscv32"
    qemu.write_bytes(b"")
    (tmp_path / "esp32c3-rom.bin").write_bytes(b"")
    cmd = emulator.qemu_command(qemu, Path("f.bin"), Path("e.efuse"), 4444)
    assert cmd[cmd.index("-L") + 1] == str(tmp_path)
    assert "tcp:127.0.0.1:4444,server=on,wait=off" in cmd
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


def _port_free(port: int) -> bool:
    try:
        with socket.socket() as s:
            s.bind(("127.0.0.1", port))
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


needs_port_1883 = pytest.mark.skipif(
    not _port_free(1883), reason="port 1883 is taken on this computer (an MQTT broker?)"
)


@needs_port_1883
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
    assert "deep-sleep, wakes in 6 h" in text
    assert "not simulated before the energy model (M3)" not in text  # no weather on day 1
    # Each message at the time the firmware sent it, not when domiot read it (the
    # machine has gone on, even slept, by then)
    wakes = [e["t_ns"] for e in events if e["kind"] == "firmware" and "wake=" in e["line"]]
    assert [e["t_ns"] for e in events if e["kind"] == "mqtt"] == wakes
    assert "Done: 1 day(s) simulated" in text


def test_run_refuses_when_port_1883_is_taken(tmp_path: Path) -> None:
    project, flash = _example(tmp_path)
    holder = None
    if _port_free(1883):  # take it, as Mosquitto or another run would
        holder = socket.socket()
        holder.bind(("127.0.0.1", 1883))
        holder.listen()
    try:
        for broker in (True, False):
            err = io.StringIO()
            opts = Options(
                project=project,
                days=1,
                qemu=str(FAKE_QEMU),
                flash=flash,
                out=tmp_path / "log",
                broker=broker,
            )
            with contextlib.redirect_stderr(err):
                assert run(opts, out=io.StringIO()) == 1
            assert "port 1883 is already in use" in err.getvalue()
            assert "real Home Assistant" in err.getvalue()
    finally:
        if holder is not None:
            holder.close()


@needs_port_1883
def test_no_broker_holds_the_port_shut(tmp_path: Path) -> None:
    project, flash = _example(tmp_path)
    out = io.StringIO()
    opts = Options(
        project=project,
        days=0.3,
        qemu=str(FAKE_QEMU),
        flash=flash,
        out=tmp_path / "log",
        broker=False,
    )
    assert run(opts, out=out) == 0, out.getvalue()
    lines = [e["line"] for e in _events(tmp_path / "log") if e["kind"] == "firmware"]
    assert "[domiot] mqtt=echec broker" in lines and "[domiot] mqtt=ok" not in lines
    assert "port 1883 held shut" in out.getvalue()


@needs_port_1883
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


@needs_port_1883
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
