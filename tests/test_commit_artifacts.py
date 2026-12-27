"""
Tests for qaboard/commit_artifacts.py: a commit's artifacts sent to the server by `qa save-artifacts`, and fetched
by the pods that run from them. The fake server answers like backend/api/commit_artifacts.py: change them together.
"""
import contextlib
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, quote, unquote, urlsplit

from qaboard import commit_artifacts
from qaboard.commit_artifacts import ArtifactsError, ServerTooOld, bundle_hash, fetch, listing, read_marker, send

COMMIT = "0123456789abcdef0123456789abcdef01234567"
PROJECT = "group/repo/sub"


class FakeServer:
  """
  The commit's artifacts folder is `files` ({path in the repository: bytes}), executables in `modes`.
  GET /api/v1/commit/<commit>/artifacts lists what the manifests under sub/manifests/ list, and the manifests;
  PUT .../files/<path> checks X-Content-SHA256; GET /s/artifacts/<path> serves the files.
  `bucket`: the project has a bucket for artifacts, {path: bytes}: POST .../upload-plan signs /bucket/<path> for the
  files that aren't manifests nor qaboard.yaml, the listing gives a `download` URL for them. None: a server from
  before buckets (404), False: no bucket ({"direct": false}). The bucket refuses requests with a token.
  `bucket_errors`: {path: [status, ...]}: what the bucket answers to the next PUTs of a file (403: an expired URL).
  """
  def __init__(self, subproject='sub', project=PROJECT, bucket=None, bucket_max_size=None):
    self.files = {}
    self.bucket = bucket
    self.bucket_max_size = bucket_max_size
    self.bucket_errors = {}
    # a proxy in front of it answers 204 to files, and keeps them
    self.lost = False
    self.plans = 0
    self.requests = []
    self.commits = []
    self.project = project
    self.corrupt = set()
    self.subproject = subproject
    # GET /api/v1/project/artifacts, that older servers don't have
    self.finds = True
    # the artifacts are in a shared storage: manifests have MD5, and the folder's URL is this one
    self.shared_url = None
    server = self

    class Handler(BaseHTTPRequestHandler):
      def log_message(self, *args):
        pass

      def reply(self, status, body, headers=None):
        content = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Length', str(len(content)))
        for name, value in (headers or {}).items():
          self.send_header(name, value)
        self.end_headers()
        self.wfile.write(content)

      def do_GET(self):
        url = urlsplit(self.path)
        server.requests.append(('GET', unquote(url.path), parse_qs(url.query)))
        if url.path.startswith('/bucket/'):
          if self.headers.get('Authorization') or self.headers.get('Cookie') or 'X-Amz-Signature' not in parse_qs(url.query):
            return self.reply(403, b'<Error><Code>AccessDenied</Code></Error>')
          path = unquote(url.path[len('/bucket/'):])
          if path not in (server.bucket or {}):
            return self.reply(404, b'<Error><Code>NoSuchKey</Code></Error>')
          return self.reply(200, b'corrupted' if path in server.corrupt else server.bucket[path])
        if url.path.startswith('/s/artifacts/'):
          path = unquote(url.path[len('/s/artifacts/'):])
          if path not in server.files:
            return self.reply(404, b'not found')
          return self.reply(200, b'corrupted' if path in server.corrupt else server.files[path])
        if re.fullmatch(r'/api/v1/commit/[0-9a-f]{40}/artifacts', url.path) and parse_qs(url.query).get('project') == [server.project]:
          listed = server.listing()
          if not listed:
            return self.reply(404, {"error": "not sent", "reason": "not_uploaded"})
          return self.reply(200, {"files": listed, "hash": bundle_hash(listed), "url": "/s/artifacts", "subproject": server.subproject})
        if url.path == '/api/v1/project/artifacts' and server.finds:
          if parse_qs(url.query).get('project') != [server.project] or parse_qs(url.query).get('commit', ['main'])[0] not in ('main', COMMIT, COMMIT[:8]):
            return self.reply(404, {"error": "no commit, branch or shared milestone", "reason": "unknown_commit"})
          return self.reply(200, server.found())
        self.reply(404, {"error": "?"})

      def do_POST(self):
        # the commit, before its artifacts (backend/api/commit.py)
        content = self.rfile.read(int(self.headers['Content-Length']))
        server.requests.append(('POST', self.path, {}))
        url = urlsplit(self.path)
        if re.fullmatch(r'/api/v1/commit/[0-9a-f]{40}/artifacts/upload-plan', url.path) and server.bucket is not None:
          if server.bucket is False:
            return self.reply(200, {"direct": False})
          files = json.loads(content)['files']
          server.plans += 1
          keeps = lambda path: path.split('/')[-1] == 'qaboard.yaml' or '/manifests/' in f"/{path}"  # noqa: E731
          refused = {f['path']: {"error": f"{f['path']} is too big", "reason": "too_large"} for f in files
                     if not keeps(f['path']) and server.bucket_max_size is not None and f['size'] > server.bucket_max_size}
          planned = {f['path']: {"url": f"{server.url}/bucket/{quote(f['path'])}?X-Amz-Signature=x&sha256={f['sha256']}", "headers": {"x-amz-checksum-sha256": f['sha256']}}
                     for f in files if not keeps(f['path']) and f['path'] not in refused}
          return self.reply(200, {"direct": True, "files": planned, "refused": refused})
        if self.path.rstrip('/') != '/api/v1/commit':
          return self.reply(404, {"error": "?"})
        server.commits.append(json.loads(content))
        self.reply(200, {"status": "OK"})

      def do_PUT(self):
        url = urlsplit(self.path)
        content = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        server.requests.append(('PUT', unquote(url.path), parse_qs(url.query)))
        if url.path.startswith('/bucket/'):
          # it checks what was signed, and knows nothing of QA-Board's tokens
          if self.headers.get('Authorization') or self.headers.get('Cookie'):
            return self.reply(403, b'<Error><Code>AccessDenied</Code></Error>')
          errors = server.bucket_errors.get(unquote(url.path[len('/bucket/'):]))
          if errors:
            return self.reply(errors.pop(0), b'<Error><Code>AccessDenied</Code><Message>Request has expired</Message></Error>')
          if hashlib.sha256(content).hexdigest() != parse_qs(url.query)['sha256'][0]:
            return self.reply(400, b'<Error><Code>BadDigest</Code></Error>')
          server.bucket[unquote(url.path[len('/bucket/'):])] = content
          return self.reply(200, b'', {'ETag': '"etag"'})
        match = re.match(r'/api/v1/commit/[0-9a-f]{40}/artifacts/files/', url.path)
        if not match or parse_qs(url.query).get('project') != [server.project]:
          return self.reply(404, {"error": "?"})
        if 'Content-Length' not in self.headers:
          return self.reply(411, {"error": "Send the file's size (Content-Length): chunked uploads aren't supported."})
        if server.lost:
          return self.reply(204, b'')
        prefix = match.group(0)
        if hashlib.sha256(content).hexdigest() != self.headers.get('X-Content-SHA256'):
          return self.reply(422, {"error": "digest", "reason": "digest_mismatch"})
        path = unquote(url.path[len(prefix):])
        server.files[path] = content
        self.reply(200, {"path": path, "size": len(content)})

    self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
    threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

  def listing(self):
    listed = {}
    for manifest, content in self.files.items():
      if not manifest.startswith(f'{self.subproject}/manifests/' if self.subproject else 'manifests/'):
        continue
      listed[manifest] = {"sha256": hashlib.sha256(content).hexdigest(), "size": len(content), "executable": False}
      for path, info in json.loads(content).items():
        if path in self.files:
          listed[path] = {"sha256": hashlib.sha256(self.files[path]).hexdigest(), "size": len(self.files[path]), "executable": bool(info.get('executable'))}
        elif path in (self.bucket or {}):
          listed[path] = {"sha256": info['sha256'], "size": len(self.bucket[path]), "executable": bool(info.get('executable')),
                          "download": f"{self.url}/bucket/{quote(path)}?X-Amz-Signature=x"}
    return dict(sorted(listed.items()))

  def found(self):
    files = {}
    for manifest, content in self.files.items():
      if '/manifests/' in f'/{manifest}':
        for path, info in json.loads(content).items():
          files[path] = {**info, "groups": [Path(manifest).stem]}
          if self.shared_url:
            files[path] = {"st_size": info['st_size'], "md5": hashlib.md5(self.files[path]).hexdigest()}
    return {"project": self.project, "commit": COMMIT, "branch": "main", "subproject": self.subproject, "files": files,
            "hash": commit_artifacts.listed_hash(files), "url": self.shared_url or "/s/artifacts", "saved_at": "2027-06-01T00:00:00+00:00"}

  def puts(self):
    return [path.split('/files/', 1)[1] for method, path, _ in self.requests if method == 'PUT']

  def downloads(self):
    return [path for method, path, _ in self.requests if method == 'GET' and path.startswith(('/s/', '/bucket/'))]

  def close(self):
    self.httpd.shutdown()
    self.httpd.server_close()


