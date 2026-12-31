"""
TODO: Write more tests.
https://docs.python.org/3/library/unittest.html
"""
import unittest

import os
from pathlib import Path
from unittest import mock

class TestConventions(unittest.TestCase):
  def test_location_spec(self):
    from qaboard.conventions import location_from_spec
    self.assertEqual(location_from_spec({"linux": "/mnt/qaboard"}), Path("/mnt/qaboard"))
    self.assertEqual(location_from_spec("/mnt/qaboard"), Path("/mnt/qaboard"))
    with mock.patch.dict(os.environ, {'XXXXX': 'user'}):
      self.assertEqual(location_from_spec("/mnt/${XXXXX}"), Path("/mnt/user"))
    self.assertEqual(location_from_spec("/mnt/{subproject.parts[0]}", {"subproject": Path("x/y")}), Path("/mnt/x"))
    self.assertEqual(location_from_spec("/mnt/{subproject_parts[0]}", {"subproject_parts": ["x","y"]}), Path("/mnt/x"))
    self.assertEqual(location_from_spec("/mnt/{subproject.name}", {"subproject": Path("x/y")}), Path("/mnt/y"))
    # no private attributes: they reach any module's globals, e.g. os.environ
    with self.assertRaises(ValueError):
      location_from_spec("/mnt/{subproject.__class__.__init__.__globals__[os].environ}", {"subproject": Path("x/y")})
    # the server reads qaboard.yaml with only the variables its admins allow (backend/backend/config.py)
    with mock.patch.dict(os.environ, {'XXXXX': 'user', 'ROOT': '/data'}), mock.patch('qaboard.conventions.EXPAND_ENVIRONMENT_VARIABLES', frozenset({'ROOT'})):
      self.assertEqual(location_from_spec("$ROOT/${ROOT}/$XXXXX"), Path("/data/data/$XXXXX"))
    # the server reads qaboard.yaml without its own environment (backend/backend/config.py)
    with mock.patch.dict(os.environ, {'XXXXX': 'user'}), mock.patch('qaboard.conventions.EXPAND_ENVIRONMENT_VARIABLES', False):
      self.assertEqual(location_from_spec("/mnt/$XXXXX/{subproject.name}", {"subproject": Path("x/y")}), Path("/mnt/$XXXXX/y"))
    # https://docs.python.org/3/library/string.html#formatspec
    # https://www.python.org/dev/peps/pep-3101
    # self.assertEqual(location_from_spec("/mnt/{subproject_parts[-1]}", {"subproject_parts": ["x","y"]}), Path("/mnt/y"))


  def test_serialize_config(self):
    from qaboard.conventions import serialize_config
    self.assertEqual(serialize_config(['a', 'b', 'c']), 'a:b:c')
    self.assertEqual(serialize_config(['a', {'b': 1}]), 'a:{"b": 1}')
    self.assertEqual(serialize_config(['a', '{"b":1']), 'a:{"b":1')

  def test_deserialize_config(self):
    from qaboard.conventions import deserialize_config
    self.assertEqual(deserialize_config('a:b:c'), ['a', 'b', 'c'])
    self.assertEqual(deserialize_config('a:{"b":1}'), ['a', {'b': 1}])
    self.assertEqual(deserialize_config('a:{"b":1'), ['a', '{"b":1'])
    # we do those adjustments only on windows...
    # self.assertEqual(deserialize_config('a:C://path:b'), ['a', 'C://path', 'b'])
    # self.assertEqual(deserialize_config('C://path:a'), ['C://path', 'a'])


  def test_batches_files_no_inputs_config(self):
    """
    Regression test: legacy qatools-style projects may define no inputs.groups
    or inputs.batches in their qatools.yaml. batches_files() used to return
    None in that case, crashing callers like `qa save-artifacts` with
    "'NoneType' object is not iterable". It must return an empty list instead.
    """
    from qaboard.conventions import batches_files
    legacy_config = {'inputs': {}}  # no groups, no batches
    self.assertEqual(batches_files(legacy_config, None, 'proj', Path('.'), Path('.')), [])
    configured_config = {'inputs': {'groups': ['a', 'b']}}
    self.assertEqual(batches_files(configured_config, None, 'proj', Path('.'), Path('.')), [Path('a'), Path('b')])

  def test_batches_files_globs_without_chdir(self):
    """The server lists batches files from many threads: the globs are relative to the project, the cwd never changes"""
    import tempfile
    from unittest import mock
    from qaboard.conventions import batches_files
    with tempfile.TemporaryDirectory() as root:
      (Path(root) / 'qa').mkdir()
      (Path(root) / 'qa' / 'a.yaml').write_text('{}')
      (Path(root) / 'qa' / 'b.yaml').write_text('{}')
      config = {'inputs': {'groups': ['qa/*.yaml']}}
      with mock.patch('os.chdir', side_effect=AssertionError("chdir is process-wide")):
        paths = batches_files(config, None, 'proj', Path('.'), Path(root))
      self.assertEqual(sorted(paths), ['qa/a.yaml', 'qa/b.yaml'])


if __name__ == '__main__':
  unittest.main()


class TestInputsFolders(unittest.TestCase):
  def test_the_database_itself(self):
    """The input "." has its own folder: not its configuration's, which has the runs on all the other inputs"""
    from qaboard.conventions import output_dirs_for_input_part
    in_database = {'outputs': {'output_dir_uses_database': True}}
    for path in ('.', './', ''):
      with self.subTest(path=path):
        self.assertEqual(output_dirs_for_input_part(Path(path), Path('/data/x'), {}), Path('_database'))
        self.assertEqual(output_dirs_for_input_part(Path(path), Path('/data/x'), in_database), Path('data/x/_database'))
    # inputs with the same name have another folder
    self.assertNotEqual(output_dirs_for_input_part(Path('_database'), Path('/data/x'), {}), Path('_database'))

  def test_others_didnt_move(self):
    from qaboard.conventions import output_dirs_for_input_part
    self.assertEqual(output_dirs_for_input_part(Path('Night/a.b.jpg'), Path('/data/x'), {}), Path('night-a.b'))
    self.assertEqual(output_dirs_for_input_part(Path('.hidden'), Path('/data/x'), {}), Path('.hidden'))


class TestProjectRefusals(unittest.TestCase):
  """backend/backend/projects.py refusals: qa shows the server's hint"""
  def test_server_hint(self):
    from qaboard.credentials import fix_for
    refused = {'reason': 'project_create_denied', 'error': "x", 'hint': "Ask an owner of camera (bob)."}
    self.assertEqual(fix_for(refused, ci=True), "Ask an owner of camera (bob).")
    self.assertEqual(fix_for({'reason': 'project_archived', 'error': "x", 'hint': None}), None)

  def test_namespace_for(self):
    from qaboard.conventions import namespace_for
    self.assertIsNone(namespace_for({'name': 'group/repo', 'namespace': 'alice'}, environ={}))
    self.assertIsNone(namespace_for({'name': 'isp'}, environ={}))
    self.assertEqual(namespace_for({'name': 'isp', 'namespace': 'alice'}, environ={'QABOARD_NAMESPACE': 'bob'}), 'alice')
    self.assertEqual(namespace_for({'name': 'isp'}, environ={'QABOARD_NAMESPACE': 'bob/'}), 'bob')
