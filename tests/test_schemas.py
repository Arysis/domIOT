import json
import runpy
from pathlib import Path

from jsonschema import Draft202012Validator

from domiot.schema_gen import project_schema

ROOT = Path(__file__).resolve().parents[1]


def test_project_schema_file_is_up_to_date():
    tool = runpy.run_path(str(ROOT / "tools" / "gen_schemas.py"))
    on_disk = (ROOT / "schemas" / "project.schema.json").read_text(encoding="utf-8")
    assert on_disk == tool["render"](), "run: python tools/gen_schemas.py"


def test_schemas_are_valid_json_schema():
    Draft202012Validator.check_schema(project_schema())
    scenario = json.loads((ROOT / "schemas" / "scenario.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(scenario)
