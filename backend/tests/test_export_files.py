"""backend/api/export_files.py: the web app says how to name files, the server lists, names and links them"""
import os
import re
import sys
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def export_api(monkeypatch):
  """Loads the real backend/api/export_files.py"""
  monkeypatch.setattr(sys.modules['sqlalchemy.orm'], 'joinedload', MagicMock(), raising=False)
  path = Path(__file__).parent.parent / "backend" / "api" / "export_files.py"
  spec = importlib.util.spec_from_file_location("backend.api._export_files_under_test", path)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


def export_request(export_api, items, **changes):
  """What read_request makes of a request for these items"""
  return export_api.ExportRequest(**{
    "project_id": 'proj', "items": items, "pattern": '*', "template": '{file}', "separator": '_', "windows": True, "folders": True,
    "whole_files": True, "file_in_names": True, "export_type": 'link', "sides": {}, "details": {"type": changes.get('export_type', 'link')},
    "key": '0123abcd', "first": items[0].output, **changes,
  })


def stored_run(tmp_path, id, input_path, files=('out.png',), configurations=('base',), extra_parameters=None, hexsha='a' * 40):
  """A run with files in its folder"""
  output_dir = tmp_path / str(id)
  for f in files:
    (output_dir / f).parent.mkdir(parents=True, exist_ok=True)
    (output_dir / f).write_text(f)
  commit = SimpleNamespace(hexsha=hexsha, project_id='proj')
  test_input = SimpleNamespace(abs_path=Path('/db') / input_path, path=Path(input_path), database=Path('/db'), data={})
  return SimpleNamespace(id=id, output_dir=output_dir, deleted=False, platform='linux', configurations=list(configurations),
                         extra_parameters=extra_parameters or {}, is_pending=False, test_input=test_input,
                         batch=SimpleNamespace(label='default', ci_commit=commit))


def test_plan_names_files_like_the_web_app(export_api, tmp_path):
  new = stored_run(tmp_path, 1, 'scenes/night.dng', files=('out.png', 'debug/mask.png', 'log.txt'))
  ref = stored_run(tmp_path, 2, 'scenes/night.dng', hexsha='b' * 40)
  items = [export_api.Item(new, 'new', {'side': 'new'}), export_api.Item(ref, 'reference', {'side': 'v1'})]
  plan = export_api.make_plan(items, '**/*.png', '{input}__{file}__{side}', '_')
  assert sorted(f['to'] for f in plan['files']) == ['scenes_night__debug_mask__new.png', 'scenes_night__out__new.png', 'scenes_night__out__v1.png']
  assert plan['collisions'] == [] and plan['runs'] == 2 and plan['runs_without_files'] == 0
  # without {side}, the new and reference files have the same names
  plan = export_api.make_plan(items, '*.png', '{input}__{file}', '_')
  assert [[f['to'] for f in same] for same in plan['collisions']] == [['scenes_night__out.png', 'scenes_night__out.png']]
  # a reference run named like several new runs is the same file under several names; the same file twice isn't a collision
  plan = export_api.make_plan([items[1], items[1]], '*.png', '{file}', '_')
  assert len(plan['files']) == 1 and plan['collisions'] == []


def test_plan_reports_what_it_cant_do(export_api, tmp_path):
  run = stored_run(tmp_path, 1, 'a.raw', files=('out.png', 'frames/1.png'))
  plan = export_api.make_plan([export_api.Item(run, 'new', {})], '*', '{file}', '_', folders=False)
  assert [f['to'] for f in plan['files']] == ['out.png'] and plan['folders_skipped'] == 1
  plan = export_api.make_plan([export_api.Item(run, 'new', {'settings': 'x' * 300})], '*.png', '{settings}_{file}', '_')
  assert plan['files'] == [] and list(plan['errors']) and 'too long' in list(plan['errors'])[0]
  with pytest.raises(export_api.ExportError):
    export_api.check_pattern('../*.png')
  with pytest.raises(export_api.ExportError):
    export_api.check_pattern('**.png/x')


@pytest.fixture
def bucket(export_api, monkeypatch):
  """
  A project's bucket as export_files sees it through backend/buckets.py: `objects` {key: bytes}, listed like S3 and
  served over HTTP at the URLs it "signs", answering S3's errors. `connected`, `error`: a bucket gone, or unreachable.
  """
  import threading
  from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
  from urllib.parse import unquote
  real = export_api.buckets
  # `truncated` {key: bytes}: the connection closes after these bytes, midway
  state = SimpleNamespace(objects={}, listed=[], connected=True, error=None, served=[], status={}, truncated={})

  class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
      key = unquote(self.path.lstrip('/'))
      state.served.append(key)
      if key in state.status:
        self.send_response(state.status[key])
        body = b'<Error><Code>AccessDenied</Code><Message>Access Denied</Message></Error>'
      elif key not in state.objects:
        self.send_response(404)
        body = b'<Error><Code>NoSuchKey</Code><Message>The specified key does not exist.</Message></Error>'
      else:
        self.send_response(200)
        body = state.objects[key]
      self.send_header('Content-Length', str(len(body)))
      self.end_headers()
      if key in state.truncated:
        self.wfile.write(body[:state.truncated[key]])
        self.close_connection = True
        return
      self.wfile.write(body)

    def log_message(self, *args):
      pass

  server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
  threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
  # Not through a proxy: corporate ones answer for loopback themselves (400). requests reads `no_proxy` before
  # `NO_PROXY`, so setting one isn't enough when CI sets the other
  for name in ('http_proxy', 'https_proxy', 'all_proxy', 'no_proxy'):
    monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv(name.upper(), raising=False)
  the_bucket = SimpleNamespace(url='s3://team-results/qaboard/', name='team-results', options={})

  def list_objects(bucket, prefix, delimiter=None, limit=100_000):
    state.listed.append(prefix)
    if state.error:
      raise state.error
    for count, key in enumerate(sorted(k for k in state.objects if k.startswith(prefix)), start=1):
      yield {"key": key, "size": len(state.objects[key]), "modified": None}
      if count >= limit:
        return

  def head_object(Bucket, Key):
    if Key not in state.objects:
      error = Exception("Not Found")
      error.response = {"Error": {"Code": "404", "Message": "Not Found"}}
      raise error
    return {"ContentLength": len(state.objects[Key])}

  monkeypatch.setattr(export_api, 'buckets', SimpleNamespace(
    of_url=lambda url, project: the_bucket if state.connected else None, key_of=real.key_of, describe=real.describe,
    human_size=real.human_size, BucketError=real.BucketError, list_objects=list_objects, error_code=real.error_code,
    address_checks=real.address_checks, http_session=real.http_session, ca_bundle=real.ca_bundle,
    client=lambda bucket: SimpleNamespace(head_object=head_object),
    sign_download=lambda bucket, key: f"http://127.0.0.1:{server.server_port}/{key}",
  ))
  yield state
  server.shutdown()


def in_bucket(run, bucket, files):
  """The run keeps these files in its project's bucket"""
  run.storage_url = f's3://team-results/qaboard/proj/-/aa/{run.id}/'
  for path, content in files.items():
    bucket.objects[f'qaboard/proj/-/aa/{run.id}/{path}'] = content if isinstance(content, bytes) else content.encode()
  return run


def test_files_in_buckets_are_listed_with_the_servers(export_api, tmp_path, bucket):
  """Runs with a bucket: their files there match the pattern like the server's, and the server's copy comes first"""
  run = in_bucket(stored_run(tmp_path, 1, 'a.raw', files=('log.txt', 'out.png')), bucket, {
    'out.png': 'the bucket\'s', 'big.png': 'big', 'plots/a.png': 'a', 'plots/deep/b.png': 'b', 'plots/deep/c.bin': 'c', 'x.bin': 'x'})
  items = [export_api.Item(run, 'new', {})]
  plan = export_api.make_plan(items, '*.png', '{file}', '_')
  assert [(f['to'], f['bucket'] and f['bucket'].size) for f in plan['files']] == [('big.png', 3), ('out.png', None)]
  # one listing per run, under what the pattern names
  assert bucket.listed == ['qaboard/proj/-/aa/1/']
  plan = export_api.make_plan(items, '**/*.png', '{file}', '_')
  assert [f['file'] for f in plan['files']] == ['big.png', 'out.png', 'plots/a.png', 'plots/deep/b.png'] and plan['nb_folders'] == 0
  bucket.listed.clear()
  plan = export_api.make_plan(items, 'plots/deep/*', '{file}', '_')
  assert [f['file'] for f in plan['files']] == ['plots/deep/b.png', 'plots/deep/c.bin'] and bucket.listed == ['qaboard/proj/-/aa/1/plots/deep/']
  # folders only the bucket has are exported whole, like the server's
  plan = export_api.make_plan(items, 'plots', '{file}', '_')
  assert [(f['to'], f['folder']['file']) for f in plan['files']] == [('plots/a.png', 'plots'), ('plots/deep/b.png', 'plots'), ('plots/deep/c.bin', 'plots')]
  # what the preview says
  preview = export_api.describe(plan, items, export_api.Folder(tmp_path / 'export', True, True))
  assert preview['nb_downloads'] == 3 and preview['download_bytes'] == 3 and preview['files'][0]['storage'] == 'bucket' and preview['files'][0]['size'] == 1
  assert 'size' not in export_api.describe(export_api.make_plan(items, 'log.txt', '{file}', '_'), items, export_api.Folder(tmp_path, True, True))['files'][0]


def test_folders_in_both_places_have_all_their_files(export_api, tmp_path, bucket):
  run = in_bucket(stored_run(tmp_path, 1, 'a.raw', files=('dma_out/frame_0.bin', 'dma_out/same.bin')), bucket, {
    'dma_out/frame_1.bin': 'one', 'dma_out/same.bin': 'the bucket\'s'})
  plan = export_api.make_plan([export_api.Item(run, 'new', {})], 'dma_out', '{file}', '_')
  assert [(f['to'], bool(f['bucket'])) for f in plan['files']] == [('dma_out/frame_0.bin', False), ('dma_out/frame_1.bin', True), ('dma_out/same.bin', False)]


@pytest.mark.parametrize("pattern", ['*', '*.png', '**/*.png', '**', '**/', 'a', 'a/', 'a/*', 'a/**', 'a/**/*.png', '**/b', '**/b/*', '*/*.png', '[ab]/*', 'a/b/z.png', '.h/*', '?.png'])
def test_buckets_match_patterns_like_the_server(export_api, tmp_path, bucket, pattern):
  """The same files in the server's folder and in a bucket: the same matches, folders included"""
  files = ('x.png', '.dot.png', 'a/y.png', 'a/b/z.png', 'a/b/w.bin', '.h/w.png', 'c.png/inside.txt')
  server = stored_run(tmp_path, 1, 'a.raw', files=files)
  remote = in_bucket(stored_run(tmp_path, 2, 'a.raw', files=()), bucket, {f: f for f in files})
  remote.output_dir.mkdir()
  def found(run):
    files, folders, _, note = export_api.list_files(run, pattern)
    assert note is None
    return ([f.relative_to(run.output_dir).as_posix() for f in files],
            [(d.relative_to(run.output_dir).as_posix(), [f.relative_to(run.output_dir).as_posix() for f in inner]) for d, inner in folders])
  assert found(remote) == found(server)


@pytest.mark.parametrize("pattern", ['*', '**', '**/*', '**/*.png', 'a', 'a/*', 'a/../*.png', 'x.png', 'link', 'link/*', 'broken*', '*/z.png'])
def test_files_are_found_without_a_stat_each(export_api, tmp_path, pattern):
  """What each match is comes from listing its folder: the same as asking for each, links included"""
  run = stored_run(tmp_path, 1, 'a.raw', files=('x.png', 'y.png', 'a/z.png', 'a/w.png', 'a/b/deep.png'))
  folder = run.output_dir
  (folder / 'link').symlink_to(folder / 'a')
  (folder / 'link.png').symlink_to(folder / 'x.png')
  (folder / 'broken.png').symlink_to(folder / 'missing')
  (folder / 'a/broken').symlink_to('/missing')
  expected = {path: path.is_dir() for path in folder.glob(pattern) if path.exists()}
  assert export_api.glob_files(folder, pattern) == expected
  # exported whole: neither what links lead to, nor broken links
  assert [str(path.relative_to(folder)) for path in export_api.folder_files(folder)] == ['link.png', 'x.png', 'y.png', 'a/w.png', 'a/z.png', 'a/b/deep.png']