def ResultsError_404():
  from qaboard.results import ResultsError
  return ResultsError("not found", status=404, body={"error": "Sorry, we could not find any data on commit"})


class ArtifactsTestCase(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.root = Path(tmp.name)
    self.repo = self.root / 'repo'
    self.repo.mkdir()
    previous = os.getcwd()
    os.chdir(self.repo)
    self.addCleanup(os.chdir, previous)
    for patch in (mock.patch.object(commit_artifacts, 'RETRY_DELAYS', (0.0, 0.0)), mock.patch.dict(os.environ, {'QABOARD_ARTIFACTS_CACHE': str(self.root / 'cache')})):
      patch.start()
      self.addCleanup(patch.stop)
    self.server = FakeServer()
    self.addCleanup(self.server.close)

  def write(self, path, content, executable=False):
    file = self.repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content)
    file.chmod(0o755 if executable else 0o644)

  def send(self, groups):
    known = listing(self.server.url, PROJECT, COMMIT, token='token')
    return send(self.server.url, PROJECT, COMMIT, {name: (Path('sub/manifests') / f'{name}.json', paths) for name, paths in groups.items()}, known, token='token')


class TestSend(ArtifactsTestCase):
  def test_empty_files(self):
    self.write('pkg/__init__.py', b'')
    self.assertEqual(self.send({'code': ['pkg/__init__.py']})["sent"], 1)
    self.assertEqual(self.server.files['pkg/__init__.py'], b'')

  def test_a_file_the_server_doesnt_confirm_isnt_sent(self):
    """A proxy that answers 204 in the server's place: the manifest would list a file the server doesn't have"""
    self.write('build/tool', b'tool')
    self.server.lost = True
    with self.assertRaisesRegex(ArtifactsError, "build/tool: .*didn't confirm that it saved the file, 4 bytes.*proxy"):
      self.send({'code': ['build/tool']})
    self.assertEqual(self.server.puts(), ['build/tool'])

  def test_sends_the_files_then_their_manifest(self):
    self.write('qaboard.yaml', b'project: {}')
    self.write('sub/qaboard.yaml', b'inputs: {}')
    self.write('build/tool', b'\x7fELF', executable=True)
    summary = self.send({'__qaboard.yaml': ['qaboard.yaml', 'sub/qaboard.yaml'], 'binaries': ['build/tool']})
    self.assertEqual(summary, {"sent": 3, "skipped": 0, "bytes": len(b'project: {}inputs: {}\x7fELF'), "to_bucket": 0})
    # a file in two groups is sent once
    self.assertEqual(self.send({'a': ['qaboard.yaml'], 'b': ['qaboard.yaml']})["sent"], 0)
    puts = self.server.puts()
    self.assertLess(puts.index('qaboard.yaml'), puts.index('sub/manifests/__qaboard.yaml.json'))
    self.assertEqual(self.server.files['build/tool'], b'\x7fELF')
    manifest = json.loads(self.server.files['sub/manifests/binaries.json'])
    self.assertEqual(manifest, {'build/tool': {'sha256': hashlib.sha256(b'\x7fELF').hexdigest(), 'st_size': 4, 'executable': True}})

  def test_manifests_say_which_files_are_the_commits_own(self):
    self.write('run.py', b'code')
    self.write('build/tool', b'binary')
    known = listing(self.server.url, PROJECT, COMMIT, token='token')
    send(self.server.url, PROJECT, COMMIT, {'all': (Path('sub/manifests/all.json'), ['run.py', 'build/tool'])}, known, token='token', in_git={'run.py'})
    manifest = json.loads(self.server.files['sub/manifests/all.json'])
    self.assertEqual({path: info['in_git'] for path, info in manifest.items()}, {'run.py': True, 'build/tool': False})

  def test_files_in_git(self):
    from qaboard.git import files_in_git
    git = lambda *args: subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args], check=True, capture_output=True)
    with mock.patch.dict(os.environ, {'GIT_CEILING_DIRECTORIES': str(self.repo.parent)}):
      self.assertIsNone(files_in_git())
      git('init')
      for path in ('run.py', 'é.txt', 'changed.py', 'sub/a.py'):
        self.write(path, b'1')
      git('add', '.')
      self.assertIsNone(files_in_git())
      git('commit', '-m', 'first')
      self.write('changed.py', b'22')
      self.write('build/tool', b'binary')
      self.assertEqual(files_in_git(), {'run.py', 'é.txt', 'sub/a.py'})
      with contextlib.chdir('sub'):
        self.assertEqual(files_in_git(), {'a.py'})

  def test_files_the_server_has_arent_sent_again(self):
    self.write('qaboard.yaml', b'a')
    self.write('build/tool', b'b')
    self.send({'all': ['qaboard.yaml', 'build/tool']})
    self.server.requests.clear()
    # nothing changed: nothing sent, not even the manifest
    self.assertEqual(self.send({'all': ['qaboard.yaml', 'build/tool']})["sent"], 0)
    self.assertEqual(self.server.puts(), [])
    self.write('build/tool', b'changed')
    summary = self.send({'all': ['qaboard.yaml', 'build/tool']})
    self.assertEqual(self.server.puts(), ['build/tool', 'sub/manifests/all.json'])
    self.assertEqual((summary["sent"], summary["skipped"]), (1, 1))

  def test_manifests_grow(self):
    # like in a shared storage: `qa save-artifacts binaries` after the build, `qa save-artifacts` later
    self.write('a', b'a')
    self.write('b', b'b')
    self.send({'g': ['a']})
    self.send({'g': ['b']})
    self.assertEqual(set(json.loads(self.server.files['sub/manifests/g.json'])), {'a', 'b'})

  def test_refusals_say_why(self):
    self.write('a', b'a')
    with mock.patch.object(commit_artifacts, 'sha256_of', return_value='0' * 64):
      # the server's own words, not the request
      with self.assertRaisesRegex(ArtifactsError, r'^QA-Board refused a: digest$'):
        self.send({'g': ['a']})

  def test_errors_for_people(self):
    from qaboard.results import ResultsError
    explain = commit_artifacts.explain
    # a proxy's; then QA-Board's own words, about this server
    self.assertEqual(explain(ResultsError("<html>413</html>", status=413), "http://qa", "build/tool", 3 * 1024**2),
                     "build/tool is 3.0 MB: something in front of QA-Board, a proxy or a CDN, refused it for its size (HTTP 413). If it's there by mistake, "
                     "leave it out of `artifacts` in qaboard.yaml. Else ask QA-Board's administrators to raise the limit there: https://samsung.github.io/qaboard/docs/backend-admin/uploads#limits")
    self.assertEqual(explain(ResultsError("...", status=413, reason="too_large", body={"error": "build/tool is 3 MB: ...", "reason": "too_large"}), "http://qa", "build/tool", 3 * 1024**2), "build/tool is 3 MB: ...")
    self.assertEqual(explain(ResultsError("<html>502</html>", status=502), "http://qa"), "QA-Board at http://qa answered 502, not as its API does: check QABOARD_URL.")
    self.assertEqual(explain(ResultsError("...", status=400, body={"error": "Nope."}), "http://qa"), "Nope.")
    down = ResultsError("Could not reach http://qa: HTTPConnectionPool(host='qa', port=80): Max retries exceeded (Caused by NewConnectionError(\"...: [Errno 111] Connection refused\"))")
    self.assertEqual(explain(down, "http://qa"), "Could not reach QA-Board at http://qa (connection refused): check QABOARD_URL, and that the server runs.")

  def test_servers_that_dont_take_artifacts(self):
    # older servers answer GET /commit/<id>/artifacts with the commit's results, or 404 without a reason
    for answer in ({"id": 1, "batches": {}}, ResultsError_404()):
      with mock.patch.object(commit_artifacts, 'request_json', side_effect=[answer] if isinstance(answer, Exception) else None, return_value=answer):
        with self.assertRaises(ServerTooOld):
          listing(self.server.url, PROJECT, COMMIT)


