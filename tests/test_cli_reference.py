"""The docs' reference of the `qa` command says what its code does (tests/scripts/cli_reference.py)"""
import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("cli_reference", ROOT / "tests" / "scripts" / "cli_reference.py")
assert spec and spec.loader
cli_reference = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli_reference)


class TestCliReference(unittest.TestCase):
  def test_the_reference_is_up_to_date(self):
    self.assertEqual(json.loads(cli_reference.REFERENCE.read_text(encoding="utf-8")), json.loads(cli_reference.generate()),
                     "run `uv run tests/scripts/cli_reference.py`, and commit website/reference/qa-cli.json")


if __name__ == "__main__":
  unittest.main()
