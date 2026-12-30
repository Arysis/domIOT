from pathlib import Path

import pytest

from domiot import yaml12
from domiot.cli import main
from domiot.emulator import default_env
from domiot.newproject import NewProjectError, create, device_name
from domiot.project import check_project


@pytest.mark.parametrize("chip", ["c3", "s3"])
def test_a_new_project_passes_the_strict_check(tmp_path: Path, chip: str) -> None:
    dest = tmp_path / "Mon Capteur"
    create(dest, chip=chip)
    result = check_project(str(dest))
    assert not result.issues, [str(i) for i in result.issues]
    project = yaml12.load((dest / "domiot.yaml").read_text(encoding="utf-8"))
    assert project["name"] == "mon-capteur"
    firmware = (dest / "mon-capteur.yaml").read_text(encoding="utf-8")
    assert "name: mon-capteur" in firmware
    assert ("ethernet:" in firmware) == (chip == "s3")
    assert (dest / "components" / "openeth_s3" / "__init__.py").is_file() == (chip == "s3")
    assert list(result.scenarios) == ["essai"]


def test_each_new_project_has_its_own_key(tmp_path: Path) -> None:
    create(tmp_path / "a")
    create(tmp_path / "b")
    key = [
        line
        for p in ("a/a.yaml", "b/b.yaml")
        for line in (tmp_path / p).read_text(encoding="utf-8").splitlines()
        if "key:" in line
    ]
    assert len(key) == 2 and key[0] != key[1]


def test_new_refuses_a_folder_that_is_not_empty(tmp_path: Path) -> None:
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "f").write_text("", encoding="utf-8")
    with pytest.raises(NewProjectError, match="not empty"):
        create(tmp_path / "x")
    with pytest.raises(NewProjectError, match="device name"):
        create(tmp_path / "y", name="Pas Bon")


def test_device_names_come_from_the_folder() -> None:
    assert device_name(Path("Ma_Station Météo")) == "ma-station-m-t-o"
    assert device_name(Path("___")) == "mon-projet"


def test_the_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["new", str(tmp_path / "salon"), "--chip", "s3"]) == 0
    assert "esp32-s3-devkitc-1" in capsys.readouterr().out
    assert main(["check", "--strict", str(tmp_path / "salon")]) == 0
    assert main(["new", str(tmp_path / "salon")]) == 1


@pytest.mark.parametrize("chip", ["c3", "s3", "esp32", "uno", "nano", "mega", "pico", "esp8266"])
def test_a_new_cpp_project_is_the_usual_one(tmp_path: Path, chip: str) -> None:
    dest = tmp_path / "lampe"
    create(dest, chip=chip, firmware="arduino")
    result = check_project(dest)
    messages = [str(i) for i in result.issues]
    if chip == "esp8266":  # a warning: it is for the real board
        assert "is not simulated" in messages.pop()
    assert not messages
    assert result.scenarios == {}  # none is needed: the parts are played by hand
    files = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file())
    assert files == [
        ".gitignore", "README.md", "domiot.yaml",
        "firmware/platformio.ini", "firmware/src/main.cpp",
    ]  # fmt: skip
    code = (dest / "firmware/src/main.cpp").read_text(encoding="utf-8")
    parts = yaml12.load((dest / "domiot.yaml").read_text(encoding="utf-8"))["parts"]
    pins = [p["pin"].removeprefix("GPIO").removeprefix("D") for p in parts]
    assert f"BOUTON = {pins[0]};" in code and f"VOYANT = {pins[1]};" in code
    env = {"c3": "esp32-c3", "s3": "esp32-s3", "nano": "nanoatmega328", "mega": "megaatmega2560"}
    env |= {"pico": "rpipico", "esp8266": "nodemcuv2"}
    assert default_env(dest / "firmware") == env.get(chip, chip)


def test_a_template_exists_or_says_so(tmp_path: Path) -> None:
    with pytest.raises(NewProjectError, match="no esphome template for 'esp32'"):
        create(tmp_path / "a", chip="esp32")
    with pytest.raises(NewProjectError, match="no template for 'rust'"):
        create(tmp_path / "a", firmware="rust")
    assert not (tmp_path / "a").exists()


def test_the_command_in_cpp(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["new", str(tmp_path / "lampe"), "--firmware", "arduino"]) == 0
    assert "main.cpp" in capsys.readouterr().out


def test_a_pico_prints_decimals(tmp_path: Path) -> None:
    """Its small printf writes nothing for %.1f unless the program asks for the decimals."""
    create(tmp_path / "p", chip="pico", firmware="arduino")
    ini = (tmp_path / "p" / "firmware" / "platformio.ini").read_text(encoding="utf-8")
    assert "-Wl,-u,_printf_float" in ini
