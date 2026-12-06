"""Loading and checking domIOT project and scenario files (format 1)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

PROJECT_FILE = "domiot.yaml"
SCENARIO_DIR = "scenarios"
WORLD_TARGETS = {"weather"}
BOARD_PREFIX = "board."

_DURATION = re.compile(r"^(\d+(?:\.\d+)?)(us|ms|s|min|h|d)$")
_UNIT_SECONDS = {"us": 1e-6, "ms": 1e-3, "s": 1.0, "min": 60.0, "h": 3600.0, "d": 86400.0}


def parse_duration(text: str) -> float:
    """Return a duration such as '7d' or '250ms' in seconds."""
    match = _DURATION.match(text.strip())
    if not match:
        raise ValueError(f"invalid duration {text!r}")
    return float(match.group(1)) * _UNIT_SECONDS[match.group(2)]


def _schema(name: str) -> dict:
    """Load a JSON schema shipped with the package, or from the source tree."""
    try:
        text = resources.files("domiot").joinpath("schemas", name).read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError):
        text = (Path(__file__).resolve().parents[2] / "schemas" / name).read_text(encoding="utf-8")
    return json.loads(text)


@dataclass
class Issue:
    file: Path
    where: str
    message: str

    def __str__(self) -> str:
        loc = f" at {self.where}" if self.where else ""
        return f"{self.file}{loc}: {self.message}"


@dataclass
class CheckResult:
    project: dict | None = None
    scenarios: dict[str, dict] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues


def _load_yaml(path: Path, result: CheckResult) -> dict | None:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        result.issues.append(Issue(path, "", "file not found"))
        return None
    except yaml.YAMLError as exc:
        result.issues.append(Issue(path, "", f"invalid YAML: {exc}"))
        return None
    if not isinstance(data, dict):
        result.issues.append(Issue(path, "", "expected a mapping at the top level"))
        return None
    return data


def _validate(data: dict, schema_name: str, path: Path, result: CheckResult) -> bool:
    validator = Draft202012Validator(_schema(schema_name))
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
    for err in errors:
        where = "/".join(str(p) for p in err.absolute_path)
        result.issues.append(Issue(path, where, err.message))
    return not errors


def _check_project_semantics(project: dict, path: Path, result: CheckResult) -> set[str]:
    ids: set[str] = set()
    pins: dict[str, str] = {}
    for index, part in enumerate(project.get("parts", [])):
        pid = part["id"]
        if pid in ids:
            result.issues.append(Issue(path, f"parts/{index}/id", f"duplicate part id {pid!r}"))
        ids.add(pid)
        if "pin" in part:
            other = pins.get(part["pin"])
            if other:
                result.issues.append(
                    Issue(path, f"parts/{index}/pin", f"{part['pin']} already used by {other!r}")
                )
            pins[part["pin"]] = pid
    for index, chain in enumerate(project.get("power", [])):
        for node in (n.strip() for n in chain.split("->")):
            if not node.startswith(BOARD_PREFIX) and node not in ids:
                result.issues.append(Issue(path, f"power/{index}", f"unknown part {node!r}"))
    firmware = project.get("firmware", {})
    for kind, rel in firmware.items():
        if not (path.parent / rel).exists():
            result.issues.append(Issue(path, f"firmware/{kind}", f"{rel!r} does not exist"))
    return ids


def _check_scenario_semantics(scenario: dict, ids: set[str], path: Path, result: CheckResult):
    for index, event in enumerate(scenario.get("events", [])):
        target = event["do"].split(".", 1)[0]
        if target not in ids and target not in WORLD_TARGETS:
            result.issues.append(Issue(path, f"events/{index}/do", f"unknown target {target!r}"))


def check_project(folder: str | Path) -> CheckResult:
    """Validate a project folder: domiot.yaml and every file in scenarios/."""
    folder = Path(folder)
    result = CheckResult()
    project_path = folder / PROJECT_FILE
    project = _load_yaml(project_path, result)
    ids: set[str] = set()
    if project is not None and _validate(project, "project.schema.json", project_path, result):
        result.project = project
        ids = _check_project_semantics(project, project_path, result)
    for scenario_path in sorted((folder / SCENARIO_DIR).glob("*.y*ml")):
        scenario = _load_yaml(scenario_path, result)
        if scenario is None:
            continue
        if _validate(scenario, "scenario.schema.json", scenario_path, result):
            result.scenarios[scenario_path.stem] = scenario
            if result.project is not None:
                _check_scenario_semantics(scenario, ids, scenario_path, result)
    return result