def test_few_calls_to_the_filesystem(export_api, tmp_path, monkeypatch):
  """On network filesystems each one is a round trip"""
  run = stored_run(tmp_path, 1, 'a.raw', files=[f'plots/{i}.png' for i in range(100)])
  (tmp_path / 'export').mkdir()
  (tmp_path / 'export/7.png').symlink_to('/missing')
  calls = []
  for name in ('stat', 'lstat'):
    call = getattr(os, name)
    monkeypatch.setattr(os, name, lambda *args, call=call, **kwargs: calls.append(args[0]) or call(*args, **kwargs))
  plan = export_api.make_plan([export_api.Item(run, 'new', {})], 'plots/*.png', '{file}', '_', export_dir=tmp_path / 'export')
  assert len(plan['files']) == 100 and len(calls) < 20
  calls.clear()
  assert export_api.plan_bytes(plan) == sum(len((run.output_dir / f['file']).read_bytes()) for f in plan['files'])
  assert len(calls) <= 100


def test_names_already_in_the_export(export_api, tmp_path):
  for name in ('a.png', 'sub/b.png'):
    (tmp_path / name).parent.mkdir(exist_ok=True)
    (tmp_path / name).touch()
  (tmp_path / 'broken.png').symlink_to('/missing')
  names = ['a.png', 'broken.png', 'new.png', 'sub/b.png', 'sub/c.png', 'other/d.png', 'other/e.png', 'a.png/f.png', 'a.png/g.png', 'x/y.png']
  assert export_api.existing_names(tmp_path, names) == {'a.png', 'broken.png', 'sub/b.png'}


def test_runs_whose_bucket_cant_be_read_say_so(export_api, tmp_path, bucket, monkeypatch):
  """A bucket that isn't connected anymore, or can't be listed: the export has what the server holds, and says so"""
  run = in_bucket(stored_run(tmp_path, 1, 'a.raw', files=('log.txt',)), bucket, {'out.png': 'png'})
  other = stored_run(tmp_path, 2, 'b.raw', files=('log.txt', 'out.png'))
  items = [export_api.Item(run, 'new', {'run': '1'}), export_api.Item(other, 'new', {'run': '2'})]
  bucket.connected = False
  plan = export_api.make_plan(items, '*', '{run}_{file}', '_')
  assert sorted(f['to'] for f in plan['files']) == ['1_log.txt', '2_log.txt', '2_out.png']
  [error] = list(plan['errors'])
  assert "(s3://team-results/...), which isn't connected to their project anymore" in error and "those files aren't exported" in error
  # not the key, which says the project and the commit to whoever reads the export's report: the bucket only
  assert 'proj/-/' not in error
  bucket.connected = True
  bucket.error = OSError("Connection refused")
  [error] = list(export_api.make_plan(items, '*', '{run}_{file}', '_')['errors'])
  assert "which couldn't be listed (OSError: Connection refused)" in error
  # runs with more files than we list: the first ones, and a note
  bucket.error = None
  in_bucket(run, bucket, {'a.png': 'a', 'b.png': 'b', 'c.png': 'c'})
  monkeypatch.setattr(export_api, 'MAX_BUCKET_OBJECTS', 2)
  plan = export_api.make_plan(items[:1], '*.png', '{file}', '_')
  assert [f['to'] for f in plan['files']] == ['a.png', 'b.png'] and 'more than 2 files' in list(plan['errors'])[0]


def test_files_in_buckets_are_downloaded_even_for_links(export_api, tmp_path, bucket):
  """They can't be linked: they're copies, said in the result and 0.export.csv"""
  import csv
  run = in_bucket(stored_run(tmp_path, 1, 'a.raw', files=('out.png',)), bucket, {'big.bin': b'\x00' * 1000, 'sub/more.bin': b'more'})
  items = [export_api.Item(run, 'new', {})]
  plan = export_api.make_plan(items, '**/*', '{file}', '_')
  folder = tmp_path / 'export'
  folder.mkdir()
  exported, skipped, problems = export_api.execute(plan, folder, 'link', None, replace=True, items=items)
  assert problems.count == 0 and skipped == [] and len(exported) == 3
  assert (folder / 'big.bin').read_bytes() == b'\x00' * 1000 and (folder / 'sub_more.bin').read_bytes() == b'more'
  assert (folder / 'out.png').samefile(run.output_dir / 'out.png') and [f['to'] for f in exported if f.get('downloaded')] == ['big.bin', 'sub_more.bin']
  # no temporary file left
  assert sorted(p.name for p in folder.iterdir()) == ['big.bin', 'out.png', 'sub_more.bin']
  csv_text, _ = export_api.mapping_texts(exported, items, {"type": "link"})
  rows = {r['name']: (r['exported_as'], r['storage']) for r in csv.DictReader(io_text(csv_text.encode()))}
  assert rows == {'big.bin': ('copy', 'bucket'), 'out.png': ('link', 'server'), 'sub_more.bin': ('copy', 'bucket')}
  # in our folders, again: downloaded again; elsewhere, kept
  exported, skipped, _ = export_api.execute(plan, folder, 'link', None, replace=True, items=items)
  assert len(exported) == 3 and skipped == []
  exported, skipped, _ = export_api.execute(plan, folder, 'link', None, replace=False, items=items)
  assert len(exported) == 1 and len(skipped) == 2


def test_copies_of_bucket_files_are_downloaded_as_the_user(export_api, tmp_path, bucket, monkeypatch):
  """The user's process gets a URL signed for the file, never the bucket's credentials"""
  calls = []
  def as_user(user, f, *args, **kwargs):
    calls.append((user, f.__name__, *map(str, args)))
    return f(*args, **kwargs)
  monkeypatch.setattr(export_api, 'as_user', as_user)
  run = in_bucket(stored_run(tmp_path, 1, 'a.raw', files=()), bucket, {'big.bin': 'big'})
  items = [export_api.Item(run, 'new', {})]
  plan = export_api.make_plan(items, '*', '{file}', '_')
  folder = tmp_path / 'export'
  folder.mkdir()
  exported, _, problems = export_api.execute(plan, folder, 'copy', SimpleNamespace(user_name='alice'), replace=True, items=items)
  assert problems.count == 0 and exported[0]['downloaded'] and (folder / 'big.bin').read_text() == 'big'
  [(user, function, url, dest, size, checks)] = calls
  assert (user, function, dest, size, checks) == ('alice', 'download', str(folder / 'big.bin'), '3', 'None') and url.endswith('/qaboard/proj/-/aa/1/big.bin')
  # copies' checks read samples of the server's files only
  assert export_api.copy_samples(plan, items) == {}
  # what fails in the user's process comes back pickled, with the storage's code
  import pickle
  error = pickle.loads(pickle.dumps(export_api.DownloadError('gone', 'NoSuchKey')))
  assert (str(error), error.code) == ('gone', 'NoSuchKey')


def test_downloads_that_fail_are_grouped_and_explained(export_api, tmp_path, bucket, monkeypatch):
  run = in_bucket(stored_run(tmp_path, 1, 'a.raw', files=('out.png',)), bucket, {f'{n}.bin': 'x' for n in range(4)})
  items = [export_api.Item(run, 'new', {})]
  plan = export_api.make_plan(items, '*', '{file}', '_')
  # removed by the bucket's lifecycle rules after the preview, refused, changed
  del bucket.objects['qaboard/proj/-/aa/1/0.bin']
  del bucket.objects['qaboard/proj/-/aa/1/1.bin']
  bucket.status['qaboard/proj/-/aa/1/2.bin'] = 403
  bucket.objects['qaboard/proj/-/aa/1/3.bin'] = b'longer now'
  folder = tmp_path / 'export'
  folder.mkdir()
  exported, _, problems = export_api.execute(plan, folder, 'link', None, replace=True, items=items)
  assert [f['to'] for f in exported] == ['out.png']
  described = {p['code']: p for p in problems.describe(folder)}
  assert {code: (p['step'], p['actor'], p['count']) for code, p in described.items()} == {
    'NoSuchKey': ('download', 'server', 2), 'AccessDenied': ('download', 'server', 1), 'SizeMismatch': ('download', 'server', 1)}
  assert 'lifecycle rules' in described['NoSuchKey']['message'] and 'Admin → Storage' in described['AccessDenied']['hint']
  # signed URLs are never in what users see
  assert '127.0.0.1' not in json_text(problems.describe(folder))
  # nothing partial is left
  assert sorted(p.name for p in folder.iterdir()) == ['out.png']
  # past the deadline, files of buckets are left, and said so
  monkeypatch.setattr(export_api, 'DOWNLOAD_DEADLINE', -1)
  _, _, problems = export_api.execute(plan, folder, 'link', None, replace=True, items=items)
  assert [(p['code'], p['count']) for p in problems.describe(folder)] == [('TooSlow', 4)]


def test_unreachable_buckets(export_api, tmp_path, bucket, monkeypatch):
  run = in_bucket(stored_run(tmp_path, 1, 'a.raw', files=()), bucket, {'a.bin': 'a'})
  items = [export_api.Item(run, 'new', {})]
  plan = export_api.make_plan(items, '*', '{file}', '_')
  monkeypatch.setattr(export_api.buckets, 'sign_download', lambda bucket, key: 'http://127.0.0.1:1/a.bin?X-Amz-Signature=secret')
  folder = tmp_path / 'export'
  folder.mkdir()
  _, _, problems = export_api.execute(plan, folder, 'link', None, replace=True, items=items)
  [problem] = problems.describe(folder)
  assert problem['code'] == 'Unreachable' and "couldn't reach the project's bucket" in problem['message'] and 'secret' not in json_text(problem)


def test_connections_cut_midway(export_api, tmp_path, bucket):
  """The bucket stops sending midway: urllib3's errors, not requests', are 'Unreachable' too, and leave no partial file"""
  run = in_bucket(stored_run(tmp_path, 1, 'a.raw', files=()), bucket, {'a.bin': b'a' * 5000})
  bucket.truncated['qaboard/proj/-/aa/1/a.bin'] = 100
  items = [export_api.Item(run, 'new', {})]
  plan = export_api.make_plan(items, '*', '{file}', '_')
  folder = tmp_path / 'export'
  folder.mkdir()
  exported, _, problems = export_api.execute(plan, folder, 'link', None, replace=True, items=items)
  [problem] = problems.describe(folder)
  assert exported == [] and problem['code'] == 'Unreachable' and list(folder.iterdir()) == []


def test_buckets_of_endpoints_anyone_may_use_are_read_on_public_addresses_only(export_api, tmp_path, bucket, monkeypatch):
  """QABOARD_BUCKET_ENDPOINTS="*" (backend/buckets.py address_checks): the download checks where it connects"""
  monkeypatch.setenv('QABOARD_BUCKET_ENDPOINTS', '*')
  run = in_bucket(stored_run(tmp_path, 1, 'a.raw', files=()), bucket, {'a.bin': 'a'})
  items = [export_api.Item(run, 'new', {})]
  plan = export_api.make_plan(items, '*', '{file}', '_')
  folder = tmp_path / 'export'
  folder.mkdir()
  # an endpoint admins listed: wherever it is
  monkeypatch.setattr(export_api.buckets.of_url(None, None), 'options', {"endpoint": "http://127.0.0.1"})
  monkeypatch.setenv('QABOARD_BUCKET_ENDPOINTS', 'http://127.0.0.1')
  exported, _, problems = export_api.execute(plan, folder, 'link', None, replace=True, items=items)
  assert problems.count == 0 and (folder / 'a.bin').read_text() == 'a'
  # one `*` allows: the signed URL reaches the server's own network, refused
  monkeypatch.setenv('QABOARD_BUCKET_ENDPOINTS', '*')
  served = len(bucket.served)
  _, _, problems = export_api.execute(plan, folder, 'link', None, replace=True, items=items)
  [problem] = problems.describe(folder)
  assert problem['code'] == 'Unreachable' and len(bucket.served) == served
  assert "127.0.0.1 isn't on the internet" in json_text(problem)


