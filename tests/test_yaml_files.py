"""qaboard/yaml_files.py reads the same as PyYAML's own parser: values, what is valid, errors"""
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from qaboard.yaml_files import safe_load

ROOT = Path(__file__).resolve().parent.parent

TEXTS = (
  "", "# nothing\n", "a: 1\n", "é: [1.5, 1e3, 012, 1:30, yes, ~, 2020-01-01]\n",
  "a: &x {b: 1}\nc:\n  <<: *x\n  d: |\n    text\n",
  # libyaml reads these differently, or doesn't refuse them
  "a: 1\t\n", "a: b\tc\n", "a:\n\ufeff  b: 1\n", "\ufeffa: 1\n", "a: {b: is it? yes}\n", "# is it? yes\na: {b: 1}\n", "a: {\n  b: is it? yes}\n",
  # errors
  "a: [1\nb: 2\n", "a: b: c\n", "a: *x\n", "a: !!python/object:os.system {}\n", "\ta: 1\n", "a: '\n", "--- 1\n--- 2\n",
)


def result(load, source):
  try:
    return load(source)
  except yaml.YAMLError as e:
    return f"{type(e).__name__}: {e}"


def standard(source):
  return yaml.load(source, Loader=yaml.SafeLoader)


class TestSafeLoad(unittest.TestCase):
  def test_same_as_pyyaml(self):
    for text in TEXTS:
      with self.subTest(text=text):
        self.assertEqual(result(safe_load, text), result(standard, text))
        self.assertEqual(result(safe_load, io.StringIO(text)), result(standard, io.StringIO(text)))

  def test_files(self):
    files = [*ROOT.glob('qaboard/sample_project/**/*.yaml'), *ROOT.glob('examples/*/**/qaboard.yaml'), *ROOT.glob('examples/*/**/*batches*.yaml')]
    self.assertTrue(files)
    for path in files:
      with self.subTest(path=path), path.open(encoding='utf-8') as f, path.open(encoding='utf-8') as g:
        self.assertEqual(repr(result(safe_load, f)), repr(result(standard, g)))

  def test_errors_name_the_file(self):
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / 'qaboard.yaml'
      path.write_text("project:\n  name: a: b\n")
      with path.open() as f, self.assertRaises(yaml.YAMLError) as raised:
        safe_load(f)
    self.assertEqual((raised.exception.problem_mark.name, raised.exception.problem_mark.line), (str(path), 1))

  def test_without_libyaml(self):
    with mock.patch.object(yaml, 'CSafeLoader', None, create=True):
      self.assertEqual(safe_load(io.StringIO("a: [1]\n")), {'a': [1]})

  @unittest.skipUnless(getattr(yaml, 'CSafeLoader', None), "PyYAML was built without libyaml")
  def test_qa_init_uses_libyaml(self):
    text = (ROOT / 'qaboard' / 'sample_project' / 'qaboard.yaml').read_text(encoding='utf-8')
    with mock.patch.object(yaml, 'SafeLoader', side_effect=AssertionError("the slow parser")):
      self.assertIn('project', safe_load(text))

  @unittest.skipUnless(getattr(yaml, 'CSafeLoader', None), "PyYAML was built without libyaml")
  def test_uses_libyaml(self):
    with mock.patch.object(yaml, 'SafeLoader', side_effect=AssertionError("the slow parser")):
      self.assertEqual(safe_load("a: [1]\n"), {'a': [1]})


if __name__ == '__main__':
  unittest.main()
