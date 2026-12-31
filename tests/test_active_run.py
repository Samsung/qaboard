"""
Tests for qaboard/active_run.py: runs created from code with `qaboard.start_run()`, without `qa run`.

Each test runs a script like a user's, in a temporary project, against a small HTTP server that answers like
QA-Board and records what it gets: what is tested is what the server and the storage see.
"""
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent


def maintenance(reason='maintenance', retry_after=1, message=None):
  """What QA-Board (or nginx in front of it) answers while it's in maintenance, read-only or without its database"""
  return (503, {'error': 'QA-Board is in maintenance.', 'reason': reason, 'retry_after': retry_after, **({'message': message} if message else {})},
          {'Retry-After': str(retry_after)})


# what the server keeps of runs in buckets: backend/buckets.py INDEX_FILES
INDEX_FILES = ('log.txt', 'series.jsonl', 'media.jsonl', 'series.json', 'system.series.json', 'run.json', 'metrics.json', 'manifest.outputs.json', 'manifest.inputs.json')


# what the server says of a storage quota at 88% (backend/backend/quotas.py left)
NEARLY_FULL = {
  'scope': 'member', 'id': 'alice in kitefin/detector', 'place': 'server', 'limit': 50_000_000_000, 'used': 44_000_000_000, 'left': 6_000_000_000,
  'state': 'warning', 'mode': 'enforce',
  'message': "alice can store 50 GB in kitefin/detector (QA-Board's storage) and uses 44 GB (88%), 6 GB left. To make room, delete runs you don't need "
             "(https://qa/storage), or ask the project's owners for more (https://qa/storage/quotas).",
}