def test_crops_of_bucket_images(export_api, tmp_path, bucket, monkeypatch):
  """Crops need pixels: from a copy on the server (bucket_files.local_copy), never from the whole file downloaded in
  the export's folder, which the user may have replaced"""
  source = gradient(tmp_path / 'source.png')
  run = in_bucket(stored_run(tmp_path, 1, 'a.raw', files=()), bucket, {'out.png': source.read_bytes()})
  copies = []
  monkeypatch.setattr(export_api, 'bucket_copy', lambda path: copies.append(str(path)) or source)
  items = [export_api.Item(run, 'new', {}, [region('roi')])]
  folder = tmp_path / 'export'
  folder.mkdir()
  for whole_files in (True, False):
    copies.clear()
    plan = export_api.make_plan(items, '*.png', '{file}', '_', whole_files=whole_files)
    preview = export_api.describe(plan, items, export_api.Folder(folder, False, True))
    assert (preview['nb_downloads'], preview['download_bytes']) == (1, len(source.read_bytes()))
    exported, _, problems = export_api.execute(plan, folder, 'link', None, replace=True, items=items)
    assert problems.count == 0 and copies == [str(run.output_dir / 'out.png')]
    from PIL import Image
    with Image.open(folder / 'out__roi.png') as image:
      assert image.size == (20, 10) and image.getpixel((0, 0)) == (10, 5, 7)
  # the bucket doesn't have it anymore
  def gone(path):
    raise export_api.DownloadError("gone", 'NoSuchKey')
  monkeypatch.setattr(export_api, 'bucket_copy', gone)
  _, _, problems = export_api.execute(plan, folder, 'link', None, replace=True, items=items)
  assert [(p['step'], p['actor'], p['code']) for p in problems.describe(folder)] == [('download', 'server', 'NoSuchKey')]


def test_exports_download_at_most_what_admins_allow(export_api, tmp_path, bucket, dummy_app, monkeypatch):
  """Exports run in the request: the preview says what would be downloaded, the export refuses more than the limit"""
  from flask import g
  run = in_bucket(stored_run(tmp_path, 1, 'a.raw', files=()), bucket, {'big.bin': b'x' * 3 * 1024 * 1024})
  items = [export_api.Item(run, 'new', {})]
  monkeypatch.setattr(export_api, 'check_folder', lambda export_dir: (not export_dir.exists(), True))
  monkeypatch.setenv('QABOARD_EXPORT_DOWNLOAD_MAX_MB', '2')
  folder = tmp_path / 'export'
  def run_export(dry_run):
    with dummy_app.test_request_context('/api/v1/exports', method='POST'):
      g.user = {"user_name": "alice"}
      g.actor = SimpleNamespace(user=None)
      return export_api.run_export(export_request(export_api, items, pattern='*', template='{file}'), folder, dry_run)
  preview = run_export(dry_run=True)
  assert (preview['nb_downloads'], preview['download_bytes'], preview['limit']['bytes'], preview['limit']['max']) == (1, 3 * 1024 * 1024, 3 * 1024 * 1024, 2 * 1024 * 1024)
  assert preview['limit']['error'].startswith("This export would download 3 MB (1 files) from the project's bucket: QA-Board downloads at most 2 MB per export")
  assert 'QABOARD_EXPORT_DOWNLOAD_MAX_MB' not in preview['limit']['error'] and 'ask your QA-Board admins' in preview['limit']['error']
  with pytest.raises(export_api.ExportError, match='at most 2 MB per export') as e:
    run_export(dry_run=False)
  assert e.value.status == 413 and not folder.exists()
  monkeypatch.setenv('QABOARD_EXPORT_DOWNLOAD_MAX_MB', '4')
  result = run_export(dry_run=False)
  assert result['nb_downloaded'] == 1 and result['downloaded_bytes'] == 3 * 1024 * 1024 and result['limit']['error'] is None


def test_folders_are_exported_with_their_files(export_api, tmp_path):
  """A pattern that matches a folder, e.g. "dma_out": the folder is named like a file, its files keep their names"""
  new = stored_run(tmp_path, 1, 'scenes/night.dng', files=('dma_out/frame_0.bin', 'dma_out/sub/frame:1.bin', 'out.png'))
  ref = stored_run(tmp_path, 2, 'scenes/night.dng', files=('dma_out/frame_0.bin',), hexsha='b' * 40)
  items = [export_api.Item(new, 'new', {'side': 'new'}), export_api.Item(ref, 'reference', {'side': 'ref'})]
  plan = export_api.make_plan(items, 'dma_out', '{input}__{file}__{side}', '_')
  assert [f['to'] for f in plan['files']] == [
    'scenes_night__dma_out__new/frame_0.bin', 'scenes_night__dma_out__new/sub/frame-1.bin', 'scenes_night__dma_out__ref/frame_0.bin']
  assert plan['nb_folders'] == 2 and plan['nb_in_folders'] == 3 and plan['folders_skipped'] == 0 and plan['collisions'] == []
  assert plan['files'][1]['file'] == 'dma_out/sub/frame:1.bin' and plan['files'][1]['folder'] == {'to': 'scenes_night__dma_out__new', 'file': 'dma_out'}
  # one folder per run: like one file, names can leave it out
  plan = export_api.make_plan(items, 'dma_out', '{input}__{file}__{side}', '_', file_in_names='auto')
  assert plan['files'][0]['to'] == 'scenes_night__new/frame_0.bin' and plan['file_in_names'] is False
  # "*": the files, and the folders, whole
  plan = export_api.make_plan(items[:1], '*', '{file}__{side}', '_', windows=False)
  assert [f['to'] for f in plan['files']] == ['dma_out__new/frame_0.bin', 'dma_out__new/sub/frame:1.bin', 'out__new.png']
  # "**/*" matches the folders' files: they're exported, not the folders
  plan = export_api.make_plan(items[:1], '**/*', '{file}__{side}', '_')
  assert sorted(f['to'] for f in plan['files']) == ['dma_out_frame_0__new.bin', 'dma_out_sub_frame-1__new.bin', 'out__new.png'] and plan['nb_folders'] == 0
  # without folders
  plan = export_api.make_plan(items, 'dma_out', '{input}__{file}__{side}', '_', folders=False)
  assert plan['files'] == [] and plan['folders_skipped'] == 2 and plan['runs_without_files'] == 2
  # exported as real folders of hard links, that Windows shares open
  folder = tmp_path / 'export'
  folder.mkdir()
  plan = export_api.make_plan(items, 'dma_out', '{input}__{file}__{side}', '_')
  exported, skipped, problems = export_api.execute(plan, folder, 'link', None, replace=True, items=items)
  assert problems.count == 0 and len(exported) == 3 and not any(f.get('symlink') for f in exported)
  linked = folder / 'scenes_night__dma_out__new' / 'sub' / 'frame-1.bin'
  assert not linked.parent.is_symlink() and linked.samefile(new.output_dir / 'dma_out/sub/frame:1.bin')


def test_links_say_when_they_are_symbolic(export_api, tmp_path, monkeypatch):
  """Hard links don't cross filesystems: symbolic links instead, that Windows shares often can't open"""
  run = stored_run(tmp_path, 1, 'a.raw')
  items = [export_api.Item(run, 'new', {})]
  plan = export_api.make_plan(items, '*.png', '{file}', '_')
  monkeypatch.setattr(export_api.os, 'link', lambda *args: (_ for _ in ()).throw(OSError(18, 'Invalid cross-device link')))
  folder = tmp_path / 'export'
  folder.mkdir()
  exported, _, problems = export_api.execute(plan, folder, 'link', None, replace=True, items=items)
  assert problems.count == 0 and exported[0]['symlink'] and (folder / 'out.png').is_symlink()


def test_windows_compatible_names(export_api, tmp_path):
  """By default, names must work on Windows: case-insensitive, and full paths under 260 characters"""
  new = stored_run(tmp_path, 1, 'a.raw', files=('Out.png',))
  ref = stored_run(tmp_path, 2, 'a.raw', files=('out.png',), hexsha='b' * 40)
  items = [export_api.Item(new, 'new', {}), export_api.Item(ref, 'reference', {})]
  assert len(export_api.make_plan(items, '*.png', '{file}', '_')['collisions']) == 1
  assert export_api.make_plan(items, '*.png', '{file}', '_', windows=False)['collisions'] == []
  # the folder's path counts, as Windows users see it
  folder = Path('/storage/' + 'x' * 240)
  long_settings = [export_api.Item(new, 'new', {'settings': 'gain=4,iso=100'})]
  plan = export_api.make_plan(long_settings, '*.png', '{input}__{settings}__{file}', '_', folder=folder)
  assert [length for length, _ in plan['too_long']] == [len(str(folder)) + 1 + len('a__gain=4,iso=100__Out.png')]
  assert export_api.make_plan(long_settings, '*.png', '{input}__{settings}__{file}', '_', folder=folder, windows=False)['too_long'] == []
  assert export_api.make_plan(long_settings, '*.png', '{file}', '_', folder=Path('/storage/short'))['too_long'] == []
  # characters Windows doesn't allow
  odd = [export_api.Item(new, 'new', {'settings': 'mode:"a|b"'})]
  assert export_api.make_plan(odd, '*.png', '{settings}_{file}', '_')['files'][0]['to'] == 'mode--a-b-_Out.png'
  assert export_api.make_plan(odd, '*.png', '{settings}_{file}', '_', windows=False)['files'][0]['to'] == 'mode:"a|b"_Out.png'


def test_copies_need_the_users_unix_account(export_api, monkeypatch):
  """Copies are made as the user: without their Unix account, the preview says so, before the export fails file after file"""
  monkeypatch.setattr(export_api, "unix_identity", lambda name: (1000, 100, [100]) if name == "alice" else (_ for _ in ()).throw(export_api.UnknownAccountError(name)))
  export_api.check_can_copy(SimpleNamespace(user_name="alice"))
  with pytest.raises(export_api.ExportError, match="doesn't know their Unix account") as e:
    export_api.check_can_copy(SimpleNamespace(user_name="ci[bot]"))
  assert e.value.status == 403
  with pytest.raises(export_api.ExportError):
    export_api.check_can_copy(None)


def gradient(path, size=(100, 50), mode='RGB'):
  """A real image whose pixel (x, y) is (x, y, 7): crops can be checked by their first pixel"""
  from PIL import Image
  image = Image.new(mode, size)
  image.putdata([(x, y, 7) if mode == 'RGB' else (x, y, 7, 255) for y in range(size[1]) for x in range(size[0])])
  path.parent.mkdir(parents=True, exist_ok=True)
  image.save(path)
  return path


def with_images(run, *files, **kwargs):
  for f in files:
    gradient(run.output_dir / f, **kwargs)
  return run


def region(name='roi', x=10, y=5, w=20, h=10, **kwargs):
  return {'name': name, 'x': x, 'y': y, 'w': w, 'h': h, 'unit': 'px', 'image_width': None, 'image_height': None, 'file': None, **kwargs}


