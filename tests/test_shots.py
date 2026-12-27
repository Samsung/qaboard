"""The docs' shots: what docs-media/shots.yaml retires is no longer published (website/media.json), or strict builds of the docs fail"""
import json
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


class TestShots(unittest.TestCase):
  def test_retired_shots_are_not_published(self):
    shots = yaml.safe_load((ROOT / "docs-media" / "shots.yaml").read_text())["shots"]
    retired = {shot["id"] for shot in shots if shot["status"] == "retired"}
    published = set(json.loads((ROOT / "website" / "media.json").read_text())["shots"])
    self.assertTrue(retired and published)
    self.assertEqual(retired & published, set(), "remove them from website/media.json")


if __name__ == "__main__":
  unittest.main()
