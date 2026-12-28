"""The filter box on the server (backend/run_filters.py): the web app's results, in a bounded time"""
import json
import time
from pathlib import Path

import pytest
from qaboard.filters import searched_text_of

from backend.run_filters import FilterError, MAX_WORDS, match_query

# tested by the web app and `qa` too (tests/test_filters.py)
FIXTURE = json.loads((Path(__file__).resolve().parents[2] / 'tests' / 'fixtures' / 'filters.json').read_text())


@pytest.mark.parametrize('outputs, case', [(fixture['outputs'], case) for fixture in (FIXTURE, FIXTURE['on_numbers']) for case in fixture['cases']],
                         ids=lambda value: str(value.get('filter')) if 'matches' in value else '')
def test_same_runs_as_the_web_app(outputs, case):
  matches = match_query(case['filter'])
  assert [str(o['id']) for o in outputs.values() if matches(searched_text_of(o))] == case['matches']


@pytest.mark.parametrize('expression', ['(a+)+$', '^(a|a)*$', '(a|aa)+$', '(.*a){25}$', '.*.*.*.*.*=x', '^(([a-z])+.)+[A-Z]([a-z])+$'])
def test_linear_time(expression):
  text = 'a' * 20_000 + '!'
  matches = match_query(expression)
  start = time.perf_counter()
  assert not matches(text)
  assert time.perf_counter() - start < 2


def test_ids_the_web_app_lists():
  # components/LocalChanges/LocalChangesView.jsx, ids_filter
  matches = match_query('id:(12|abcdefghijklmnop)(?![0-9a-z])')
  assert matches('a.jpg id:12')
  assert matches('a.jpg id:12 changes:local')
  assert matches('a.jpg id:abcdefghijklmnop id:7')
  assert not matches('a.jpg id:123')
  assert match_query(r'gain:2(?!\d)')('gain:2}') and not match_query(r'gain:2(?!\d)')('gain:25}')


@pytest.mark.parametrize('expression', ['a(?!b)', '(?<!a)b', r'(a)\1', '(?!x)a'])
def test_refuses_what_it_cant_match(expression):
  """rather than answer other runs than those the web app shows"""
  with pytest.raises(FilterError, match="can't use"):
    match_query(expression)


def test_refuses_long_filters():
  with pytest.raises(FilterError, match="too long"):
    match_query('a ' * (MAX_WORDS + 1))
  assert match_query(f"id:({'|'.join(str(i) for i in range(2000))})(?![0-9a-z])")('a.jpg id:1999')


def test_invalid_expressions_match_as_text():
  assert match_query('drive (a')('videos/drive (a).mp4')
  assert match_query('gain[')('gain[3]')