def test_file_in_names_auto(export_api, tmp_path, monkeypatch):
  """With "auto", names leave out the file when each run has one, unless different files would get the same name"""
  a = stored_run(tmp_path, 1, 'scenes/a.raw', files=('out.png',))
  b = stored_run(tmp_path, 2, 'scenes/b.raw', files=('out.png',))
  items = [export_api.Item(a, 'new', {'side': 'new'}), export_api.Item(b, 'new', {'side': 'new'})]
  template = '{input}__{file}__{side}'
  plan = export_api.make_plan(items, '*.png', template, '_', file_in_names='auto')
  assert [f['to'] for f in plan['files']] == ['scenes_a__new.png', 'scenes_b__new.png']
  assert plan['file_in_names'] is False and plan['max_files_per_run'] == 1
  # by default, names have the file, like before
  plan = export_api.make_plan(items, '*.png', template, '_')
  assert [f['to'] for f in plan['files']] == ['scenes_a__out__new.png', 'scenes_b__out__new.png'] and plan['file_in_names'] is True
  # a run with two files: names keep the file
  two = stored_run(tmp_path, 3, 'scenes/c.raw', files=('out.png', 'mask.png'))
  plan = export_api.make_plan([*items, export_api.Item(two, 'new', {'side': 'new'})], '*.png', template, '_', file_in_names='auto')
  assert 'scenes_c__mask__new.png' in [f['to'] for f in plan['files']] and plan['file_in_names'] is True and plan['max_files_per_run'] == 2
  # different files with the same name without the file: names keep the file, and the runs are listed once
  listed = []
  list_files = export_api.list_files
  monkeypatch.setattr(export_api, 'list_files', lambda output, *args: listed.append(output.id) or list_files(output, *args))
  other = stored_run(tmp_path, 4, 'scenes/a.raw', files=('mask.png',))
  plan = export_api.make_plan([items[0], export_api.Item(other, 'new', {'side': 'new'})], '*.png', template, '_', file_in_names='auto')
  assert [f['to'] for f in plan['files']] == ['scenes_a__out__new.png', 'scenes_a__mask__new.png'] and plan['collisions'] == []
  assert plan['file_in_names'] is True and sorted(listed) == [1, 4]
  # names can't be made without the file
  plan = export_api.make_plan(items[:1], '*.png', '{file}', '_', file_in_names='auto')
  assert [f['to'] for f in plan['files']] == ['out.png'] and plan['file_in_names'] is True and not plan['errors']


def test_crops_of_regions(export_api, tmp_path):
  """Regions of interest of images are exported as crops, named with {region}"""
  run = with_images(stored_run(tmp_path, 1, 'scenes/a.raw', files=('out.png', 'out.raw', 'other.png')), 'out.png', 'other.png')
  regions = [
    region('roi', x=10, y=5, w=20, h=10, file='out.png'),
    region('half', x=0.5, y=0.5, w=0.25, h=0.5, unit='fraction', file='out.png'),
    # drawn on an image half the size
    region('scaled', x=10, y=5, w=10, h=5, image_width=50, image_height=25, file='out.png'),
    region('clamped', x=90, y=40, w=50, h=50, file='out.png'),
    region('far', x=200, y=0, w=10, h=10, file='out.png'),
    # every matching file
    region('all', x=0, y=0, w=1, h=1),
  ]
  items = [export_api.Item(run, 'new', {'side': 'new'}, regions)]
  plan = export_api.make_plan(items, '*', '{input}__{file}__{side}', '_')
  names = [(f['to'], f['region']['name'] if f['region'] else None) for f in plan['files']]
  assert names == [
    ('scenes_a__other__new.png', None), ('scenes_a__other__new__all.png', 'all'),
    ('scenes_a__out__new.png', None), ('scenes_a__out__new__roi.png', 'roi'), ('scenes_a__out__new__half.png', 'half'),
    ('scenes_a__out__new__scaled.png', 'scaled'), ('scenes_a__out__new__clamped.png', 'clamped'), ('scenes_a__out__new__far.png', 'far'),
    ('scenes_a__out__new__all.png', 'all'),
    ('scenes_a__out__new.raw', None),
  ]
  assert plan['nb_crops'] == 7 and plan['not_croppable'] == ['out.raw'] and plan['collisions'] == []
  # only the crops, named where the template says
  plan = export_api.make_plan(items, '*', '{input}__{region}__{file}', '_', whole_files=False)
  assert [f['to'] for f in plan['files']][:2] == ['scenes_a__all__other.png', 'scenes_a__roi__out.png'] and plan['nb_crops'] == len(plan['files'])

  export_dir = tmp_path / 'export'
  export_dir.mkdir()
  plan = export_api.make_plan(items, '*.png', '{input}__{file}__{side}', '_')
  exported, skipped, problems = export_api.execute(plan, export_dir, 'link', None, replace=True)
  from PIL import Image
  def crop(name):
    with Image.open(export_dir / f'scenes_a__out__new__{name}.png') as image:
      return image.size, image.getpixel((0, 0))
  assert crop('roi') == ((20, 10), (10, 5, 7))
  assert crop('half') == ((25, 25), (50, 25, 7))
  assert crop('scaled') == ((20, 10), (20, 10, 7))
  assert crop('clamped') == ((10, 10), (90, 40, 7))
  assert {f['region']['name']: f['crop'] for f in exported if f['region'] and f['file'] == 'out.png'} == {
    'roi': '10,5,20,10', 'half': '50,25,25,25', 'scaled': '20,10,20,10', 'clamped': '90,40,10,10', 'all': '0,0,1,1'}
  assert [(p['step'], p['actor'], p['code'], p['count'], p['examples'][0]['error']) for p in problems.describe(export_dir)] == [
    ('crop', 'server', 'ValueError', 1, 'region far is outside the image (100x50)')] and skipped == []
  # crops are new files, never links; whole files are links
  crop_path = export_dir / 'scenes_a__out__new__roi.png'
  assert not crop_path.is_symlink() and crop_path.stat().st_nlink == 1
  assert (export_dir / 'scenes_a__out__new.png').samefile(run.output_dir / 'out.png')
  # in our folders, crops are replaced, else kept
  exported, skipped, _ = export_api.execute(plan, export_dir, 'link', None, replace=True)
  assert len(exported) == len(plan['files']) - 1 and skipped == []
  exported, skipped, _ = export_api.execute(plan, export_dir, 'link', None, replace=False)
  assert len(skipped) == plan['nb_crops'] - 1 and len(exported) == 2

  # where crops come from
  exported, _, _ = export_api.execute(plan, export_dir, 'link', None, replace=True)
  csv_text, _ = export_api.mapping_texts(exported, items, {})
  import csv
  rows = {r['name']: r for r in csv.DictReader(io_text(csv_text.encode()))}
  assert (rows['scenes_a__out__new__roi.png']['region'], rows['scenes_a__out__new__roi.png']['crop']) == ('roi', '10,5,20,10')
  assert (rows['scenes_a__out__new.png']['region'], rows['scenes_a__out__new.png']['crop']) == ('', '')


def test_crops_keep_the_images_format(export_api, tmp_path):
  from PIL import Image
  source = tmp_path / 'deep.png'
  Image.new('I;16', (40, 30), 1000).save(source)
  data, box = export_api.crop_image(source, region(x=0, y=0, w=10, h=10), '.png')
  (tmp_path / 'crop.png').write_bytes(data)
  with Image.open(tmp_path / 'crop.png') as image:
    assert image.size == (10, 10) and image.mode.startswith('I') and image.getpixel((0, 0)) == 1000
  # JPEGs can't have transparency
  rgba = gradient(tmp_path / 'rgba.png', mode='RGBA')
  data, box = export_api.crop_image(rgba, region(x=10, y=5, w=20, h=10), '.jpg')
  (tmp_path / 'crop.jpg').write_bytes(data)
  with Image.open(tmp_path / 'crop.jpg') as image:
    assert image.format == 'JPEG' and image.mode == 'RGB' and image.size == (20, 10)


def test_preview_says_where_files_come_from(export_api, tmp_path):
  run = with_images(stored_run(tmp_path, 1, 'a.raw', files=('out.png', 'log.bin')), 'out.png')
  items = [export_api.Item(run, 'new', {'side': 'new'}), export_api.Item(run, 'reference', {'side': 'v1'}, [region('roi'), region('roi', x=0)])]
  plan = export_api.make_plan(items, '*', '{file}__{region}', '_', file_in_names='auto')
  # the same file under the same name is exported once
  preview = export_api.describe(plan, items, export_api.Folder(tmp_path / 'export', True, True))
  assert [(f['to'], f['item'], f['region']) for f in preview['files']] == [
    ('log.bin', 0, None), ('out.png', 0, None), ('out__roi.png', 1, 'roi'), ('out__roi.png', 1, 'roi')]
  assert preview['nb_crops'] == 2 and preview['nb_not_croppable'] == 1 and preview['not_croppable'] == ['log.bin']
  assert preview['file_in_names'] is True and preview['max_files_per_run'] == 2
  # two different crops of the same file with the same name
  assert preview['nb_collisions'] == 1 and [s['region'] for s in preview['collisions'][0]['sources']] == ['roi', 'roi']


def test_regions_are_checked(export_api):
  ok = export_api.check_regions([{'name': ' roi ', 'x': 1, 'y': 2, 'w': 3, 'h': 4}], 0)
  assert ok == [{'name': 'roi', 'x': 1, 'y': 2, 'w': 3, 'h': 4, 'image_width': None, 'image_height': None, 'unit': 'px', 'file': None, 'label': None, 'source': None}]
  assert export_api.check_regions(None, 0) == []
  for regions, message in [
    ([{'x': 1, 'y': 2, 'w': 3, 'h': 4}], 'need a `name`'),
    ([{'name': '  ', 'x': 1, 'y': 2, 'w': 3, 'h': 4}], 'need a `name`'),
    ([{'name': 'a', 'x': float('nan'), 'y': 2, 'w': 3, 'h': 4}], '`x` must be a number'),
    ([{'name': 'a', 'x': '1', 'y': 2, 'w': 3, 'h': 4}], '`x` must be a number'),
    ([{'name': 'a', 'x': 1, 'y': 2, 'w': 0, 'h': 4}], 'must be positive'),
    ([{'name': 'a', 'x': 1, 'y': 2, 'w': 3, 'h': 4, 'unit': 'cm'}], '`unit`'),
    ([{'name': 'a', 'x': 1, 'y': 2, 'w': 3, 'h': 4, 'file': 3}], '`file`'),
    ([{'name': 'a', 'x': 1, 'y': 2, 'w': 3, 'h': 4}] * 501, 'at most 500 regions'),
    ({'name': 'a'}, 'a list'),
  ]:
    with pytest.raises(export_api.ExportError, match=message) as e:
      export_api.check_regions(regions, 3)
    assert e.value.status == 400 and 'runs[3]' in str(e.value)


def test_the_export_is_what_was_previewed(export_api, tmp_path, dummy_app, monkeypatch):
  """POST /api/v1/exports/preview then /api/v1/exports, with the new keys"""
  import json
  from flask import g
  a = with_images(stored_run(tmp_path, 1, 'scenes/a.raw', files=('out.png',)), 'out.png')
  b = with_images(stored_run(tmp_path, 2, 'scenes/b.raw', files=('out.png',)), 'out.png')
  monkeypatch.setattr(export_api, 'Output', MagicMock())
  export_api.Output.query.options.return_value.filter.return_value.all.return_value = [a, b]
  monkeypatch.setattr(export_api, 'check_folder', lambda export_dir: (not export_dir.exists(), True))
  # alice may act on the project: access rules are tested in test_security.py
  monkeypatch.setattr(export_api, 'require_project_access', lambda *args, **kwargs: None)
  folder = tmp_path / 'export'
  body = {
    "project": "proj", "files": "*.png", "template": "{input}__{file}__{side}", "folder": {"path": str(folder), "id": "0123abcd"},
    "file_in_names": "auto",
    "runs": [{"id": 1, "side": "new", "fields": {"side": "new", "region": "not-this"}, "regions": [{"name": "roi", "x": 10, "y": 5, "w": 20, "h": 10}]},
             {"id": 2, "side": "new", "fields": {"side": "new"}}],
  }
  def post(path, body):
    with dummy_app.test_request_context(path, method='POST', json=body):
      g.user = {"user_name": "alice"}
      g.actor = SimpleNamespace(user=None)
      response = export_api.export_runs()
      response, status = response if isinstance(response, tuple) else (response, 200)
      return status, response.get_json()
  status, preview = post('/api/v1/exports/preview', body)
  assert status == 200, preview
  assert [(f['to'], f['item'], f['region']) for f in preview['files']] == [
    ('scenes_a__new.png', 0, None), ('scenes_a__new__roi.png', 0, 'roi'), ('scenes_b__new.png', 1, None)]
  assert preview['file_in_names'] is False and preview['max_files_per_run'] == 1 and preview['nb_crops'] == 1 and not folder.exists()
  status, result = post('/api/v1/exports', body)
  assert status == 200, result
  assert result['nb_files_exported'] == 3 and result['errors'] == [] and [f['to'] for f in result['files']] == [f['to'] for f in preview['files']]
  details = json.loads((folder / '0.export.json').read_text())
  assert details['nb_crops'] == 1 and details['file_in_names'] is False and details['whole_files'] is True
  assert [(r['name'], r['crop']) for r in details['files']][:2] == [('scenes_a__new.png', ''), ('scenes_a__new__roi.png', '10,5,20,10')]
  # what's checked
  for changes, message in [({"file_in_names": "yes"}, "file_in_names"), ({"runs": [{"id": 1, "regions": [{"x": 1}]}]}, "runs\\[0\\].regions\\[0\\]")]:
    status, error = post('/api/v1/exports/preview', {**body, **changes})
    assert status == 400 and re.search(message, error['error']), error
  monkeypatch.setattr(export_api, 'MAX_CROPS', 0)
  status, error = post('/api/v1/exports/preview', body)
  assert status == 400 and 'Too many crops' in error['error']