class FakeServer:
  """
  Answers POST /api/v1/output/, PATCH /api/v1/output/<id>/progress and PUT /api/v1/output/<id>/files/<path> like
  QA-Board (backend/api/outputs.py), and keeps the requests, and the files it was sent in `files`.
  - uploads=False: a server that doesn't accept files
  - shared_folders=False: a server without a storage shared with runs (storage.shared_folders): it refuses runs that
    say where they saved their files (400 no_shared_storage)
  - file_errors: {path: [(status, body), ...]}: what it answers to the next requests for a file, before accepting it
    (body None: an answer without content)
  - end_errors: [(status, body) or (status, body, headers), ...]: what it answers to the next requests that end a
    run, before accepting one. E.g. maintenance(): the server is in maintenance (backend/backend/maintenance.py)
  - start_errors: like end_errors, to the next requests that say a run starts
  - served: {URL path: bytes}: files it serves, like nginx under /s/
  - local_changes_level: the most runs may record of their local changes, as it answers (backend/api/outputs.py)
  - bucket_min_size: the project connected a bucket (backend/buckets.py): POST /api/v1/output/<id>/upload-plan gives
    signed URLs for the files of that size or more, served here under /bucket/ and kept in `bucket`. None: a server
    from before buckets (404). False: a project without a bucket ({"direct": false})
  - bucket_max_size: the largest file the bucket takes: bigger ones are `refused` in the plan, with why
  - plan_errors: [(status, body) or None, ...]: what it answers to the next upload plans (None: it plans as usual)
  - bucket_errors: {path: [(status, XML body), ...]}: what the bucket answers to the next PUT of a file (or of its parts)
  - part_min_size: files of that size or more are sent in parts, when the client says it can ("parts": true), of
    `part_size` bytes, `part_page` parts' URLs per answer (POST .../upload-plan/parts). The parts are in `uploads`
    until they are completed (POST .../upload-plan/complete) or dropped (`aborted`)
  - parts_errors: [(status, body), ...]: what it answers to the next requests for more parts' URLs
  - input_preview: the id of the run's input, when the server doesn't read its file: its answer to the run's start
    asks for a preview (backend/inputs/previews.py), PUT /api/v1/inputs/<id>/preview?project= keeps it in `previews`
  - public_id: the run's public id in its answers (backend/public_ids.py) when the server chooses it. None: a server
    from before public ids
  - client_ids: like the server, a new run takes the public id the client sent. False: a server from before it (it
    ignores the field)
  - known: the server knows the run already (done before on the same commit, batch and input): it keeps `public_id`
  - newer_attempt: an attempt of the run started since: it refuses the older one `qa sync` sends (409 newer_attempt)
  - refuse_public_id: it refuses the public id the client sent (400 invalid_public_id), as for another run's
  - hide_integer_ids: a server with api.hide_integer_ids (backend/integer_ids.py): `id`s are public ids (input_preview
    too), and it refuses clients that don't say they read them (409 client_outdated), like older `qa`
  - rate_limits: [body, ...]: the next requests that would create the run are refused like backend/limits.py does,
    429 rate_limited with the body ({error, limit, per, retry_after}) and its Retry-After
  - index_files: what the server keeps when the project has a bucket, fewer for older servers
  - max_file_size: the largest file the server takes, for a project without a bucket (bucket_min_size=False): the plan
    says it, and bigger files are `refused`, with why. None: a server from before it said so
  - storage_quota: a storage quota is nearly full (backend/quotas.py left): what it answers in `storage_quota` when a run
    that sent its files ends, and to GET /api/v1/output/<id>?storage_quota=1. None: none is, or an older server
  - batch_info: once runs ended, GET /api/v1/commit/<commit> has them, as `qa batch` reads them
  """
  def __init__(self, progress_status=200, output_status=200, output_error=None, port=0, uploads=True, shared_folders=True, file_errors=None, end_errors=None,
               local_changes_level=None, bucket_min_size=None, bucket_errors=None, plan_errors=None, bucket_max_size=None,
               part_min_size=None, part_size=4, part_page=2, parts_errors=None, input_preview=None, public_id='runpublicidqqqqq',
               client_ids=True, known=False, refuse_public_id=False, hide_integer_ids=False, rate_limits=None, index_files=INDEX_FILES, newer_attempt=False,
               start_errors=None, max_file_size=None, storage_quota=None, batch_info=False):
    self.public_id = public_id
    self.rate_limits = list(rate_limits or [])
    # the run's, once it created it
    self.run_public_id = public_id if known else None
    self.previews = {}
    self.bucket = {}
    self.uploads = {}
    self.aborted = []
    self.parts_errors = list(parts_errors or [])
    self.bucket_errors = {path: list(errors) for path, errors in (bucket_errors or {}).items()}
    self.plan_errors = list(plan_errors or [])
    self.plans = 0
    self.requests = []
    self.files = {}
    self.file_errors = {path: list(errors) for path, errors in (file_errors or {}).items()}
    self.end_errors = list(end_errors or [])
    self.start_errors = list(start_errors or [])
    self.finished = False
    self.served = {}
    server = self

    def run_id():
      # servers that hide integer ids answer the run's public id as its id
      return (server.run_public_id or server.public_id) if hide_integer_ids else 42

    class Handler(BaseHTTPRequestHandler):
      def log_message(self, *args):
        pass

      def answer(self, status, body, headers=None):
        # bytes: the HTML page of a proxy in front of the server
        payload = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else b''
        self.send_response(status)
        for name, value in (headers or {}).items():
          self.send_header(name, value)
        self.send_header('Content-Type', 'text/html' if isinstance(body, bytes) else 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

      def do_GET(self):
        path = unquote(urlsplit(self.path).path)
        if path in server.served:
          server.requests.append(('GET', self.path, None, dict(self.headers)))
          self.send_response(200)
          self.send_header('Content-Length', str(len(server.served[path])))
          self.end_headers()
          self.wfile.write(server.served[path])
          return
        self.handle_request()

      def handle_request(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
        server.requests.append((self.command, self.path, body, dict(self.headers)))
        if hide_integer_ids and self.headers.get('X-QABoard-Ids') != 'public':
          return self.answer(409, {'error': "This QA-Board server doesn't send integer ids", 'reason': 'client_outdated'})
        if self.path.rstrip('/') == '/api/v1/output':
          if output_status != 200:
            return self.answer(output_status, output_error or {'error': 'no'})
          if not body.get('is_pending') and server.end_errors:
            return self.answer(*server.end_errors.pop(0))
          if body.get('is_running') and server.start_errors:
            return self.answer(*server.start_errors.pop(0))
          if server.run_public_id is None and server.rate_limits:
            limited = {'reason': 'rate_limited', **server.rate_limits.pop(0)}
            return self.answer(429, limited, {'Retry-After': str(limited['retry_after'])})
          if body.get('storage') == 'upload' and not uploads:
            return self.answer(400, {'error': "This server doesn't accept uploaded files.", 'reason': 'uploads_disabled'})
          if body.get('storage') != 'upload' and body.get('output_directory') and not shared_folders:
            return self.answer(400, {'error': "This QA-Board server has no storage shared with runs: they send it their files. "
                                              "Set `storage: upload` in qaboard.yaml (or QA_STORAGE=upload).", 'reason': 'no_shared_storage'})
          sent_public_id = body.get('public_id') if client_ids and server.public_id else None
          if sent_public_id is not None and refuse_public_id and sent_public_id != server.run_public_id:
            return self.answer(400, {'error': "public_id must be 16 characters of a-z and 2-7, not only digits, and not another run's.", 'reason': 'invalid_public_id'})
          if server.public_id and server.run_public_id is None:
            server.run_public_id = sent_public_id or server.public_id
          if newer_attempt and body.get('sent_later'):
            return self.answer(409, {'error': "A newer attempt of this run started on 2026-12-22 at 10:00 UTC: QA-Board keeps its results.", 'reason': 'newer_attempt'})
          server.finished = not body.get('is_pending')
          if body.get('storage') == 'upload' and body.get('is_running') and not body.get('keep_previous'):
            server.files.clear()
          wants_preview = input_preview is not None and body.get('is_running') and (body.get('project'), input_preview) not in server.previews
          return self.answer(200, {'id': run_id(), **({'public_id': server.run_public_id} if server.public_id else {}),
                                   'started_at': '2026-12-22T09:00:00.123456Z',
                                   **({'local_changes_level': local_changes_level} if local_changes_level else {}),
                                   **({'input_preview': {'input_id': input_preview}} if wants_preview else {}),
                                   **({'storage_quota': storage_quota} if storage_quota and server.finished and body.get('storage') == 'upload' else {})})
        if self.command == 'GET' and batch_info and urlsplit(self.path).path.startswith('/api/v1/commit/'):
          label = parse_qs(urlsplit(self.path).query)['batch'][0]
          return self.answer(200, {'id': 1, 'batches': {label: {'id': 7, 'label': label, 'outputs': server.runs()}}})
        if self.command == 'GET' and re.fullmatch(r'/api/v1/output/\w+/?', urlsplit(self.path).path):
          asked = 'storage_quota' in parse_qs(urlsplit(self.path).query)
          return self.answer(200, {'id': run_id(), 'is_pending': False, 'is_failed': False, **({'storage_quota': storage_quota} if storage_quota and asked else {})})
        if self.path.endswith('/upload-plan') and bucket_min_size is not None:
          error = server.plan_errors.pop(0) if server.plan_errors else None
          if error is not None:
            return self.answer(*error)
          if server.finished:
            return self.answer(409, {'error': 'The run has ended', 'reason': 'not_running'})
          if bucket_min_size is False:
            too_large = {f['path']: {'error': f"{f['path']} is {f['size']} bytes: this server takes files up to {max_file_size} bytes, so it wasn't kept.",
                                     'reason': 'too_large', 'max_file_size': max_file_size}
                         for f in body.get('files', []) if max_file_size is not None and f['size'] > max_file_size}
            return self.answer(200, {'direct': False, **({'max_file_size': max_file_size} if max_file_size is not None else {}), **({'refused': too_large} if too_large else {})})
          server.plans += 1
          files = {f['path']: {'url': f"{server.url}/bucket/{quote(f['path'])}?X-Amz-Signature={server.plans}&size={f['size']}",
                               'headers': {'Content-Type': 'application/octet-stream', 'x-amz-checksum-sha256': base64.b64encode(bytes.fromhex(f['sha256'])).decode()}}
                   for f in body.get('files', []) if f['size'] >= bucket_min_size and f['path'] not in index_files}
          refused = {path: {'error': f"{path} is too big: the project's bucket takes files up to {bucket_max_size} bytes, so it wasn't kept.", 'reason': 'too_large'}
                     for path in files if bucket_max_size is not None and int(parse_qs(urlsplit(files[path]['url']).query)['size'][0]) > bucket_max_size}
          files = {path: plan for path, plan in files.items() if path not in refused}
          sizes = {f['path']: f['size'] for f in body.get('files', [])}
          for path in files:
            if part_min_size is not None and body.get('parts') is True and sizes[path] >= part_min_size:
              upload_id = f"upload-{server.plans}-{path}"
              server.uploads[upload_id] = {'path': path, 'size': sizes[path], 'parts': {}}
              files[path] = {'upload_id': upload_id, 'size': sizes[path], 'part_size': part_size, 'parts_count': -(-sizes[path] // part_size),
                             'token': f"token-{upload_id}", 'parts': server.parts(upload_id, 1)}
          return self.answer(200, {'direct': True, 'min_size': bucket_min_size, 'expires_in': 3600, 'files': files, 'refused': refused})
        if '/upload-plan/' in self.path:
          upload = server.uploads.get(body.get('upload_id'))
          if body.get('token') != f"token-{body.get('upload_id')}" or (upload is None and not self.path.endswith('/abort')):
            return self.answer(400, {'error': "This upload in parts isn't one planned for this file of this run, of this size."})
          if self.path.endswith('/parts'):
            if server.parts_errors:
              return self.answer(*server.parts_errors.pop(0))
            return self.answer(200, {'parts': server.parts(body['upload_id'], body.get('first', 1)), 'expires_in': 3600})
          if self.path.endswith('/abort'):
            server.uploads.pop(body['upload_id'], None)
            server.aborted.append(body['path'])
            return self.answer(200, {'aborted': True})
          count = -(-upload['size'] // part_size)
          etags = [(n, f'"{hashlib.md5(upload["parts"].get(n, b"")).hexdigest()}"') for n in range(1, count + 1)]
          if [(part['number'], part['etag']) for part in body.get('parts') or []] != etags:
            return self.answer(422, {'error': "The project's bucket refused the parts: InvalidPart", 'reason': 'bucket_refused'})
          server.bucket[upload['path']] = b''.join(upload['parts'][n] for n in range(1, count + 1))
          del server.uploads[body['upload_id']]
          return self.answer(200, {'path': upload['path'], 'size': upload['size']})
        if self.path.endswith('/progress'):
          return self.answer(progress_status, {'id': run_id()} if progress_status == 200 else {'error': 'not found'})
        self.answer(404, {'error': 'not found'})

      def do_PUT(self):
        content = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        url = urlsplit(self.path)
        if url.path.startswith('/bucket/'):
          # the bucket: it checks what was signed (the size, the SHA-256), and knows nothing of QA-Board's tokens
          path = unquote(url.path)[len('/bucket/'):]
          server.requests.append(('PUT', self.path, content, dict(self.headers)))
          if server.bucket_errors.get(path):
            status, text = server.bucket_errors[path].pop(0)
            self.send_response(status)
            self.send_header('Content-Length', str(len(text.encode())))
            self.end_headers()
            self.wfile.write(text.encode())
            return
          signed = parse_qs(url.query)
          if 'Authorization' in self.headers or 'Cookie' in self.headers or 'X-Amz-Signature' not in signed:
            return self.answer(403, {'error': 'credentials sent to the bucket'})
          if 'uploadId' in signed:
            # a part: its size is signed, the bucket answers its ETag
            upload = server.uploads.get(signed['uploadId'][0])
            if upload is None or int(signed['size'][0]) != len(content):
              return self.answer(400, {'error': 'NoSuchUpload or BadDigest'})
            upload['parts'][int(signed['partNumber'][0])] = content
            self.send_response(200)
            self.send_header('ETag', f'"{hashlib.md5(content).hexdigest()}"')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
          if int(signed['size'][0]) != len(content) or self.headers.get('x-amz-checksum-sha256') != base64.b64encode(hashlib.sha256(content).digest()).decode():
            return self.answer(400, {'error': 'BadDigest'})
          server.bucket[path] = content
          self.send_response(200)
          self.send_header('ETag', f'"{hashlib.md5(content).hexdigest()}"')
          self.send_header('Content-Length', '0')
          self.end_headers()
          return
        if url.path.startswith('/api/v1/inputs/') and url.path.endswith('/preview'):
          server.requests.append(('PUT', self.path, content, dict(self.headers)))
          segment = url.path.split('/')[4]
          key = (parse_qs(url.query).get('project', [None])[0], int(segment) if segment.isdigit() else segment)
          if key[1] != input_preview:
            return self.answer(404, {'error': 'No run of the project used this input', 'reason': 'input_not_found'})
          if key in server.previews:
            return self.answer(200, {'stored': False, 'reason': 'exists'})
          if not content.startswith(b'\xff\xd8'):
            return self.answer(400, {'error': 'Send the preview as a JPEG, PNG or WebP image.', 'reason': 'invalid_preview'})
          server.previews[key] = content
          return self.answer(200, {'stored': True})
        path = unquote(url.path).split('/files/', 1)[-1]
        offset = parse_qs(url.query).get('offset', [None])[0]
        server.requests.append(('PUT', self.path, content, dict(self.headers)))
        if 'Content-Length' not in self.headers:
          return self.answer(411, {'error': "Send the file's size (Content-Length): chunked uploads aren't supported."})
        if server.file_errors.get(path):
          return self.answer(*server.file_errors[path].pop(0))
        if server.finished:
          return self.answer(409, {'error': 'The run has ended', 'reason': 'not_running'})
        if self.headers.get('X-Content-SHA256') != hashlib.sha256(content).hexdigest():
          return self.answer(422, {'error': 'digest', 'reason': 'digest_mismatch'})
        if offset is None:
          server.files[path] = content
        else:
          size = len(server.files.get(path, b''))
          if size != int(offset):
            return self.answer(409, {'error': 'offset', 'reason': 'offset_mismatch', 'size': size})
          server.files[path] = server.files.get(path, b'') + content
        self.answer(200, {'path': path, 'size': len(server.files[path])})

      do_POST = do_PATCH = handle_request

    self.part_size, self.part_page = part_size, part_page
    self.httpd = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
    threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

  def parts(self, upload_id, first):
    """The URLs of an upload's parts from `first`, a page of them, like backend/buckets.py sign_parts"""
    upload = self.uploads[upload_id]
    count = -(-upload['size'] // self.part_size)
    return [{'number': n, 'headers': {},
             'url': f"{self.url}/bucket/{quote(upload['path'])}?uploadId={upload_id}&partNumber={n}&X-Amz-Signature=x&size={min(self.part_size, upload['size'] - (n - 1) * self.part_size)}"}
            for n in range(first, min(count, first + self.part_page - 1) + 1)]

  def runs(self):
    """The runs that ended, as the commit's results list them. They all have the id 42"""
    return {'42': {'id': 42, 'output_dir_url': '/s/uploads/42', 'is_pending': False, 'is_failed': False, 'metrics': {}}} if self.finished else {}

  def close(self):
    self.httpd.shutdown()
    self.httpd.server_close()

  def outputs(self):
    return [body for method, path, body, _ in self.requests if method == 'POST' and path.rstrip('/') == '/api/v1/output']

  def progress(self):
    return [body for method, path, body, _ in self.requests if method == 'PATCH' and path.endswith('/42/progress')]

  def puts(self, path=None):
    """The files' requests, as (path, ?offset or None, content)"""
    requests = []
    for method, url, content, _ in self.requests:
      if method == 'PUT' and '/files/' in url:
        parts = urlsplit(url)
        requests.append((unquote(parts.path).split('/files/', 1)[-1], parse_qs(parts.query).get('offset', [None])[0], content))
    return [r for r in requests if path is None or r[0] == path]


def git(cwd, *args):
  return subprocess.run(['git', '-c', 'user.email=alice@example.com', '-c', 'user.name=alice', *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


TRAINING = """
import sys
import qaboard as qb
from qaboard import Metric

with qb.start_run(input="train/coco-mini", configs=["resnet50", {"lr": 0.001}], batch="lr-sweep", summary={"val/loss": "min"}) as run:
  run.log_params({"optimizer": "adamw"})
  for step in range(100):
    run.log({"train": {"loss": 1 / (1 + step)}, "lr": 0.001}, step=step)
    if step % 25 == 0:
      run.log({"val/loss": Metric(0.5 if step == 25 else 1.0, smaller_is_better=True)}, step=step)
  run.log_metrics({"mAP": Metric(0.41, smaller_is_better=False, target=0.4)})
  run.log_artifact("checkpoints/last.pt", b"weights")
  (run.output_dir / "model.onnx").write_bytes(b"model")
  print("training done")
"""


class ActiveRunTestCase(unittest.TestCase):
  def setUp(self):
    from qaboard._testing import reset_process_state
    reset_process_state()
    self.addCleanup(reset_process_state)
    self.tmp = tempfile.TemporaryDirectory()
    self.addCleanup(self.tmp.cleanup)
    tmp = Path(self.tmp.name).resolve()
    self.project, self.storage, self.home = tmp / 'detector', tmp / 'storage', tmp / 'home'
    for directory in (self.project, self.storage, self.home):
      directory.mkdir()
    (self.project / 'qaboard.yaml').write_text(f"project:\n  name: kitefin/detector\n  url: git@example.com:kitefin/detector.git\nstorage: {self.storage}\n")
    (self.project / 'train.py').write_text(TRAINING)
    git(self.project, 'init', '-q', '.')
    git(self.project, 'add', '.')
    git(self.project, 'commit', '-q', '-m', 'Train the detector')
    self.commit = git(self.project, 'rev-parse', 'HEAD')

  def server(self, **options):
    server = FakeServer(**options)
    self.addCleanup(server.close)
    return server

  def python(self, script='train.py', code=None, cwd=None, server=None, **env):
    """Runs a script of the project (or `code`), like a user outside the CI"""
    from tests.environment import outside_ci, run_python
    environ = outside_ci()
    environ.update({
      'PYTHONPATH': str(ROOT), 'HOME': str(self.home), 'XDG_CONFIG_HOME': str(self.home), 'QABOARD_IGNORE_SITE': '1', 'QA_USER': 'alice',
      **({'QABOARD_URL': server.url if isinstance(server, FakeServer) else server} if server else {}),
      **env,
    })
    args = [sys.executable, '-c', code] if code is not None else [sys.executable, script]
    return run_python(args, cwd=cwd or self.project, env=environ)

  def shared_dir(self, batch='@alice| lr-sweep'):
    from qaboard.conventions import run_dir_in_commit
    relative = run_dir_in_commit(batch, 'linux' if os.name != 'nt' else 'windows', ['resnet50', {'lr': 0.001}], {}, 'train/coco-mini', Path('.'), {})
    return self.storage / 'kitefin/detector' / self.commit[:2] / self.commit[2:16] / relative


class TestRegions(ActiveRunTestCase):
  """Runs about a region of their input, like `qa batch` does them for a collection's members"""
  CODE = """
import json, qaboard
from qaboard.input_collections import CollectionInput
annotation = {'id': 'abcdefghijklmnop', 'set': 'alice/missed', 'labels': ['car'], 'version': 2}
item = lambda x, said=None: CollectionInput(id=1, database='/data', path='street/a.jpg', region={'x': x, 'y': 2, 'w': 30, 'h': 40, 'image_width': 100, 'image_height': 90}, annotation=said)
for i in (item(0, annotation), item(50), CollectionInput(id=1, database='/data', path='street/a.jpg')):
  with qaboard.start_run(i, experiment='missed', capture_output=False) as run:
    run.log_metrics({'recall': 1})
  print(json.dumps([str(run.output_dir), run.region, dict(run.params), dict(run.run.extra_parameters)]))
with qaboard.start_run('street/a.jpg', database='/data', region={'x': 50, 'y': 2, 'w': 30, 'h': 40}, experiment='missed', capture_output=False) as run: pass
print(json.dumps(str(run.output_dir)))
"""

  def test_each_region_is_a_run(self):
    server = self.server()
    result = self.python(code=self.CODE, server=server, QA_STORAGE='upload')
    self.assertEqual(result.returncode, 0, result.stderr)
    *runs, given = [json.loads(line) for line in result.stdout.splitlines()]
    regions = [{'type': 'bbox', 'x': x, 'y': 2, 'w': 30, 'h': 40} for x in (0, 50)]
    self.assertEqual([run[1] for run in runs], [*regions, None])
    # in its parameters, like context.params in run()
    parameters = [*({'input_region': region} for region in regions), {}]
    self.assertEqual([run[2:] for run in runs], [[p, p] for p in parameters])
    self.assertEqual(len({run[0] for run in runs}), 3)
    # region=: the same run as the collection's item
    self.assertEqual(given, runs[1][0])
    ended = [body for body in server.outputs() if not body['is_pending']]
    self.assertEqual([body['extra_parameters'] for body in ended], [*parameters, parameters[1]])
    self.assertEqual({(body['database'], body['input_path']) for body in ended}, {('/data', 'street/a.jpg')})
    # the annotation it came from, as the collection has it
    self.assertEqual([body['data'].get('annotations') for body in ended], [
      [{'id': 'abcdefghijklmnop', 'set': 'alice/missed', 'labels': ['car'], 'version': 2, 'region': {**regions[0], 'image_width': 100, 'image_height': 90}}], None, None, None])
    run_json = json.loads((Path(runs[0][0]) / 'run.json').read_text())
    self.assertEqual(run_json['extra_parameters'], parameters[0])

  def test_a_region_in_time(self):
    """Some time of a sound or a video: from a collection, or given"""
    server = self.server()
    code = """
import json, qaboard
from qaboard.input_collections import CollectionInput
annotation = {'id': 'abcdefghijklmnop', 'set': 'alice/horns', 'labels': ['horn'], 'version': 2}
item = CollectionInput(id=1, database='/data', path='street/a.wav', region={'type': 'interval', 'start': 12.4, 'end': 15.0}, annotation=annotation)
for i, region in ((item, None), ('street/a.wav', {'start': 12.4, 'end': 15}), ('street/a.wav', {'start': 12.4, 'end': 15, 'x': 1, 'y': 2, 'w': 30, 'h': 40})):
  with qaboard.start_run(i, database='/data', region=region, experiment='horns', capture_output=False) as run: pass
  print(json.dumps([str(run.output_dir), run.region, dict(run.params)]))
"""
    result = self.python(code=code, server=server, QA_STORAGE='upload')
    self.assertEqual(result.returncode, 0, result.stderr)
    item, given, boxed = [json.loads(line) for line in result.stdout.splitlines()]
    time = {'type': 'interval', 'start': 12.4, 'end': 15.0}
    self.assertEqual(item[1:], [time, {'input_region': time}])
    # region=: the same run as the collection's item
    self.assertEqual(given, item)
    self.assertEqual(boxed[1], {**time, 'x': 1, 'y': 2, 'w': 30, 'h': 40})
    self.assertNotEqual(boxed[0], item[0])
    ended = [body for body in server.outputs() if not body['is_pending']]
    self.assertEqual(ended[0]['data']['annotations'], [{'id': 'abcdefghijklmnop', 'set': 'alice/horns', 'labels': ['horn'], 'version': 2, 'region': time}])

  def test_the_annotations_a_script_uses(self):
    """start_run(annotations=...): on the run like those a batch gives, to know when a score changed because they did"""
    server = self.server()
    code = """
import json, qaboard
from qaboard.input_collections import CollectionInput
box = {'type': 'bbox', 'x': 1, 'y': 2, 'w': 30, 'h': 40}
item = CollectionInput(id=1, database='/data', path='street/a.jpg', region=box, annotation={'id': 'abcdefghijklmnop', 'set': 'labels/cars', 'set_id': 'uri77krxte74puod', 'labels': ['car'], 'version': 2, 'region': box})
for given in (iter([item, {'labels': ['mine'], 'region': box}]), [], None):
  with qaboard.start_run('street/a.jpg', database='/data', annotations=given, capture_output=False) as run: pass
  print(json.dumps([run.annotations, dict(run.params)]))
try:
  qaboard.start_run('street/a.jpg', annotations=['car'])
except TypeError as e:
  print(json.dumps(str(e)))
"""
    result = self.python(code=code, server=server, QA_STORAGE='upload')
    self.assertEqual(result.returncode, 0, result.stderr)
    *runs, refused = [json.loads(line) for line in result.stdout.splitlines()]
    self.assertEqual([None if annotations is None else [a['labels'] for a in annotations] for annotations, _ in runs], [[['car'], ['mine']], [], None])
    # the same run whatever they are
    self.assertEqual([params for _, params in runs], [{}, {}, {}])
    used = [body['data'].get('annotations_used') for body in server.outputs() if not body['is_pending']]
    self.assertEqual([u and (u['count'], u.get('sets')) for u in used], [(2, ['uri77krxte74puod']), (0, None), None])
    self.assertIn("a list of what qaboard.annotations.find() gives", refused)

  def test_a_region_is_a_box_or_some_time(self):
    for region in ('[0, 0, 10, 10]', "{'start': 5, 'end': 5}", "{'start': 5}"):
      result = self.python(code=f"import qaboard\nqaboard.start_run('a.jpg', region={region})")
      self.assertIn("start_run(region=...) is a region of the input, in its pixels, like {'x': 0, 'y': 0, 'w': 256, 'h': 128}, or in seconds, "
                    f"like {{'start': 12.4, 'end': 15}}, not {region}", result.stderr)


class TestMissedTargets(ActiveRunTestCase):
  """A run that works and isn't good enough: not failed, and it says why (qaboard/targets.py)"""
  CODE = """
import qaboard as qb
from qaboard import Metric
with qb.start_run(input="portrait/01.jpg", experiment="faces") as run:
  assert run.run.missed == []
  run.log_metrics({"psnr": Metric(28.1, label="PSNR", suffix=" dB", smaller_is_better=False, target=30, target_passfail=True), "ssim": Metric(0.5, smaller_is_better=False, target=0.9)})
  run.missed("no face found")
  run.missed("no face found")
  run.log_metrics({"missed": "too dark", "faces": 0})
psnr = {"metric": "psnr", "value": 28.1, "target": 30, "smaller_is_better": False}
assert run.run.missed == [{"reason": "no face found"}, {"reason": "too dark"}, psnr], run.run.missed
assert not run.is_failed and "missed" not in run.run.metrics
assert run.run.status == "missed" and repr(run).endswith("finished, misses its targets>"), repr(run)
run.missed("too late")
assert len(run.run.missed) == 3
"""

  def test_a_program_wrote_the_metrics(self):
    """metrics.json, written while the run runs, as with `qa run`: it was replaced without a word"""
    server = self.server()
    result = self.python(code="""
import json
import qaboard as qb
qb.define_metric("ap/*", smaller_is_better=False)
with qb.start_run(input="eval") as run:
  run.log({"frames": 3})
  run.log_metrics({"status": {"text": "unstable", "icon": "warning-sign"}})
  (run.output_dir / "metrics.json").write_text(json.dumps({
    "psnr": {"value": 31.2, "suffix": " dB"}, "ap": {"cat": 0.5}, "frames": 1, "missed": "too dark",
    "params": {"model": "v2"}, "compute_time": 1000, "is_failed": False,
  }))
""", server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    finished = server.outputs()[-1]
    metrics = {k: v for k, v in finished['metrics'].items() if k != 'compute_time'}
    self.assertEqual(metrics, {"psnr": 31.2, "ap/cat": 0.5, "frames": 3, "status": {"text": "unstable", "icon": "warning-sign"}, "missed": ["too dark"], "is_failed": False})
    self.assertLess(finished['metrics']['compute_time'], 100)
    self.assertEqual(finished['data']['params']['model'], "v2")
    self.assertEqual({k: v for k, v in finished['metrics_definitions'].items() if k in ('psnr', 'ap/cat')},
                     {"psnr": {"suffix": " dB", "smaller_is_better": None}, "ap/cat": {"smaller_is_better": False}})
    # one from before the run is an earlier attempt's
    result = self.python(QA_OFFLINE='1', code="""
import json, pathlib
import qaboard as qb
folder = pathlib.Path("again"); folder.mkdir()
(folder / "metrics.json").write_text('{"old": 1}')
with qb.start_run(input="eval", output_dir=folder) as run:
  run.log_metrics({"new": 2})
assert "old" not in json.loads((folder / "metrics.json").read_text())
with qb.start_run(input="eval", output_dir=folder, resume=True) as run:
  (folder / "metrics.json").write_text('{"half": ')
assert json.loads((folder / "metrics.json").read_text())["new"] == 2
""")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("could not read", result.stderr)

  def test_the_run_says_why(self):
    server = self.server()
    result = self.python(code=self.CODE, server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("the run misses its targets: no face found, too dark, PSNR 28.1 dB (target ≥ 30 dB)\n", result.stderr)
    self.assertIn("run.missed(): the run is finished, not logged", result.stderr)
    *before, finished = server.outputs()
    self.assertEqual((finished['is_failed'], finished['metrics']['missed']), (False, ['no face found', 'too dark']))
    self.assertEqual(finished['metrics_definitions']['psnr']['target_passfail'], True)
    self.assertTrue(all('missed' not in body.get('metrics', {}) for body in before))


class TestSharedRuns(ActiveRunTestCase):
  def test_a_training_shows_like_a_qa_run(self):
    server = self.server()
    result = self.python(server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    # links to the run by its public id: random, nothing else matches it. The run chose it, and sends it every time
    public_ids = {body.get('public_id') for body in server.outputs()}
    self.assertEqual(len(public_ids), 1, public_ids)
    public_id = public_ids.pop()
    self.assertRegex(public_id, r'^[a-z2-7]{16}$')
    self.assertEqual(server.run_public_id, public_id)
    self.assertIn(f"results: {server.url}/kitefin/detector/commit/{self.commit}?batch=%40alice%7C+lr-sweep&filter=id%3A{public_id}", result.stderr)
    self.assertEqual(result.stderr.count(f"all the runs of lr-sweep: {server.url}/kitefin/detector/runs/lr-sweep\n"), 1, result.stderr)
    started, *_, finished = server.outputs()
    run_dir = self.shared_dir()

    # what `qa --share --label lr-sweep run` sends (backend/api/outputs.py:new_output_webhook)
    for body in (started, finished):
      self.assertEqual(body['project'], 'kitefin/detector')
      self.assertEqual(body['commit_sha'], self.commit)
      self.assertEqual(body['commit_message'].strip(), 'Train the detector')
      self.assertEqual(body['batch_label'], '@alice| lr-sweep')  # outside the CI, people's runs go to their own batch
      self.assertEqual(body['job_type'], 'local')
      self.assertEqual(body['user'], 'alice')
      self.assertEqual((body['input_path'], body['database']), ('train/coco-mini', '/'))  # like qa, without inputs.database in qaboard.yaml
      self.assertEqual((body['configurations'], body['extra_parameters']), (['resnet50', {'lr': 0.001}], {}))
      self.assertNotIn('configuration', body)  # the server would parse the legacy text instead of the list
      self.assertEqual(body['output_directory'], str(run_dir))
      self.assertEqual(body['qaboard_config']['project']['name'], 'kitefin/detector')
      self.assertEqual(body['data']['params'], {'optimizer': 'adamw'} if body is finished else {})
      self.assertEqual(body['data']['sdk']['script'], 'train.py')
    self.assertEqual((started['is_pending'], started['is_running']), (True, True))
    self.assertEqual((finished['is_pending'], finished['is_running'], finished['is_failed']), (False, False, False))

    # the series' summaries (their last value, the minimum where asked) and the metrics logged
    metrics = finished['metrics']
    self.assertEqual({k: metrics[k] for k in ('train/loss', 'lr', 'val/loss', 'mAP', 'is_failed')},
                     {'train/loss': 0.01, 'lr': 0.001, 'val/loss': 0.5, 'mAP': 0.41, 'is_failed': False})
    self.assertGreaterEqual(metrics['compute_time'], 0)
    self.assertEqual(finished['metrics_definitions']['mAP'], {'smaller_is_better': False, 'target': 0.4})
    self.assertEqual(finished['metrics_definitions']['val/loss'], {'smaller_is_better': True})
    self.assertGreater(finished['data']['storage'], 0)

    # the same files as a `qa run`, and the series
    files = {p.relative_to(run_dir).as_posix() for p in run_dir.rglob('*') if p.is_file()}
    self.assertEqual(files, {'run.json', 'metrics.json', 'metrics_definitions.json', 'manifest.outputs.json', 'log.txt',
                             'series.jsonl', 'series.json', 'checkpoints/last.pt', 'model.onnx', 'system.series.json'})
    # what it used of its machine: a summary for the server, the samples plotted from its folder (qaboard/system_metrics.py)
    self.assertGreater(finished['data']['resources']['memory']['peak_mb'], 0)
    self.assertIn('memory_mb', json.loads((run_dir / 'system.series.json').read_text())['series'])

    self.assertEqual(json.loads((run_dir / 'metrics.json').read_text()), metrics)
    self.assertEqual(json.loads((run_dir / 'run.json').read_text())['configurations'], ['resnet50', {'lr': 0.001}])
    manifest = json.loads((run_dir / 'manifest.outputs.json').read_text())
    self.assertLessEqual({'series.json', 'series.jsonl', 'checkpoints/last.pt', 'model.onnx'}, set(manifest))
    self.assertIn('system.series.json', manifest)
    self.assertIn('training done', (run_dir / 'log.txt').read_text())
    self.assertEqual(json.loads((run_dir / 'series.json').read_text())['series']['train/loss']['points'], 100)
    if os.name != 'nt':
      # others, like the server, can list and delete the run's folder
      self.assertEqual(run_dir.stat().st_mode & 0o777, 0o777)
      self.assertEqual((run_dir / 'checkpoints').stat().st_mode & 0o777, 0o777)

  def test_what_describes_the_input_is_its_metadata(self):
    server = self.server()
    result = self.python(server=server, code="""
import qaboard as qb
metadata = {"device": "watch-6", "age": 41, "_cache": "/tmp/x", "labels": ("a", "b")}
with qb.start_run(input="wrist/017", configs=["v2"], metadata=metadata) as run:
  run.log_metrics({"mae": 3.1})
  described = run.output_dir
print('metadata', dict(run.input_metadata) == dict(run.run.input_metadata) == {"device": "watch-6", "age": 41, "labels": ["a", "b"]})
with qb.start_run(input="wrist/017", configs=["v2"]) as run:
  pass
from qaboard import attempts
print('same run', attempts.split(run.output_dir)[0] == attempts.split(described)[0])
try:
  qb.start_run(input="x", metadata="watch-6")
except TypeError as e:
  print(e)
""")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('metadata True', result.stdout)
    self.assertIn('same run True', result.stdout)
    self.assertIn("start_run(metadata=...) is a mapping that describes the input", result.stdout)
    started, finished, started_again, finished_again = server.outputs()
    for sent in (started, finished):
      self.assertEqual(sent['input_metadata'], {'device': 'watch-6', 'age': 41, 'labels': ['a', 'b']})
      self.assertEqual(sent['configurations'], ['v2'])
    # not given: the server keeps what the input has
    for sent in (started_again, finished_again):
      self.assertNotIn('input_metadata', sent)

  def test_servers_from_before_public_ids(self):
    # they answer the integer id only, and ignore the one the run chose: links filter on the integer id, at the end of
    # the text searched, never on an id the server doesn't know
    server = self.server(public_id=None)
    result = self.python(server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn(f"results: {server.url}/kitefin/detector/commit/{self.commit}?batch=%40alice%7C+lr-sweep&filter=id%3A42%24", result.stderr)
    self.assertNotIn("filter=id%3A42%24", result.stderr.replace(f"{self.commit}?batch=%40alice%7C+lr-sweep&filter=id%3A42%24", ''))

  def test_servers_that_choose_the_public_id(self):
    # servers from before clients chose them ignore the field, and so does any server for a run it knew (done again
    # on the same commit): links use the one it answered
    for options in [{'client_ids': False}, {'known': True}]:
      with self.subTest(**options):
        server = self.server(**options)
        result = self.python(server=server)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"results: {server.url}/kitefin/detector/commit/{self.commit}?batch=%40alice%7C+lr-sweep&filter=id%3Arunpublicidqqqqq", result.stderr)
        # once the server answered, the run sends the server's
        self.assertEqual(server.outputs()[-1]['public_id'], 'runpublicidqqqqq')

  def test_a_refused_public_id_is_left_to_the_server(self):
    server = self.server(refuse_public_id=True)
    result = self.python(server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertNotIn("refused", result.stderr)
    bodies = server.outputs()
    self.assertIn('public_id', bodies[0])
    self.assertNotIn('public_id', bodies[1])
    self.assertIn(f"filter=id%3Arunpublicidqqqqq", result.stderr)

  def test_the_end_of_a_run_is_tried_again(self):
    # e.g. a cloud load balancer while the server restarts: else the run would stay running, then be failed
    server = self.server(end_errors=[(522, {'error': 'origin timed out'})])
    result = self.python(server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertTrue(server.finished)
    self.assertEqual([b['is_running'] for b in server.outputs()][-2:], [False, False])

  def test_the_end_of_a_run_outlasts_a_maintenance(self):
    # longer than the usual tries: e.g. an upgrade, or the database's maintenance with the server read-only
    server = self.server(end_errors=[maintenance('read_only', message='Back in a few minutes.')] * 7)
    result = self.python(server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertTrue(server.finished)
    # said once
    self.assertEqual(result.stderr.count("QA-Board is read-only for maintenance (Back in a few minutes.): trying again for up to 10 min"), 1, result.stderr)

  def test_the_end_of_a_run_waits_for_maintenance_for_a_while(self):
    server = self.server(end_errors=[maintenance()] * 100)
    result = self.python(server=server, QA_MAINTENANCE_WAIT='0.05')
    self.assertFalse(server.finished)
    self.assertIn("QA_MAINTENANCE_WAIT", result.stderr)

  def test_the_web_app_sees_the_metrics_while_the_run_goes_on(self):
    server = self.server()
    result = self.python(server=server, QA_SYNC_INTERVAL='0.1', code="""
import time
import qaboard as qb
from qaboard import Metric
run = qb.start_run(input="train/coco-mini")
run.log({"loss": Metric(1.0, smaller_is_better=True)})
time.sleep(1)
run.log({"loss": 0.5})
run.log_params({"device": "cuda:0"})
time.sleep(1)
run.finish()
""")
    self.assertEqual(result.returncode, 0, result.stderr)
    progress = server.progress()
    self.assertGreaterEqual(len(progress), 2)
    self.assertLessEqual(len(progress), 4)  # only when something changed
    self.assertEqual(progress[0]['metrics'], {'loss': 1.0})
    self.assertEqual({k: v for k, v in progress[-1].items() if k != 'resources'}, {'metrics': {'loss': 0.5}, 'params': {'device': 'cuda:0'}})
    # what the run uses of its machine, with each report
    self.assertTrue(all(body['resources']['version'] == 1 for body in progress))
    # how to show the metrics: once, not with every update
    self.assertEqual([p.get('metrics_definitions') for p in progress if 'metrics_definitions' in p], [{'loss': {'smaller_is_better': True}}])
    self.assertEqual(len(server.outputs()), 2)  # started, finished: progress doesn't go through the heavy route
    self.assertNotIn('is_failed', progress[-1]['metrics'])

  def test_says_it_still_runs_when_it_has_nothing_new(self):
    server = self.server()
    result = self.python(server=server, QA_SYNC_INTERVAL='0.1', QA_HEARTBEAT_INTERVAL='0.3', code="""
import time
import qaboard as qb
run = qb.start_run(input="train/coco-mini")
time.sleep(1.5)
run.finish()
""")
    self.assertEqual(result.returncode, 0, result.stderr)
    started, finished = server.outputs()
    self.assertTrue(started['heartbeat'])
    self.assertNotIn('heartbeat', finished)
    # heartbeats say what the run looks like: servers from before them replace the metrics with what they get
    self.assertGreaterEqual(len(server.progress()), 2)
    self.assertTrue(all(body['metrics'] == {} and 'params' in body for body in server.progress()))

  def test_older_servers_get_the_metrics_at_the_end(self):
    server = self.server(progress_status=404)
    result = self.python(server=server, QA_SYNC_INTERVAL='0.1', code="""
import time
import qaboard as qb
with qb.start_run(input="train/coco-mini") as run:
  for step in range(3):
    run.log({"loss": 1.0 / (1 + step)})
    time.sleep(0.4)
""")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertNotIn('WARNING', result.stderr)
    self.assertEqual(len([r for r in server.requests if r[0] == 'PATCH']), 1)  # asked once
    self.assertEqual(server.outputs()[-1]['metrics']['loss'], 1 / 3)

  def test_experiments_are_named_with_slashes(self):
    server = self.server()
    result = self.python(server=server, code=(
      "import qaboard as qb\n"
      "with qb.start_run(input='train/coco-mini', configs=['resnet50', {'lr': 0.001}], experiment='backbone/lr-sweep') as run:\n"
      "  assert (run.experiment, run.batch) == ('backbone/lr-sweep', '@alice| backbone/lr-sweep'), (run.experiment, run.batch)\n"
      "  assert run.run.experiment == 'backbone/lr-sweep'\n"
      "  run.log({'loss': 1.0})\n"
    ))
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(server.outputs()[-1]['batch_label'], '@alice| backbone/lr-sweep')
    self.assertTrue(self.shared_dir('@alice| backbone/lr-sweep').is_dir())
    # label= is the same argument, by the name `qa --label` gives it; batch= too, else it names the group of tests
    result = self.python(QA_OFFLINE='1', code=(
      "import qaboard as qb\n"
      "for kwargs in ({'experiment': 'a', 'label': 'b'}, {'experiment': 3}):\n"
      "  try:\n"
      "    qb.start_run(capture_output=False, **kwargs)\n"
      "  except TypeError as e:\n"
      "    print(e)\n"
      "  else:\n"
      "    raise AssertionError(kwargs)\n"
      "with qb.start_run(experiment='x', batch='x', capture_output=False) as run:\n"
      "  assert run.experiment == 'x'\n"
      "with qb.start_run(experiment='x/y', batch='unit', capture_output=False) as run:\n"
      "  assert run.experiment == 'x/y', run.experiment\n"
      "with qb.start_run(capture_output=False) as run:\n"
      "  assert run.experiment == 'default'\n"
    ))
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('they are the same argument', result.stdout)

  def test_the_ci_uses_its_commit_and_the_batch_as_named(self):
    server = self.server()
    result = self.python(server=server, CI='true', CI_COMMIT_SHA='a' * 40, CI_COMMIT_REF_NAME='feature/quantize')
    self.assertEqual(result.returncode, 0, result.stderr)
    body = server.outputs()[-1]
    self.assertEqual((body['job_type'], body['commit_sha'], body['commit_branch'], body['batch_label']), ('ci', 'a' * 40, 'feature/quantize', 'lr-sweep'))
    self.assertIn(f"{self.storage}/kitefin/detector/aa/{'a' * 14}/output/lr-sweep/", body['output_directory'])
    self.assertNotIn('dirty', body['data'])
    self.assertNotIn('local_changes', body['data'])

  def test_code_that_differs_from_the_commit_is_marked(self):
    server = self.server()
    (self.project / 'train.py').write_text(TRAINING + "\n# tuned by hand\n")
    (self.project / 'augment.py').write_text("flip = True\n")
    result = self.python(server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("local changes: 2 files (1 new), +3 -0, saved in ", result.stderr)
    started, *_, finished = server.outputs()
    self.assertIs(started['data']['dirty'], True)
    # before the server answers, the run doesn't say where its patch is
    self.assertNotIn('patch', started['data']['local_changes'])
    changes = finished['data']['local_changes']
    self.assertEqual([f['path'] for f in changes['files']], ['augment.py', 'train.py'])
    self.assertEqual((changes['head'], changes['scope'], changes['patch']['path']), (self.commit, 'run', '.qaboard/local-changes.patch'))
    patch = (self.shared_dir() / '.qaboard/local-changes.patch').read_text()
    self.assertIn('+# tuned by hand', patch)
    self.assertIn('+flip = True', patch)

  def test_the_server_can_allow_less_local_changes(self):
    server = self.server(local_changes_level='summary')
    (self.project / 'train.py').write_text(TRAINING + "\n# tuned by hand\n")
    result = self.python(server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    changes = server.outputs()[-1]['data']['local_changes']
    self.assertEqual((changes['level'], changes['patch']), ('summary', {'omitted': 'level'}))
    self.assertFalse((self.shared_dir() / '.qaboard').exists())

  def test_projects_can_turn_local_changes_off(self):
    server = self.server()
    with (self.project / 'qaboard.yaml').open('a') as f:
      f.write("outputs:\n  local_changes: off\n")
    git(self.project, 'commit', '-q', '-am', 'No local changes')
    (self.project / 'train.py').write_text(TRAINING + "\n# tuned by hand\n")
    result = self.python(server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertNotIn('local_changes', server.outputs()[-1]['data'])

  def test_sends_the_token(self):
    server = self.server()
    result = self.python(server=server, QABOARD_TOKEN='qab_secret', code="import qaboard as qb\nqb.start_run().finish()")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual({headers.get('Authorization') for _, _, _, headers in server.requests}, {'Bearer qab_secret'})
    # without an input, the run is named after its script: here there is none
    self.assertEqual(server.outputs()[0]['input_path'], 'run')

  def test_a_server_without_a_shared_storage(self):
    """storage.shared_folders off: the server refuses runs saved in a folder, and says to send the files instead"""
    server = self.server(shared_folders=False)
    result = self.python(server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("the server refused the run", result.stderr)
    self.assertIn("has no storage shared with runs", result.stderr)
    # what to do about it, not the fix of servers that don't take files
    self.assertIn("Set `storage: upload` in qaboard.yaml (or QA_STORAGE=upload)", result.stderr)
    self.assertNotIn("QABOARD_UPLOAD_ROOT", result.stderr)
    self.assertIn("not sent, the server refused it", result.stderr)
    # QA_STORAGE wins over qaboard.yaml
    result = self.python(server=server, QA_STORAGE=str(self.storage))
    self.assertIn("Unset QA_STORAGE, or set QA_STORAGE=upload", result.stderr)
    # sent, the files are taken
    result = self.python(server=server, QA_STORAGE='upload')
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertNotIn("refused", result.stderr)
    self.assertIn('model.onnx', server.files)


class TestWhatRunsSayForLists(ActiveRunTestCase):
  """What the Runs page needs to be right without opening each run"""
  def test_a_run_that_ended_well_is_not_replaced_without_a_word(self):
    server = self.server()
    script = ("import qaboard as qb\n"
              "with qb.start_run(experiment='sweep', configs=[{'lr': 0.1}], capture_output=False) as run:\n"
              "  run.log({'loss': 1})\n"
              "  if False: raise ValueError('no such dataset')\n")
    said = "it replaces the earlier one, that ended well"
    self.assertNotIn(said, self.python(code=script, server=server).stderr)
    again = self.python(code=script, server=server)
    self.assertEqual(again.returncode, 0, again.stderr)
    self.assertIn(said, again.stderr)
    self.assertIn("{'seed': 1}", again.stderr)
    # other parameters: another run
    self.assertNotIn(said, self.python(code=script.replace('0.1', '0.2'), server=server).stderr)
    # a run that failed is there to be done again
    self.python(code=script.replace('False', 'True'), server=server)
    self.assertNotIn(said, self.python(code=script, server=server).stderr)

  def test_another_commits_run_is_not_replaced(self):
    """Without a shared storage, output/ has the last run whatever its commit: the server keeps both, there's nothing to warn about"""
    server = self.server()
    code = "import qaboard as qb\nwith qb.start_run('a', capture_output=False) as run: run.log_metrics({'loss': 1})\nprint(run.output_dir)"
    first = self.python(code=code, server=server, QA_STORAGE='upload')
    git(self.project, 'commit', '-q', '--allow-empty', '-m', 'Another')
    second = self.python(code=code, server=server, QA_STORAGE='upload')
    self.assertEqual(first.stdout, second.stdout, second.stderr)
    self.assertNotIn("the same run again", second.stderr)
    self.assertIn("the same run again", self.python(code=code, server=server, QA_STORAGE='upload').stderr)

  def test_why_it_failed_and_which_metrics_diverged(self):
    server = self.server()
    result = self.python(code="import qaboard as qb\n"
                         "with qb.start_run(experiment='a//b/', summary={'best': 'min'}, capture_output=False) as run:\n"
                         "  for step, loss in enumerate([0.5, 0.1, float('nan'), float('inf')]):\n"
                         "    run.log({'loss': loss, 'best': loss, 'recovers': 1 if step == 3 else loss})\n"
                         "  raise ValueError('no such dataset\\nmore')\n", server=server)
    self.assertNotEqual(result.returncode, 0)
    last = server.outputs()[-1]
    self.assertEqual(last['data']['error'], 'ValueError: no such dataset\nmore')
    # the last finite value is the metric, and isn't its result
    self.assertEqual((last['metrics']['loss'], last['data']['not_finite']), (0.1, {'loss': 2}))
    self.assertEqual(last['batch_label'].split('| ')[-1], 'a/b')


class TestWhenTheServerIsAway(ActiveRunTestCase):
  """Logging never fails, or waits, because of the server: the files have everything."""
  def test_no_server(self):
    result = self.python(server='http://127.0.0.1:9')
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('WARNING', result.stderr)
    self.assertIn("the server doesn't know how the run ended", result.stderr)
    self.assertIn('training done', result.stdout)
    run_dir = self.shared_dir()
    self.assertEqual(json.loads((run_dir / 'metrics.json').read_text())['mAP'], 0.41)
    self.assertTrue((run_dir / 'series.jsonl').is_file())

  def test_refused_runs_keep_logging_and_ask_once_more_at_the_end(self):
    server = self.server(output_status=403, output_error={'error': 'You need the developer role to send results to kitefin/detector.', 'reason': 'missing_role'})
    result = self.python(server=server, QA_SYNC_INTERVAL='0.1', code="""
import time
import qaboard as qb
with qb.start_run(input="train/coco-mini") as run:
  for step in range(3):
    run.log({"loss": 1.0})
    time.sleep(0.3)
""")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('the server refused the run: You need the developer role', result.stderr)
    self.assertEqual(len(server.requests), 2)  # when it starts, when it ends: not every few seconds
    self.assertTrue((self.storage / 'kitefin/detector').is_dir())

  def test_projects_the_sender_cant_create_say_whom_to_ask(self):
    # like backend/projects.py refusal(): the server says what to do, qa repeats it
    server = self.server(output_status=403, output_error={
      'error': "Only the developers and owners of the namespace kitefin create its projects, and kitefin/detector doesn't exist yet.",
      'reason': 'project_create_denied', 'project': 'kitefin/detector', 'suggestion': 'alice/detector',
      'hint': "Ask an owner of kitefin (bob) for the developer role on kitefin, or to create kitefin/detector.",
    })
    result = self.python(server=server, code="""
import qaboard as qb
with qb.start_run(input="train/coco-mini") as run:
  run.log({"loss": 1.0})
""")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("doesn't exist yet", result.stderr)
    self.assertIn("Ask an owner of kitefin (bob)", result.stderr)

  def test_a_limit_of_the_month_is_said_not_waited_for(self):
    # backend/limits.py: the person created their runs of the month. Waiting days for Retry-After would hang the
    # training's end: the run says why, keeps its files, and asks once more when it ends (FINAL_RETRY_DELAYS not used)
    month = {'error': "alice created 500 new runs this month, the most this server allows per person: new runs are accepted again on January 1 (UTC). To get more, ask QA-Board's administrators.",
             'limit': 500, 'per': 'month', 'retry_after': 20 * 24 * 3600, 'scope': 'person'}
    server = self.server(rate_limits=[month] * 5)
    started = time.monotonic()
    result = self.python(server=server, QA_SYNC_INTERVAL='0.1', code="""
import time
import qaboard as qb
with qb.start_run(input="train/coco-mini") as run:
  for step in range(3):
    run.log({"loss": 1.0})
    time.sleep(0.3)
""")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertLess(time.monotonic() - started, 60)
    self.assertEqual(result.stderr.count("500 new runs this month"), 1, result.stderr)
    self.assertIn("ask QA-Board's administrators", result.stderr)
    self.assertEqual(len(server.requests), 2)  # when it starts, when it ends
    self.assertTrue((self.storage / 'kitefin/detector').is_dir())

  def test_a_limit_of_the_minute_is_waited_for(self):
    # limits.requests_per_minute: the run asks again a moment later, it isn't refused
    minute = {'error': "Too many requests: this server answers 100 per minute and per person. Try again in 1 seconds.", 'limit': 100, 'per': 'minute', 'retry_after': 1}
    server = self.server(rate_limits=[minute])
    result = self.python(server=server, QA_SYNC_INTERVAL='0.1', code="""
import time
import qaboard as qb
with qb.start_run(input="train/coco-mini") as run:
  for step in range(5):
    run.log({"loss": 1.0})
    time.sleep(0.3)
""")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertNotIn("refused", result.stderr)
    self.assertTrue(server.finished)
    self.assertGreaterEqual(len(server.outputs()), 3)

  def test_a_server_that_comes_back_gets_everything(self):
    # nothing answers when the run starts; then the server is there
    import socket
    with socket.socket() as s:
      s.bind(('127.0.0.1', 0))
      port = s.getsockname()[1]
    (self.project / 'late.py').write_text("""
import sys, time
import qaboard as qb
import qaboard.active_run
qaboard.active_run.MAX_SYNC_INTERVAL = 0.2   # the run asks again later and later while the server is away
with qb.start_run(input="train/coco-mini") as run:
  run.log({"loss": 1.0})
  print("logged", flush=True)
  sys.stdin.readline()   # the test starts the server
  sys.stdin.readline()   # and saw the run's progress
""")
    from tests.environment import outside_ci
    environ = outside_ci()
    environ.update({'PYTHONPATH': str(ROOT), 'HOME': str(self.home), 'QABOARD_IGNORE_SITE': '1', 'QA_USER': 'alice', 'QABOARD_URL': f"http://127.0.0.1:{port}", 'QA_SYNC_INTERVAL': '0.1'})
    process = subprocess.Popen([sys.executable, 'late.py'], cwd=self.project, env=environ, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    self.addCleanup(process.kill)
    self.assertEqual(process.stdout.readline().strip(), 'logged')
    server = FakeServer(port=port)
    self.addCleanup(server.close)
    process.stdin.write('go\n')
    process.stdin.flush()
    deadline = time.time() + 30
    while not server.progress() and time.time() < deadline:
      time.sleep(0.05)
    _, stderr = process.communicate('done\n', timeout=60)
    self.assertEqual(process.returncode, 0, stderr)
    started, finished = server.outputs()
    self.assertEqual((started['is_running'], finished['is_pending'], finished['metrics']['loss']), (True, False, 1.0))
    # what was logged while the server was away shows before the run ends
    self.assertEqual(server.progress()[0]['metrics'], {'loss': 1.0})
    self.assertIn('finished: http://127.0.0.1', stderr)
    # the code differs from the commit (late.py is new): the patch, not saved while the server was away, is once it answers
    self.assertIn("the patch isn't saved: the server didn't answer", stderr)
    self.assertEqual(finished['data']['local_changes']['patch']['path'], '.qaboard/local-changes.patch')
    self.assertIn('+import qaboard as qb', (Path(finished['output_directory']) / '.qaboard/local-changes.patch').read_text())

  def test_offline(self):
    server = self.server()
    result = self.python(server=server, QA_OFFLINE='1')
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(server.requests, [])
    # like a local `qa run`: in the project's output/, in the batch as named
    from qaboard.conventions import run_dir_in_commit
    run_dir = self.project / run_dir_in_commit('lr-sweep', 'linux' if os.name != 'nt' else 'windows', ['resnet50', {'lr': 0.001}], {}, 'train/coco-mini', Path('.'), {})
    self.assertEqual(json.loads((run_dir / 'metrics.json').read_text())['val/loss'], 0.5)
    self.assertFalse(any(self.storage.iterdir()))

  def test_share_false(self):
    server = self.server()
    result = self.python(server=server, code="import qaboard as qb\nrun = qb.start_run(share=False)\nassert run.url is None and run.server is None\nrun.finish()")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(server.requests, [])


class TestSendLater(ActiveRunTestCase):
  """The server was away for the whole run, or refused it: `qa sync <folder>` sends it later (qaboard/unsent.py)."""
  def qa(self, *args, cwd=None, **env):
    from tests.environment import outside_ci, run_python
    environ = outside_ci()
    environ.update({'PYTHONPATH': str(ROOT), 'HOME': str(self.home), 'XDG_CONFIG_HOME': str(self.home), 'QABOARD_IGNORE_SITE': '1', 'QA_USER': 'alice', **env})
    return run_python([sys.executable, '-m', 'qaboard', *args], cwd=cwd or self.project, env=environ)

  def test_a_run_the_server_never_heard_of_is_sent_later(self):
    result = self.python(server='http://127.0.0.1:9')
    self.assertEqual(result.returncode, 0, result.stderr)
    run_dir = self.shared_dir()
    self.assertIn(f"To send it later: qa sync {run_dir}", result.stderr)
    # its address is known already: the run chose its public id
    address = result.stderr.split('It will be at ', 1)[1].split()[0]
    self.assertIn('filter=id%3A', address)
    record = json.loads((run_dir / '.qaboard/unsent.json').read_text())
    self.assertEqual((record['reason'], record['payload']['is_pending'], record['payload']['metrics']['mAP']), ('the server was away', False, 0.41))
    # the record isn't one of the run's outputs
    self.assertNotIn('.qaboard/unsent.json', json.loads((run_dir / 'manifest.outputs.json').read_text()))

    listed = self.qa('--dryrun', 'sync', str(run_dir))
    self.assertEqual(listed.returncode, 0, listed.stderr)
    self.assertIn('would be sent to http://127.0.0.1:9 (the server was away', listed.stdout)

    server = self.server()
    # from another folder: qa sync doesn't need the project
    sent = self.qa('sync', '--server', server.url, str(self.storage), cwd=self.home)
    self.assertEqual(sent.returncode, 0, sent.stderr + sent.stdout)
    finished, = server.outputs()
    self.assertEqual((finished['is_pending'], finished['metrics']['mAP'], finished['data']['params']['optimizer']), (False, 0.41, 'adamw'))
    self.assertEqual(finished['output_directory'], str(run_dir))
    self.assertEqual(f"id:{finished['public_id']}", parse_qs(urlsplit(address).query)['filter'][0])
    self.assertIn(f"sent: {server.url}/kitefin/detector/commit/{self.commit}", sent.stdout)
    self.assertFalse((run_dir / '.qaboard/unsent.json').exists())
    again = self.qa('sync', '--server', server.url, str(run_dir))
    self.assertEqual(again.returncode, 0, again.stderr)
    self.assertIn('Nothing to send', again.stderr)
    self.assertEqual(len(server.outputs()), 1)

  def test_a_newer_attempt_is_left_alone(self):
    for storage in ('shared', 'upload'):
      with self.subTest(storage=storage):
        if storage == 'upload':
          (self.project / 'qaboard.yaml').write_text("project:\n  name: kitefin/detector\n  url: git@example.com:kitefin/detector.git\n")
          git(self.project, 'commit', '-q', '-am', 'No storage')
        self.assertEqual(self.python(server='http://127.0.0.1:9').returncode, 0)
        folder = self.storage if storage == 'shared' else self.project / 'output'
        record, = folder.rglob('.qaboard/unsent.json')
        server = self.server(newer_attempt=True)
        sent = self.qa('sync', '--server', server.url, str(folder))
        # nothing to fix: not an error
        self.assertEqual(sent.returncode, 0, sent.stderr)
        self.assertIn('left alone: ', sent.stdout)
        self.assertIn('A newer attempt of this run started', sent.stdout)
        self.assertNotIn('sent: ', sent.stdout)
        self.assertEqual(server.files, {})
        self.assertTrue(record.is_file())
        # said once, and remembered: the run stays, listed by --dryrun
        again = self.qa('sync', '--server', server.url, str(folder))
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(again.stdout, '')
        self.assertIn('1 run left alone, like the last time', again.stderr)
        listed = self.qa('--dryrun', 'sync', str(folder))
        self.assertIn('A newer attempt of this run started', listed.stdout)
        # it still asks: once the server has no newer attempt (it was deleted), the run is sent
        server = self.server()
        sent = self.qa('sync', '--server', server.url, str(folder))
        self.assertEqual(sent.returncode, 0, sent.stderr)
        self.assertIn('sent: ', sent.stdout)
        self.assertEqual(server.outputs()[-1]['metrics']['mAP'], 0.41)
        self.assertFalse(record.exists())

  def test_what_tells_if_an_attempt_is_newer(self):
    from qaboard.unsent import _sent_later
    # the server never heard of the run
    self.assertEqual(self.python(server='http://127.0.0.1:9').returncode, 0)
    record = json.loads((self.shared_dir() / '.qaboard/unsent.json').read_text())
    self.assertIsNone(record['server_started_at'])
    self.assertLess(record['started_at'][:19], record['saved_at'][:20])
    self.assertEqual(_sent_later(record), {'started_at': record['started_at'], 'ended_at': record['saved_at']})
    # it knew the run, and didn't hear how it ended: when it started, by the server's clock
    server = self.server(end_errors=[(403, {'error': 'no', 'reason': 'missing_role'})] * 20)
    self.assertEqual(self.python(server=server).returncode, 0)
    record, = [json.loads(path.read_text()) for path in self.storage.rglob('.qaboard/unsent.json')]
    self.assertEqual((record['run_id'], _sent_later(record)['known_started_at']), (42, '2026-12-22T09:00:00.123456Z'))
    # records from before we saved it: only when they ended is sure
    del record['server_started_at'], record['started_at']
    self.assertEqual(_sent_later(record), {'ended_at': record['saved_at']})

  def test_refused_runs_are_sent_once_allowed(self):
    refusing = self.server(output_status=403, output_error={'error': 'You need the developer role to send results to kitefin/detector.', 'reason': 'missing_role'})
    result = self.python(server=refusing)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('To send it later: qa sync', result.stderr)
    # once given the role: to the same server, by default
    still = self.qa('sync', str(self.storage))
    self.assertEqual(still.returncode, 1, still.stdout)
    self.assertIn('You need the developer role', still.stderr)
    self.assertTrue((self.shared_dir() / '.qaboard/unsent.json').is_file())

  def test_a_run_that_reached_the_server_leaves_nothing_to_send(self):
    server = self.server()
    result = self.python(server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertNotIn('qa sync', result.stderr)
    self.assertFalse((self.shared_dir() / '.qaboard/unsent.json').exists())

  def test_offline_runs_meant_for_the_web_app(self):
    # a machine without network: QA_OFFLINE=1, and share=True says the run is for the web app
    code = TRAINING.replace('summary={"val/loss": "min"})', 'summary={"val/loss": "min"}, share=True)')
    server = self.server()
    result = self.python(server=server, code=code, QA_OFFLINE='1')
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(server.requests, [])
    self.assertIn('To send it later: qa sync', result.stderr)
    sent = self.qa('sync', str(self.storage), QABOARD_URL=server.url)
    self.assertEqual(sent.returncode, 0, sent.stderr)
    self.assertEqual(server.outputs()[-1]['metrics']['mAP'], 0.41)

  def test_share_later(self):
    # a cluster without network: the run doesn't try the server, and is kept to send
    code = TRAINING.replace('summary={"val/loss": "min"})', 'summary={"val/loss": "min"}, share="later")')
    server = self.server()
    result = self.python(server=server, code=code)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(server.requests, [])
    self.assertIn('To send it later: qa sync', result.stderr)
    self.assertEqual(json.loads((self.shared_dir() / '.qaboard/unsent.json').read_text())['reason'], 'kept to send later')
    sent = self.qa('sync', str(self.storage))
    self.assertEqual(sent.returncode, 0, sent.stderr)
    self.assertEqual(server.outputs()[-1]['metrics']['mAP'], 0.41)
    wrong = self.python(server=server, code='import qaboard as qb\nqb.start_run(share="sometimes")')
    self.assertIn('is True, False or "later"', wrong.stderr)

  def test_runs_that_send_their_files(self):
    (self.project / 'qaboard.yaml').write_text("project:\n  name: kitefin/detector\n  url: git@example.com:kitefin/detector.git\n")
    git(self.project, 'commit', '-q', '-am', 'No storage')
    commit = git(self.project, 'rev-parse', 'HEAD')
    result = self.python(server='http://127.0.0.1:9')
    self.assertEqual(result.returncode, 0, result.stderr)
    server = self.server()
    # by default, the project's output/ folder
    sent = self.qa('sync', '--server', server.url)
    self.assertEqual(sent.returncode, 0, sent.stderr)
    self.assertIn(f"sent: {server.url}/kitefin/detector/commit/{commit}", sent.stdout)
    started, finished = server.outputs()
    self.assertEqual((started['is_running'], started['storage'], finished['is_pending'], finished['metrics']['mAP']), (True, 'upload', False, 0.41))
    self.assertEqual(started['public_id'], finished['public_id'])
    # the files before the end, all of them but the record
    kinds = [method for method, path, *_ in server.requests if method == 'PUT' or path.rstrip('/') == '/api/v1/output']
    self.assertEqual((kinds[0], kinds[-2], kinds[-1]), ('POST', 'PUT', 'POST'))
    from qaboard.conventions import run_dir_in_commit
    run_dir = self.project / run_dir_in_commit('@alice| lr-sweep', 'linux' if os.name != 'nt' else 'windows', ['resnet50', {'lr': 0.001}], {}, 'train/coco-mini', Path('.'), {})
    local = {file.relative_to(run_dir).as_posix(): file.read_bytes() for file in run_dir.rglob('*') if file.is_file()}
    self.assertEqual(server.files, local)
    for name in ('log.txt', 'series.jsonl', 'metrics.json', 'checkpoints/last.pt', 'model.onnx'):
      self.assertIn(name, server.files)
    self.assertFalse((run_dir / '.qaboard/unsent.json').exists())


class TestLifecycle(ActiveRunTestCase):
  def test_an_exception_fails_the_run(self):
    server = self.server()
    result = self.python(server=server, code="""
import qaboard as qb
with qb.start_run(input="train/coco-mini") as run:
  run.log({"loss": 1.0})
  raise RuntimeError("CUDA out of memory")
""")
    self.assertEqual(result.returncode, 1)
    self.assertIn('CUDA out of memory', result.stderr)
    finished = server.outputs()[-1]
    self.assertEqual((finished['is_pending'], finished['is_failed'], finished['metrics']['is_failed']), (False, True, True))
    self.assertEqual(finished['metrics']['loss'], 1.0)
    run_dir = Path(finished['output_directory'])
    log = (run_dir / 'log.txt').read_text()
    self.assertIn('[ERROR] The run failed.', log)
    self.assertIn('RuntimeError: CUDA out of memory', log)
    self.assertIs(json.loads((run_dir / 'metrics.json').read_text())['is_failed'], True)

  def test_runs_nobody_finished_end_with_the_process(self):
    server = self.server()
    result = self.python(server=server, code="import qaboard as qb\nrun = qb.start_run()\nrun.log({'loss': 1.0})")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual([(o['is_pending'], o.get('is_failed')) for o in server.outputs()], [(True, None), (False, False)])
    server.requests.clear()
    result = self.python(server=server, code="import qaboard as qb\nrun = qb.start_run()\nrun.log({'loss': 1.0})\nraise ValueError('bad batch')")
    self.assertEqual(result.returncode, 1)
    self.assertEqual([(o['is_pending'], o.get('is_failed')) for o in server.outputs()], [(True, None), (False, True)])
    self.assertIn('ValueError: bad batch', (Path(server.outputs()[-1]['output_directory']) / 'log.txt').read_text())

  def test_log_does_not_wait_for_the_files(self):
    # on a slow NFS, the background thread writes series.json and reads the run's files without the lock log() takes
    result = self.python(QA_OFFLINE='1', code="""
import os, threading, time
import qaboard as qb
writing, release = threading.Event(), threading.Event()
real_replace = os.replace
def slow_replace(source, target):
  if os.path.basename(target) == 'series.json' and not writing.is_set():
    writing.set()
    release.wait(60)
  return real_replace(source, target)
os.replace = slow_replace
run = qb.start_run(input="train/coco-mini")
run.log({"loss": 1.0})
assert writing.wait(60), "the background thread didn't write the series"
started = time.time()
for step in range(1, 100):
  run.log({"loss": 1.0 / step})
assert run.metrics["loss"] == 1.0 / 99
waited = time.time() - started
release.set()
run.finish()
assert waited < 5, waited
assert len(run.series("loss")) == 100
""")
    self.assertEqual(result.returncode, 0, result.stderr)

  def test_fail_and_finish_once(self):
    server = self.server()
    result = self.python(server=server, code="""
import qaboard as qb
run = qb.start_run()
assert qb.current_run() is run
run.fail("the loss diverged")
run.finish()
assert qb.current_run() is None
assert run.is_failed and run.state == 'finished' and run.error == 'the loss diverged'
# callbacks that fire while a framework shuts down don't end the program: said once, not logged
assert run.log({"loss": 1.0}) == -1
run.log({"loss": 0.5}); run.log_metrics({"x": 1}); run.log_params({"y": 2})
assert run.log_artifact("late.txt", b"x") is None
assert dict(run.metrics) == {}, run.metrics
""")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(result.stderr.count('the run is finished, not logged'), 1)
    self.assertEqual(len(server.outputs()), 2)
    self.assertIn('the loss diverged', (Path(server.outputs()[-1]['output_directory']) / 'log.txt').read_text())

  def test_doing_a_run_again_is_a_new_attempt_and_resume_continues_it(self):
    server = self.server()
    code = """
import sys
import qaboard as qb
with qb.start_run(input="train/coco-mini", resume=sys.argv[1] == 'resume') as run:
  print("attempt output", sys.argv[1])
  print(run.log({"loss": 1.0}), file=sys.stderr)
  (run.output_dir / f"checkpoint-{sys.argv[1]}.pt").write_bytes(b"weights")
"""
    (self.project / 'again.py').write_text(code)
    directories = []
    for mode in ('first', 'second', 'resume'):
      result = subprocess.run([sys.executable, 'again.py', mode], cwd=self.project, capture_output=True, text=True, timeout=120, env={
        **{k: v for k, v in os.environ.items() if not k.startswith(('QA', 'CI', 'GITHUB_', 'GIT_'))},
        'PYTHONPATH': str(ROOT), 'HOME': str(self.home), 'QABOARD_IGNORE_SITE': '1', 'QA_USER': 'alice', 'QABOARD_URL': server.url,
      })
      self.assertEqual(result.returncode, 0, result.stderr)
      directories.append(Path(server.outputs()[-1]['output_directory']))
    first, second, resumed = directories
    # like `qa run` (qaboard/attempts.py): its own directory, the previous attempt's files removed, its log kept
    self.assertEqual(second.name, f"{first.name}_attempt2")
    self.assertEqual((first / 'latest_attempt.txt').read_text().strip(), '2')
    self.assertFalse((first / 'checkpoint-first.pt').exists())
    self.assertIn('attempt output first', (second / 'log.attempt1.txt').read_text())
    self.assertEqual(server.outputs()[3]['data']['attempt_logs'], [1])
    # resume: the same directory, with its files, and the steps go on
    self.assertEqual(resumed, second)
    self.assertTrue((second / 'checkpoint-second.pt').exists() and (second / 'checkpoint-resume.pt').exists())
    self.assertEqual([json.loads(line)['_step'] for line in (second / 'series.jsonl').read_text().splitlines()], [0, 1])

  def test_a_run_again_in_its_own_folder_drops_the_media_it_logged(self):
    code = "import qaboard as qb, sys\nwith qb.start_run(output_dir='my-run', resume={resume}) as run:\n  run.log_media('{key}', qb.Text('x'), step=0)"
    run_dir = self.project / 'my-run'
    # not a run yet: files another program wrote, in the same format
    (run_dir / 'media/theirs').mkdir(parents=True)
    (run_dir / 'media/theirs/0_0.txt').write_text('x')
    (run_dir / 'media.jsonl').write_text('{"_step": 0, "key": "theirs", "kind": "text", "index": 0, "path": "media/theirs/0_0.txt"}\n')
    for key, resume, expected in (('first', False, ['first', 'theirs']), ('second', True, ['first', 'second', 'theirs']), ('third', False, ['theirs', 'third'])):
      result = self.python(code=code.format(key=key, resume=resume), QA_OFFLINE='1')
      self.assertEqual(result.returncode, 0, result.stderr)
      self.assertEqual(sorted(p.name for p in (run_dir / 'media').iterdir()), expected)

  def test_what_logging_accepts(self):
    result = self.python(QA_OFFLINE='1', code="""
import math
import qaboard as qb
from qaboard import Run

def raises(error, call, *args, **kwargs):
  try:
    call(*args, **kwargs)
  except error as e:
    return str(e)
  raise AssertionError(f"{call.__name__}{args} did not raise {error.__name__}")

run = qb.start_run(input="eval", configs={"lr": 0.1}, output_dir="my-run", capture_output=False)
assert run.configs == ({"lr": 0.1},) and run.params == {"lr": 0.1}
assert run.output_dir.name == "my-run" and run.output_dir.is_absolute()
assert run.log({"loss": 1.0}) == 0 and run.log({"loss": 0.5}) == 1 and run.log({"loss": 0.25}, step=10) == 10
assert run.log({"loss": math.nan}) == 11          # kept in the series, not in the metric
assert dict(run.metrics) == {"loss": 0.25}, run.metrics
assert [p.step for p in run.series("loss")] == [0, 1, 10, 11]
# the call's shape is checked: mistakes show the first time
assert 'mapping' in raises(TypeError, run.log, 1.0)
assert 'integer' in raises(TypeError, run.log, {"loss": 1}, step="first")
assert 'integer' in raises(TypeError, run.log, {"loss": 1}, step=1.7)
raises(ValueError, run.log, {"_step": 1})
raises(ValueError, run.log, {"x" * 201: 1})
# like log_metrics: the run sets them, and the server would refuse everything sent with them
for name in ("is_failed", "compute_time"):
  assert "the run's own" in raises(ValueError, run.log, {name: 1})
# values are not: hours into a training, a text or a missing value is skipped, the rest is logged
assert run.log({"loss": "high", "lr": None, "ok": 2.0}, step=12.0) == 12
assert [p.step for p in run.series("ok")] == [12] and run.series("lr") == [] and len(run.series("loss")) == 4
assert 'run.fail()' in raises(ValueError, run.log_metrics, {"is_failed": True})
raises(TypeError, run.log_metrics, {"x": [1, 2]})
raises(ValueError, run.log_artifact, "../outside.txt", b"x")
# why it misses its targets: said with a reason, each once. A number is a metric like others
for reason in (True, "", " ", None, 3, ["blurry", 1]):
  assert "takes the reason" in raises(TypeError, run.missed, reason)
raises(ValueError, run.log_artifact, "report.txt", "not-a-file")
run.log_metrics({"mAP": 0.41, "verdict": "good", "nan": math.nan, "loss": 0.2})
run.log_params({"model": {"depth": 50}})
run.log_params({"model": {"width": 2}, "lr": 0.2})
run.log_metrics({"long": "x" * 600})
assert dict(run.metrics) == {"loss": 0.2, "ok": 2.0, "mAP": 0.41, "verdict": "good", "nan": None, "long": "x" * 500}, run.metrics
assert run.params == {"lr": 0.2, "model": {"depth": 50, "width": 2}}, run.params
# with the rules of what run() returns: badges stay whole, params are the run's
badge = {"text": "unstable", "icon": "warning-sign"}
run.log_metrics({"status": badge, "latency": {"p99": {"value": 12, "suffix": " ms"}}, "params": {"lr": 0.3}})
assert (run.metrics["status"], run.metrics["latency/p99"], run.params["lr"]) == (badge, 12, 0.3), run.metrics
run.log_params({"lr": 0.2})
# links: the same text replaces the link, they show as the run's badges
run.log_link("Model card", "https://hub/v1")
run.log_link("Dataset", "https://data/coco", icon="database")
run.log_link("Model card", "https://hub/v2")
assert run.params["badges"] == [{"text": "Dataset", "href": "https://data/coco", "icon": "database"}, {"text": "Model card", "href": "https://hub/v2"}], run.params
raises(TypeError, run.log_link, "Model card", None)
run.log_params({"badges": []})
# saving the same name again replaces the file: it is the run's own
run.log_artifact("checkpoints/last.pt", b"1")
assert run.log_artifact("checkpoints/last.pt", b"22").read_bytes() == b"22"
# a file alone keeps its name
(run.output_dir.parent / "report.html").write_text("<p>ok</p>")
assert run.log_artifact(run.output_dir.parent / "report.html") == run.output_dir / "report.html"
# the same Run as qaboard.runs(url) gives
picture = run.run
assert type(picture) is Run and picture.state == 'running' and picture.input == 'eval' and picture.metrics == run.metrics
assert picture.params == run.params and picture.data["params"] == {"model": {"depth": 50, "width": 2}, "lr": 0.2, "badges": []}
run.finish()
assert run.run.state == 'finished' and run.run.metrics['is_failed'] is False
assert [p.value for p in run.run.series("loss")][:3] == [1.0, 0.5, 0.25]
assert not (run.output_dir / 'log.txt').exists()
raises(TypeError, qb.start_run, configs=[1])
raises(ValueError, qb.start_run, input="../other")
raises(ValueError, qb.start_run, summary="median")
raises(ValueError, qb.start_run, project="another/project")
""")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(result.stderr.count('not logging loss'), 1)

  def test_what_integrations_use(self):
    # the W&B and MLflow shims (qaboard/integrations/): not in the user docs
    result = self.python(code="""
import qaboard as qb
run = qb.start_run(input="a", share=False, summary={"loss": "min"})
assert run.last_step == -1
for step, loss in ((1, 3), (4, 1), (7, 2)):
  run.log({"loss": loss, "val/acc": loss}, step=step)
assert run.last_step == 7
run.set_summary("loss", "max")
run.set_summary("val/*", "mean")
assert dict(run.metrics) == {"loss": 3, "val/acc": 2}, run.metrics
try:
  run.set_summary("loss", "median")
except ValueError as e:
  assert "expected one of last, min" in str(e), e
else:
  raise AssertionError("unknown summaries are refused")
run.finish()
run = qb.start_run(input="a", share=False, resume=True)
assert run.last_step == 7
run.finish()
""")
    self.assertEqual(result.returncode, 0, result.stderr)

  def test_summaries_by_pattern(self):
    result = self.python(QA_OFFLINE='1', code="""
import qaboard as qb
run = qb.start_run(summary={"val/*": "min", "system/*": "none", "val/top1": "max"})
for value in (3.0, 1.0, 2.0):
  run.log({"val/loss": value, "val/top1": value, "system/gpu": value, "train/loss": value})
assert dict(run.metrics) == {"val/loss": 1.0, "val/top1": 3.0, "train/loss": 2.0}, run.metrics
run.finish()
""")
    self.assertEqual(result.returncode, 0, result.stderr)

  def test_series_by_another_series(self):
    result = self.python(QA_OFFLINE='1', code="""
import json
import qaboard as qb
def raises(error, f, *args, **kwargs):
  try:
    f(*args, **kwargs)
  except error:
    return
  raise AssertionError(f"{f} didn't raise {error}")
raises(ValueError, qb.start_run, x="step")
raises(TypeError, qb.start_run, x={"val/*": 1})
run = qb.start_run(x={"val/*": "epoch"})
for epoch in (1, 2):
  run.log({"train/loss": 1 / epoch, "samples": 64 * epoch})
  run.log({"val/loss": 2 / epoch, "epoch": epoch})
run.set_axis("train/*", "samples")
run.log({"train/loss": 0.1, "samples": 192})
raises(ValueError, run.set_axis, "train/*", "_step")
run.finish()
series = json.loads((run.output_dir / "series.json").read_text())["series"]
assert (series["val/loss"]["axis"], series["val/loss"]["x"]) == ("epoch", [1, 2]), series["val/loss"]
assert (series["train/loss"]["axis"], series["train/loss"]["x"]) == ("samples", [None, None, 192]), series["train/loss"]
assert "axis" not in series["epoch"]
""")
    self.assertEqual(result.returncode, 0, result.stderr)

  def test_a_thread_that_logs_while_the_run_finishes(self):
    # it checked that the run goes on just before another thread finished it
    code = """
from unittest import mock
import qaboard as qb
run = qb.start_run(input='a', share=False)
run.log({'loss': 1})
with mock.patch.object(type(run), '_can_log', return_value=True):
  run.finish()
  print(run.log({'loss': 2}))
print(len((run.output_dir / 'series.jsonl').read_text().splitlines()), run._series._file)
"""
    result = self.python(code=code)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(result.stdout.split(), ['-1', '1', 'None'])

  def test_starting_a_run_again_while_it_goes_on_ends_the_first(self):
    # a notebook's cell run twice
    server = self.server()
    result = self.python(server=server, code="""
import sys
import qaboard as qb
first = qb.start_run(input="notebook")
first.log({"loss": 1.0})
print("from the first")
second = qb.start_run(input="notebook")
assert first.state == 'finished' and qb.current_run() is second
second.log({"loss": 0.1})
print("from the second")
other = qb.start_run(input="another")   # another run: both go on
assert second.state == 'running'
other.finish()
second.finish()
assert sys.stdout is sys.__stdout__ and sys.stderr is sys.__stderr__
""")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('was not finished: finishing it', result.stderr)
    last = [o for o in server.outputs() if o['input_path'] == 'notebook'][-1]
    # the server ends on the second run: its folder, its metrics
    self.assertTrue(last['output_directory'].endswith('_attempt2'), last['output_directory'])
    self.assertEqual((last['is_pending'], last['metrics']['loss']), (False, 0.1))
    log = (Path(last['output_directory']) / 'log.txt').read_text()
    self.assertIn('from the second', log)
    self.assertNotIn('from the first', log)

  def test_overlapping_runs_give_the_streams_back(self):
    result = self.python(QA_OFFLINE='1', code="""
import sys
import qaboard as qb
a = qb.start_run(input="a")
b = qb.start_run(input="b")
a.finish()
print("only for b")
b.finish()
assert sys.stdout is sys.__stdout__ and sys.stderr is sys.__stderr__, sys.stdout
assert "only for b" in (b.output_dir / "log.txt").read_text()
assert "only for b" not in (a.output_dir / "log.txt").read_text()
""")
    self.assertEqual(result.returncode, 0, result.stderr)

  def test_resume_keeps_what_was_logged_even_after_a_kill(self):
    code = """
import os, signal, sys, time
import qaboard as qb
import qaboard.active_run
qaboard.active_run.FLUSH_INTERVAL = 0.1
run = qb.start_run(input="train/coco-mini", resume=True)
if sys.argv[1] == 'first':
  run.log({"loss": 1.0})
  run.log_metrics({"best_epoch": 3})
  run.log_params({"device": "cuda:0"})
  time.sleep(1)
  os.kill(os.getpid(), signal.SIGKILL)   # nothing is saved on the way out
assert run.log({"loss": 0.5}) == 1
assert dict(run.metrics) == {"loss": 0.5, "best_epoch": 3}, run.metrics
assert run.params == {"device": "cuda:0"}, run.params
before = run._previous_time
assert before > 0, before   # how long it ran before counts
run.finish()
assert run.run.metrics["compute_time"] >= before
"""
    (self.project / 'resume.py').write_text(code)
    first = self.python(code="import sys; sys.argv = ['resume.py', 'first']; exec(open('resume.py').read())", QA_OFFLINE='1')
    self.assertNotEqual(first.returncode, 0)
    second = self.python(code="import sys; sys.argv = ['resume.py', 'second']; exec(open('resume.py').read())", QA_OFFLINE='1')
    self.assertEqual(second.returncode, 0, second.stderr)

  def test_a_killed_job_fails_its_run(self):
    # schedulers end jobs with SIGTERM: without a `with` block too, the run doesn't stay "running"
    server = self.server()
    (self.project / 'killed.py').write_text("""
import sys, time
import qaboard as qb
run = qb.start_run(input="train/coco-mini")
run.log({"loss": 1.0})
print("started", flush=True)
time.sleep(60)
""")
    from tests.environment import outside_ci
    environ = outside_ci()
    environ.update({'PYTHONPATH': str(ROOT), 'HOME': str(self.home), 'QABOARD_IGNORE_SITE': '1', 'QA_USER': 'alice', 'QABOARD_URL': server.url})
    process = subprocess.Popen([sys.executable, 'killed.py'], cwd=self.project, env=environ, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    self.addCleanup(process.kill)
    self.assertEqual(process.stdout.readline().strip(), 'started')
    process.terminate()
    process.communicate(timeout=60)
    self.assertNotEqual(process.returncode, 0)
    self.assertEqual([(o['is_pending'], o.get('is_failed')) for o in server.outputs()], [(True, None), (False, True)])
    # and why, for its card
    self.assertRegex(server.outputs()[-1]['data']['stopped'], r'^stopped by SIGTERM after \d+ s')

  def test_a_program_that_handles_sigterm_keeps_its_handler(self):
    # e.g. to save a checkpoint before the scheduler's SIGKILL: with and without a `with` block, it decides how the run ends
    from tests.environment import outside_ci
    for end, failed in (('sys.exit(1)', True), ('sys.exit(0)', False)):
      for start in ('run = qb.start_run(input="a")\nif True:', 'with qb.start_run(input="a") as run:'):
        with self.subTest(end=end, start=start):
          server = self.server()
          (self.project / 'handles.py').write_text(f"""
import os, signal, sys, time
import qaboard as qb
def save_checkpoint(signo, frame):
  # not print(): it fails when the signal comes while print("started") is still writing
  os.write(1, b"checkpoint\\n")
  {end}
signal.signal(signal.SIGTERM, save_checkpoint)
{start}
  print("started", flush=True)
  time.sleep(60)
""")
          environ = outside_ci()
          environ.update({'PYTHONPATH': str(ROOT), 'HOME': str(self.home), 'QABOARD_IGNORE_SITE': '1', 'QA_USER': 'alice', 'QABOARD_URL': server.url})
          process = subprocess.Popen([sys.executable, 'handles.py'], cwd=self.project, env=environ, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
          self.addCleanup(process.kill)
          self.assertEqual(process.stdout.readline().strip(), 'started')
          process.terminate()
          out, _ = process.communicate(timeout=60)
          self.assertIn('checkpoint', out)
          last = server.outputs()[-1]
          self.assertEqual((last['is_pending'], bool(last.get('is_failed') or last['metrics'].get('is_failed')), 'stopped' in last['data']), (False, failed, failed))

  def test_a_script_that_exits_with_an_error_fails_its_run(self):
    # Python tells its atexit hooks nothing about the exit code (qaboard/process_exit.py)
    caught = "try:\n  sys.exit(1)\nexcept SystemExit:\n  pass"
    without_monitoring = "del sys.monitoring"  # like Python 3.11
    cases = [
      ('exit-1', '', 'sys.exit(1)', True),
      ('exit-message', '', 'sys.exit("the loss diverged")', True),
      ('exit-0', '', 'sys.exit(0)', False),
      ('exit', '', 'sys.exit()', False),
      ('exception', '', '1/0', True),
    ]
    if hasattr(sys, 'monitoring'):
      cases += [
        *((f'old-{name}', without_monitoring, end, failed) for name, _, end, failed in cases),
        ('raise', '', 'raise SystemExit(2)', True),
        ('caught', '', caught, False),
        ('caught-then-exit-0', '', f'{caught}\nraise SystemExit(0)', False),
      ]
    for name, before, end, failed in cases:
      with self.subTest(name):
        result = self.python(QA_OFFLINE='1', code=f"import sys\n{before}\nimport qaboard as qb\nrun = qb.start_run(output_dir={name!r})\n{end}")
        self.assertEqual(result.returncode != 0, failed, result.stderr)
        self.assertEqual(json.loads((self.project / name / 'metrics.json').read_text())['is_failed'], failed, result.stderr)
        self.assertIn('failed' if failed else 'finished', result.stderr)

  @unittest.skipUnless(hasattr(os, 'fork'), 'needs fork')
  def test_forked_workers_dont_log(self):
    result = self.python(QA_OFFLINE='1', code="""
import os
import qaboard as qb
run = qb.start_run(input="train/coco-mini", capture_output=False)
run.log({"loss": 1.0})
pid = os.fork()
if pid == 0:
  assert run.log({"loss": 0.0}) == -1
  os._exit(0)
assert os.waitpid(pid, 0)[1] == 0
assert [p.value for p in run.series("loss")] == [1.0]
run.finish()
""")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('in another process than the run', result.stderr)

  def test_long_lived_processes_use_the_commit_of_now(self):
    # a notebook that commits between two runs
    server = self.server()
    result = self.python(server=server, code="""
import subprocess
import qaboard as qb
qb.start_run(input="a").finish()
open("notes.txt", "w").write("more")
subprocess.run(["git", "add", "notes.txt"], check=True)
subprocess.run(["git", "-c", "user.email=a@example.com", "-c", "user.name=a", "commit", "-q", "-m", "Notes"], check=True)
run = qb.start_run(input="b")
print(run.commit)
run.finish()
""")
    self.assertEqual(result.returncode, 0, result.stderr)
    head = git(self.project, 'rev-parse', 'HEAD')
    self.assertNotEqual(head, self.commit)
    last = server.outputs()[-1]
    self.assertEqual((last['commit_sha'], last['commit_message'].strip()), (head, 'Notes'))
    self.assertIs(last['data']['dirty'], False)
    self.assertIn(f"/{head[:2]}/{head[2:16]}/", last['output_directory'])


class TestRunsThatSendTheirFiles(ActiveRunTestCase):
  """Without a storage shared with the server: the run is saved in the project's output/ folder, and sent from there."""
  def setUp(self):
    super().setUp()
    self.set_storage(None)

  def set_storage(self, storage):
    (self.project / 'qaboard.yaml').write_text("project:\n  name: kitefin/detector\n  url: git@example.com:kitefin/detector.git\n" + (f"storage: {storage}\n" if storage else ''))
    git(self.project, 'commit', '-q', '-am', 'Storage')
    self.commit = git(self.project, 'rev-parse', 'HEAD')

  def local_dir(self, batch='@alice| lr-sweep'):
    from qaboard.conventions import run_dir_in_commit
    return self.project / run_dir_in_commit(batch, 'linux' if os.name != 'nt' else 'windows', ['resnet50', {'lr': 0.001}], {}, 'train/coco-mini', Path('.'), {})

  def test_a_training_sends_its_files(self):
    server = self.server()
    result = self.python(server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn(f"run files: {self.local_dir()}", result.stderr)
    self.assertIn(f"finished: {server.url}/kitefin/detector/commit/", result.stderr)
    started, *_, finished = server.outputs()
    for body in (started, finished):
      self.assertEqual(body['storage'], 'upload')
      # this computer's folders mean nothing to the server
      self.assertNotIn('output_directory', body)
      self.assertNotIn('artifacts_commit', body)
    self.assertEqual((started['is_pending'], finished['is_pending'], finished['metrics']['mAP']), (True, False, 0.41))
    # what the run's folder has, as it is
    local = {file.relative_to(self.local_dir()).as_posix(): file.read_bytes() for file in self.local_dir().rglob('*') if file.is_file()}
    self.assertEqual(server.files, local)
    for name in ('log.txt', 'series.json', 'series.jsonl', 'run.json', 'metrics.json', 'manifest.outputs.json', 'checkpoints/last.pt', 'model.onnx'):
      self.assertIn(name, server.files)
    self.assertIn(b'training done', server.files['log.txt'])
    # the files are there before the run shows as finished
    kinds = [method for method, path, *_ in server.requests if method == 'PUT' or path.rstrip('/') == '/api/v1/output']
    self.assertEqual((kinds[0], kinds[-1], kinds[-2]), ('POST', 'POST', 'PUT'))

  def test_servers_that_hide_integer_ids(self):
    """api.hide_integer_ids (backend/integer_ids.py): the run's id is its public id, its files are sent the same"""
    server = self.server(hide_integer_ids=True)
    result = self.python(server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertNotIn('client_outdated', result.stderr)
    self.assertIn('training done', server.files['log.txt'].decode())
    files = [path for method, path, *_ in server.requests if method == 'PUT' and '/files/' in path]
    # the run took the public id `qa` chose (client ids): its files are sent under it
    self.assertTrue(server.run_public_id)
    self.assertTrue(files and all(path.startswith(f'/api/v1/output/{server.run_public_id}/files/') for path in files), files)

  def test_storage_upload_in_the_settings_or_the_environment(self):
    server = self.server()
    self.set_storage('upload')
    self.assertEqual(self.python(server=server).returncode, 0)
    self.assertEqual(server.outputs()[-1]['storage'], 'upload')
    self.set_storage(self.storage)
    result = self.python(server=server, QA_STORAGE='upload')
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(server.outputs()[-1]['storage'], 'upload')
    self.assertEqual(list(self.storage.iterdir()), [])
    # and the other way round
    result = self.python(server=server, QA_STORAGE=str(self.storage))
    self.assertNotIn('storage', server.outputs()[-1])
    self.assertTrue(server.outputs()[-1]['output_directory'].startswith(str(self.storage)))

  def test_the_log_is_sent_while_the_run_goes_on(self):
    server = self.server()
    code = """
import time
import qaboard as qb
with qb.start_run(input="slow") as run:
  print("first step", flush=True)
  (run.output_dir / "result.bin").write_bytes(b"result")
  time.sleep(1.5)
"""
    process = threading.Thread(target=lambda: setattr(self, 'result', self.python(server=server, code=code, QA_SYNC_INTERVAL='0.1')))
    process.start()
    seen = None
    for _ in range(300):
      if b'first step' in server.files.get('log.txt', b''):
        seen = dict(server.files)
        break
      time.sleep(0.02)
    process.join()
    self.assertEqual(self.result.returncode, 0, self.result.stderr)
    self.assertIsNotNone(seen, "the log was not sent before the run ended")
    self.assertNotIn('result.bin', seen)
    self.assertEqual(server.files['result.bin'], b'result')

  def test_a_server_that_doesnt_accept_files(self):
    server = self.server(uploads=False)
    result = self.python(server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("the server refused the run", result.stderr)
    self.assertIn("doesn't accept uploaded files", result.stderr)
    # and what to do about it (UPLOAD_FIX)
    self.assertIn("QABOARD_UPLOAD_ROOT", result.stderr)
    self.assertEqual(server.files, {})
    self.assertTrue((self.local_dir() / 'model.onnx').exists())

  def test_files_the_server_doesnt_take_are_said(self):
    too_large = (413, {'error': 'model.onnx is larger than what this server accepts (1 MB).', 'reason': 'too_large'})
    server = self.server(file_errors={'model.onnx': [too_large]})
    result = self.python(server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("the server doesn't have all the run's files", result.stderr)
    self.assertIn("model.onnx is larger than what this server accepts (1 MB).", result.stderr)
    self.assertNotIn('model.onnx', server.files)
    self.assertFalse(server.outputs()[-1]['is_pending'])
    # the run's page can say so
    self.assertEqual(server.outputs()[-1]['data']['files_missing'], 1)

  def test_a_nearly_full_quota_is_said_once_after_the_files(self):
    two_runs = "import qaboard as qb\nfor name in ('a', 'b'):\n  with qb.start_run(name, share=True) as run:\n    (run.output_dir / 'x.bin').write_bytes(b'x')\n    run.log({'loss': 1})\n"
    server = self.server(storage_quota=NEARLY_FULL)
    result = self.python(code=two_runs, server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(result.stderr.count(f"qaboard: WARNING: {NEARLY_FULL['message']}\n"), 1, result.stderr)
    self.assertLess(result.stderr.index('qaboard: finished:'), result.stderr.index(NEARLY_FULL['message']))
    self.assertEqual(result.stdout, '')
    # in a batch's runs, `qa batch` says it
    result = self.python(code=two_runs, server=self.server(storage_quota=NEARLY_FULL), QA_BATCH='true')
    self.assertNotIn(NEARLY_FULL['message'], result.stderr)
    # nothing nearly full, or a server that doesn't say it
    result = self.python(code=two_runs, server=self.server())
    self.assertNotIn('storage and uses', result.stderr)

  def test_an_answer_without_words_about_the_quota_says_nothing(self):
    from qaboard.storage_quota import quota_in
    self.assertEqual(quota_in({'storage_quota': NEARLY_FULL}), NEARLY_FULL)
    for answer in (None, [], {}, {'storage_quota': None}, {'storage_quota': 'full'}, {'storage_quota': {'left': 3}}, {'storage_quota': {'message': ''}}):
      self.assertIsNone(quota_in(answer), answer)

  def test_a_resumed_run_keeps_what_it_sent(self):
    server = self.server()
    code = "import qaboard as qb\nwith qb.start_run(input='a', resume={resume}) as run:\n  (run.output_dir / '{name}').write_text('x')"
    self.assertEqual(self.python(server=server, code=code.format(resume=False, name='first.txt')).returncode, 0)
    self.assertNotIn('keep_previous', server.outputs()[0])
    result = self.python(server=server, code=code.format(resume=True, name='second.txt'))
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertTrue(server.outputs()[-1]['keep_previous'])
    self.assertIn('first.txt', server.files)
    self.assertIn('second.txt', server.files)
    # started again: the server forgets the previous files, and so does this computer
    self.assertEqual(self.python(server=server, code=code.format(resume=False, name='third.txt')).returncode, 0)
    self.assertNotIn('first.txt', server.files)
    self.assertIn('third.txt', server.files)

  def test_runs_nobody_finished_send_their_files_at_exit(self):
    # they end in an atexit hook, when thread pools take no new work
    server = self.server()
    for ending, failed in (("", False), ("raise ValueError('bad batch')", True)):
      code = f"import qaboard as qb\nrun = qb.start_run(input='a')\nrun.log_artifact('model.onnx', b'model')\n{ending}"
      result = self.python(server=server, code=code)
      self.assertEqual(result.returncode, 1 if failed else 0, result.stderr)
      self.assertNotIn("doesn't have all the run's files", result.stderr)
      self.assertEqual(server.outputs()[-1]['is_failed'], failed)
      self.assertEqual(server.files.get('model.onnx'), b'model')
      for name in ('run.json', 'metrics.json', 'manifest.outputs.json'):
        self.assertIn(name, server.files)

  def test_not_shared_nothing_is_sent(self):
    server = self.server()
    for options in ({'QA_OFFLINE': '1'}, {}):
      code = f"import qaboard as qb\nqb.start_run(input='a'{'' if options else ', share=False'}).finish()"
      result = self.python(server=server, code=code, **options)
      self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(server.requests, [])


class TestNames(ActiveRunTestCase):
  def start(self, server, arguments, **env):
    result = self.python(server=server, code=f"import qaboard as qb\nrun = qb.start_run(input='a', {arguments})\nprint(run.batch)\nrun.finish()", **env)
    return result, (server.outputs()[-1] if server.outputs() else None)

  def test_batch_and_label_name_the_same_thing(self):
    server = self.server()
    for arguments in ("batch='nightly'", "label='nightly'", "label='nightly', batch='nightly'"):
      result, body = self.start(server, arguments)
      self.assertEqual(result.returncode, 0, result.stderr)
      self.assertEqual((body['batch_label'], body['raw_batch_label'], result.stdout.strip()), ('@alice| nightly', 'nightly', '@alice| nightly'))
      self.assertNotIn('batch', body)

  def test_with_both_the_batch_names_the_tests_on_the_runs_card(self):
    server = self.server()
    result, body = self.start(server, "label='nightly', batch='unit-tests'")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual((body['batch_label'], body['batch']), ('@alice| nightly', 'unit-tests'))
    # like `qa --label nightly batch unit-tests` vs `qa --label nightly batch benchmarks`: the same run, in the same folder
    _, other = self.start(server, "label='nightly', batch='benchmarks'")
    self.assertEqual(attempts_split(other['output_directory']), attempts_split(body['output_directory']))

  def test_names_are_texts(self):
    for arguments in ("batch=''", "label=3"):
      result, _ = self.start(self.server(), arguments)
      self.assertEqual(result.returncode, 1)
      self.assertIn('is a name', result.stderr)


class TestInsideQaRun(ActiveRunTestCase):
  def test_start_run_doesnt_replace_the_run_qa_run_is_doing(self):
    server = self.server()
    code = """
import os, sys
import qaboard as qb
from qaboard.active_run import RUN_DIR_VARIABLE
with qb.start_run(input="a", capture_output=False) as outer:
  (outer.output_dir / "kept.txt").write_text("kept")
  os.environ[RUN_DIR_VARIABLE] = str(outer.output_dir)   # what `qa run` does
  try:
    qb.start_run(input="a")
  except ValueError as e:
    print(e)
  assert (outer.output_dir / "kept.txt").exists()
  # another input is another run
  qb.start_run(input="b", capture_output=False).finish()
"""
    result = self.python(server=server, code=code)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("would replace the run that `qa run` is doing now", result.stdout)
    self.assertIn("give start_run() another input=", result.stdout)


def attempts_split(directory):
  from qaboard import attempts
  return attempts.split(Path(directory))[0]


class TestWithoutAProject(ActiveRunTestCase):
  """Notebooks and scripts outside a project: no qaboard.yaml, maybe no git."""
  def setUp(self):
    super().setUp()
    self.notebooks = Path(self.tmp.name).resolve() / 'notebooks'
    self.notebooks.mkdir()

  def test_needs_the_project(self):
    result = self.python(cwd=self.notebooks, code="import qaboard as qb\nqb.start_run()")
    self.assertEqual(result.returncode, 1)
    self.assertIn("pass project='group/repo'", result.stderr)

  def test_without_storage_runs_send_their_files(self):
    server = self.server()
    code = "import qaboard as qb\nwith qb.start_run(project='kitefin/detector', input='explore') as run:\n  run.log({'loss': 1.0})\nprint(run.output_dir)"
    result = self.python(cwd=self.notebooks, server=server, code=code)
    self.assertEqual(result.returncode, 0, result.stderr)
    # saved here like a run that isn't shared, and sent from here
    self.assertTrue(Path(result.stdout.strip()).is_relative_to(self.notebooks / 'output'))
    started, finished = server.outputs()
    self.assertEqual((started['storage'], started['project'], started['commit_sha']), ('upload', 'kitefin/detector', '<local:alice>'))
    self.assertNotIn('output_directory', finished)
    self.assertIn('series.jsonl', server.files)
    # no server: they stay here
    result = self.python(cwd=self.notebooks, code=code)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertNotIn('results:', result.stderr)

  def test_says_once_what_it_chose(self):
    server = self.server()
    code = "import qaboard as qb\nqb.start_run(input='a').finish()\nqb.start_run(input='b').finish()"
    result = self.python(cwd=self.notebooks, server=server, code=code, QA_PROJECT='kitefin/planner', QA_STORAGE=str(self.storage))
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(result.stderr.count('what QA-Board chose for you'), 1, result.stderr)
    for said in ("project 'kitefin/planner', from $QA_PROJECT", "the run has no commit. It joins your other runs from this machine (<local:alice>)", "Pass commit= to attach it", "your own batch, '@alice| default'", "without a qaboard.yaml"):
      self.assertIn(said, result.stderr)
    # another project, e.g. in a notebook: said again, once, not for each run or batch
    code = """
import qaboard as qb
for project in ('kitefin/detector', 'kitefin/planner', 'kitefin/detector'):
  for batch in ('a', 'b'):
    qb.start_run(project=project, batch=batch).finish()
"""
    result = self.python(cwd=self.notebooks, server=server, code=code)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(result.stderr.count('what QA-Board chose for you'), 2, result.stderr)
    # no server: it says why the run isn't in the web app
    result = self.python(cwd=self.notebooks, code="import qaboard as qb\nqb.start_run(project='kitefin/detector').finish()")
    self.assertIn("no QA-Board server is set", result.stderr)
    self.assertNotIn("from $", result.stderr)
    # chosen on purpose: nothing to say
    for env, code in (({'QA_QUIET': '1'}, "qb.start_run(project='kitefin/detector').finish()"), ({}, "qb.start_run(project='kitefin/detector', share=False).finish()")):
      result = self.python(cwd=self.notebooks, code=f"import qaboard as qb\n{code}", **env)
      self.assertEqual(result.returncode, 0, result.stderr)
      self.assertNotIn('no QA-Board server is set', result.stderr)

  def test_sends_the_repository_default_branch(self):
    # the reference branch of projects without a qaboard.yaml: the clone's origin/HEAD
    git(self.notebooks, 'init', '-q', '.')
    git(self.notebooks, 'commit', '-q', '--allow-empty', '-m', 'Start')
    git(self.notebooks, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    git(self.notebooks, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main')
    server = self.server()
    result = self.python(cwd=self.notebooks, server=server, code="import qaboard as qb\nqb.start_run(project='kitefin/planner').finish()")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual({body.get('project_default_branch') for body in server.outputs()}, {'main'})
    # with a qaboard.yaml too: the reference branch when it doesn't set project.reference_branch. The CI says it first
    result = self.python(server=server, code="import qaboard as qb\nqb.start_run().finish()", CI_DEFAULT_BRANCH='trunk')
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(server.outputs()[-1]['project_default_branch'], 'trunk')

  def test_in_the_ci_the_project_is_the_repository(self):
    server = self.server()
    code = "import qaboard as qb\nqb.start_run(input='tests').finish()"
    for variable in ('GITHUB_REPOSITORY', 'CI_PROJECT_PATH', 'QA_PROJECT'):
      result = self.python(cwd=self.notebooks, server=server, code=code, **{variable: 'kitefin/planner'})
      self.assertEqual(result.returncode, 0, result.stderr)
      self.assertEqual(server.outputs()[-1]['project'], 'kitefin/planner')

  def test_with_storage_runs_are_shared_under_a_placeholder_commit(self):
    server = self.server()
    code = "import qaboard as qb\nwith qb.start_run(project='kitefin/detector', input='explore') as run:\n  run.log({'loss': 1.0})"
    result = self.python(cwd=self.notebooks, server=server, code=code, QA_STORAGE=str(self.storage))
    self.assertEqual(result.returncode, 0, result.stderr)
    body = server.outputs()[-1]
    self.assertEqual((body['project'], body['commit_sha'], body['batch_label']), ('kitefin/detector', '<local:alice>', '@alice| default'))
    self.assertTrue(body['commit_authored_datetime'])
    # the project keeps the configuration its qaboard.yaml gave it: we don't send an empty one
    self.assertNotIn('qaboard_config', body)
    self.assertTrue(body['output_directory'].startswith(f"{self.storage}/kitefin/detector/local/alice/output/"), body['output_directory'])

  def test_attached_to_a_commit(self):
    server = self.server()
    code = f"import qaboard as qb\nqb.start_run(project='kitefin/detector', commit='{'b' * 40}').finish()"
    result = self.python(cwd=self.notebooks, server=server, code=code, QA_STORAGE=str(self.storage))
    self.assertEqual(result.returncode, 0, result.stderr)
    body = server.outputs()[-1]
    self.assertEqual(body['commit_sha'], 'b' * 40)
    self.assertIn(f"/kitefin/detector/bb/{'b' * 14}/output/", body['output_directory'])
    result = self.python(cwd=self.notebooks, code="import qaboard as qb\nqb.start_run(project='kitefin/detector', commit='main')")
    self.assertIn("give the commit's full id", result.stderr)


PLAN_AND_START = """
import json, sys
from qaboard.active_run import plan_run, start_run
kwargs = json.loads(sys.argv[1])
plan = plan_run(**kwargs)
run = start_run(**kwargs)
run.finish()
print(json.dumps({
  'plan': [plan.project, plan.commit, plan.batch, plan.input, list(plan.configurations), plan.platform, plan.share, str(plan.output_dir), plan.new_attempt, plan.uploads_files],
  'run': [run.project, run.commit, run.batch, run.input, list(run.configs), run.platform, run.share, str(run.output_dir), run._uploads_files],
}))
"""


class TestPlan(ActiveRunTestCase):
  """plan_run() says which run start_run() starts, and where: `qa upload --dryrun` prints it"""
  def plan_and_start(self, cwd=None, server=None, **kwargs):
    code = PLAN_AND_START.replace('sys.argv[1]', repr(json.dumps(kwargs)))
    result = self.python(code=code, cwd=cwd, server=server, **self.env)
    self.assertEqual(result.returncode, 0, result.stderr)
    return json.loads(result.stdout.strip().splitlines()[-1])

  def assertAgree(self, answer):
    plan, run = answer['plan'], answer['run']
    *same, output_dir, new_attempt, uploads_files = plan
    self.assertEqual(same, run[:7])
    self.assertEqual(uploads_files, run[8])
    from qaboard import attempts
    if new_attempt:
      # the plan has the latest attempt's folder: the run reserved the next one
      self.assertEqual(attempts.split(Path(output_dir))[0], attempts.split(Path(run[7]))[0])
    else:
      self.assertEqual(output_dir, run[7])

  def test_a_shared_run_in_the_storage(self):
    server = self.server()
    self.env = {}
    arguments = dict(input='train/coco-mini', configs=['resnet50', {'lr': 0.001}], batch='lr-sweep')
    self.assertAgree(self.plan_and_start(server=server, **arguments))
    # done again: a new attempt
    answer = self.plan_and_start(server=server, **arguments)
    self.assertTrue(answer['plan'][8])
    self.assertAgree(answer)
    self.assertNotEqual(answer['plan'][7], answer['run'][7])

  def test_a_local_run(self):
    self.env = {}
    answer = self.plan_and_start(input='explore', label='nightly', batch='unit-tests', share=False)
    self.assertAgree(answer)
    self.assertEqual(answer['plan'][2], 'nightly')

  def test_runs_that_send_their_files(self):
    server = self.server()
    notebooks = Path(self.tmp.name).resolve() / 'notebooks'
    notebooks.mkdir()
    self.env = {'GITHUB_ACTIONS': 'true', 'CI': 'true', 'GITHUB_SHA': 'c' * 40}
    answer = self.plan_and_start(cwd=notebooks, server=server, project='kitefin/planner', input='tests', platform='arm')
    self.assertAgree(answer)
    self.assertEqual(answer['plan'][:3], ['kitefin/planner', 'c' * 40, 'default'])
    self.assertTrue(answer['plan'][9])

  def test_the_database_as_input(self):
    self.env = {}
    answer = self.plan_and_start(input='.', label='nightly', share=False)
    self.assertAgree(answer)
    self.assertEqual((answer['run'][3], Path(answer['run'][7]).name), ('.', '_database'))

  def test_plans_write_and_send_nothing(self):
    server = self.server()
    self.env = {}
    result = self.python(server=server, code="from qaboard.active_run import plan_run\nprint(plan_run(input='x').output_dir)")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertFalse(Path(result.stdout.strip()).exists())
    self.assertEqual(server.requests, [])


class TestImport(ActiveRunTestCase):
  def test_import_qaboard_stays_light(self):
    result = self.python(code="import sys, qaboard\nassert 'qaboard.active_run' not in sys.modules and 'qaboard.config' not in sys.modules\nassert callable(qaboard.start_run) and qaboard.current_run() is None")
    self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
  unittest.main()


class TestInputsInBuckets(ActiveRunTestCase):
  def test_runs_on_an_input_in_a_bucket_download_it(self):
    server = self.server()
    result = self.python(server=server, code="""
from unittest import mock
import qaboard as qb
from qaboard import bucket_inputs
with mock.patch('qaboard.bucket_inputs.fetch') as fetch:
  with qb.start_run(input="night/1.png", database="s3://frames/drives") as run:
    run.log({"loss": 1.0})
(database, input), _ = fetch.call_args
print('fetched', input, database == bucket_inputs.location('s3://frames/drives'))
with mock.patch('qaboard.bucket_inputs.fetch', side_effect=bucket_inputs.BucketInputsError('no bucket is connected')):
  with qb.start_run(input="night/2.png", database="s3://frames/drives") as run:
    run.log({"loss": 1.0})
""", QABOARD_INPUTS_CACHE=str(self.home / 'inputs'))
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('fetched night/1.png True', result.stdout)
    self.assertIn("night/2.png wasn't downloaded from s3://frames/drives: no bucket is connected", result.stdout + result.stderr)
    self.assertEqual(server.outputs()[-1]['is_failed'], False)