class TestFetch(ArtifactsTestCase):
  def setUp(self):
    super().setUp()
    self.write('qaboard.yaml', b'project: {}')
    self.write('sub/qaboard.yaml', b'inputs: {}')
    self.write('build/tool', b'#!/bin/sh\necho tool\n', executable=True)
    self.send({'__qaboard.yaml': ['qaboard.yaml', 'sub/qaboard.yaml'], 'binaries': ['build/tool']})
    self.server.requests.clear()

  def test_fetches_once_per_cache(self):
    folder = fetch(self.server.url, PROJECT, COMMIT)
    self.assertTrue(folder.is_relative_to(self.root / 'cache'))
    self.assertEqual((folder / 'sub/qaboard.yaml').read_bytes(), b'inputs: {}')
    self.assertTrue(os.access(folder / 'build/tool', os.X_OK))
    self.assertFalse(os.access(folder / 'qaboard.yaml', os.X_OK))
    self.assertTrue((folder / 'sub/manifests/binaries.json').is_file())
    marker = read_marker(folder / 'sub')
    self.assertEqual((marker['project'], marker['commit'], marker['subproject'], marker['root']), (PROJECT, COMMIT, 'sub', str(folder)))
    self.assertEqual(len(self.server.downloads()), 5)
    # again: only the list
    self.assertEqual(fetch(self.server.url, PROJECT, COMMIT), folder)
    self.assertEqual(len(self.server.downloads()), 5)
    # nothing left behind
    self.assertEqual([p.name for p in (self.root / 'cache').iterdir()], [folder.name])

  def test_new_artifacts_are_fetched_again(self):
    first = fetch(self.server.url, PROJECT, COMMIT)
    self.write('build/tool', b'v2', executable=True)
    self.send({'binaries': ['build/tool']})
    second = fetch(self.server.url, PROJECT, COMMIT)
    self.assertNotEqual(first, second)
    self.assertEqual((second / 'build/tool').read_bytes(), b'v2')

  def test_downloads_are_checked(self):
    self.server.corrupt.add('build/tool')
    with self.assertRaisesRegex(ArtifactsError, "doesn't have the SHA-256"):
      fetch(self.server.url, PROJECT, COMMIT)
    self.assertEqual(list((self.root / 'cache').iterdir()), [])

  def test_without_artifacts(self):
    server = FakeServer()
    self.addCleanup(server.close)
    with self.assertRaisesRegex(ArtifactsError, 'qa save-artifacts'):
      fetch(server.url, PROJECT, COMMIT)

  def test_listed_paths_stay_in_the_cache(self):
    for path in ('../escape', '/etc/passwd', 'a/../../b', 'a\\b'):
      with mock.patch.object(commit_artifacts, 'listing', return_value={"files": {path: {"sha256": "0" * 64, "size": 1}}, "hash": bundle_hash({path: {"sha256": "0" * 64}}), "url": "/s/x"}):
        with self.assertRaisesRegex(ArtifactsError, 'outside'):
          fetch(self.server.url, PROJECT, COMMIT)