def test_reference_from_another_project(export_api, tmp_path, dummy_app, monkeypatch):
  """Runs compared with a reference from another project: both are exported, and the link back keeps the comparison"""
  from flask import g
  new = stored_run(tmp_path, 1, 'scenes/a.raw')
  ref = stored_run(tmp_path, 2, 'scenes/a.raw', hexsha='b' * 40)
  ref.batch.ci_commit.project_id = 'other/proj'
  # users act on the project's runs, and only need to see the reference's
  asked = []
  monkeypatch.setattr(export_api, 'require_project_access', lambda user, project, permission='runs.act': asked.append((project, permission)))
  monkeypatch.setattr(export_api, 'Output', MagicMock())
  export_api.Output.query.options.return_value.filter.return_value.all.return_value = [new, ref]
  monkeypatch.setattr(export_api, 'check_folder', lambda export_dir: (not export_dir.exists(), True))
  sides = {"new": {"project": "proj", "commit": "a" * 40, "batch": "default"},
           "reference": {"project": "other/proj", "commit": "b" * 40, "batch": "default"}}
  body = {
    "project": "proj", "files": "*.png", "folder": {"path": str(tmp_path / 'export'), "id": "0123abcd"}, "sides": sides,
    "runs": [{"id": 1, "side": "new", "fields": {"side": "new"}}, {"id": 2, "side": "reference", "fields": {"side": "v1"}}],
  }
  with dummy_app.test_request_context('/api/v1/exports', method='POST', json=body):
    g.user = {"user_name": "alice"}
    g.actor = SimpleNamespace(user=None)
    result = export_api.export_runs().get_json()
  assert [f['to'] for f in result['files']] == ['scenes_a__out__new.png', 'scenes_a__out__v1.png'] and result['nb_files_exported'] == 2
  assert ('proj', 'runs.act') in asked and ('other/proj', 'project.read') in asked and ('other/proj', 'runs.act') not in asked
  url = (tmp_path / 'export' / '0.qa.url').read_text()
  assert f"reference={'b' * 40}" in url and 'ref_project=other%2Fproj' in url
  # in the same project, the link doesn't say it
  assert 'ref_project' not in export_api.page_url({**sides, "reference": {**sides['reference'], "project": "proj"}})


def by_side(export_api, tmp_path):
  """"A folder for new, one for reference": the export makes new/ and reference/ in its folder"""
  new = stored_run(tmp_path, 1, 'scenes/a.raw')
  ref = stored_run(tmp_path, 2, 'scenes/a.raw', hexsha='b' * 40)
  items = [export_api.Item(new, 'new', {'side': 'new'}), export_api.Item(ref, 'reference', {'side': 'reference'})]
  return export_api.make_plan(items, '*.png', '{side}/{input}__{file}', '_')


def test_copies_folders_are_made_as_the_user(export_api, tmp_path, monkeypatch):
  """Copies are written as the user, and so are the folders they go in: the server may not be able to write where the user can"""
  calls = []
  def as_user(user, f, *args, **kwargs):
    calls.append((user, f.__name__, *map(str, args)))
    return f(*args, **kwargs)
  monkeypatch.setattr(export_api, 'as_user', as_user)
  plan = by_side(export_api, tmp_path)
  folder = tmp_path / 'copies'
  folder.mkdir()
  exported, skipped, problems = export_api.execute(plan, folder, 'copy', SimpleNamespace(user_name='alice'), replace=True)
  assert problems.count == 0 and skipped == [] and len(exported) == 2
  assert [c for c in calls if c[1] == 'mkdir_shared'] == [('alice', 'mkdir_shared', str(folder / 'new')), ('alice', 'mkdir_shared', str(folder / 'reference'))]
  assert (folder / 'new' / 'scenes_a__out.png').read_text() == 'out.png'
  # links are made by the server, and so are their folders
  calls.clear()
  folder = tmp_path / 'links'
  folder.mkdir()
  exported, skipped, problems = export_api.execute(plan, folder, 'link', SimpleNamespace(user_name='alice'), replace=True)
  assert problems.count == 0 and len(exported) == 2 and calls == [] and (folder / 'reference' / 'scenes_a__out.png').is_file()


@pytest.mark.skipif(not hasattr(os, 'geteuid') or os.geteuid() != 0, reason="acts as another user: the server runs as root")
def test_copies_and_their_folders_belong_to_the_user(export_api, monkeypatch):
  """For real, as another account: in a folder that belongs to the user, new/ and reference/ are theirs, like the copies"""
  import shutil
  import tempfile
  uid = gid = 54321
  import backend.fs_utils as fs_utils
  monkeypatch.setattr(fs_utils, 'unix_identity', lambda user: (uid, gid, [gid]))
  # the user must reach the runs and the export folder: not in pytest's tmp_path, only root's
  base = Path(tempfile.mkdtemp())
  try:
    base.chmod(0o755)
    plan = by_side(export_api, base / 'runs')
    for path in (base / 'runs').rglob('*'):
      path.chmod(0o755 if path.is_dir() else 0o644)
    (base / 'runs').chmod(0o755)
    folder = base / 'theirs'
    folder.mkdir()
    folder.chmod(0o755)
    os.chown(folder, uid, gid)
    exported, skipped, problems = export_api.execute(plan, folder, 'copy', SimpleNamespace(user_name='alice'), replace=False)
    assert problems.describe(folder) == [] and len(exported) == 2
    for path in ('new', 'reference', 'new/scenes_a__out.png', 'reference/scenes_a__out.png'):
      assert (folder / path).stat().st_uid == uid, path
  finally:
    shutil.rmtree(base)


def failing(export_api, monkeypatch, about='destination', succeed_first=0):
  """Exports where each file fails like it does when the user can't write in the folder, or can't read the runs' files"""
  import errno
  done = []
  def export_file(source, dest, type, user=None):
    if len(done) < succeed_first:
      done.append(dest)
      return
    raise PermissionError(errno.EACCES, 'Permission denied', str(dest if about == 'destination' else source))
  monkeypatch.setattr(export_api, 'export_file', export_file)


def many_runs(export_api, tmp_path, n):
  return [export_api.Item(stored_run(tmp_path, i, f'scenes/{i}.raw'), 'new', {'side': 'new'}) for i in range(n)]


def test_failures_are_grouped_and_explained(export_api, tmp_path, monkeypatch):
  """Users see what went wrong once, with what to do, not one error per file; the first files all fail: we stop"""
  items = many_runs(export_api, tmp_path, 60)
  plan = export_api.make_plan(items, '*.png', '{input}__{file}__{side}', '_')
  folder = tmp_path / 'export'
  folder.mkdir()
  failing(export_api, monkeypatch)
  exported, skipped, problems = export_api.execute(plan, folder, 'copy', SimpleNamespace(user_name='alice'), replace=False, items=items)
  assert exported == [] and problems.count == export_api.GIVE_UP_AFTER and problems.not_attempted == 60 - export_api.GIVE_UP_AFTER
  [problem] = problems.describe(folder)
  assert (problem['step'], problem['actor'], problem['code'], problem['about'], problem['count']) == ('copy', 'alice', 'EACCES', 'destination', 50)
  assert problem['message'] == "Your account (alice) can't write in the export's folder (copying files)."
  assert str(folder) in problem['hint'] and len(problem['examples']) == 3
  assert problem['examples'][0] == {"file": "out.png", "to": "scenes_0__out__new.png", "side": "new",
                                    "error": f"Permission denied: '{folder / 'scenes_0__out__new.png'}'"}
  # scripts read `errors`: one line per problem
  [line] = problems.as_errors(folder)
  assert line.startswith("Your account (alice) can't write in the export's folder (copying files). (50 files) E.g. scenes_0__out__new.png: Permission denied")

  # the runs' files: copies are made as the user, they need to read them
  failing(export_api, monkeypatch, about='source')
  _, _, problems = export_api.execute(plan, folder, 'copy', SimpleNamespace(user_name='alice'), replace=False, items=items)
  [problem] = problems.describe(folder)
  assert problem['about'] == 'source' and problem['message'] == "Your account (alice) can't read these runs' files." and 'export links' in problem['hint']

  # some files are exported: we try them all
  failing(export_api, monkeypatch, succeed_first=1)
  exported, _, problems = export_api.execute(plan, folder, 'copy', SimpleNamespace(user_name='alice'), replace=False, items=items)
  assert len(exported) == 1 and problems.count == 59 and problems.not_attempted == 0


def test_copies_are_refused_when_the_server_cant_act_as_users(export_api, tmp_path, dummy_app, monkeypatch):
  """
  Every copy would fail the same way, and it's the server's setup (uwsgi.ini's cap): the preview says so, the export is
  refused before writing anything, and it doesn't blame the user's account
  """
  from flask import g
  from backend.fs_utils import CannotActAsError
  items = many_runs(export_api, tmp_path, 2)
  outputs = [i.output for i in items]
  monkeypatch.setattr(export_api, 'Output', MagicMock())
  export_api.Output.query.options.return_value.filter.return_value.all.return_value = outputs
  monkeypatch.setattr(export_api, 'check_folder', lambda export_dir: (not export_dir.exists(), True))
  monkeypatch.setattr(export_api, 'require_project_access', lambda *args, **kwargs: None)
  monkeypatch.setattr(export_api, 'unix_identity', lambda name: (1000, 100, [100]))
  def as_user(user, f, *args, **kwargs):
    raise CannotActAsError(user, 'ispq (uid 1411)')
  monkeypatch.setattr(export_api, 'as_user', as_user)
  body = {"project": "proj", "files": "*.png", "type": "copy", "template": "{input}__{file}__{side}", "folder": {"path": str(tmp_path / 'export'), "id": "0123abcd"},
          "runs": [{"id": o.id, "side": "new", "fields": {"side": "new"}} for o in outputs]}
  for path in ('/api/v1/exports/preview', '/api/v1/exports'):
    with dummy_app.test_request_context(path, method='POST', json=body):
      g.user = {"user_name": "alice"}
      g.actor = SimpleNamespace(user=SimpleNamespace(user_name='alice'))
      response = export_api.export_runs()
    if path.endswith('preview'):
      check = response.get_json()['copy_check']
      assert check['folder_error'] is None and "can't act as you" in check['server_error'] and 'CAP_SETUID' in check['server_error']
    else:
      body_, status = response
      assert status == 503 and "can't act as you" in body_.get_json()['error']
  assert not (tmp_path / 'export').exists()


def test_copies_the_server_cant_make_dont_blame_the_users_account(export_api, tmp_path, monkeypatch):
  from backend.fs_utils import CannotActAsError
  def as_user(user, f, *args, **kwargs):
    raise CannotActAsError(user, 'ispq (uid 1411)')
  monkeypatch.setattr(export_api, 'as_user', as_user)
  plan = export_api.make_plan(many_runs(export_api, tmp_path, 3), '*.png', '{input}__{file}', '_')
  folder = tmp_path / 'export'
  folder.mkdir()
  exported, skipped, problems = export_api.execute(plan, folder, 'copy', SimpleNamespace(user_name='alice'), replace=True)
  [problem] = problems.describe(folder)
  assert exported == [] and problem['count'] == 3 and problem['code'] == 'CannotActAsError'
  assert problem['message'].startswith("The QA-Board server can't act as you") and 'CAP_SETUID' in problem['hint']
  assert "can't write" not in problem['message'] + problem['hint']


