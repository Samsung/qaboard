"""
backend/inputs/collections.py match_sql: batch files' `only`/`exclude` as SQL, without a database. That PostgreSQL
finds what qaboard.iterators.match finds is checked in integration_tests/test_input_filters.py.
"""
import fnmatch
import re

import pytest

from backend.inputs.collections import CollectionError, clean_match, match_sql, wildcard_regex, META, FULL_PATH, PATH


@pytest.mark.parametrize('pattern', ['*night*', 'imx-?', 'imx-[ab]', 'imx-[!a]', 'a+b (c)', 'a.b', 'x[', '[]]', '', '*', '^$|{}\\'])
def test_wildcards_like_fnmatch(pattern):
  values = ['', 'night', 'a night b', 'imx-a', 'imx-b', 'imx-ab', 'a+b (c)', 'aab (c)', 'a.b', 'axb', 'x[', ']', 'd[1].raw', '^$|{}\\']
  regex = re.compile(wildcard_regex(pattern), re.DOTALL)
  assert [v for v in values if regex.match(v)] == [v for v in values if fnmatch.fnmatchcase(v, pattern)]


def test_sql_and_parameters():
  sql, params = match_sql({"iso": ">=800", "sensor": ["imx-a", "imx-*"], "hdr": True, "rel_input_path": "night/*", "input_path": "*.raw"}, 'p')
  # values never reach the SQL: only parameters
  assert all(text not in sql for text in ('800', 'imx', 'night', 'iso', 'sensor'))
  assert set(re.findall(r':(p_\d+)', sql)) == set(params)
  assert params == {'p_0': 'iso', 'p_1': 800.0, 'p_2': 'sensor', 'p_3': '^(?:imx-a)$', 'p_4': '^(?:imx-.*)$', 'p_5': 'hdr', 'p_6': 'true',
                    'p_7': '^(?:night/.*)$', 'p_8': '^(?:.*\\.raw)$'}
  assert META in sql and PATH in sql and FULL_PATH in sql
  assert match_sql({}, 'p') == ('TRUE', {})
  assert match_sql({"sensor": []}, 'p')[0] == '(FALSE)'


def test_refusals():
  for bad in ({"iso": "<abc"}, {"iso": ">nan"}, {"iso": "<inf"}, {"a": {"b": {"c": {"d": {"e": 1}}}}}, {"k": ["x"] * 101}, {"k": "x" * 2000}):
    with pytest.raises(CollectionError):
      match_sql(bad, 'p')
  assert clean_match(None, 'only') is None and clean_match('', 'only') is None and clean_match('{}', 'only') is None
  assert clean_match('{"iso": ">=800"}', 'only') == {"iso": ">=800"}
  for bad in ('[1]', 'nope', '"text"'):
    with pytest.raises(CollectionError):
      clean_match(bad, 'only')
