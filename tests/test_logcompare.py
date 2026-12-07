from domiot.cli import main
from domiot.logcompare import compare, domiot_lines

SIM = """ESP-ROM:esp32c3-api1-20210207
Réveil n° 1 (demarrage), ESP-IDF v5.5.5
[domiot] wake=demarrage pending=0x09
[domiot] event=demarrage
[domiot] mqtt=ok
[domiot] sleep=21600 gpio_mask=0x28 open=0 pending=0x00
[domiot] deep sleep
"""


def test_domiot_lines_ignore_the_rest():
    assert domiot_lines("12:00:01.123 > [domiot] mqtt=ok\r\nnoise\n") == ["mqtt=ok"]


def test_same_run_with_a_sleep_within_tolerance():
    real = SIM.replace("sleep=21600", "sleep=21599").replace("ESP-ROM", "rst:0x1")
    assert compare(SIM, real) == []


def test_differences_are_reported_in_order():
    real = SIM.replace("mqtt=ok", "mqtt=echec broker").replace("[domiot] deep sleep\n", "")
    differences = compare(SIM, real)
    assert [d.index for d in differences] == [3, 5]
    assert differences[0].real == "mqtt=echec broker"
    assert differences[1].real is None


def test_only_sleep_is_tolerant():
    assert compare(SIM, SIM.replace("pending=0x09", "pending=0x08"))
    assert compare(SIM, SIM.replace("sleep=21600", "sleep=21000"))


def test_cli(tmp_path, capsys):
    (tmp_path / "sim.log").write_text(SIM, encoding="utf-8")
    (tmp_path / "real.log").write_text(SIM.replace("event=demarrage", "event=courrier"))
    assert main(["compare-logs", str(tmp_path / "sim.log"), str(tmp_path / "sim.log")]) == 0
    assert "Same 5 [domiot] lines." in capsys.readouterr().out
    assert main(["compare-logs", str(tmp_path / "sim.log"), str(tmp_path / "real.log")]) == 1
    assert "board:     event=courrier" in capsys.readouterr().out
