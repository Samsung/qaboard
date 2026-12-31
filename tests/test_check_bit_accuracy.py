"""
`qa check-bit-accuracy` finds runs from their context (input, configurations, platform, tuning) instead of guessing paths:
QA-Board knows where they are, otherwise we follow the storage conventions, where {user} can be any user.
The CLI is tested in test_cli.py
"""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock


from qaboard import bit_accuracy, matching
from qaboard.bit_accuracy import CommitRuns, USER_WILDCARD, glob_user, is_bit_accurate, matching_run
from qaboard.api import dir_to_url
from qaboard.conventions import make_batch_conf_dir, output_dirs_for_input_part, run_dir_in_commit
from qaboard.run import RunContext


def run_context(input='dir/a.jpg', database='/db', platform='linux', configurations=('base',), extra_parameters=None):
  return RunContext(
    type='default',
    input_path=Path(database) / input,
    database=Path(database),
    platform=platform,
    configurations=list(configurations),
    extra_parameters=extra_parameters or {},
  )

def qaboard_run(output_dir, input='dir/a.jpg', database='/db', platform='linux', configurations=('base',), extra_parameters=None):
  return {
    'test_input_path': input,
    'test_input_database': database,
    'platform': platform,
    'configurations': list(configurations),
    'extra_parameters': extra_parameters or {},
    'output_dir_url': dir_to_url(Path(output_dir)),
  }

def write_manifests(output_dir, files, inputs=None):
  output_dir.mkdir(parents=True, exist_ok=True)
  (output_dir / 'manifest.outputs.json').write_text(json.dumps({f: {'md5': md5} for f, md5 in files.items()}))
  (output_dir / 'manifest.inputs.json').write_text(json.dumps(inputs or {'input.jpg': {'md5': 'input'}}))


class TestGlobUser(unittest.TestCase):
  def test_without_user(self):
    with tempfile.TemporaryDirectory() as tmp:
      self.assertEqual(glob_user(Path(tmp)), [Path(tmp)])
      self.assertEqual(glob_user(Path(tmp) / 'missing'), [])

  def test_any_user(self):
    with tempfile.TemporaryDirectory() as tmp:
      for user in ['alice', 'bob', 'carol']:
        (Path(tmp) / f'{user}_outputs' / 'project').mkdir(parents=True)
      (Path(tmp) / 'dave_outputs').mkdir() # without the project
      found = glob_user(Path(tmp) / f'{USER_WILDCARD}_outputs' / 'project')
      self.assertEqual(found, [Path(tmp) / f'{user}_outputs' / 'project' for user in ['alice', 'bob', 'carol']])

  def test_the_rest_of_the_path_is_not_a_pattern(self):
    with tempfile.TemporaryDirectory() as tmp:
      (Path(tmp) / '[x]' / 'alice').mkdir(parents=True)
      (Path(tmp) / 'x' / 'bob').mkdir(parents=True)
      self.assertEqual(glob_user(Path(tmp) / '[x]' / USER_WILDCARD), [Path(tmp) / '[x]' / 'alice'])


class TestRunDirInCommit(unittest.TestCase):
  def test_like_qa_batch(self):
    config = {}
    run = run_context(extra_parameters={'gain': 2})
    expected = make_batch_conf_dir(Path('/commit'), 'my-label', run.platform, run.configurations, run.extra_parameters, save_with_ci=True) / \
               output_dirs_for_input_part(run.rel_input_path, run.database, config)
    self.assertEqual(Path('/commit') / run_dir_in_commit('my-label', run.platform, run.configurations, run.extra_parameters, run.rel_input_path, run.database, config), expected)

  def test_forwarded_arguments_are_not_part_of_it(self):
    run = run_context()
    self.assertEqual(
      run_dir_in_commit('default', 'linux', ['base'], {}, run.rel_input_path, run.database, {}),
      run_dir_in_commit('default', 'linux', ['base'], {'forwarded_args': ['--verbose']}, run.rel_input_path, run.database, {}),
    )

  def test_platform_configurations_and_tuning_are_part_of_it(self):
    run = run_context()
    run_dir = lambda *args: run_dir_in_commit('default', *args, run.rel_input_path, run.database, {})
    dirs = {run_dir('linux', ['base'], {}), run_dir('hw', ['base'], {}), run_dir('linux', ['other'], {}), run_dir('linux', ['base'], {'gain': 2})}
    self.assertEqual(len(dirs), 4)


