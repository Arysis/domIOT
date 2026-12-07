"""Write schemas/project.schema.json from the part catalogue.

Run it after changing src/domiot/data/parts.yaml or a board file:

    python tools/gen_schemas.py

tests/test_schemas.py fails while the file is out of date.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from domiot.schema_gen import project_schema

TARGET = ROOT / "schemas" / "project.schema.json"


def render() -> str:
    return json.dumps(project_schema(), indent=2, ensure_ascii=False) + "\n"


def main() -> int:
    TARGET.write_text(render(), encoding="utf-8")
    print(f"wrote {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
