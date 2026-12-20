"""
Tests for qaboard/public_ids.py: the public ids `qa` chooses for the runs it creates, in the server's format
(backend/backend/public_ids.py imports this module: backend/tests/test_public_ids.py checks it takes them).
"""
import ast
import sys
import unittest
from pathlib import Path

from qaboard.public_ids import new_public_id, is_public_id, LENGTH


class TestPublicIds(unittest.TestCase):
  def test_random_base32_never_only_digits(self):
    ids = {new_public_id() for _ in range(2000)}
    self.assertEqual(len(ids), 2000)
    for value in ids:
      self.assertEqual(len(value), LENGTH)
      self.assertTrue(is_public_id(value), value)
      self.assertFalse(value.isdigit())

  def test_what_isnt_one(self):
    # only digits would read as an integer id
    for value in [None, 12, '', 'abc', '2222222222222222', 'ABCDEFGHIJKLMNOP', 'abcdefghijklmno1', 'abcdefghijklmnopq', ' abcdefghijklmnop', 'abcdefghijklmnop\n']:
      self.assertFalse(is_public_id(value), value)
    self.assertTrue(is_public_id('abcdefghijklmnop'))
    self.assertTrue(is_public_id('2222222222222a22'))


class TestIsolation(unittest.TestCase):
  """The server imports qaboard/public_ids.py, and programs may: it needs only the standard library."""
  def test_imports_only_the_standard_library(self):
    path = Path(__file__).resolve().parent.parent / 'qaboard' / 'public_ids.py'
    for node in ast.walk(ast.parse(path.read_text())):
      if isinstance(node, ast.ImportFrom):
        self.assertEqual(node.level, 0, f'public_ids.py imports from qaboard: {node.module}')
        names = [node.module or '']
      elif isinstance(node, ast.Import):
        names = [alias.name for alias in node.names]
      else:
        continue
      for name in names:
        self.assertIn(name.split('.')[0], sys.stdlib_module_names, f'public_ids.py imports {name}')


if __name__ == '__main__':
  unittest.main()