def test_failed_exports_are_reported_once(export_api, tmp_path, dummy_app, monkeypatch, caplog):
  """Admins get the tracebacks in the logs and one Sentry event per export, users a reference to give them"""
  import types
  from contextlib import contextmanager
  from flask import g
  items = many_runs(export_api, tmp_path, 3)
  outputs = [i.output for i in items]
  monkeypatch.setattr(export_api, 'Output', MagicMock())
  export_api.Output.query.options.return_value.filter.return_value.all.return_value = outputs
  monkeypatch.setattr(export_api, 'check_folder', lambda export_dir: (not export_dir.exists(), True))
  monkeypatch.setattr(export_api, 'require_project_access', lambda *args, **kwargs: None)
  monkeypatch.setattr(export_api, 'unix_identity', lambda name: (1000, 100, [100]))
  # what users can do is checked in test_copies_check_what_the_user_can_do
  monkeypatch.setattr(export_api, 'check_copies', lambda *args: {"folder_error": None, "unreadable": []})
  failing(export_api, monkeypatch)
  events = []
  scope = SimpleNamespace(tags={}, contexts={}, fingerprint=None)
  scope.set_tag = lambda key, value: scope.tags.__setitem__(key, value)
  scope.set_context = lambda key, value: scope.contexts.__setitem__(key, value)
  sentry = types.ModuleType('sentry_sdk')
  sentry.is_initialized = lambda: True
  sentry.new_scope = contextmanager(lambda: (yield scope))
  sentry.capture_exception = lambda error: events.append(error)
  monkeypatch.setitem(sys.modules, 'sentry_sdk', sentry)
  body = {"project": "proj", "files": "*.png", "type": "copy", "template": "{input}__{file}__{side}", "folder": {"path": str(tmp_path / 'export'), "id": "0123abcd"},
          "runs": [{"id": o.id, "side": "new", "fields": {"side": "new"}} for o in outputs]}
  with dummy_app.test_request_context('/api/v1/exports', method='POST', json=body):
    g.user = {"user_name": "alice"}
    g.actor = SimpleNamespace(user=SimpleNamespace(user_name='alice'))
    result = export_api.export_runs().get_json()
  assert result['nb_files_exported'] == 0 and result['nb_failed'] == 3 and result['nb_not_attempted'] == 0
  assert re.fullmatch(r'[0-9a-f]{12}', result['reference']) and [p['count'] for p in result['problems']] == [3]
  # no traceback for users
  assert 'Traceback' not in json_text(result)
  logs = caplog.text
  assert f"export {result['reference']}: 3 files failed" in logs and 'Traceback' in logs and 'PermissionError' in logs
  assert len(events) == 1 and isinstance(events[0], PermissionError)
  assert scope.tags == {'export.reference': result['reference'], 'export.step': 'copy', 'export.by': 'user', 'export.error': 'EACCES'}
  assert scope.fingerprint == ['qaboard-export-failed', 'copy', 'user', 'EACCES', 'destination']
  context = scope.contexts['export']
  assert context["nb_failed"] == 3 and {k: v for k, v in context["copies_as"].items() if k != "groups_known"} == {"user": "alice", "uid": 1000, "gid": 100, "groups": [100]}
  assert context['folder_stat']['mode'] and context['server']['uid'] == os.geteuid()


def io_text(data):
  import io
  return io.StringIO(data.decode())


def json_text(data):
  import json
  return json.dumps(data)


@pytest.mark.skipif(not hasattr(os, 'geteuid') or os.geteuid() != 0, reason="acts as another user: the server runs as root")
def test_copies_check_what_the_user_can_do(export_api, dummy_app, monkeypatch):
  """Before copying, as the user: can they write in the folder, read the runs' files? Not one error per file after"""
  import shutil
  import tempfile
  from flask import g
  uid = gid = 54321
  import backend.fs_utils as fs_utils
  monkeypatch.setattr(fs_utils, 'unix_identity', lambda user: (uid, gid, [gid]))
  monkeypatch.setattr(export_api, 'unix_identity', lambda user: (uid, gid, [gid]))
  monkeypatch.setattr(export_api, 'groups_known', lambda user: False)
  monkeypatch.setattr(export_api, 'check_folder', lambda export_dir: (not export_dir.exists(), False))
  base = Path(tempfile.mkdtemp())
  try:
    base.chmod(0o755)
    new = stored_run(base / 'runs', 1, 'scenes/a.raw')
    ref = stored_run(base / 'runs', 2, 'scenes/a.raw', hexsha='b' * 40)
    for path in [base / 'runs', *(base / 'runs').rglob('*')]:
      path.chmod(0o755 if path.is_dir() else 0o644)
    # the reference's files: only their owner reads them
    (ref.output_dir / 'out.png').chmod(0o600)
    items = [export_api.Item(new, 'new', {'side': 'new'}), export_api.Item(ref, 'reference', {'side': 'reference'})]
    # the server can write there, the user can't
    folder = base / 'servers'
    folder.mkdir()
    folder.chmod(0o755)
    def run(dry_run):
      with dummy_app.test_request_context('/api/v1/exports', method='POST'):
        g.user = {"user_name": "alice"}
        g.actor = SimpleNamespace(user=SimpleNamespace(user_name='alice'))
        return export_api.run_export(export_request(export_api, items, pattern='*.png', template='{side}/{input}__{file}', export_type='copy'), folder, dry_run)
    check = run(dry_run=True)['copy_check']
    assert check['user'] == 'alice' and check['groups_known'] is False and check['nb_checked'] == 2
    assert check['folder_error'] == f"Permission denied: '{folder}'"
    assert check['unreadable'] == [{"side": "reference", "error": f"Permission denied: '{ref.output_dir / 'out.png'}'"}]
    with pytest.raises(export_api.ExportError, match="your account \\(alice\\) can't write in") as e:
      run(dry_run=False)
    assert e.value.status == 403 and list(folder.iterdir()) == []
    # in a folder they can write in, only the files they can't read fail
    folder.chmod(0o777)
    check = run(dry_run=True)['copy_check']
    assert check['folder_error'] is None and len(check['unreadable']) == 1
  finally:
    shutil.rmtree(base)


def test_exports_go_on_when_the_filesystem_doesnt_say_who_can_write(export_api, tmp_path, monkeypatch):
  """Permission calls often fail on NFS: not knowing if the user or the server can write doesn't refuse the export"""
  import errno
  import tempfile
  monkeypatch.setitem(sys.modules, 'backend.exports', MagicMock())
  monkeypatch.setattr(export_api, 'check_storage_path', lambda path: None)
  monkeypatch.setattr(os, 'access', lambda *args, **kwargs: False)
  def mkstemp(*args, **kwargs):
    raise OSError(errno.EIO, os.strerror(errno.EIO))
  monkeypatch.setattr(tempfile, 'mkstemp', mkstemp)
  folder = tmp_path / 'export'
  folder.mkdir()
  check = export_api.can_copy(folder, {})
  assert check['folder_error'] is None and "didn't say" in check['error'] and str(folder) in check['error']
  from backend import models
  monkeypatch.setattr(models, 'Export', MagicMock(), raising=False)
  models.Export.query.filter.return_value.first.return_value = None
  assert export_api.check_folder(folder) == (False, False)
  export_api.check_server_writes(folder)
  # a refusal still refuses
  def refused(*args, **kwargs):
    raise OSError(errno.EACCES, os.strerror(errno.EACCES))
  monkeypatch.setattr(tempfile, 'mkstemp', refused)
  assert export_api.can_copy(folder, {}) == {"folder_error": f"Permission denied: '{folder}'", "unreadable": []}
  with pytest.raises(export_api.ExportError, match="Export copies instead") as e:
    export_api.check_server_writes(folder)
  assert e.value.status == 403 and e.value.reason == 'folder_not_writable'


@pytest.mark.skipif(not hasattr(os, 'geteuid') or os.geteuid() != 0, reason="acts as another user: the server runs as root")
def test_copies_go_where_only_the_user_writes(export_api, dummy_app, monkeypatch):
  """The server isn't root (UWSGI_UID), the folder is the user's: they write the copies and the report, links are refused"""
  import shutil
  import tempfile
  from flask import g
  import backend.fs_utils as fs_utils
  from backend import models
  uid = gid = 54321
  monkeypatch.setitem(sys.modules, 'backend.exports', MagicMock())
  monkeypatch.setattr(models, 'Export', MagicMock(), raising=False)
  models.Export.query.filter.return_value.first.return_value = None
  monkeypatch.setattr(export_api, 'check_storage_path', lambda path: None)
  for module in (fs_utils, export_api):
    monkeypatch.setattr(module, 'unix_identity', lambda user: (uid, gid, [gid]))
  monkeypatch.setattr(export_api, 'groups_known', lambda user: True)
  # we stay root to become the user: only what the server does itself is refused
  real_can_write = fs_utils.can_write
  monkeypatch.setattr(export_api, 'can_write', lambda folder, effective_ids=False: real_can_write(folder, effective_ids) if effective_ids
                      else (False, PermissionError(13, 'Permission denied')))
  base = Path(tempfile.mkdtemp())
  try:
    base.chmod(0o755)
    run = stored_run(base / 'runs', 1, 'a.raw')
    for path in [base / 'runs', *(base / 'runs').rglob('*')]:
      path.chmod(0o755 if path.is_dir() else 0o644)
    folder = base / 'theirs'
    folder.mkdir()
    folder.chmod(0o755)
    os.chown(folder, uid, gid)
    def run_export(export_type, dry_run=False, to=folder):
      with dummy_app.test_request_context('/api/v1/exports', method='POST'):
        g.user = {"user_name": "alice"}
        g.actor = SimpleNamespace(user=SimpleNamespace(user_name='alice'))
        return export_api.run_export(export_request(export_api, [export_api.Item(run, 'new', {})], pattern='*.png', template='{input}', export_type=export_type), to, dry_run)
    with pytest.raises(export_api.ExportError, match="Links are made by the QA-Board server"):
      run_export('link', dry_run=True)
    assert run_export('copy', dry_run=True)['copy_check']['folder_error'] is None
    result = run_export('copy')
    assert result['nb_files_exported'] == 1 and result['nb_failed'] == 0 and result['mapping'] == '0.export.csv'
    written = list(folder.iterdir())
    assert {'a.png', '0.export.csv', '0.export.json'} <= {p.name for p in written}
    assert {p.stat().st_uid for p in written} == {uid}
    # a new folder in theirs: the server can't make it, they do
    real_mkdir_shared = export_api.mkdir_shared
    def mkdir_shared(path):
      if os.geteuid() == 0:
        raise PermissionError(13, 'Permission denied', str(path))
      real_mkdir_shared(path)
    monkeypatch.setattr(export_api, 'mkdir_shared', mkdir_shared)
    assert run_export('copy', to=folder / 'new')['nb_files_exported'] == 1
    assert (folder / 'new').stat().st_uid == uid
    with pytest.raises(export_api.ExportError, match="When creating"):
      run_export('link', to=folder / 'links')
    # never one that was there: people can delete our exports' folders
    with pytest.raises(export_api.ExportError, match="File exists"):
      export_api.create_folder(folder / 'new', 'copy', SimpleNamespace(user_name='alice'))
  finally:
    shutil.rmtree(base)


def test_folders_the_server_cant_see_are_refused(export_api, tmp_path, monkeypatch):
  """They'd look new: we'd replace files in them, and list them as exports people can delete"""
  monkeypatch.setitem(sys.modules, 'backend.exports', MagicMock())
  monkeypatch.setattr(sys.modules['backend.models'], 'Export', MagicMock(), raising=False)
  monkeypatch.setattr(export_api, 'check_storage_path', lambda path: None)
  folder = tmp_path / 'private' / 'mine'
  real_lstat, real_stat = os.lstat, os.stat
  def refuse(real, refused):
    def call(path, *args, **kwargs):
      if str(path) == refused:
        raise PermissionError(13, 'Permission denied', str(path))
      return real(path, *args, **kwargs)
    return call
  monkeypatch.setattr(os, 'lstat', refuse(real_lstat, str(folder)))
  with pytest.raises(export_api.ExportError, match="can't open") as e:
    export_api.check_folder(folder)
  assert e.value.status == 403
  monkeypatch.setattr(os, 'stat', refuse(real_stat, f"{folder}/."))
  with pytest.raises(export_api.ExportError, match="can't open"):
    export_api.check_server_sees(folder)


