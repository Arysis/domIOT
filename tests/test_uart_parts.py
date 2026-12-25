"""M17: the parts on a UART (Modbus meter, GPS, MP3 player, Nextion) and the
tables the emulator answers them from."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from domiot import catalogue
from domiot.outputs import Outputs
from domiot.parts import Env, crc16_modbus, model
from domiot.parts.gps import checksum
from domiot.world import World

H = 3600 * 10**9


def _part(type_name: str, world: World | None = None, **fields: object):
    part_type = catalogue.part_types()[type_name]
    assert part_type.model is not None
    env = Env(world or World(None))
    return model(part_type.model)({"id": "p", "type": type_name, **fields}, env)


def test_modbus_crc() -> None:
    # The PZEM-004T's documentation: read 10 input registers of address 1
    assert crc16_modbus(bytes.fromhex("01040000000a")).hex() == "700d"


def test_the_pzem_answers_its_read_from_the_world() -> None:
    world = World({"power": {"points": {"00:00": "0 W", "01:00": "1150 W"}}})
    pzem = _part("pzem004t", world, pins={"rx": "GPIO17", "tx": "GPIO18"})
    table = pzem.device(H)
    reply = table["replies"]["01040000000a700d"]
    assert table["replies"]["f8040000000a6464"] == reply  # the general address
    data = bytes.fromhex(reply)
    assert data[:3] == bytes([1, 4, 20]) and crc16_modbus(data[:-2]) == data[-2:]
    regs = [int.from_bytes(data[3 + 2 * i : 5 + 2 * i], "big") for i in range(10)]
    assert regs[0] == 2300  # 230.0 V
    assert regs[1] | regs[2] << 16 == 5000  # 5 A
    assert regs[3] | regs[4] << 16 == 11500  # 1150.0 W
    assert regs[5] | regs[6] << 16 == round(1150 / 2)  # the ramp over an hour: 575 Wh
    assert (regs[7], regs[8]) == (500, 100)


def test_the_gps_streams_its_sentences_once_a_second() -> None:
    start = datetime(2027, 4, 12, 8, 30, tzinfo=UTC)
    gps = _part("gps", World(None, start), latitude=48.8584, longitude=2.2945)
    table = gps.device(1_500_000_000)
    assert table["period_ms"] == 1000
    lines = bytes.fromhex(table["stream"]).decode().split("\r\n")[:2]
    assert lines[0].startswith("$GPGGA,083001.00,4851.5040,N,00217.6700,E,1,08,")
    assert lines[1].startswith("$GPRMC,083001.00,A,4851.5040,N,00217.6700,E,")
    assert ",120427," in lines[1]
    for line in lines:
        body, star = line[1:].split("*")
        assert checksum(body) == star
    assert gps.device(1_900_000_000) == table  # the same second: the same tables


def _df(command: int, param: int) -> bytes:
    body = bytes([0xFF, 0x06, command, 0x00, param >> 8, param & 0xFF])
    total = (-sum(body)) & 0xFFFF
    return b"\x7e" + body + total.to_bytes(2, "big") + b"\xef"


def test_the_dfplayer_keeps_what_it_was_told() -> None:
    player = _part("dfplayer")
    assert player.text() == "stopped"
    assert not player.receive(0, _df(0x06, 20) + _df(0x03, 4)[:5])  # stopped: unseen
    assert player.receive(1, _df(0x03, 4)[5:])
    assert player.text() == "playing track 4, volume 20"
    assert player.receive(2, _df(0x0E, 0))
    assert player.state() == {"track": 4, "volume": 20, "playing": False, "plays": 1}


def test_the_nextion_answers_and_keeps_its_components() -> None:
    screen = _part("nextion")
    replies = screen.device(0)["replies"]
    assert bytes.fromhex(replies[(b"connect\xff\xff\xff").hex()]).startswith(b"comok ")
    assert replies["ffffff"] == "01ffffff"
    # ESPHome's lines before "connect": a Nextion says 0x1A, which ESPHome skips
    assert replies[(b"boguscommand=0\xff\xff\xff").hex()] == "1affffff"
    assert replies[(b"DRAKJHSUYDGBNCJHGJKSHBDN\xff\xff\xff").hex()] == "1affffff"
    end = b"\xff\xff\xff"
    assert screen.receive(0, b"page 1" + end + b't0.txt="1150 W"' + end + b"n0.val=42" + end)
    assert screen.screen() == "page 1\nn0: 42\nt0: 1150 W"
    assert not screen.receive(1, b"sleep=0" + end)  # nothing a person sees


def test_the_outputs_send_the_tables_when_they_change() -> None:
    project = {"parts": [
        {"id": "compteur", "type": "pzem004t", "pins": {"rx": "GPIO17", "tx": "GPIO18"}},
        {"id": "ecran", "type": "nextion", "uart": 2, "pins": {"rx": "GPIO15", "tx": "GPIO16"}},
    ]}  # fmt: skip
    world = World({"power": {"points": {"00:00": "100 W", "01:00": "200 W"}}})
    outputs = Outputs(project, Env(world))
    assert outputs.raw_uarts() == [1, 2]
    assert outputs.displays() == {}
    sent = []

    class Machine:
        def uart_dev(self, **fields: object) -> None:
            sent.append(fields)

    outputs.feed(Machine(), 0)
    outputs.feed(Machine(), 0)
    assert [f["uart"] for f in sent] == [1, 2]
    outputs.feed(Machine(), H)  # the meter's power moved, the screen's table did not
    assert [f["uart"] for f in sent] == [1, 2, 1]
    changed = outputs.uart(5, 2, b'page 0\xff\xff\xfft0.txt="200 W"\xff\xff\xff')
    assert [p.id for p in changed] == ["ecran"]


@pytest.mark.parametrize("name", ["pzem004t", "gps", "dfplayer", "nextion"])
def test_the_uart_parts_are_in_the_palette(name: str) -> None:
    from domiot import editor

    assert name in editor.catalogue_data()["parts"]
