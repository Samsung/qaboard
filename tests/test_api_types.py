"""The web app's types of the server's answers are those openapi.yaml describes (tests/scripts/api_types.py)"""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("api_types", ROOT / "tests" / "scripts" / "api_types.py")
assert spec and spec.loader
api_types = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api_types)


class TestApiTypes(unittest.TestCase):
  def test_the_types_are_up_to_date(self):
    self.assertEqual(api_types.TYPES.read_text(encoding="utf-8"), api_types.generate(), "run `uv run tests/scripts/api_types.py`, and commit webapp/src/api/schema.d.ts")

  def test_types(self):
    for schema, expected in (
      ({"type": ["string", "null"]}, "string | null"),
      ({"type": ["string", "null"], "enum": ["ci", None]}, '"ci" | null'),
      ({"type": "array", "items": {"$ref": "#/components/schemas/Run"}}, "Array<Run>"),
      ({"type": "object", "additionalProperties": {"type": "integer"}}, "Record<string, number>"),
      ({"allOf": [{"$ref": "#/components/schemas/Run"}, {"type": ["object", "null"]}]}, "Run & (Record<string, any> | null)"),
      ({"type": "object", "required": ["a"], "properties": {"a": {"type": "string", "description": "What it is"}, "b-c": {}}},
       '{\n  /** What it is */\n  a: string;\n  "b-c"?: unknown;\n}'),
    ):
      with self.subTest(expected):
        self.assertEqual(api_types.type_of(schema), expected)


if __name__ == "__main__":
  unittest.main()