class TestFromScripts(ArtifactsTestCase):
  """qaboard.artifacts(project, commit).local_path(name)"""
  def setUp(self):
    super().setUp()
    patch = mock.patch.dict(os.environ, {'XDG_CACHE_HOME': str(self.root / 'home-cache')})
    patch.start()
    self.addCleanup(patch.stop)
    self.write('sub/qaboard.yaml', b'inputs: {}')
    self.write('sub/models/net.onnx', b'weights')
    self.write('sub/models/labels.txt', b'cat\r\n')
    self.write('build/tool', b'#!/bin/sh\n', executable=True)
    self.send({'__qaboard.yaml': ['sub/qaboard.yaml'], 'models': ['sub/models/net.onnx', 'sub/models/labels.txt', 'build/tool']})
    self.server.requests.clear()

  def artifacts(self, commit='main', project=PROJECT):
    import qaboard
    return qaboard.artifacts(project, commit, server=self.server.url, token='token')

  def test_downloads_only_what_is_asked_once(self):
    found = self.artifacts()
    self.assertEqual((found.commit, found.project, found.branch), (COMMIT, PROJECT, 'main'))
    model = found.local_path('models/net.onnx')
    self.assertEqual((model.name, model.read_bytes()), ('net.onnx', b'weights'))
    self.assertEqual(self.server.downloads(), ['/s/artifacts/sub/models/net.onnx'])
    # again, and by its path in the repository
    self.assertEqual(self.artifacts(COMMIT[:8]).local_path(Path('sub/models/net.onnx')), model)
    self.assertEqual(len(self.server.downloads()), 1)
    self.assertTrue(os.access(found.local_path('build/tool'), os.X_OK))
    self.assertEqual([p.name for p in model.parent.iterdir() if not p.name.startswith('.')], ['net.onnx'])

  def test_the_same_file_in_new_artifacts_is_not_downloaded_again(self):
    model = self.artifacts().local_path('models/net.onnx')
    self.write('build/tool', b'v2', executable=True)
    self.send({'models': ['sub/models/net.onnx', 'build/tool']})
    self.server.requests.clear()
    self.assertEqual(self.artifacts().local_path('models/net.onnx'), model)
    self.assertEqual(self.artifacts().local_path('build/tool').read_bytes(), b'v2')
    self.assertEqual(self.server.downloads(), ['/s/artifacts/build/tool'])
    self.write('sub/models/net.onnx', b'retrained')
    self.send({'models': ['sub/models/net.onnx']})
    self.assertEqual(self.artifacts().local_path('models/net.onnx').read_bytes(), b'retrained')

  def test_folders(self):
    models = self.artifacts().local_path('models')
    self.assertEqual(sorted(p.name for p in models.iterdir() if p.is_file() and not p.name.startswith('.')), ['labels.txt', 'net.onnx'])
    everything = self.artifacts().local_path()
    self.assertTrue((everything / 'qaboard.yaml').is_file() and everything.name == 'sub')
    self.assertTrue((everything.parent / 'build/tool').is_file())

  def test_a_storage_on_this_machine_is_read_in_place(self):
    self.server.shared_url = f"/s{quote(str(self.repo))}"
    self.assertEqual(self.artifacts().local_path('models/net.onnx'), self.repo / 'sub/models/net.onnx')
    self.assertEqual(self.artifacts().local_path('models'), self.repo / 'sub/models')
    self.assertEqual(self.server.downloads(), [])

  def test_a_storage_we_dont_see_is_downloaded(self):
    self.server.shared_url = '/s/artifacts'
    self.assertEqual(self.artifacts().local_path('models/labels.txt').read_bytes(), b'cat\r\n')
    self.server.files['sub/models/net.onnx'] = b'cut'
    listed = self.server.found()
    listed['files']['sub/models/net.onnx']['st_size'] = 7
    with mock.patch.object(self.server, 'found', return_value=listed), self.assertRaisesRegex(ArtifactsError, 'got 3 bytes'):
      self.artifacts().local_path('models/net.onnx')

  def test_from_the_bucket(self):
    server = FakeServer(bucket={})
    self.addCleanup(server.close)
    self.server = server
    self.send({'__qaboard.yaml': ['sub/qaboard.yaml'], 'models': ['sub/models/net.onnx']})
    self.assertEqual(self.artifacts().local_path('models/net.onnx').read_bytes(), b'weights')
    self.assertEqual(server.downloads(), ['/bucket/sub/models/net.onnx'])

  def test_errors(self):
    with self.assertRaisesRegex(FileNotFoundError, 'Did you mean sub/models/net.onnx'):
      self.artifacts().local_path('net.onnx')
    for name in ('/etc/passwd', '../x', 'models/../../..'):
      with self.assertRaises(ValueError):
        self.artifacts().local_path(name)
    with self.assertRaisesRegex(ArtifactsError, 'no commit, branch'):
      self.artifacts('nope')
    self.server.corrupt.add('sub/models/net.onnx')
    with self.assertRaisesRegex(ArtifactsError, "doesn't have the SHA-256"):
      self.artifacts().local_path('models/net.onnx')
    self.server.finds = False
    with self.assertRaises(ServerTooOld):
      self.artifacts()

  def test_listed_paths_stay_in_the_cache(self):
    listed = self.server.found()
    listed['files'] = {'models/../../../escape': {"sha256": "0" * 64}}
    with mock.patch.object(self.server, 'found', return_value=listed), self.assertRaisesRegex(ArtifactsError, 'outside'):
      self.artifacts().local_path()

  def test_fetch_artifacts(self):
    from click.testing import CliRunner
    with mock.patch('qaboard.api.qaboard_url', self.server.url):
      run = lambda *args: CliRunner().invoke(commit_artifacts.fetch_artifacts, ['--project', PROJECT, *args])  # noqa: E731
      # by its full id: like before, without looking for it
      full = run('--commit', COMMIT)
      self.assertEqual(full.exit_code, 0, full.output)
      self.assertNotIn('/api/v1/project/artifacts', [path for _, path, _ in self.server.requests])
      self.assertTrue((Path(full.stdout.strip()) / 'models/net.onnx').is_file())
      branch = run('--commit', 'main')
      self.assertEqual(branch.stdout, full.stdout)
      self.assertIn(COMMIT, branch.stderr)
      one = run('--file', 'models/net.onnx', '--file', 'build/tool')
      self.assertEqual([Path(line).name for line in one.stdout.splitlines()], ['net.onnx', 'tool'])
      self.assertNotEqual(run('--file', 'nope').exit_code, 0)
      self.assertNotEqual(run('--commit', 'nope').exit_code, 0)

  def test_the_hash_runs_send(self):
    """Copies say what the server says: a run's artifacts are compared with the commit's"""
    folder = fetch(self.server.url, PROJECT, COMMIT)
    self.assertEqual(commit_artifacts.folder_hash(folder / 'sub'), self.artifacts().hash)
    # a checkout, even with a folder with this name
    self.write('manifests/deployment.json', b'{}')
    self.assertIsNone(commit_artifacts.folder_hash(self.repo))