class TestMatchingRun(unittest.TestCase):
  def test_matches_the_run_context(self):
    runs = [
      qaboard_run('/other-input', input='dir/b.jpg'),
      qaboard_run('/other-platform', platform='hw'),
      qaboard_run('/other-configurations', configurations=['base', 'delta']),
      qaboard_run('/other-tuning', extra_parameters={'gain': 2}),
      qaboard_run('/same', extra_parameters={'forwarded_args': ['--verbose']}),
    ]
    self.assertEqual(matching_run(run_context(), runs)['output_dir_url'], dir_to_url(Path('/same')))
    self.assertEqual(matching_run(run_context(platform='hw'), runs)['output_dir_url'], dir_to_url(Path('/other-platform')))
    self.assertIsNone(matching_run(run_context(input='dir/c.jpg'), runs))
    self.assertIsNone(matching_run(run_context(), []))

  def test_prefers_the_same_database(self):
    runs = [qaboard_run('/in-db1', database='/db1'), qaboard_run('/in-db2', database='/db2')]
    self.assertEqual(matching_run(run_context(database='/db2'), runs)['output_dir_url'], dir_to_url(Path('/in-db2')))
    # it's another input than the other database's: a run that isn't there has no identical reference run
    other_settings = [runs[0], qaboard_run('/in-db2', database='/db2', configurations=['other'])]
    self.assertIsNone(matching_run(run_context(database='/db2'), other_settings))
    # a database that moved
    self.assertEqual(matching_run(run_context(database='/db2'), runs[:1])['output_dir_url'], dir_to_url(Path('/in-db1')))

  def test_closest_like_the_web_app(self):
    cases = json.loads((Path(__file__).parent / 'fixtures' / 'matching.json').read_text())['cases']
    self.assertGreater(len(cases), 5)
    for case in cases:
      if 'metadata' in case['run']:
        continue
      with self.subTest(case['name']):
        settings = lambda run: {'database': '/a', 'configurations': ['base'], **{k: v for k, v in run.items() if k in ('database', 'platform', 'configurations', 'extra_parameters')}}
        # among the run's data on the server, the RunContext of `qa batch` has the one it's about
        about = lambda run: matching._annotation(run) if 'input_region' in (run.get('extra_parameters') or {}) else None
        # `qa` only compares with runs that ended
        references = [{**qaboard_run(f"/{r['id']}", input=r.get('path', 'night/street.png'), **settings(r)), 'data': r.get('data')} for r in case['references'] if not r.get('is_pending')]
        for order in (1, -1):
          run = replace(run_context(input='night/street.png', **settings(case['run'])), annotation=about(case['run']))
          found = matching_run(run, references[::order], 'closest')
          self.assertEqual(found and found['output_dir_url'], case['reference_id'] and dir_to_url(Path(f"/{case['reference_id']}")))

  def test_closest(self):
    runs = [
      qaboard_run('/other-input', input='dir/b.jpg'),
      qaboard_run('/far', configurations=['base', {'gain': 100}]),
      qaboard_run('/close', configurations=['base', {'gain': 4}]),
      qaboard_run('/close-other-platform', platform='hw', configurations=['base', {'gain': 4}]),
    ]
    run = run_context(configurations=['base', {'gain': 3}])
    self.assertIsNone(matching_run(run, runs))
    self.assertEqual(matching_run(run, runs, 'closest')['output_dir_url'], dir_to_url(Path('/close')))
    self.assertEqual(matching_run(run_context(platform='hw', configurations=['base', {'gain': 3}]), runs, 'closest')['output_dir_url'], dir_to_url(Path('/close-other-platform')))
    # the same run when there is one
    same = qaboard_run('/same', configurations=['base', {'gain': 3}], extra_parameters={'forwarded_args': ['-v']})
    self.assertEqual(matching_run(run, [*runs, same], 'closest')['output_dir_url'], dir_to_url(Path('/same')))
    self.assertIsNone(matching_run(run_context(input='dir/c.jpg'), runs, 'closest'))