def test_copies_never_replace_files_the_server_doesnt_see(export_api, tmp_path):
  source, dest = tmp_path / 'source', tmp_path / 'dest'
  source.write_text('new')
  dest.write_text('theirs')
  with pytest.raises(FileExistsError):
    export_api.copy_new(source, dest)
  assert dest.read_text() == 'theirs'


def test_a_report_that_cant_be_written_doesnt_fail_the_export(export_api, tmp_path, monkeypatch, caplog):
  """The files are exported by then"""
  def refused(path, text, replace=False):
    raise OSError(28, 'No space left on device')
  monkeypatch.setattr(export_api, 'write_new', refused)
  writer = export_api.FolderWriter(tmp_path, 'link', None, replace=False)
  assert writer.write_report({'0.export.csv': 'a'}) == () and writer.mapping is None
  assert 'Could not write 0.export.csv' in caplog.text


def test_exports_dont_go_in_the_folders_of_uploaded_runs(export_api, tmp_path, monkeypatch):
  """Those folders are the server's: another project's run would list what an export adds there"""
  from backend import uploads
  monkeypatch.setattr(sys.modules['backend.models'], 'Export', MagicMock(), raising=False)
  monkeypatch.setitem(sys.modules, 'backend.exports', MagicMock())
  monkeypatch.setattr(export_api, 'check_storage_path', lambda path: None)
  runs = tmp_path / 'their' / 'project' / '-'
  monkeypatch.setattr(uploads, 'project_of', lambda path: (str(tmp_path / 'their/project'), 'their/project') if path.startswith(str(runs)) else None)
  with pytest.raises(export_api.ExportError) as refused:
    export_api.check_folder(runs / 'ab' / 'cdef' / 'output' / 'mine')
  assert refused.value.status == 403
  # through a symbolic link too
  runs.mkdir(parents=True)
  (tmp_path / 'share').mkdir()
  (tmp_path / 'share' / 'link').symlink_to(runs)
  with pytest.raises(export_api.ExportError):
    export_api.check_folder(tmp_path / 'share' / 'link')
  assert export_api.check_folder(tmp_path / 'share' / 'new') == (True, True)


# --- Zips: the same plan, written in an archive the browser downloads (backend/api/export_zip.py) ---

@pytest.fixture
def zip_api(export_api, monkeypatch):
  """Loads the real backend/api/export_zip.py, on the export_files.py of export_api"""
  monkeypatch.setitem(sys.modules, 'backend.api.export_files', export_api)
  path = Path(__file__).parent.parent / "backend" / "api" / "export_zip.py"
  spec = importlib.util.spec_from_file_location("backend.api._export_zip_under_test", path)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


@pytest.fixture
def zips(export_api, zip_api, tmp_path, dummy_app, monkeypatch):
  """
  POST /api/v1/exports/zip(/preview), called like the web app does (`form`: the JSON in a form's `request` field), as
  alice; POST /api/v1/exports(/preview) with `folder`. `runs`: the runs Output.query finds. The server sends the
  files under `tmp_path/runs` (check_sendable)
  """
  import io
  import zipfile
  from flask import g
  state = SimpleNamespace(runs=[], zip=None, response=None)
  # every destination, unless a test offers fewer (storage.export_destinations)
  import backend.export_destinations as destinations
  state.offered = list(destinations.CHOICES)
  monkeypatch.setattr(destinations, 'offered', lambda: state.offered)
  monkeypatch.setattr(export_api, 'Output', MagicMock())
  export_api.Output.query.options.return_value.filter.return_value.all.side_effect = lambda: state.runs
  # alice may act on the project: access rules are tested in test_security.py
  monkeypatch.setattr(export_api, 'require_project_access', lambda *args, **kwargs: None)
  storage = tmp_path / 'runs'
  def check_sendable(path):
    if not Path(os.path.realpath(path)).is_relative_to(storage):
      raise zip_api.RefusedFile("QA-Board doesn't send files outside its storage")
  monkeypatch.setattr(zip_api, 'check_sendable', check_sendable)

  def call(path, handler, **kwargs):
    with dummy_app.test_request_context(path, method='POST', **kwargs):
      g.user = {"user_name": "alice"}
      g.actor = SimpleNamespace(user=None, token=None)
      response = handler()
      response, status = response if isinstance(response, tuple) else (response, response.status_code)
      if response.mimetype == 'application/zip':
        # sent while it's written: read in the request, like uWSGI does
        state.response = response
        state.zip = zipfile.ZipFile(io.BytesIO(b''.join(response.response)))
        return status, state.zip
      return status, response.get_json()

  def post(body, preview=False, form=False):
    path = '/api/v1/exports/zip/preview' if preview else '/api/v1/exports/zip'
    import json
    return call(path, zip_api.export_zip, **({"data": {"request": json.dumps(body)}} if form else {"json": body}))

  def folder(body, preview=False):
    return call('/api/v1/exports/preview' if preview else '/api/v1/exports', export_api.export_runs, json=body)

  state.call, state.post, state.folder, state.storage = call, post, folder, storage
  return state


def zip_body(**changes):
  return {
    "project": "proj", "files": "*", "template": "{input}__{file}__{side}", "folder": {"name": "night scenes", "id": "0123abcd"},
    "sides": {"new": {"project": "proj", "commit": "a" * 40, "batch": "default"}},
    "runs": [{"id": 1, "side": "new", "fields": {"side": "new"}, "regions": [{"name": "roi", "x": 10, "y": 5, "w": 20, "h": 10}]},
             {"id": 2, "side": "new", "fields": {"side": "new"}}],
    **changes,
  }


def one_run(**changes):
  return zip_body(runs=[{"id": 1, "side": "new", "fields": {"side": "new"}}], **changes)


def test_zips_have_the_files_the_crops_and_the_report_of_folders(export_api, zips):
  """The same names, crops and report as an export to a folder, in a zip: copies, folders with their files"""
  import csv
  import json
  import zipfile
  from PIL import Image
  a = with_images(stored_run(zips.storage, 1, 'scenes/a.raw', files=('log.txt', 'frames/1.bin', 'frames/2/x.bin')), 'out.png')
  b = with_images(stored_run(zips.storage, 2, 'scenes/b.raw', files=()), 'out.png')
  zips.runs = [a, b]
  status, preview = zips.post(zip_body(), preview=True)
  assert status == 200, preview
  names = [f['to'] for f in preview['files']]
  assert names == ['scenes_a__frames__new/1.bin', 'scenes_a__frames__new/2/x.bin', 'scenes_a__log__new.txt', 'scenes_a__out__new.png',
                   'scenes_a__out__new__roi.png', 'scenes_b__out__new.png']
  # what it weighs: whole files, not crops; the cap; no folder
  whole = sum(os.path.getsize(p) for p in [a.output_dir / 'log.txt', a.output_dir / 'frames/1.bin', a.output_dir / 'frames/2/x.bin', a.output_dir / 'out.png', b.output_dir / 'out.png'])
  assert (preview['destination'], preview['type'], preview['limit']) == ('zip', 'copy', {"bytes": whole, "max": 2048 * 1024 * 1024, "error": None})
  assert preview['filename'] == 'proj-aaaaaaaa-night-scenes.zip' and 'folder' not in preview and 'zip_bytes' not in preview

  # the web app sends the request in a form, into a hidden frame: the zip comes back as the answer
  for form in (True, False):
    status, archive = zips.post(zip_body(), form=form)
    assert status == 200, archive
    headers = zips.response.headers
    assert (headers['Content-Disposition'], headers['X-Accel-Buffering'], headers['Cache-Control']) == ('attachment; filename="proj-aaaaaaaa-night-scenes.zip"', 'no', 'no-store')
    assert archive.testzip() is None
    assert archive.namelist() == [*names, '0.qa.html', '0.qa.url', '0.export.csv', '0.export.json']
  assert archive.read('scenes_a__frames__new/2/x.bin') == b'frames/2/x.bin' and archive.read('scenes_b__out__new.png') == (b.output_dir / 'out.png').read_bytes()
  with Image.open(archive.open('scenes_a__out__new__roi.png')) as image:
    assert image.size == (20, 10) and image.getpixel((0, 0)) == (10, 5, 7)
  # media as they are, text compressed
  assert archive.getinfo('scenes_a__out__new.png').compress_type == zipfile.ZIP_STORED and archive.getinfo('0.export.csv').compress_type == zipfile.ZIP_DEFLATED
  rows = {r['name']: r for r in csv.DictReader(io_text(archive.read('0.export.csv')))}
  assert sorted(rows) == sorted(names)
  assert (rows['scenes_a__out__new.png']['exported_as'], rows['scenes_a__out__new__roi.png']['exported_as'], rows['scenes_a__out__new__roi.png']['crop']) == ('copy', 'crop', '10,5,20,10')
  assert rows['scenes_a__out__new.png']['source'] == str(a.output_dir / 'out.png')
  details = json.loads(archive.read('0.export.json'))
  assert (details['destination'], details['type'], details['nb_exported'], details['nb_failed'], details['errors']) == ('zip', 'copy', 6, 0, [])
  assert details['runs']['1']['folder'] == str(a.output_dir)
  assert f"commit/{'a' * 40}" in archive.read('0.qa.url').decode()


def test_zips_dont_say_server_paths_where_people_dont_open_them(export_api, zips, monkeypatch):
  """storage.shared_paths off: the report says the files' paths in their run, not on the server"""
  import csv
  import json
  run = stored_run(zips.storage, 1, 'scenes/a.raw', files=('logs/log.txt',))
  zips.runs = [run]
  monkeypatch.setattr(export_api, 'shared_paths', lambda: False)
  status, archive = zips.post(one_run(files='**/*.txt', template='{file}'))
  assert status == 200, archive
  [row] = csv.DictReader(io_text(archive.read('0.export.csv')))
  assert (row['name'], row['file'], row['source']) == ('logs_log.txt', 'logs/log.txt', 'logs/log.txt')
  text = archive.read('0.export.json').decode()
  assert 'folder' not in json.loads(text)['runs']['1'] and str(zips.storage) not in text


def test_zips_of_bucket_files(export_api, zips, bucket):
  """Files runs keep in their project's bucket: read by the server from a URL it signs, streamed in the zip"""
  run = in_bucket(stored_run(zips.storage, 1, 'scenes/a.raw', files=('log.txt',)), bucket, {'big.bin': b'\x01' * 3000, 'gone.bin': b'x', 'cut.bin': b'c' * 5000})
  zips.runs = [run]
  body = one_run(template='{file}')
  status, preview = zips.post(body, preview=True)
  assert status == 200, preview
  assert preview['limit']['bytes'] == 3000 + 1 + 5000 + len('log.txt') and preview['nb_downloads'] == 3
  # its policy changed after the preview; a connection cut midway
  bucket.status['qaboard/proj/-/aa/1/gone.bin'] = 403
  bucket.truncated['qaboard/proj/-/aa/1/cut.bin'] = 100
  status, archive = zips.post(body)
  assert status == 200 and archive.testzip() is None
  # what failed midway isn't in the zip, not even truncated
  assert archive.read('big.bin') == b'\x01' * 3000 and 'gone.bin' not in archive.namelist() and 'cut.bin' not in archive.namelist()
  import csv
  import json
  rows = {r['name']: (r['exported_as'], r['storage']) for r in csv.DictReader(io_text(archive.read('0.export.csv')))}
  assert rows == {'big.bin': ('copy', 'bucket'), 'log.txt': ('copy', 'server')}
  problems = {p['code']: p for p in json.loads(archive.read('0.export.json'))['problems']}
  assert {(p['step'], p['actor'], p['code'], p['count']) for p in problems.values()} == {('download', 'server', 'AccessDenied', 1), ('download', 'server', 'Unreachable', 1)}
  errors = archive.read('0.export-errors.txt').decode()
  assert errors.startswith('2 of the 4 files are in the zip.') and 'refused to give the files' in errors and '127.0.0.1' not in errors
  assert errors.endswith('Not there:\ncut.bin\ngone.bin\n')


