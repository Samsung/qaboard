"""
Files of events (qaboard/events.py), read and compared like the web app does (webapp/src/viewers/events/events.js): the same
fixtures as webapp/src/viewers/__tests__/events.test.js. Run with: uv run green tests.test_events
"""
import ast
import json
import random
import sys
import time
import unittest
from pathlib import Path

from qaboard.events import compare_events, is_changed, is_events, parse_events

FIXTURES = Path(__file__).parent / 'fixtures'
EXPECTED = json.loads((FIXTURES / 'events' / 'expected.json').read_text(encoding='utf-8'))


def read(name):
  return parse_events((FIXTURES / 'events' / name).read_text(encoding='utf-8'))


def event(time, name='planner', severity='error', text=None):
  return {'time': time, 'name': name, 'severity': severity, **({'text': text} if text else {})}


class TestParse(unittest.TestCase):
  def test_like_the_web_app(self):
    for name, events in EXPECTED['events'].items():
      with self.subTest(name):
        self.assertEqual(read(name), events)

  def test_names(self):
    names = json.loads((FIXTURES / 'file-types.json').read_text(encoding='utf-8'))['events']
    self.assertEqual([name for name in names['yes'] if not is_events(name)], [])
    self.assertEqual([name for name in names['no'] if is_events(name)], [])

  def test_a_run_without_events(self):
    self.assertEqual(parse_events(''), [])
    self.assertEqual(parse_events('\n\n'), [])

  def test_fields_of_the_wrong_type(self):
    line = {'time': 1, 'name': 'a', 'severity': 'ERROR', 'text': 5, 'duration': -1, 'count': 2.5}
    self.assertEqual(parse_events(json.dumps(line)), [event(1, 'a')])
    self.assertIsNone(parse_events('{"time": true, "name": "a"}\n{"time": NaN, "name": "a"}\n{"time": 1, "name": " "}'))


class TestCompare(unittest.TestCase):
  def test_like_the_web_app(self):
    new, gone, pairs = compare_events(read('new.events.jsonl'), read('reference.events.jsonl'))
    self.assertEqual([[e['time'], e['name']] for e in new], EXPECTED['compare']['new'])
    self.assertEqual([[e['time'], e['name']] for e in gone], EXPECTED['compare']['gone'])
    self.assertEqual([[e['time'], r['time'], e['name']] for e, r in pairs], EXPECTED['compare']['pairs'])

  def test_texts_like_the_web_app(self):
    for case in EXPECTED['compare_texts']:
      with self.subTest(case['case']):
        new, gone, pairs = compare_events(*([event(time, 'collision', case['severity'], text) for time, text in case[side]] for side in ('new', 'reference')))
        self.assertEqual([[e['time'], r['time']] for e, r in pairs], case['pairs'])
        self.assertEqual([[e['time'], r['time']] for e, r in pairs if is_changed(e, r)], case['changed'])
        self.assertEqual(([e['time'] for e in new], [e['time'] for e in gone]), (case.get('added', []), case.get('gone', [])))

  def test_the_closest_first_whatever_their_number(self):
    new, gone, pairs = compare_events([event(10), event(50), event(90)], [event(52)])
    self.assertEqual(([e['time'] for e in new], gone, [(e['time'], r['time']) for e, r in pairs]), ([10, 90], [], [(50, 52)]))
    # 11 is closer to 12 than to 9: then 9 is with what is left
    _, _, pairs = compare_events([event(9), event(12)], [event(0), event(11)])
    self.assertEqual([(e['time'], r['time']) for e, r in pairs], [(9, 0), (12, 11)])

  def test_like_trying_all_the_pairs(self):
    rand = random.Random(3)
    for _ in range(50):
      new, ref = ([event(t) for t in sorted(rand.sample(range(10**6), rand.randint(0, 12)))] for _ in range(2))
      expected, left_new, left_ref = [], [e['time'] for e in new], [e['time'] for e in ref]
      while left_new and left_ref:
        a, b = min(((a, b) for a in left_new for b in left_ref), key=lambda pair: abs(pair[0] - pair[1]))
        expected.append((a, b))
        left_new.remove(a)
        left_ref.remove(b)
      only_new, only_ref, pairs = compare_events(new, ref)
      self.assertEqual([(e['time'], r['time']) for e, r in pairs], sorted(expected))
      self.assertEqual(([e['time'] for e in only_new], [e['time'] for e in only_ref]), (left_new, left_ref))

  def test_thousands_of_the_same_name(self):
    start = time.monotonic()
    # without a text, with a few, with one each
    for text_of in (lambda i: None, lambda i: 'abc'[i % 3], lambda i: chr(0x4e00 + i)):
      _, gone, pairs = compare_events([event(i, text=text_of(i)) for i in range(20_000)], [event(i + .4, text=text_of(i + 1)) for i in range(20_001)])
      self.assertEqual((len(pairs), len(gone)), (20_000, 1))
    self.assertLess(time.monotonic() - start, 10)  # trying all the pairs would take minutes


class TestIsolation(unittest.TestCase):
  """Projects can use qaboard/events.py alone: it needs only the standard library."""
  def test_imports_only_the_standard_library(self):
    path = Path(__file__).resolve().parent.parent / 'qaboard' / 'events.py'
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
      names = [node.module or '.'] if isinstance(node, ast.ImportFrom) else [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
      for name in names:
        self.assertIn(name.split('.')[0], sys.stdlib_module_names, f'events.py imports {name}')


if __name__ == '__main__':
  unittest.main()