class TestCommitRuns(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.tmp = Path(tmp.name)
    self.run = run_context()
    self.run_dir = run_dir_in_commit('default', 'linux', ['base'], {}, self.run.rel_input_path, self.run.database, {})
    patcher = mock.patch('qaboard.config.config', {})
    patcher.start()
    self.addCleanup(patcher.stop)
    # runs that aren't here would have their manifests fetched from the server (and retried for 5s when none answers)
    patcher = mock.patch.object(bit_accuracy, 'fetched_manifests', return_value=None)
    patcher.start()
    self.addCleanup(patcher.stop)

  def storage(self, *users):
    """The commit's outputs directory for each user"""
    commit_dirs = [self.tmp / 'storage' / user / 'commit' for user in users]
    for d in commit_dirs:
      (d / self.run_dir).mkdir(parents=True)
    return mock.patch.object(bit_accuracy, 'commit_outputs_dirs', return_value=commit_dirs)

  def test_asks_qaboard_first(self):
    anywhere = self.tmp / 'anywhere'
    with self.storage('ci'), mock.patch.object(bit_accuracy, 'runs_known_by_qaboard', return_value=(qaboard_run(anywhere),)) as known:
      self.assertEqual(CommitRuns('a' * 40, 'default').find(self.run), [anywhere])
      known.assert_called_once_with('a' * 40, 'default')

  def test_storage_for_every_user(self):
    with self.storage('alice', 'ci'), mock.patch.object(bit_accuracy, 'runs_known_by_qaboard', return_value=None):
      found = CommitRuns('a' * 40, 'default').find(self.run)
    self.assertEqual(found, [self.tmp / 'storage' / user / 'commit' / self.run_dir for user in ['alice', 'ci']])

  def test_storage_when_qaboard_doesnt_know_the_run(self):
    with self.storage('ci'), mock.patch.object(bit_accuracy, 'runs_known_by_qaboard', return_value=(qaboard_run('/x', input='dir/b.jpg'),)):
      found = CommitRuns('a' * 40, 'default').find(self.run)
    self.assertEqual(found, [self.tmp / 'storage' / 'ci' / 'commit' / self.run_dir])

  def test_local_dir_first(self):
    local_dir = self.tmp / 'local'
    (local_dir / self.run_dir).mkdir(parents=True)
    with self.storage('ci'), mock.patch.object(bit_accuracy, 'runs_known_by_qaboard', side_effect=AssertionError):
      self.assertEqual(CommitRuns('a' * 40, 'default', ask_qaboard=False, local_dir=local_dir).find(self.run), [local_dir / self.run_dir])

  def test_local_runs_are_not_in_the_storage(self):
    with self.storage('ci'):
      runs = CommitRuns('a' * 40, 'default', ask_qaboard=False, local_dir=self.tmp / 'local', in_storage=False)
      self.assertEqual(runs.find(self.run), [])
      self.assertEqual(runs.looked_at(self.run), [self.tmp / 'local' / self.run_dir])

  def test_label(self):
    with self.storage('ci'):
      self.assertEqual(CommitRuns('a' * 40, 'other-label', ask_qaboard=False).find(self.run), [])


  def save_run(self, root, configurations, platform='linux', input='dir/a.jpg'):
    """A run saved by `qa run` under `root`"""
    run = run_context(input=input, platform=platform, configurations=configurations)
    output_dir = root / run_dir_in_commit('default', platform, configurations, {}, run.rel_input_path, run.database, {})
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / 'run.json').write_text(json.dumps({'database': '/db', 'input_path': input, 'platform': platform, 'configurations': configurations, 'extra_parameters': {}}))
    return output_dir

  def test_closest_saved_runs(self):
    run = run_context(configurations=['base', {'gain': 3}])
    storage = [self.tmp / 'storage' / user / 'commit' for user in ['alice', 'ci']]
    far = self.save_run(storage[1], ['base', {'gain': 100}])
    close = self.save_run(storage[1], ['base', {'gain': 4}])
    # another input with the same folder name: it would be the closest
    self.save_run(storage[1], ['base', {'gain': 3.1}], input='dir/a.png')
    with mock.patch.object(bit_accuracy, 'commit_outputs_dirs', return_value=storage):
      runs = CommitRuns('a' * 40, 'default', ask_qaboard=False, match='closest')
      self.assertEqual(runs.find(run), [close])
      self.assertEqual(runs.find_runs(run)[0][1]['configurations'], ['base', {'gain': 4}])
      self.assertEqual(CommitRuns('a' * 40, 'default', ask_qaboard=False).find(run), [])
      # the same run in each user's folder
      same = [self.save_run(d, ['base', {'gain': 3}]) for d in storage]
      self.assertEqual(runs.find(run), same)
      self.assertEqual(CommitRuns('a' * 40, 'other-label', ask_qaboard=False, match='closest').find(run), [])
      self.assertIn(far, [d for d, _ in runs.saved_runs_on_input(storage[1], run)])
      self.assertEqual(runs.looked_at(run_context(input='dir/c.jpg'))[0].parts[-3:], ('output', '*', 'dir-c'))

  def test_closest_asks_qaboard_first(self):
    run = run_context(configurations=['base', {'gain': 3}])
    self.save_run(self.tmp / 'storage', ['base', {'gain': 3}])
    known = (qaboard_run(self.tmp / 'anywhere', configurations=['base', {'gain': 4}]),)
    with mock.patch.object(bit_accuracy, 'commit_outputs_dirs', return_value=[self.tmp / 'storage']), \
         mock.patch.object(bit_accuracy, 'runs_known_by_qaboard', return_value=known):
      self.assertEqual(CommitRuns('a' * 40, 'default', match='closest').find(run), [self.tmp / 'anywhere'])


