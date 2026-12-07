import pytest
from yaml.constructor import ConstructorError

from domiot import yaml12


def test_yaml_1_1_conversions_are_gone():
    data = yaml12.load("at: 10:12\nstart: 2027-01-11\nanswer: yes\nmode: on\noctal: 010\n")
    assert data == {
        "at": "10:12",
        "start": "2027-01-11",
        "answer": "yes",
        "mode": "on",
        "octal": 10,
    }


def test_yaml_1_2_core_types():
    data = yaml12.load("a: true\nb: null\nc: 0x1F\nd: 0o17\ne: 1.5e3\nf: -3\ng: ~\n")
    assert data == {"a": True, "b": None, "c": 31, "d": 15, "e": 1500.0, "f": -3, "g": None}


def test_duplicate_keys_are_rejected():
    with pytest.raises(ConstructorError, match="duplicate key 'a' \\(first on line 1\\)"):
        yaml12.load("a: 1\nb: 2\na: 3\n")


def test_line_of():
    data = yaml12.load("name: x\nparts:\n  - id: a\n  - id: b\n    pin: GPIO3\n")
    assert yaml12.line_of(data, ["name"]) == 1
    assert yaml12.line_of(data, ["parts", 1]) == 4
    assert yaml12.line_of(data, ["parts", 1, "pin"]) == 5
    assert yaml12.line_of(data, ["parts", 7]) == 2