def test_zips_are_refused_above_the_cap_before_anything_is_sent(export_api, zip_api, zips, bucket, monkeypatch):
  run = stored_run(zips.storage, 1, 'scenes/a.raw', files=())
  (run.output_dir).mkdir(parents=True)
  (run.output_dir / 'big.bin').write_bytes(b'x' * 3 * 1024 * 1024)
  zips.runs = [run]
  body = one_run()
  monkeypatch.setenv('QABOARD_EXPORT_DOWNLOAD_MAX_MB', '2')
  status, preview = zips.post(body, preview=True)
  assert status == 200 and (preview['limit']['bytes'], preview['limit']['max']) == (3 * 1024 * 1024, 2 * 1024 * 1024)
  # for people: no setting's name, what to do; a folder where there are
  assert preview['limit']['error'] == ("This zip would be 3 MB: QA-Board makes zips of 2 MB at most. Export fewer runs or files (a narrower pattern), "
                                       "in several zips, or ask your QA-Board admins to raise the limit. Or export to a new folder: it has no size limit.")
  status, error = zips.post(body)
  assert status == 413 and error['error'] == preview['limit']['error']
  monkeypatch.setattr(zip_api, 'shared_paths', lambda: False)
  assert 'new folder' not in zips.post(body)[1]['error']

  # the images it crops come from the bucket too: they count, even if crops aren't
  image = io_bytes_png()
  bucket_run = in_bucket(stored_run(zips.storage, 2, 'scenes/b.raw', files=()), bucket, {'big.png': image})
  zips.runs = [bucket_run]
  monkeypatch.setattr(export_api, 'download_max', lambda: len(image) - 1)
  monkeypatch.setattr(zip_api, 'download_max', lambda: len(image) - 1)
  body = zip_body(runs=[{"id": 2, "side": "new", "fields": {"side": "new"}, "regions": [{"name": "roi", "x": 1, "y": 1, "w": 2, "h": 2}]}],
                  files='*.png', whole_files=False)
  status, preview = zips.post(body, preview=True)
  assert status == 200 and preview['limit']['bytes'] == 0 and "would download" in preview['limit']['error']
  assert zips.post(body)[0] == 413


def io_bytes_png():
  import io
  from PIL import Image
  data = io.BytesIO()
  Image.new('RGB', (8, 8)).save(data, format='PNG')
  return data.getvalue()


def test_zips_check_the_request_each_time(export_api, zip_api, zips, monkeypatch):
  """Nothing is kept between requests: access is checked when it's downloaded; forms carry JSON"""
  zips.runs = [with_images(stored_run(zips.storage, 1, 'scenes/a.raw', files=()), 'out.png')]
  from flask import jsonify
  monkeypatch.setattr(export_api, 'require_project_access', lambda *args, **kwargs: (jsonify({"error": "no"}), 403))
  assert zips.post(one_run())[0] == 403
  monkeypatch.setattr(export_api, 'require_project_access', lambda *args, **kwargs: None)
  status, error = zips.call('/api/v1/exports/zip', zip_api.export_zip, data={"request": "not json"})
  assert status == 400 and 'JSON' in error['error']


def test_zips_send_only_what_people_could_open_and_stop_in_time(export_api, zip_api, zips, monkeypatch):
  """Not a run's link to the server's files; past the deadline, the zip ends with the report of what's missing"""
  import json
  run = with_images(stored_run(zips.storage, 1, 'scenes/a.raw', files=('log.txt',)), 'out.png')
  secret = zips.storage.parent / 'secret.txt'
  secret.write_text('the server only')
  (run.output_dir / 'secret.txt').symlink_to(secret)
  zips.runs = [run]
  body = one_run(template='{file}')
  status, archive = zips.post(body)
  assert status == 200
  assert 'secret.txt' not in archive.namelist() and {'log.txt', 'out.png'} <= set(archive.namelist())
  [problem] = json.loads(archive.read('0.export.json'))['problems']
  assert (problem['step'], problem['actor'], problem['code']) == ('copy', 'server', 'RefusedFile') and "doesn't send" in problem['message']
  assert str(secret) not in archive.read('0.export.json').decode()

  # past the deadline before a file: left out
  monkeypatch.setattr(zip_api, 'ZIP_DEADLINE', -1)
  status, archive = zips.post(body)
  assert archive.testzip() is None and archive.namelist() == ['0.qa.html', '0.qa.url', '0.export.csv', '0.export.json', '0.export-errors.txt']
  errors = archive.read('0.export-errors.txt').decode()
  assert 'took too long' in errors and 'Export fewer files at a time' in errors and errors.endswith('Not there:\nlog.txt\nout.png\nsecret.txt\n')

  # past the deadline while a file is sent: it isn't in the zip, which ends valid, with the report
  monkeypatch.setattr(zip_api, 'ZIP_DEADLINE', 210)
  monkeypatch.setattr(zip_api, 'ZIP_CHUNK', 4)
  clock = iter([0])
  monkeypatch.setattr(zip_api, 'monotonic', lambda: next(clock, 10 ** 12))
  status, archive = zips.post(one_run(files='log.txt', template='{file}'))
  assert archive.testzip() is None and archive.namelist() == ['0.qa.html', '0.qa.url', '0.export.csv', '0.export.json', '0.export-errors.txt']
  [problem] = json.loads(archive.read('0.export.json'))['problems']
  assert (problem['code'], problem['examples'][0]['to']) == ('TooSlow', 'log.txt')
  assert archive.read('0.export-errors.txt').decode().endswith('Not there:\nlog.txt\n')


def test_folders_are_refused_where_people_dont_open_the_servers_folders(export_api, zips, monkeypatch):
  zips.runs = [with_images(stored_run(zips.storage, 1, 'scenes/a.raw', files=()), 'out.png'), with_images(stored_run(zips.storage, 2, 'scenes/b.raw', files=()), 'out.png')]
  monkeypatch.setattr(export_api, 'check_folder', lambda export_dir: (True, True))
  monkeypatch.setattr(export_api, 'shared_paths', lambda: False)
  for preview in (True, False):
    status, error = zips.folder(zip_body(), preview=preview)
    assert (status, error['reason'], error['error']) == (400, 'no_shared_paths', export_api.NO_SHARED_PATHS_ERROR) and 'zip' in error['error']
  assert zips.post(zip_body(), preview=True)[0] == 200
  monkeypatch.setattr(export_api, 'shared_paths', lambda: True)
  status, preview = zips.folder(one_run(folder={"path": str(zips.storage.parent / 'export'), "id": "0123abcd"}), preview=True)
  assert status == 200 and preview['destination'] == 'folder' and preview['folder'] == str(zips.storage.parent / 'export') and 'filename' not in preview


def test_destinations_the_server_doesnt_offer_are_refused(export_api, zips, monkeypatch):
  """storage.export_destinations: by default folders where people open the server's storage, zips elsewhere"""
  zips.runs = [with_images(stored_run(zips.storage, 1, 'scenes/a.raw', files=()), 'out.png'), with_images(stored_run(zips.storage, 2, 'scenes/b.raw', files=()), 'out.png')]
  monkeypatch.setattr(export_api, 'check_folder', lambda export_dir: (True, True))
  monkeypatch.setattr(export_api, 'shared_paths', lambda: True)
  zips.offered = ['folder']
  for preview in (True, False):
    status, error = zips.post(zip_body(), preview=preview)
    assert (status, error['reason'], error['destinations']) == (400, 'export_destination_off', ['folder'])
    assert error['error'].startswith("This QA-Board server doesn't export to zips to download: it exports to folders of its shared storage.")
  in_folder = zip_body(folder={"path": str(zips.storage.parent / 'export'), "id": "0123abcd"})
  assert zips.folder(in_folder, preview=True)[0] == 200
  zips.offered = ['zip', 'bucket']
  status, error = zips.folder(in_folder, preview=True)
  assert (status, error['reason']) == (400, 'export_destination_off') and 'zips to download and projects\' buckets' in error['error']
  assert zips.post(zip_body(), preview=True)[0] == 200


def test_offered_destinations(monkeypatch):
  import backend.export_destinations as destinations
  import backend.settings
  import backend.storage
  chosen, shared = [], True
  monkeypatch.setattr(backend.settings, 'setting', lambda key: chosen if key == 'storage.export_destinations' else None)
  monkeypatch.setattr(backend.storage, 'shared_paths', lambda: shared)
  assert destinations.offered() == ['folder']
  shared = False
  assert destinations.offered() == ['zip']
  # in the web app's order; folders need shared paths; unknown names are ignored
  chosen = ['agent', 'folder', 'bucket', 'nope']
  assert destinations.offered() == ['bucket', 'agent']
  chosen = ['folder']
  assert destinations.offered() == ['zip']
  shared, chosen = True, ['zip', 'folder']
  assert destinations.offered() == ['folder', 'zip']
  assert destinations.not_offered('zip') is None
  message, reason = destinations.not_offered('agent')
  assert reason == 'export_destination_off' and 'team machines' in message and 'Export destinations' in message
  # every destination says what admins call it
  assert {destinations.destination_class(kind).offer for kind in destinations.DESTINATIONS} == {'folder', 'zip', 'bucket', 'agent'}
  with pytest.raises(ValueError, match="not nope"):
    backend.settings.validate('storage.export_destinations', ['zip', 'nope'])
  assert backend.settings.validate('storage.export_destinations', [' zip ', 'bucket']) == ['zip', 'bucket']


def test_folders_people_choose_on_windows_shares(export_api, zips, monkeypatch):
  """"A folder I choose": Windows paths on the shares of the path mappings, as people paste them, else what shares it knows"""
  import qaboard.compat
  zips.runs = [with_images(stored_run(zips.storage, 1, 'scenes/a.raw', files=()), 'out.png')]
  monkeypatch.setattr(export_api, 'check_folder', lambda export_dir: (True, True))
  monkeypatch.setattr(export_api, 'shared_paths', lambda: True)
  root = zips.storage.parent
  monkeypatch.setattr(qaboard.compat, 'mappings', (('\\\\NetApp\\Algo\\', f'{root}/'), ('Z:', f'{root}/z')))
  for pasted, folder in [
    (' "\\\\netapp\\algo\\exports\\mine" ', root / 'exports' / 'mine'),
    ('//NETAPP/algo/exports/mine/', root / 'exports' / 'mine'),
    ('\\\\netapp\\algo/exports\\mine', root / 'exports' / 'mine'),
    ('z:\\mine', root / 'z' / 'mine'),
    (f"'{root}/linux'", root / 'linux'),
  ]:
    status, preview = zips.folder(one_run(folder={"path": pasted, "id": "0123abcd"}), preview=True)
    assert (status, preview.get('folder')) == (200, str(folder)), pasted
  for pasted in ('\\\\netapp\\algo2\\exports', 'Y:\\exports', '"\\\\other\\share"'):
    status, error = zips.folder(one_run(folder={"path": pasted, "id": "0123abcd"}), preview=True)
    assert (status, error['reason'], error['shares']) == (400, 'unknown_windows_share', ['\\\\NetApp\\Algo', 'Z:']), pasted
    assert pasted.strip('"') in error['error'] and 'The shares it knows are \\\\NetApp\\Algo, Z:' in error['error']
  status, error = zips.folder(one_run(folder={"path": 'exports/mine', "id": "0123abcd"}), preview=True)
  assert status == 400 and error['error'].startswith("Give the folder's full path, not exports/mine") and 'reason' not in error
  monkeypatch.setattr(qaboard.compat, 'mappings', ())
  status, error = zips.folder(one_run(folder={"path": 'C:\\Users\\me', "id": "0123abcd"}), preview=True)
  assert (status, error['reason'], error['shares']) == (400, 'unknown_windows_share', []) and 'knows no Windows shares' in error['error']
