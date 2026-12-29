"""
Inputs in buckets, on the machine that runs `qa` (qaboard/bucket_inputs.py): where a database named by a URL is on
this machine (a mount, else the cache), what QA-Board is told it is, globs on what the server lists, and downloads.
The server's side is tested with a real bucket in backend/integration_tests/test_bucket_inputs.py.
"""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from qaboard import bucket_inputs
from qaboard.bucket_inputs import BucketInputsError, Listing


class BucketInputsCase(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.tmp = Path(os.path.realpath(tmp.name))
    self.cache = self.tmp / 'cache'
    self.mount = self.tmp / 'mnt'
    environ = mock.patch.dict('os.environ', {
      'QABOARD_INPUTS_CACHE': str(self.cache),
      'QABOARD_INPUTS_MOUNTS': f's3://mounted/data={self.mount}',
    })
    environ.start()
    self.addCleanup(environ.stop)


class TestWhereDatabasesAre(BucketInputsCase):
  def test_a_database_in_a_bucket_is_a_folder_of_the_cache(self):
    root = bucket_inputs.local_root('s3://bkt/sets/')
    self.assertEqual(root, self.cache / 'bkt' / 'sets')
    self.assertEqual(bucket_inputs.local_root('s3://bkt'), self.cache / 'bkt')
    self.assertEqual(bucket_inputs.url_of(root / 'a' / 'b.png'), 's3://bkt/sets/a/b.png')
    self.assertTrue(bucket_inputs.is_downloaded(root))
    self.assertEqual(bucket_inputs.location('s3://bkt/sets'), root)
    self.assertIsNone(bucket_inputs.location('/data'))

  def test_a_url_that_went_through_path_is_still_a_url(self):
    self.assertEqual(bucket_inputs.as_url(Path('s3://bkt/sets')), 's3://bkt/sets')
    self.assertEqual(bucket_inputs.url_of(Path('s3://bkt/sets')), 's3://bkt/sets')
    self.assertIsNone(bucket_inputs.as_url('/data/s3:/x'))
    self.assertIsNone(bucket_inputs.as_url(None))

  def test_a_mounted_bucket_is_read_where_it_is(self):
    self.assertEqual(bucket_inputs.local_root('s3://mounted/data/x'), self.mount / 'x')
    self.assertEqual(bucket_inputs.url_of(self.mount / 'x' / 'a.png'), 's3://mounted/data/x/a.png')
    self.assertFalse(bucket_inputs.is_downloaded(self.mount / 'x'))
    # only that prefix: its neighbours are downloaded
    self.assertEqual(bucket_inputs.local_root('s3://mounted/data-private'), self.cache / 'mounted' / 'data-private')
    self.assertEqual(bucket_inputs.local_root('s3://mounted/other'), self.cache / 'mounted' / 'other')

  def test_the_longest_mount_wins_and_the_environment_comes_first(self):
    deep, b2 = self.tmp / 'deep', self.tmp / 'b2'
    deep.mkdir()
    b2.mkdir()
    config = {'inputs': {'mounts': {'s3://mounted/data': '/from/yaml', 's3://mounted/data/deep': str(deep), 's3://b2': {'linux': str(b2), 'windows': str(b2)},
                                    's3://b3': '/not/on/this/machine'}}}
    with mock.patch('qaboard.bucket_inputs._inputs_config', return_value=config['inputs']):
      self.assertEqual(bucket_inputs.local_root('s3://mounted/data/x'), self.mount / 'x')
      self.assertEqual(bucket_inputs.local_root('s3://mounted/data/deep/x'), deep / 'x')
      self.assertEqual(bucket_inputs.local_root('s3://b2/x'), b2 / 'x')
      # qaboard.yaml is for every machine: one that doesn't have the folder downloads
      self.assertEqual(bucket_inputs.local_root('s3://b3/x'), self.cache / 'b3' / 'x')
      self.assertTrue(bucket_inputs.is_downloaded(bucket_inputs.local_root('s3://b3/x')))

  def test_the_cache_is_where_the_project_says(self):
    with mock.patch.dict('os.environ', {'XDG_CACHE_HOME': str(self.tmp / 'xdg')}):
      del os.environ['QABOARD_INPUTS_CACHE']
      self.assertEqual(bucket_inputs.cache_dir(), self.tmp / 'xdg' / 'qaboard' / 'inputs')
      with mock.patch('qaboard.bucket_inputs._inputs_config', return_value={'cache': '/shared/qaboard-inputs'}):
        self.assertEqual(bucket_inputs.cache_dir(), Path('/shared/qaboard-inputs'))

  def test_qaboard_is_told_the_url_not_this_machines_folder(self):
    root = bucket_inputs.local_root('s3://bkt/sets')
    self.assertEqual(bucket_inputs.name_of(root), 's3://bkt/sets')
    self.assertEqual(bucket_inputs.name_of(self.mount), 's3://mounted/data')
    self.assertEqual(bucket_inputs.name_of(Path('/data')), Path('/data'))
    self.assertEqual(bucket_inputs.named({'database': root, 'x': 1}), {'database': 's3://bkt/sets', 'x': 1})
    self.assertEqual(bucket_inputs.named({'database': '/data'}), {'database': '/data'})
    self.assertEqual(bucket_inputs.named({'x': 1}), {'x': 1})

  def test_symlinks_to_the_cache_are_the_cache(self):
    self.cache.mkdir()
    link = self.tmp / 'link'
    try:
      link.symlink_to(self.cache)
    except OSError:
      self.skipTest('no symlinks here')
    with mock.patch.dict('os.environ', {'QABOARD_INPUTS_CACHE': str(link)}):
      self.assertEqual(bucket_inputs.url_of(self.cache / 'bkt' / 'a.png'), 's3://bkt/a.png')


class TestGlobs(BucketInputsCase):
  FILES = ['a/1.png', 'a/2.png', 'a/sub/3.png', 'b/seq/f1.raw', 'b/seq/f2.raw', 'c.png', 'a/[x].png']

  def test_listings_glob_like_folders(self):
    """The same answers as Path.glob on the same files: batches behave alike whether inputs are in a bucket or not"""
    root = self.cache / 'bkt'
    real = self.tmp / 'real'
    listing = Listing(root, self.FILES)
    for file in self.FILES:
      (real / file).parent.mkdir(parents=True, exist_ok=True)
      (real / file).write_text('x')
    relative = lambda paths, base: sorted(p.relative_to(base).as_posix() for p in paths)
    for pattern in ['*', 'a/*', 'a/*.png', '**/*.png', 'a', 'b/*', '*/*/*.raw', 'a/?.png', 'a/[12].png', 'a/[!1].png', 'c.png', 'zzz', 'a/sub/3.png']:
      with self.subTest(pattern=pattern):
        self.assertEqual(relative(listing.glob(pattern), root), relative(real.glob(pattern), real))
    for base, pattern in [('a', '*.png'), ('b', '*.raw'), ('', '*.png'), ('b/seq', '*.raw'), ('a/1.png', '*.png')]:
      with self.subTest(base=base, pattern=pattern):
        self.assertEqual(relative(listing.rglob(root / base if base else root, pattern), root),
                         relative((real / base if base else real).rglob(pattern), real))

  def test_the_bucket_is_asked_for_what_a_glob_may_match(self):
    self.assertEqual(bucket_inputs.literal_prefix('scenes/night/*.png'), 'scenes/night/')
    self.assertEqual(bucket_inputs.literal_prefix('scenes/ni*'), 'scenes/ni')
    self.assertEqual(bucket_inputs.literal_prefix('**/*.png'), '')
    self.assertEqual(bucket_inputs.literal_prefix('a/b.png'), 'a/b.png')


class TestListing(BucketInputsCase):
  def test_folders_and_mounts_are_not_listed_by_the_server(self):
    with mock.patch('qaboard.bucket_inputs._ask', side_effect=AssertionError('asked')):
      self.assertIsNone(bucket_inputs.listing(Path('/data'), '*'))
      self.assertIsNone(bucket_inputs.listing(self.mount / 'x', '*'))

  def test_the_server_lists_what_is_downloaded(self):
    root = bucket_inputs.local_root('s3://bkt/sets')
    answer = {'files': [{'path': 'night/1.png', 'size': 3}, {'path': 'night/2.png', 'size': 3}], 'truncated': False}
    with mock.patch('qaboard.bucket_inputs._ask', return_value=answer) as ask:
      listing = bucket_inputs.listing(root, 'night/*.png')
    ask.assert_called_once_with('files', 's3://bkt/sets', prefix='night/')
    self.assertEqual(listing.glob('night/*.png'), [root / 'night' / '1.png', root / 'night' / '2.png'])

  def test_the_server_lists_for_itself(self):
    """backend/api/tuning.py lists batches with this package, reading the bucket: it never calls itself over HTTP"""
    root = bucket_inputs.local_root('s3://bkt/sets')
    asked = []
    def lister(url, prefix):
      asked.append((url, prefix))
      return {'files': [{'path': 'a.png'}]}
    with bucket_inputs.listing_with(lister):
      self.assertEqual(bucket_inputs.listing(root, '*.png').glob('*.png'), [root / 'a.png'])
    self.assertEqual(asked, [('s3://bkt/sets', '')])

  def test_errors_say_what_to_do(self):
    from qaboard.http_client import ResultsError
    refusal = ResultsError('No bucket is connected for s3://bkt')
    refusal.reason, refusal.status = 'bucket_not_connected', 404
    self.assertIn('QABOARD_INPUTS_MOUNTS="s3://bkt=', bucket_inputs._explain(refusal, 's3://bkt'))
    self.assertIn('Admin → Storage', bucket_inputs._explain(refusal, 's3://bkt'))
    old_server = ResultsError('Not found')
    old_server.reason, old_server.status = None, 404
    self.assertIn("doesn't read inputs from buckets yet", bucket_inputs._explain(old_server, 's3://bkt'))


class TestFetch(BucketInputsCase):
  def setUp(self):
    super().setUp()
    self.root = bucket_inputs.local_root('s3://bkt/sets')
    self.downloads = []
    def download(url, target, retries=None):
      self.downloads.append(url)
      Path(target).write_bytes(b'x' * int(url.rsplit('=', 1)[1]))
    patch = mock.patch('qaboard.http_client.download_from_storage', side_effect=download)
    patch.start()
    self.addCleanup(patch.stop)

  def answer(self, *files, truncated=False):
    return {'files': [{'path': path, 'size': size, 'url': f'https://storage/{path}?size={size}'} for path, size in files], 'truncated': truncated}

  def test_an_input_is_downloaded_with_the_files_next_to_it_once(self):
    with mock.patch('qaboard.bucket_inputs._ask', return_value=self.answer(('night/1.png', 4), ('night/1.json', 2))) as ask:
      said = []
      path = bucket_inputs.fetch(self.root, Path('night/1.png'), echo=said.append)
      self.assertEqual(path, self.root / 'night' / '1.png')
      ask.assert_called_once_with('input', 's3://bkt/sets', path='night/1.png')
      self.assertEqual((self.root / 'night' / '1.png').read_bytes(), b'xxxx')
      self.assertEqual((self.root / 'night' / '1.json').read_bytes(), b'xx')
      self.assertEqual(len(self.downloads), 2)
      self.assertEqual(len(said), 1)
      self.assertEqual([p.name for p in (self.root / 'night').iterdir() if p.name.endswith('.part')], [])
      # there with the right size: not again, and nothing said. Also asked by its absolute path
      bucket_inputs.fetch(self.root, self.root / 'night' / '1.png', echo=said.append)
      self.assertEqual(len(self.downloads), 2)
      self.assertEqual(len(said), 1)
    # another size in the bucket: downloaded again
    with mock.patch('qaboard.bucket_inputs._ask', return_value=self.answer(('night/1.png', 9))):
      bucket_inputs.fetch(self.root, 'night/1.png')
    self.assertEqual((self.root / 'night' / '1.png').stat().st_size, 9)

  def test_the_server_is_asked_for_the_input(self):
    """Not through a mock of ours: the request `qa run` sends"""
    with mock.patch('qaboard.bucket_inputs._server', return_value=('https://qaboard', 'group/project')), \
         mock.patch('qaboard.http_client.request_json', return_value=self.answer(('night/1.png', 4))) as request_json:
      bucket_inputs.fetch(self.root, 'night/1.png')
      self.assertEqual(request_json.call_args.args, ('https://qaboard', '/api/v1/input-buckets/input'))
      self.assertEqual(request_json.call_args.kwargs['params'], {'project': 'group/project', 'database': 's3://bkt/sets', 'path': 'night/1.png'})
      bucket_inputs.listing(self.root, 'night/*.png')
      self.assertEqual(request_json.call_args.args[1], '/api/v1/input-buckets/files')
      self.assertEqual(request_json.call_args.kwargs['params'], {'project': 'group/project', 'database': 's3://bkt/sets', 'prefix': 'night/'})
    self.assertEqual((self.root / 'night' / '1.png').stat().st_size, 4)

  def test_a_file_replaced_by_one_of_the_same_size_is_downloaded_again(self):
    first = self.answer(('a.png', 4))
    first['files'][0]['modified'] = 1_700_000_000.0
    with mock.patch('qaboard.bucket_inputs._ask', return_value=first):
      bucket_inputs.fetch(self.root, 'a.png')
      bucket_inputs.fetch(self.root, 'a.png')
    self.assertEqual(len(self.downloads), 1)
    self.assertAlmostEqual((self.root / 'a.png').stat().st_mtime, 1_700_000_000.0, delta=1)
    replaced = self.answer(('a.png', 4))
    replaced['files'][0]['modified'] = 1_800_000_000.0
    with mock.patch('qaboard.bucket_inputs._ask', return_value=replaced):
      bucket_inputs.fetch(self.root, 'a.png')
    self.assertEqual(len(self.downloads), 2)

  def test_runs_that_start_together_download_once(self):
    import threading
    import time
    if os.name == 'nt':
      self.skipTest('no locks on Windows: both download')
    def slow(url, target, retries=None):
      time.sleep(0.2)
      self.downloads.append(url)
      Path(target).write_bytes(b'x' * 4)
    errors = []
    def run():
      try:
        bucket_inputs.fetch(self.root, 'a.png')
      except Exception as e:  # pragma: no cover
        errors.append(e)
    with mock.patch('qaboard.http_client.download_from_storage', side_effect=slow), \
         mock.patch('qaboard.bucket_inputs._ask', return_value=self.answer(('a.png', 4))):
      threads = [threading.Thread(target=run) for _ in range(4)]
      for thread in threads:
        thread.start()
      for thread in threads:
        thread.join()
    self.assertEqual(errors, [])
    self.assertEqual(len(self.downloads), 1)
    # the locks aren't in the inputs' folders
    self.assertEqual(sorted(p.name for p in self.root.iterdir()), ['a.png'])

  def test_what_is_not_downloaded_is_left_alone(self):
    with mock.patch('qaboard.bucket_inputs._ask', side_effect=AssertionError('asked')):
      self.assertIsNone(bucket_inputs.fetch(Path('/data'), 'a.png'))
      self.assertIsNone(bucket_inputs.fetch(self.mount, 'a.png'))

  def test_files_outside_of_the_database_are_refused(self):
    for path in ('../../etc/passwd', '/etc/passwd', 'a/../../b', 'a\\..\\b'):
      with self.subTest(path=path):
        with mock.patch('qaboard.bucket_inputs._ask', return_value=self.answer((path, 1))):
          with self.assertRaises(BucketInputsError):
            bucket_inputs.fetch(self.root, 'night/1.png')
    self.assertEqual(self.downloads, [])

  def test_too_many_files_say_to_mount_the_bucket(self):
    with mock.patch('qaboard.bucket_inputs._ask', return_value=self.answer(('seq/1.raw', 1), truncated=True)):
      with self.assertRaisesRegex(BucketInputsError, 'QABOARD_INPUTS_MOUNTS'):
        bucket_inputs.fetch(self.root, 'seq')
    self.assertEqual(self.downloads, [])

  def test_a_run_takes_one_input_not_the_database(self):
    with self.assertRaisesRegex(BucketInputsError, 'one input'):
      bucket_inputs.fetch(self.root, self.root)

  def test_a_failed_download_leaves_no_file(self):
    from qaboard.http_client import ResultsError
    with mock.patch('qaboard.http_client.download_from_storage', side_effect=ResultsError('503')):
      with mock.patch('qaboard.bucket_inputs._ask', return_value=self.answer(('a.png', 4))):
        with self.assertRaisesRegex(BucketInputsError, 'Could not download s3://bkt/sets/a.png'):
          bucket_inputs.fetch(self.root, 'a.png')
    self.assertFalse((self.root / 'a.png').exists())
    self.assertEqual(list(self.root.glob('.*.part')), [])


class TestTheRestOfQa(BucketInputsCase):
  """What names inputs elsewhere in `qa` knows databases in buckets by their URL"""
  def test_existing_runs_are_matched_by_url(self):
    from qaboard.api import matching_output
    from qaboard.run import RunContext
    root = bucket_inputs.local_root('s3://bkt/sets')
    context = RunContext(type='default', input_path=root / 'night' / '1.png', database=root, platform='linux', configurations=['base'])
    output = {"id": 1, "test_input_database": "s3://bkt/sets", "test_input_path": "night/1.png", "is_pending": False, "platform": "linux",
              "configurations": ["base"], "extra_parameters": {}, "output_dir_url": "/s/x", "output_type": "default"}
    other = {**output, "id": 2, "test_input_path": "night/2.png"}
    self.assertEqual(matching_output(context, [other, output])["id"], 1)
    self.assertIsNone(matching_output(context, [other]))

  def test_output_folders_named_after_the_database_use_the_bucket(self):
    from qaboard.conventions import output_dirs_for_input_part
    root = bucket_inputs.local_root('s3://bkt/sets')
    config = {'outputs': {'output_dir_uses_database': True}}
    self.assertEqual(output_dirs_for_input_part(Path('night/1.png'), root, config).parts[:2], ('bkt', 'sets'))
    self.assertEqual(output_dirs_for_input_part(Path('night/1.png'), self.mount, config).parts[:2], ('mounted', 'data'))
    self.assertEqual(output_dirs_for_input_part(Path('night/1.png'), Path('/data/x'), config).parts[:2], ('data', 'x'))

  def test_the_sdk_gives_the_inputs_local_path(self):
    from qaboard.results import Run
    run = Run.__new__(Run)
    run.database, run.input = 's3://bkt/sets', 'night/1.png'
    try:
      path = run.input_path
    except AttributeError:
      self.skipTest('Run needs more than a database and an input here')
    self.assertEqual(path, self.cache / 'bkt' / 'sets' / 'night' / '1.png')

  def test_agents_redo_runs_of_the_projects_buckets_only(self):
    from qaboard import agent
    folder = self.tmp / 'checkout'
    folder.mkdir()
    (folder / 'qaboard.yaml').write_text('inputs:\n  database: s3://bkt/sets\n')
    self.assertEqual(agent.project_bucket_databases(folder), ['s3://bkt/sets'])
    self.assertEqual(agent.project_databases(folder), [])


class TestBatchFilters(BucketInputsCase):
  def test_inputs_are_downloaded_for_filters_on_their_metadata(self):
    """metadata() may read the input: a batch filtering on it downloads the inputs it lists first"""
    from qaboard.iterators import iter_inputs_at_path
    database = bucket_inputs.location('s3://frames/drives')
    entrypoint = self.tmp / 'entrypoint.py'
    entrypoint.write_text('def metadata(context):\n  return {"night": context.input_path.read_text() == "night"}\n')
    config = {"project": {"entrypoint": str(entrypoint)}}
    def fetch(database, input_path, echo=None):
      Path(input_path).parent.mkdir(parents=True, exist_ok=True)
      Path(input_path).write_text('night' if Path(input_path).stem == 'a' else 'day')
    listed = Listing(database, ['a.txt', 'b.txt'])
    with mock.patch('qaboard.bucket_inputs.listing', return_value=listed), \
         mock.patch('qaboard.bucket_inputs.fetch', side_effect=fetch) as fetched:
      found = list(iter_inputs_at_path('*.txt', database, ['*.txt'], False, config, only={"night": True}))
      self.assertEqual([i.name for i, _ in found], ['a.txt'])
      self.assertEqual(fetched.call_count, 2)
      # without filters, nothing is downloaded: runs fetch their own input
      fetched.reset_mock()
      self.assertEqual(len(list(iter_inputs_at_path('*.txt', database, ['*.txt'], False, config))), 2)
      fetched.assert_not_called()
  def test_a_few_inputs_are_downloaded_at_a_time_and_read_in_order(self):
    import threading
    import time
    from qaboard.iterators import iter_inputs_at_path
    database = bucket_inputs.location('s3://frames/drives')
    entrypoint = self.tmp / 'ordered_entrypoint.py'
    # the project's code: called from one thread, for one input after the other
    entrypoint.write_text('import threading\ncalls = []\ndef metadata(context):\n  calls.append((context.input_path.read_text(), threading.current_thread() is threading.main_thread()))\n'
                          '  return {"calls": len(calls), "last": calls[-1]}\n')
    names = [f'{n:02}' for n in range(12)]
    lock, together = threading.Lock(), threading.Barrier(bucket_inputs.INPUTS_AT_ONCE)
    running, most = [], []
    def fetch(database, input_path, echo=None):
      name = Path(input_path).stem
      with lock:
        running.append(name)
        most.append(len(running))
      if int(name) < bucket_inputs.INPUTS_AT_ONCE:
        together.wait(20)  # breaks if they aren't downloaded at the same time
      time.sleep(0.03 if int(name) % 2 == 0 else 0)  # they don't end in order
      if name == '05':
        with lock:
          running.remove(name)
        raise BucketInputsError('gone')
      Path(input_path).parent.mkdir(parents=True, exist_ok=True)
      Path(input_path).write_text(name)
      echo(f'Fetched {name}')
      with lock:
        running.remove(name)
    database.mkdir(parents=True)
    (database / '05.txt').write_text('05')  # what the cache had
    said = io.StringIO()
    with mock.patch('qaboard.bucket_inputs.listing', return_value=Listing(database, [f'{n}.txt' for n in names])), \
         mock.patch('qaboard.bucket_inputs.fetch', side_effect=fetch), contextlib.redirect_stderr(said):
      config = {"project": {"entrypoint": str(entrypoint)}}
      found = list(iter_inputs_at_path('*.txt', database, ['*.txt'], False, config, exclude={"calls": 3}))
    self.assertEqual([i.stem for i, _ in found], [n for n in names if n != '02'])
    from qaboard.entrypoint import entrypoint_module
    self.assertEqual(entrypoint_module(config).calls, [(n, True) for n in names])
    self.assertEqual(max(most), bucket_inputs.INPUTS_AT_ONCE)
    lines = said.getvalue().splitlines()
    self.assertEqual([line for line in lines if line.startswith('Fetched')], [f'Fetched {n}' for n in names if n != '05'])
    self.assertIn("05.txt wasn't downloaded for metadata(): gone", said.getvalue())

  def test_a_failed_download_still_calls_metadata(self):
    from qaboard.iterators import iter_inputs_at_path
    database = bucket_inputs.location('s3://frames/drives')
    # a download that fails: metadata() still gets the input, which says what it can
    other = self.tmp / 'other_entrypoint.py'
    other.write_text('def metadata(context):\n  return {"there": context.input_path.exists()}\n')
    config = {"project": {"entrypoint": str(other)}}
    with mock.patch('qaboard.bucket_inputs.listing', return_value=Listing(database, ['c.txt'])), \
         mock.patch('qaboard.bucket_inputs.fetch', side_effect=BucketInputsError('no bucket is connected')):
      self.assertEqual(list(iter_inputs_at_path('*.txt', database, ['*.txt'], False, config, only={"there": False})), [(database / 'c.txt', database)])