class TestIsBitAccurate(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.new, self.ref = Path(tmp.name) / 'new', Path(tmp.name) / 'ref'
    self.config = {'bit_accuracy': {'ignore': ['debug/']}}
    patcher = mock.patch('qaboard.config.config', self.config)
    patcher.start()
    self.addCleanup(patcher.stop)

  def check(self, **kwargs):
    with mock.patch('click.secho'), mock.patch('click.echo'):
      return is_bit_accurate(self.new, self.ref, run_context(), **kwargs)

  def test_manifests(self):
    write_manifests(self.new, {'out.txt': 'a', 'debug/x': '1'})
    write_manifests(self.ref, {'out.txt': 'a', 'debug/x': '2'})
    self.assertTrue(self.check())
    self.assertTrue(self.check(manifest_name='manifest.inputs.json'))
    write_manifests(self.ref, {'out.txt': 'b'})
    self.assertFalse(self.check())
    # the config is not changed
    self.assertEqual(self.config['bit_accuracy']['ignore'], ['debug/'])

  def test_strict(self):
    write_manifests(self.new, {'out.txt': 'a', 'more.txt': 'a'})
    write_manifests(self.ref, {'out.txt': 'a'})
    self.assertTrue(self.check())
    self.assertFalse(self.check(strict=True))

  def test_reference_whose_manifest_lists_nothing(self):
    """Nothing tells that the run's files are the same: it isn't a pass"""
    write_manifests(self.new, {'out.txt': 'a'})
    write_manifests(self.ref, {})
    with mock.patch('qaboard.bit_accuracy.ui.error') as error:
      self.assertFalse(self.check())
    self.assertIn("the reference's manifest.outputs.json lists no file", error.call_args.args[0])
    self.assertIn("Run the reference again", error.call_args.args[0])
    # `qa check-bit-accuracy-manifest`: no run to do again, the manifest was saved next to the input
    with mock.patch('qaboard.bit_accuracy.ui.error') as error:
      self.assertFalse(self.check(reference_fix="Save it again"))
    self.assertIn("Save it again", error.call_args.args[0])
    self.assertNotIn("Run the reference", error.call_args.args[0])
    # runs that make no files to check are the same
    write_manifests(self.new, {'debug/x': '1', 'log.txt': 'a'})
    self.assertTrue(self.check())
    write_manifests(self.new, {})
    self.assertTrue(self.check())
    # the reference lists files, none of them the run's: compared only with --strict, as before
    write_manifests(self.new, {'out.txt': 'a'})
    write_manifests(self.ref, {'run.json': 'a'})
    self.assertTrue(self.check())
    self.assertFalse(self.check(strict=True))

  def test_no_inputs_listed(self):
    """Runs may list no input: only an empty list of outputs is a failure"""
    write_manifests(self.new, {'out.txt': 'a'})
    write_manifests(self.ref, {'out.txt': 'a'})
    (self.ref / 'manifest.inputs.json').write_text('{}')
    self.assertTrue(self.check(manifest_name='manifest.inputs.json'))

  def test_missing_runs(self):
    write_manifests(self.new, {'out.txt': 'a'})
    self.assertFalse(self.check())
    self.assertFalse(self.check(manifest_name='manifest.inputs.json'))

  def test_files_without_manifests(self):
    for d in [self.new, self.ref]:
      d.mkdir()
      (d / 'out.txt').write_text('same')
    self.assertTrue(self.check())
    (self.ref / 'out.txt').write_text('other')
    self.assertFalse(self.check())




class TestReferencesOnTheServer(unittest.TestCase):
  """Without a storage shared with the server: the reference's files are on it, we compare their manifests"""
  def setUp(self):
    from .test_active_run import FakeServer
    self.tmp = tempfile.TemporaryDirectory()
    self.addCleanup(self.tmp.cleanup)
    self.server = FakeServer()
    self.addCleanup(self.server.close)
    patches = [
      mock.patch('qaboard.api.qaboard_url', self.server.url),
      mock.patch.dict('os.environ', {'XDG_CACHE_HOME': self.tmp.name}),
      mock.patch('qaboard.results._token_for', return_value='token'),
    ]
    for patch in patches:
      patch.start()
      self.addCleanup(patch.stop)

  def reference(self, files, **run):
    url = '/s/uploads/group/repo/-/01/23/output/abc/a.jpg'
    self.server.served[f"{url}/manifest.outputs.json"] = json.dumps({f: {'md5': md5} for f, md5 in files.items()}).encode()
    return {**qaboard_run('/nowhere'), 'output_dir_url': url, 'id': 3, 'finished_at': '2026-11-18T10:00:00Z', 'is_pending': False, **run}

  def find(self, reference):
    with mock.patch.object(bit_accuracy, 'runs_known_by_qaboard', return_value=(reference,)):
      (found, _), = CommitRuns('f' * 40, 'default').find_runs(run_context())
    return found

  def test_compares_the_manifests(self):
    new = Path(self.tmp.name) / 'new'
    write_manifests(new, {'out.png': 'a', 'out.txt': 'b'})
    reference_dir = self.find(self.reference({'out.png': 'a', 'out.txt': 'b'}))
    self.assertTrue(is_bit_accurate(new, reference_dir, run_context()))
    # the reference didn't save its inputs' manifest: nothing to compare
    self.assertTrue(is_bit_accurate(new, reference_dir, run_context(), manifest_name='manifest.inputs.json'))
    self.assertFalse(is_bit_accurate(new, self.find(self.reference({'out.png': 'a', 'out.txt': 'c'}, id=4)), run_context()))
    # with the authentication of `qa`
    self.assertEqual(self.server.requests[0][3]['Authorization'], 'Bearer token')

  def test_finished_runs_manifests_are_fetched_once(self):
    reference = self.reference({'out.png': 'a'})
    self.assertEqual(self.find(reference), self.find(reference))
    self.assertEqual(len([r for r in self.server.requests if r[1].endswith('manifest.outputs.json')]), 1)

  def test_files_cant_be_compared(self):
    new = Path(self.tmp.name) / 'new'
    write_manifests(new, {'out.png': 'a'})
    reference_dir = self.find(self.reference({'out.png': 'a'}))
    with mock.patch.object(bit_accuracy, 'custom_cmp', 'my-diff'):
      self.assertFalse(is_bit_accurate(new, reference_dir, run_context()))
    (new / 'manifest.outputs.json').unlink()
    self.assertFalse(is_bit_accurate(new, reference_dir, run_context()))


if __name__ == '__main__':
  unittest.main()
