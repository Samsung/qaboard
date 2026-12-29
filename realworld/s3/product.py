"""
The product on a storage: `qa` and the SDK of this checkout send runs to the server of stack.py, whose project keeps
its files, artifacts and exports in a bucket of the storage and reads its inputs from another. Files are read back like
the web app does: through nginx, and tiles from the image server. Then all of it is deleted.
"""
import hashlib
import io
import json
import os
import shutil
import subprocess
import textwrap
import time
import zlib
from pathlib import Path
from string import Template
from typing import Callable, Dict, List
from urllib.parse import quote, unquote

from providers import BUCKET, Provider
from stack import HERE, LOCAL, REPO, STATE, URL, Stack, get, quoted

INPUTS = ('indoor.png', 'nuit étoilée (night) #1.png')


def png(width: int, height: int, seed: int) -> bytes:
  import struct
  def chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
  rows = b''.join(b'\x00' + bytes(v for x in range(width) for v in ((x + seed) % 256, y % 256, 128)) for y in range(height))
  return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b'')


def digest(data: bytes) -> str:
  return hashlib.sha256(data).hexdigest()


class Product:
  def __init__(self, stack: Stack, provider: Provider):
    self.stack, self.provider = stack, provider
    self.project = f'realworld/{provider.name}'
    self.datasets = f'datasets-{provider.name}'
    self.workdir = STATE / 'projects' / provider.name
    self.cache = STATE / 'inputs-cache' / provider.name
    self.artifacts_cache = STATE / 'artifacts-cache' / provider.name
    self.sha = ''
    self.s3 = provider.client()
    self.runs: Dict[str, dict] = {}
    self.bucket_id = None

  # ---- helpers
  def qa(self, *args: str, expect: int = 0) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith(('GITHUB_', 'GITLAB_', 'CI_', 'JENKINS', 'QA_', 'QABOARD_')) and k != 'CI'}
    env.update(CI='true', GIT_COMMIT=self.sha, GIT_BRANCH='main', USER='ci', LOGNAME='ci', QABOARD_URL=URL, QABOARD_TOKEN=self.stack.token, QA_NO_CHECK_FOR_UPDATES='1',
               QABOARD_INPUTS_CACHE=str(self.cache), QABOARD_ARTIFACTS_CACHE=str(self.artifacts_cache), NO_PROXY=LOCAL, no_proxy=LOCAL)
    # `qa batch` starts `qa run`s
    env['PATH'] = f"{Path(self.python).parent}{os.pathsep}{env['PATH']}"
    result = subprocess.run([self.python, *args], cwd=self.workdir, env=env, capture_output=True, text=True)
    said = result.stdout + result.stderr
    assert result.returncode == expect, f"{' '.join(args)[:80]} exited with {result.returncode}: {said[-1500:]}"
    return said

  @property
  def python(self) -> str:
    return str(REPO / '.venv' / 'bin' / 'python')

  def keys(self, bucket: str = BUCKET, prefix: str = 'qaboard/') -> List[str]:
    return [o['Key'] for page in self.s3.get_paginator('list_objects_v2').paginate(Bucket=bucket, Prefix=prefix) for o in page.get('Contents') or []]

  def outputs(self) -> List[dict]:
    commit = self.stack.api('GET', f'commit/{self.sha}?project={quote(self.project, safe="")}')
    return [o for batch in commit['batches'].values() for o in batch['outputs'].values()]

  def file(self, run: dict, path: str, **kwargs):
    return get(f"{URL}{run['output_dir_url']}/{quoted(path)}", token=self.stack.token, **kwargs)

  # ---- the checks, in order
  def connect(self) -> str:
    """The project's owners connect a bucket for what it writes, and one with its inputs"""
    self.cleanup()
    shutil.copytree(HERE / 'project', self.workdir)
    config = self.workdir / 'qaboard.yaml'
    config.write_text(Template(config.read_text()).substitute(provider=self.provider.name))
    (self.workdir / '.gitignore').write_text('output/\n')
    def git(*args):
      return subprocess.run(['git', '-c', 'user.name=ci', '-c', 'user.email=ci@kitefin.example', *args], cwd=self.workdir, check=True, capture_output=True, text=True).stdout.strip()
    git('init', '-q', '-b', 'main')
    git('add', '-A')
    git('commit', '-q', '-m', f'{self.provider.label}: a run on a real storage')
    self.sha = git('rev-parse', 'HEAD')

    if self.datasets not in [b['Name'] for b in self.s3.list_buckets()['Buckets']]:
      self.s3.create_bucket(Bucket=self.datasets)
    for i, name in enumerate(INPUTS):
      self.s3.put_object(Bucket=self.datasets, Key=f'scenes/{name}', Body=png(320, 200, i * 40))
    body = {"scope": self.project, "provider": 's3', "endpoint": self.provider.endpoint, "region": self.provider.region, "credentials": 'keys',
            "access_key_id": self.provider.access_key, "secret_access_key": self.provider.secret_key}
    for more in ({"bucket": BUCKET, "prefix": 'qaboard', "purposes": ['runs', 'artifacts', 'exports'], "redirect_downloads": True}, {"bucket": self.datasets, "prefix": '', "purposes": ['inputs']}):
      status, content, _ = get(f'{URL}/api/v1/project/storage', method='POST', body={**body, **more}, token=self.stack.token)
      assert status == 200, f"HTTP {status}: {content[:1000].decode()}"
    return 'runs, artifacts, exports; inputs'

  def batch(self) -> str:
    """`qa batch` downloads the inputs, runs, and sends the files straight to the bucket: small ones, 130 MB in parts, odd names"""
    said = self.qa('-m', 'qaboard', 'batch', 'scenes')
    self.runs = {o['test_input_path']: o for o in self.outputs()}
    assert sorted(self.runs) == sorted(INPUTS), f"runs: {sorted(self.runs)}\n{said[-1000:]}"
    failed = [o for o in self.runs.values() if o['is_failed'] or o['is_pending']]
    assert not failed, failed[0].get('data')
    return f'{len(self.runs)} runs'

  def moved(self) -> str:
    """The server moves the log to the bucket when the run ended, and keeps the manifest"""
    deadline = time.time() + 60
    while time.time() < deadline:
      self.runs = {o['test_input_path']: o for o in self.outputs() if o['test_input_path'] in INPUTS}
      if all((o.get('data') or {}).get('files_moved') for o in self.runs.values()):
        break
      time.sleep(2)
    for run in self.runs.values():
      moved = (run.get('data') or {}).get('files_moved')
      assert moved and not moved.get('skipped'), f"not moved: {moved}"
      on_server = {p.name for p in Path(unquote(run['output_dir_url'])[2:]).rglob('*') if p.is_file()}
      assert on_server <= {'manifest.outputs.json', 'manifest.inputs.json', 'metrics.json', 'run.json'}, f"left on the server: {on_server}"
    keys = [k.rsplit('/', 1)[-1] for k in self.keys(prefix=f'qaboard/{self.project}/')]
    assert keys.count('log.txt') == len(self.runs), keys
    return ''

  def read(self) -> str:
    """Every file has the same bytes through nginx as where it was written; ranges, HEAD, types"""
    count = 0
    for input_path, run in self.runs.items():
      local = [d for d in self.workdir.rglob('out.png') if d.read_bytes() == self.input(input_path)]
      assert len(local) == 1, f"{len(local)} local folders for {input_path}"
      folder = local[0].parent
      for file in sorted(p for p in folder.rglob('*') if p.is_file()):
        path = file.relative_to(folder).as_posix()
        if path in ('log.txt', 'run.json', 'manifest.outputs.json', 'metrics.json', 'manifest.inputs.json') or path.startswith('.'):
          continue
        status, content, headers = self.file(run, path)
        assert status == 200 and digest(content) == digest(file.read_bytes()), f"{path}: HTTP {status}, {len(content)} bytes"
        assert 'X-Amz' not in str(headers) and self.provider.endpoint not in str(headers), str(headers)
        count += 1
      status, content, _ = self.file(run, 'log.txt')
      assert status == 200 and b'Reading ' in content, f"log.txt: HTTP {status}"
      status, content, headers = self.file(run, 'big.tiff', headers={'Range': 'bytes=0-7'})
      assert status == 206 and content[:2] == b'II' and len(content) == 8, f"a range: HTTP {status}, {len(content)} bytes"
      status, content, headers = self.file(run, 'big.tiff', method='HEAD')
      assert status == 200 and headers.get('Content-Length') == str((folder / 'big.tiff').stat().st_size), f"HEAD: HTTP {status}, {headers}"
      assert self.file(run, 'nothing.png')[0] == 404
      etag = headers.get('ETag')
      assert etag and self.file(run, 'big.tiff', headers={'If-None-Match': etag})[0] == 304, f"ETag {etag}: not a 304"
    listing = get(f"{URL}{self.night['output_dir_url']}/names/", token=self.stack.token, headers={'Accept': 'application/json'})
    for name in ('été 100% #1?.png', 'a%2Fb+c&d=e.png', '日本語 #1?.png'):
      assert name.encode() in listing[1] or name.encode('ascii', 'backslashreplace') in listing[1] or name in listing[1].decode('unicode_escape', 'ignore'), listing[1][:500]
    return f'{count} files'

  @property
  def night(self) -> dict:
    return self.runs[INPUTS[1]]

  def input(self, name: str) -> bytes:
    return self.s3.get_object(Bucket=self.datasets, Key=f'scenes/{name}')['Body'].read()

  def tiles(self) -> str:
    """The image server reads a TIFF and oddly named PNGs from the bucket"""
    import PIL.Image
    from io import BytesIO
    folder = self.night['output_dir_url'][len('/s/'):]
    seen = 0
    for path, size, inside in (('big.tiff', (3000, 2000), (1500, 1000)), ('names/日本語 #1?.png', (320, 200), (100, 50))):
      url = f"{URL}/iiif/2/{quote(unquote(folder) + '/' + path, safe='')}"
      status, content, _ = get(f'{url}/info.json', token=self.stack.token)
      assert status == 200, f"{path}: HTTP {status} {content[:300]!r}"
      info = json.loads(content)
      assert (info['width'], info['height']) == size, info
      x, y = inside
      status, content, _ = get(f'{url}/{x},{y},64,64/full/0/default.png', token=self.stack.token)
      assert status == 200, f"{path}, a region: HTTP {status}"
      region = PIL.Image.open(BytesIO(content)).convert('RGB')
      whole = PIL.Image.open(BytesIO(self.file(self.night, path)[1])).convert('RGB').crop((x, y, x + 64, y + 64))
      assert region.tobytes() == whole.tobytes(), f"{path}: another picture"
      seen += 1
    return f'{seen} images, regions identical to the files'

  def inputs(self) -> str:
    """QA-Board shows the inputs from their bucket: thumbnails, files"""
    import PIL.Image
    found = self.stack.api('GET', f'inputs?project={quote(self.project, safe="")}')['inputs']
    assert sorted(i['path'] for i in found) == sorted(INPUTS), found
    for item in found:
      status, content, _ = get(f"{URL}/api/v1/inputs/{item['id']}/thumbnail?project={quote(self.project, safe='')}", token=self.stack.token)
      assert status == 200 and PIL.Image.open(io.BytesIO(content)).format == 'JPEG', f"thumbnail of {item['path']}: HTTP {status} {content[:200]!r}"
      status, content, _ = get(f"{URL}/s/qaboard-bucket-inputs/{self.datasets}/scenes/{quoted(item['path'])}", token=self.stack.token)
      assert status == 200 and content == self.input(item['path']), f"{item['path']}: HTTP {status}"
      identifier = quote(f"qaboard-bucket-inputs/{self.datasets}/scenes/{item['path']}", safe='')
      status, content, _ = get(f'{URL}/iiif/2/{identifier}/info.json', token=self.stack.token)
      assert status == 200 and json.loads(content)['width'] == 320, f"the image server on {item['path']}: HTTP {status}"
    return 'thumbnails, files, tiles'

  def download(self) -> str:
    """Large downloads go straight from the bucket, when owners turned it on: a link to one file, with its name"""
    browser = {'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'document'}
    status, _, headers = get(f"{URL}{self.night['output_dir_url']}/weights.bin?download", token=self.stack.token, headers=browser)
    location = headers.get('Location') or ''
    assert status == 302 and location.startswith(self.provider.endpoint), f"HTTP {status} {location[:80]}"
    status, content, headers = get(location)
    assert status == 200 and len(content) == 130 * 1024 ** 2 and 'weights.bin' in headers.get('Content-Disposition', ''), f"HTTP {status}, {len(content)} bytes, {headers}"
    return '130 MB'

  def sdk(self) -> str:
    """`start_run()`: series and files, then the run goes on (its log and series come back from the bucket)"""
    script = textwrap.dedent(f"""
      import qaboard, sys
      with qaboard.start_run("training", project={self.project!r}, commit={self.sha!r}, resume=len(sys.argv) > 1) as run:
        start = 5 if len(sys.argv) > 1 else 0
        for step in range(start, start + 5):
          run.log({{"loss": 1 / (step + 1)}}, step=step)
        (run.output_dir / f"model-{{start}} é.bin").write_bytes(b"0123456789abcdef" * 65536)
        print("trained until step", start + 4)
    """)
    (self.workdir / 'train.py').write_text(script)
    self.qa('train.py')
    self.wait_moved('training')
    self.qa('train.py', 'more')
    run = self.wait_moved('training')
    assert run['metrics'].get('loss') == 0.1, run['metrics']
    series = self.file(run, 'series.jsonl')[1].decode()
    assert series.count('"loss"') >= 10, series[:500]
    for start in (0, 5):
      status, content, _ = self.file(run, f'model-{start} é.bin')
      assert status == 200 and len(content) == 1024 ** 2, f"model-{start}: HTTP {status}"
    self.runs['training'] = run
    return 'also resumed'

  def wait_moved(self, input_path: str) -> dict:
    deadline = time.time() + 60
    while time.time() < deadline:
      run = next(o for o in self.outputs() if o['test_input_path'] == input_path)
      if (run.get('data') or {}).get('files_moved') and not run['is_pending']:
        return run
      time.sleep(2)
    raise AssertionError(f"{input_path}: its files didn't move in a minute")

  def artifacts(self) -> str:
    """A commit's artifacts are saved in the bucket, and come back"""
    build = self.workdir / 'build'
    build.mkdir(exist_ok=True)
    (build / 'tool é.bin').write_bytes(b'tool' * 300_000)
    with (self.workdir / 'qaboard.yaml').open('a') as f:
      f.write("\nartifacts:\n  build:\n    glob: build/*\n")
    self.qa('-m', 'qaboard', 'save-artifacts')
    assert any(k.endswith('/build/tool é.bin') and '/artifacts/' in k for k in self.keys()), "not in the bucket"
    shutil.rmtree(build)
    shutil.rmtree(self.artifacts_cache, ignore_errors=True)
    self.qa('-m', 'qaboard', 'fetch-artifacts', '--project', self.project, '--commit', self.sha)
    found = [f for f in self.artifacts_cache.rglob('tool é.bin')]
    assert len(found) == 1 and found[0].read_bytes() == b'tool' * 300_000, found
    return ''

  def export(self) -> str:
    """An export to the bucket copies the files inside the storage"""
    body = {"project": self.project, "runs": [{"id": self.night['id'], "side": 'new', "fields": {}}], "files": 'names/*', "template": '{file}', "separator": '_', "type": 'copy',
            "folder": {"id": '0123abcd', "name": 'to share'}}
    export = self.stack.api('POST', f'exports/bucket?project={quote(self.project, safe="")}', body)
    deadline = time.time() + 60
    while time.time() < deadline and export.get('state') not in ('done', 'failed'):
      time.sleep(1)
      export = self.stack.api('GET', f"exports/{export['id']}")
    assert export.get('state') == 'done', export
    found = [k for k in self.keys() if k.startswith('qaboard/exports/')]
    assert len([k for k in found if k.endswith('.png')]) == 3, found
    return f'{len(found)} files'

  def deletes(self) -> str:
    """Deleting the runs deletes their files, also what a client that died left half sent; nothing else"""
    # a client that dies in the middle of a big file
    run = self.stack.api('POST', 'output/', {"project": self.project, "user": 'ci', "commit_sha": self.sha, "git_commit_sha": self.sha, "storage": 'upload', "input_path": 'killed', "job_type": 'ci', "batch_label": 'default',
                                             "platform": 'linux', "configurations": [], "extra_parameters": {}, "database": '/', "is_pending": True, "is_running": True})
    plan = self.stack.api('POST', f"output/{run['id']}/upload-plan", {"parts": True, "files": [{"path": 'dump.bin', "size": 200 * 1024 ** 2, "sha256": '0' * 64}]})
    part = plan['files']['dump.bin']['parts'][0]
    import requests
    answer = requests.put(part['url'], data=b'x' * plan['files']['dump.bin']['part_size'], headers=part['headers'], timeout=60)
    assert answer.status_code == 200, answer.text
    pending = lambda: [u['Key'] for u in self.s3.list_multipart_uploads(Bucket=BUCKET).get('Uploads') or [] if self.project in u['Key']]  # noqa: E731
    assert len(pending()) == 1, pending()
    self.stack.api('PUT', f"output/{run['id']}", {"is_pending": False, "is_running": False, "is_failed": True})
    before = self.keys()
    for output in self.outputs():
      self.stack.api('DELETE', f"output/{output['id']}")
    left = self.keys(prefix=f'qaboard/{self.project}/-/{self.sha[:2]}/{self.sha[2:]}/output/')
    assert not left, f"left in the bucket: {left[:5]}"
    assert not pending(), f"unfinished uploads left: {pending()}"
    kept = self.keys()
    assert any('/artifacts/' in k for k in kept) and any('/exports/' in k for k in kept), "it deleted more than the runs"
    assert len(self.keys(self.datasets, '')) == len(INPUTS), "it deleted inputs"
    return f'{len(before) - len(kept)} files, 1 unfinished upload'

  def cleanup(self) -> None:
    shutil.rmtree(self.workdir, ignore_errors=True)
    shutil.rmtree(self.cache, ignore_errors=True)
    self.workdir.parent.mkdir(parents=True, exist_ok=True)

  CHECKS = [
    ('p-connect', "Connect the project's buckets", connect),
    ('p-batch', "qa batch: inputs from a bucket, files to one", batch),
    ('p-moved', "Logs move when runs end", moved),
    ('p-read', "Files through nginx: same bytes, ranges", read),
    ('p-tiles', "Tiles from the image server", tiles),
    ('p-inputs', "Inputs: thumbnails, files, tiles", inputs),
    ('p-download', "A large download straight from the bucket", download),
    ('p-sdk', "start_run(), then resumed", sdk),
    ('p-artifacts', "Artifacts: saved, fetched", artifacts),
    ('p-export', "Export to the bucket", export),
    ('p-delete', "Deleting runs deletes their files", deletes),
  ]


def run(product: Product, say: Callable[[str], None] = print, keep: bool = False) -> dict:
  """`keep`: without deleting the runs at the end"""
  from checks import run_all
  return run_all([(id_, label, lambda check=check: check(product)) for id_, label, check in Product.CHECKS if not (keep and id_ == 'p-delete')], product.provider, say, needed=('p-connect', 'p-batch'))
