"""The voice assistant's parts (M11): the microphone's sounds, the speaker's WAV,
the say_<sound> actions and the ha_state of <entity> check."""

from __future__ import annotations

import shutil
import struct
import wave
from pathlib import Path

import pytest

from domiot import runchecks
from domiot import scenario as grammar
from domiot.parts import Env, microphone, speaker
from domiot.project import check_project
from domiot.run import plan
from domiot.timeline import Action

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "assistant-vocal"
NS = 1_000_000_000


def write_wav(path: Path, samples: list[int], rate: int = 16000, channels: int = 1) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def test_the_microphone_reads_mono_and_mixes_stereo(tmp_path):
    write_wav(tmp_path / "mono.wav", [1, -2, 3], rate=8000)
    write_wav(tmp_path / "stereo.wav", [10, 20, -10, -30], channels=2)
    mic = microphone.Model(
        {"id": "m", "type": "microphone", "_folder": str(tmp_path),
         "sounds": {"a": "mono.wav", "b": "stereo.wav"}},
        Env(world=None),  # type: ignore[arg-type]
    )  # fmt: skip
    assert mic.sound("say_a") == (8000, struct.pack("<3h", 1, -2, 3))
    assert mic.sound("say_b") == (16000, struct.pack("<2h", 15, -20))
    assert mic.sound("say_c") is None and mic.sound("press") is None


def test_a_wav_that_is_not_16_bit_is_refused(tmp_path):
    with wave.open(str(tmp_path / "x.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(1)
        w.setframerate(8000)
        w.writeframes(b"\x80" * 10)
    with pytest.raises(microphone.SoundError, match="16-bit"):
        microphone.read_wav(tmp_path / "x.wav")


def test_the_speaker_puts_the_silences_back(tmp_path):
    spk = speaker.Model({"id": "hp", "type": "speaker"}, Env(world=None))  # type: ignore[arg-type]
    assert spk.text() == "silent"
    tone = struct.pack("<4h", 1, 2, 3, 4)
    assert spk.i2s(NS, 1000, 16, 1, tone)
    assert spk.i2s(NS + NS // 100, 1000, 16, 1, tone)  # 10 ms later: 6 frames of silence
    assert not spk.i2s(NS * 2, 8000, 16, 1, tone)  # another format: left out
    assert spk.wav() == tone + bytes(12) + tone
    assert spk.text() == "played 0.0 s" and spk.played_ns == 8_000_000
    path = spk.save(tmp_path)
    assert path is not None and path.name == "speaker-hp.wav"
    with wave.open(str(path)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getnframes()) == (1000, 1, 14)


def test_the_example_checks_and_its_sound_is_planned(tmp_path):
    result = check_project(EXAMPLE)
    assert not result.errors, result.errors
    project = result.project
    for part in project["parts"]:
        if part["type"] == "microphone":
            part["_folder"] = str(EXAMPLE)
    action = Action(5 * NS, 0, "micro", "say_allume", 0)
    on_pins, later = plan(project, [action])
    assert not later
    port, rate, samples = on_pins[0].sound
    assert (port, rate) == (0, 16000) and len(samples) > 16000


def test_say_needs_a_sound_of_the_microphone(tmp_path):
    folder = tmp_path / "p"
    shutil.copytree(EXAMPLE, folder, ignore=shutil.ignore_patterns(".esphome", ".domiot"))
    salon = folder / "scenarios" / "salon.yaml"
    salon.write_text(salon.read_text().replace("micro.say_allume", "micro.say_eteins"))
    errors = [str(e) for e in check_project(folder).errors]
    assert any("cannot 'say_eteins', it can: say_allume" in e for e in errors), errors
    (folder / "sons" / "allume-la-lumiere.wav").unlink()
    errors = [str(e) for e in check_project(folder).errors]
    assert any("no file 'sons/allume-la-lumiere.wav'" in e for e in errors), errors


def test_ha_state_of_an_entity():
    check = grammar.parse_check("ha_state of light.lumiere within 60s after micro.say_allume")
    assert isinstance(check, grammar.EventCheck)
    assert (check.event, check.entity) == ("ha_state", "light.lumiere")
    applied = [(10 * NS, "micro.say_allume")]

    def results(values):
        return runchecks.evaluate(
            ["ha_state of light.lumiere within 60s after micro.say_allume"], applied, [],
            600 * NS, False, str, ha_times=[], ha_state_times=[20 * NS], ha_values=values,
        )[0].status  # fmt: skip

    assert results({"light.lumiere": [(30 * NS, "on")]}) == "ok"
    assert results({"switch.autre": [(30 * NS, "on")]}) == "failed"