class TestBucket(ArtifactsTestCase):
  """Projects with a bucket for their artifacts: the server plans, the bucket gets the files, without our token"""
  def setUp(self):
    super().setUp()
    self.server = FakeServer(bucket={})
    self.addCleanup(self.server.close)
    self.write('qaboard.yaml', b'project: {}')
    self.write('sub/qaboard.yaml', b'inputs: {}')
    self.write('build/tool', b'#!/bin/sh\necho tool\n', executable=True)
    self.groups = {'__qaboard.yaml': ['qaboard.yaml', 'sub/qaboard.yaml'], 'binaries': ['build/tool']}

  def test_sends_to_the_bucket_what_the_server_says(self):
    summary = self.send(self.groups)
    self.assertEqual((summary["sent"], summary["to_bucket"]), (3, 1))
    self.assertEqual(self.server.bucket, {'build/tool': b'#!/bin/sh\necho tool\n'})
    # what the server reads, and the manifests, go to it
    self.assertEqual(sorted(self.server.files), ['qaboard.yaml', 'sub/manifests/__qaboard.yaml.json', 'sub/manifests/binaries.json', 'sub/qaboard.yaml'])
    # sent once
    self.server.requests.clear()
    self.assertEqual(self.send(self.groups)["sent"], 0)
    self.assertEqual([r for r in self.server.requests if r[0] == 'PUT'], [])

  def test_fetches_from_the_bucket_without_our_token(self):
    self.send(self.groups)
    folder = fetch(self.server.url, PROJECT, COMMIT, token='token')
    self.assertEqual((folder / 'build/tool').read_bytes(), b'#!/bin/sh\necho tool\n')
    self.assertTrue(os.access(folder / 'build/tool', os.X_OK))
    self.assertIn('/bucket/build/tool', self.server.downloads())

  def test_bucket_downloads_are_checked(self):
    self.send(self.groups)
    self.server.corrupt.add('build/tool')
    with self.assertRaisesRegex(ArtifactsError, "doesn't have the SHA-256"):
      fetch(self.server.url, PROJECT, COMMIT)

  def test_urls_that_expired_during_a_long_save_are_signed_again(self):
    self.server.bucket_errors['build/tool'] = [403]
    self.assertEqual(self.send(self.groups)["to_bucket"], 1)
    self.assertEqual(self.server.bucket, {'build/tool': b'#!/bin/sh\necho tool\n'})
    self.assertEqual(self.server.plans, 2)
    # once: a bucket that keeps refusing stops the save
    self.server.bucket.clear()
    self.write('build/tool', b'#!/bin/sh\necho other\n', executable=True)
    self.server.bucket_errors['build/tool'] = [403, 403]
    with self.assertRaisesRegex(ArtifactsError, "build/tool: .*expired"):
      self.send(self.groups)

  def test_files_the_bucket_refuses_stop_the_save(self):
    self.server.bucket_max_size = 5
    with self.assertRaisesRegex(ArtifactsError, r"QA-Board refused build/tool: build/tool is too big"):
      self.send(self.groups)
    self.assertEqual(self.server.bucket, {})

  def test_projects_without_a_bucket_and_older_servers(self):
    for bucket in (False, None):
      server = FakeServer(bucket=bucket)
      self.addCleanup(server.close)
      self.server = server
      self.assertEqual(self.send(self.groups)["to_bucket"], 0)
      self.assertIn('build/tool', server.files)


