"""
The demo projects' "Things to try" (docs-media/demo-data/showcases.json, restored as the web.showcases setting): their
links open commits that the stories (examples/*/story.yaml) create, in their own project. Commit shas are
sha1("<project id>:<commit id>") (examples/STORY.md).
"""
import hashlib
import json
import re
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import yaml

ROOT = Path(__file__).resolve().parent.parent
SHA = re.compile(r'[0-9a-f]{40}')


def story_shas() -> dict:
  shas = {}
  for story_file in sorted((ROOT / "examples").glob("*/story.yaml")):
    story = yaml.safe_load(story_file.read_text())
    project = story["id"]
    shas[project] = {hashlib.sha1(f"{project}:{commit['id']}".encode()).hexdigest() for commit in story["commits"]}
  return shas


class TestDemoShowcases(unittest.TestCase):
  def test_links_open_commits_of_their_project(self):
    showcases = json.loads((ROOT / "docs-media" / "demo-data" / "showcases.json").read_text())
    shas = story_shas()
    self.assertGreater(len(showcases), 0)
    ids = [showcase["id"] for showcase in showcases]
    self.assertEqual(len(ids), len(set(ids)))
    for showcase in showcases:
      with self.subTest(showcase["title"]):
        self.assertLessEqual(set(showcase), {"id", "project", "title", "text", "link"})
        self.assertIn(showcase["project"], shas)
        self.assertLessEqual(len(showcase["title"]), 80)
        self.assertLessEqual(len(showcase.get("text") or ""), 240)
        url = urlsplit(showcase["link"])
        self.assertFalse(url.scheme or url.netloc)
        self.assertTrue(url.path.startswith(f"/{showcase['project']}/"), url.path)
        # dates change with each restore (docs-media/demo-data/restore.sh): links name commits instead
        query = parse_qs(url.query)
        self.assertFalse({"from", "to"} & set(query))
        commits = SHA.findall(url.path) + query.get("reference", [])
        self.assertTrue(commits)
        for sha in commits:
          self.assertIn(sha, shas[showcase["project"]])
