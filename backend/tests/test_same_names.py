"""What the server and the web app (and `qa`) must spell the same: tests/fixtures/same-names.json, which says where else each is written"""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BACKEND = Path(__file__).resolve().parent.parent / 'backend'
NAMES = json.loads((ROOT / 'tests' / 'fixtures' / 'same-names.json').read_text())


def same(found, name):
  entry = NAMES[name]
  expected = entry['value']
  if isinstance(expected, list):
    found, expected = sorted(found), sorted(expected)
  assert found == expected, f"{name} changed: update it in tests/fixtures/same-names.json, and everywhere it's written:\n- " + '\n- '.join(entry['where'])


def test_metric_aggregations():
  # the module isn't imported: conftest.py mocks the models
  sql = re.search(r"    aggregations = \{\n(.*?)\n    \}", (BACKEND / 'models' / 'Batch.py').read_text(), re.S)
  assert sql, "backend/models/Batch.py: where is the SQL of each aggregation?"
  same(re.findall(r"^      '(\w+)':", sql[1], re.M), 'metric_aggregations')
  enums = [re.findall(r'\w+', enum) for enum in re.findall(r'enum: \[([^\]]*)\]', (BACKEND / 'openapi.yaml').read_text()) if {'sum', 'median'} <= set(re.findall(r'\w+', enum))]
  assert len(enums) >= 3
  for enum in enums:
    same(enum, 'metric_aggregations')


def test_the_runs_page():
  runs, runs_list = (BACKEND / 'api' / 'runs.py').read_text(), (BACKEND / 'runs_list.py').read_text()
  same(int(re.search(r'^MAX_DAYS = (\d+)', runs, re.M)[1]), 'runs_max_days')
  same(int(re.search(r'^MAX_DAYS_WITH_CI = (\d+)', runs, re.M)[1]), 'runs_max_days_with_ci')
  same(re.findall(r"'(\w+)'", re.search(r'^STATUSES = \((.*)\)', runs_list, re.M)[1]), 'runs_statuses')


def test_inputs():
  from backend.bucket_inputs import VIRTUAL_ROOT
  same(VIRTUAL_ROOT, 'bucket_inputs_root')
  same(re.search(r"^FOLDER_HEADER = '([\w-]+)'", (BACKEND / 'api' / 'inputs.py').read_text(), re.M)[1], 'folder_header')
  assert f"{NAMES['folder_header']['value']}: {{description" in (BACKEND / 'openapi.yaml').read_text()


def test_regions():
  from backend.inputs import collections, annotations
  same(annotations.REGION_TYPES, 'region_types')
  same(annotations.REGION_KEYS, 'region_types')
  same(collections.REGION_KEYS, 'region_types')
  spec = (BACKEND / 'openapi.yaml').read_text()
  schemas = [re.search(rf"^    {name}:\n(.*?)\n\n", spec, re.S | re.M)[1] for name in ('BoxRegion', 'IntervalRegion')]
  same([re.search(r"        type: \{type: string, enum: \[(\w+)\]", schema)[1] for schema in schemas], 'region_types')


def test_peoples_pages():
  from backend.access.policy import is_valid_project_id
  prefix = NAMES['people_prefix']['value']
  assert not is_valid_project_id(f'{prefix}alice', new=True) and is_valid_project_id('alice', new=True)


def test_export_destinations():
  source = (BACKEND / 'export_destinations' / '__init__.py').read_text()
  same(re.findall(r"'(\w+)'", re.search(r'^CHOICES = \((.*)\)', source, re.M)[1]), 'export_destinations')


def test_value_tiles():
  pytest.importorskip('numpy')
  from backend.api import value_tiles as vt
  same({
    'tile': vt.TILE, 'max_scale': vt.MAX_SCALE, 'steps_per_octave': vt.STEPS_PER_OCTAVE, 'aggregations': list(vt.AGGREGATIONS),
    'difference_codes': {code: vt.DIFF_MIN * 2 ** ((int(code) - 1) / vt.STEPS_PER_OCTAVE) for code in NAMES['value_tiles']['value']['difference_codes']},
  }, 'value_tiles')