class TestFilesCache(ArtifactsTestCase):
  """$QABOARD_ARTIFACTS_FILES: batches fetch into folders of their own, the files they need again aren't downloaded"""
  def setUp(self):
    super().setUp()
    self.server = FakeServer(bucket={})
    self.addCleanup(self.server.close)
    self.write('qaboard.yaml', b'project: {}')
    self.write('build/tool', b'v1', executable=True)
    self.write('build/data', b'data')
    self.send({'g': ['qaboard.yaml', 'build/tool', 'build/data']})
    self.files = self.root / 'files'
    patch = mock.patch.dict(os.environ, {'QABOARD_ARTIFACTS_FILES': str(self.files)})
    patch.start()
    self.addCleanup(patch.stop)

  def test_a_second_batch_downloads_nothing(self):
    first = fetch(self.server.url, PROJECT, COMMIT, cache=self.root / 'batch1')
    downloaded = len(self.server.downloads())
    self.assertEqual(downloaded, 4)
    # what a run writes in its batch's copy never reaches the cache
    (first / 'build/data').write_bytes(b'changed by a run')
    self.server.requests.clear()
    second = fetch(self.server.url, PROJECT, COMMIT, cache=self.root / 'batch2')
    self.assertEqual(self.server.downloads(), [])
    self.assertEqual((second / 'build/data').read_bytes(), b'data')
    self.assertTrue(os.access(second / 'build/tool', os.X_OK))
    self.assertFalse((second / 'build/data').samefile(self.files / hashlib.sha256(b'data').hexdigest()[:2] / hashlib.sha256(b'data').hexdigest()))
    # a new build: only what changed is downloaded
    self.write('build/tool', b'v2', executable=True)
    self.send({'g': ['build/tool']})
    self.server.requests.clear()
    third = fetch(self.server.url, PROJECT, COMMIT, cache=self.root / 'batch3')
    self.assertEqual(sorted(self.server.downloads()), ['/bucket/build/tool', '/s/artifacts/sub/manifests/g.json'])
    self.assertEqual((third / 'build/tool').read_bytes(), b'v2')

  def test_damaged_files_are_downloaded_again(self):
    fetch(self.server.url, PROJECT, COMMIT, cache=self.root / 'batch1')
    sha256 = hashlib.sha256(b'data').hexdigest()
    (self.files / sha256[:2] / sha256).write_bytes(b'damaged')
    self.server.requests.clear()
    second = fetch(self.server.url, PROJECT, COMMIT, cache=self.root / 'batch2')
    self.assertEqual(self.server.downloads(), ['/bucket/build/data'])
    self.assertEqual((second / 'build/data').read_bytes(), b'data')
    self.assertEqual((self.files / sha256[:2] / sha256).read_bytes(), b'data')


if __name__ == '__main__':
  unittest.main()
