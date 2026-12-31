"""
What Python and the web app must spell the same, from one list (tests/fixtures/same-names.json). Here: qaboard/, and what
no other test reads. The backend's side: backend/tests/test_same_names.py. The web app's: src/__tests__/sameNames.test.js.
"""
import json
import re
import unittest
from pathlib import Path
from typing import get_args

from qaboard import input_folders, matching, metrics, results

ROOT = Path(__file__).resolve().parent.parent
NAMES = json.loads((ROOT / 'tests' / 'fixtures' / 'same-names.json').read_text())


class TestSameNames(unittest.TestCase):
  def assertSame(self, found, name):
    entry = NAMES[name]
    if isinstance(entry['value'], list):
      found, expected = sorted(found), sorted(entry['value'])
    else:
      expected = entry['value']
    self.assertEqual(found, expected, f"\n{name} changed: update it in tests/fixtures/same-names.json, and everywhere it's written:\n- " + '\n- '.join(entry['where']))

  def test_the_places_exist(self):
    for name, entry in NAMES.items():
      for where in entry['where'] if name != '_comment' else []:
        folder = None
        for file in re.findall(r'[\w./-]+\.(?:py|json|jsx|js|yaml|mdx)|[\w./-]+/(?=:)', where):
          path = ROOT / file if '/' in file else (folder or ROOT) / file
          self.assertTrue(path.exists(), f"{name}: {file} doesn't exist (tests/fixtures/same-names.json)")
          folder = path.parent

  def test_metric_aggregations(self):
    self.assertSame(get_args(metrics.Aggregation), 'metric_aggregations')
    schema = json.loads((ROOT / 'qaboard' / 'schemas' / 'metrics.schema.json').read_text())
    enums = [found for found in re.findall(r'"aggregation": (\{"enum": \[[^\]]*\])', json.dumps(schema))]
    self.assertTrue(enums)
    for enum in enums:
      self.assertSame(json.loads(enum + '}')['enum'], 'metric_aggregations')
    for name in NAMES['metric_aggregations']['value']:
      self.assertIsNotNone(metrics.aggregate([1.0, 2.0, 6.0], name))
    self.assertEqual(len({metrics.aggregate([1.0, 2.0, 6.0], name) for name in NAMES['metric_aggregations']['value']}), len(NAMES['metric_aggregations']['value']),
                     "two aggregations give the same number: does qaboard.metrics.aggregate know them all?")

  def test_the_runs_page(self):
    self.assertSame(results.STATUSES, 'runs_statuses')
    self.assertSame(results.MAX_DAYS, 'runs_max_days')
    self.assertSame(results.MAX_DAYS_WITH_CI, 'runs_max_days_with_ci')

  def test_regions(self):
    self.assertSame(matching.REGION_TYPES, 'region_types')
    self.assertSame([matching.INPUT_REGION, matching.INPUT_ANNOTATIONS], 'input_parameters')
    region = {'x': 0, 'y': 1, 'w': 2, 'h': 3, 'start': 1.5, 'end': 2.0}
    for kind in NAMES['region_types']['value']:
      self.assertTrue(matching.is_region({**region, 'type': kind}), kind)

  def test_folder_inputs(self):
    source = (ROOT / 'qaboard' / 'input_folders.py').read_text()
    # NAME = 'name', and A, B = 'a', 'b'
    kinds = {name for line in re.findall(r"^[A-Z]+(?:, [A-Z]+)* = ('[a-z]+'(?:, '[a-z]+')*)$", source, re.M) for name in re.findall(r"'([a-z]+)'", line)}
    self.assertIn(input_folders.SEQUENCE, kinds)
    self.assertSame(kinds, 'folder_kinds')
    self.assertIn(f'"{NAMES["folder_header"]["value"]}"', (ROOT / 'qaboard' / 'input_previews.py').read_text())

  def test_inputs_in_buckets(self):
    self.assertIn(f"'{NAMES['bucket_inputs_root']['value']}/'", (ROOT / 'docs-media' / 'demo' / 'local-stack' / 'fileserver.py').read_text())

  def test_the_links_that_fill_the_tuning_form(self):
    source = (ROOT / 'qaboard' / 'evidence' / 'work.py').read_text()
    written = set(re.findall(r"prefill\['(\w+)'\]", source)) | {key for start in re.findall(r"prefill(?:: [^=]+)? = \{([^\n]*)", source) for key in re.findall(r"'(\w+)':", start)}
    self.assertSame(written, 'tuning_prefill')

  def test_views_of_the_mcp_app(self):
    answered = {view for file in (ROOT / 'qaboard' / 'evidence').glob('*.py') for view in re.findall(r"'view': '(\w+)'", file.read_text())}
    self.assertEqual(set(NAMES['mcp_app_views']['value']) - answered, set(), "the app of `qa mcp` shows views that nothing answers anymore")


if __name__ == '__main__':
  unittest.main()
