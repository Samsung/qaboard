"""What `qa`, the server and the web app each compute, and must answer the same: tests/fixtures/reference-branch.json, runs-page.json"""
import datetime
import importlib
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from qaboard import results

# (qaboard.config is the project's configuration)
config = importlib.import_module('qaboard.config')
FIXTURES = Path(__file__).resolve().parent / 'fixtures'
BRANCHES = json.loads((FIXTURES / 'reference-branch.json').read_text())
RUNS_PAGE = json.loads((FIXTURES / 'runs-page.json').read_text())


class TestSameAnswers(unittest.TestCase):
  def test_reference_branch(self):
    for case in BRANCHES['cases']:
      with self.subTest(case), patch.object(config, 'current') as current, patch.object(config, 'repo_default_branch', return_value=case['default_branch']):
        current.return_value.config = {'project': case['project']}
        self.assertEqual(config.reference_branch(), case['is'])

  def test_the_runs_pages_address(self):
    for case in RUNS_PAGE['cases']:
      with self.subTest(case['search']):
        page = results._runs_page(f"https://qaboard/group/repo/runs{'/' + case['experiment'] if case['experiment'] else ''}{case['search']}")
        assert page is not None
        read = {key: value.isoformat() if isinstance(value, datetime.date) else value for key, value in page.items() if key in case['reads']}
        self.assertEqual({**read, 'nb_selected': int(read['nb_selected'] or 0)}, case['reads'])


if __name__ == '__main__':
  unittest.main()
