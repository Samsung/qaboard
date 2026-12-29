"""
QA-Board as in production, from this checkout: PostgreSQL, Redis, the jobs worker (tests/scripts/dev.py), the backend under
uWSGI with 4 processes (backend/uwsgi.ini), nginx with our configuration (services/nginx) and the image server
(services/cantaloupe). Its state is in .state/, apart from your development server's.
"""
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from providers import PREFIX, docker

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
STATE = HERE / '.state'
NGINX_IMAGE = 'nginx:1.29-alpine'
# built from services/cantaloupe, unless you have one: RW_CANTALOUPE_IMAGE
CANTALOUPE_IMAGE = os.environ.get('RW_CANTALOUPE_IMAGE') or 'rw-s3-cantaloupe'
SECRET = 'realworld-s3-image-server-secret'
WEB, UWSGI, HTTP, IIIF = 5353, 5354, 5355, 5356
URL = f'http://localhost:{WEB}'
PROCESSES = 4
CONTAINERS = [PREFIX + 'nginx', PREFIX + 'cantaloupe']
# local: never through the environment's proxy
LOCAL = 'localhost,127.0.0.1,.test'


def dev_module():
  os.environ['QABOARD_DEV_DIR'] = str(STATE / 'dev')
  spec = importlib.util.spec_from_file_location('qaboard_dev', REPO / 'tests' / 'scripts' / 'dev.py')
  assert spec is not None and spec.loader is not None
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


class Stack:
  def __init__(self, endpoints: List[str]):
    self.dev = dev_module()
    self.endpoints = endpoints
    self.uwsgi: Optional[subprocess.Popen] = None
    self.token = ''

  def environment(self) -> Dict[str, str]:
    """The backend's"""
    env = self.dev.backend_env(self.dev.load_state())
    env.pop('FLASK_DEBUG', None)
    env.update(QABOARD_URL=URL, QABOARD_HOST=f'localhost:{WEB}', QABOARD_TRUSTED_HOSTS='')
    return env

  def up(self, server: bool = True) -> None:
    """`server`: without it, only what the backend's code needs to be imported (its database)"""
    os.environ.update({
      'QABOARD_BUCKET_ENDPOINTS': ' '.join(self.endpoints), 'QABOARD_IMAGE_SERVER_SECRET': SECRET, 'NO_PROXY': LOCAL, 'no_proxy': LOCAL,
    })
    subprocess.run(['uv', 'run', '--quiet', str(REPO / 'tests' / 'scripts' / 'dev.py'), 'up', '--no-web', '--port', '5351', '--web-port', '5350'], check=True, stdout=subprocess.DEVNULL)
    self.token = (STATE / 'dev' / 'token').read_text().strip()
    if not server:
      return
    results = STATE / 'dev' / 'results'

    # the backend: our uwsgi.ini, on other ports
    ini = (REPO / 'backend' / 'uwsgi.ini').read_text()
    ini, changed = re.subn(r'^(socket|http-socket) = :\d+', lambda m: f"{m[1]} = 127.0.0.1:{UWSGI if m[1] == 'socket' else HTTP}", ini, flags=re.M)
    assert changed == 2, "backend/uwsgi.ini changed: update tests/realworld/s3/stack.py"
    # (the kernel's limit is often lower than what production asks for)
    (STATE / 'uwsgi.ini').write_text(re.sub(r'^listen = \d+', 'listen = 100', ini, flags=re.M))
    log = (STATE / 'uwsgi.log').open('w')
    self.uwsgi = subprocess.Popen([str(REPO / 'backend' / '.venv' / 'bin' / 'uwsgi'), '--ini', str(STATE / 'uwsgi.ini')], cwd=REPO / 'backend',
                                  env={**self.environment(), 'UWSGI_PROCESSES': str(PROCESSES)}, stdout=log, stderr=log, start_new_session=True)
    (STATE / 'uwsgi.pid').write_text(str(self.uwsgi.pid))

    # nginx: our configuration, on this machine's network
    folder = STATE / 'nginx'
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(REPO / 'services' / 'nginx', folder)
    # WebDAV: a module the official image doesn't have, that only some sites use
    shutil.rmtree(folder / 'modules-enabled')
    (folder / 'modules-enabled').mkdir()
    (folder / 'upstreams' / 'backend.conf').write_text(f'server 127.0.0.1:{UWSGI};\n')
    conf = folder / 'conf.d' / 'qaboard.conf'
    text = conf.read_text().replace('listen 80 default_server', f'listen 127.0.0.1:{WEB} default_server').replace('http://cantaloupe:8182', f'http://127.0.0.1:{IIIF}')
    text = re.sub(r'^\s*listen \[::\].*\n', '', text, flags=re.M).replace('http://flower:8888', 'http://127.0.0.1:9')
    conf.write_text(text)
    docker('rm', '-f', *CONTAINERS, check=False)
    docker('run', '-d', '--name', CONTAINERS[0], '--network', 'host', '-e', 'NGINX_USER=root', '-v', f'{folder}:/tmp/etc/nginx:ro', '-v', f'{results}:/var/qaboard{results}:ro',
           *(['-v', f"{os.environ['RW_WEBAPP']}:/builds:ro"] if os.environ.get('RW_WEBAPP') else []),
           '--entrypoint', 'sh', NGINX_IMAGE, '-c', "addgroup uucp 2>/dev/null; sh /tmp/etc/nginx/configure.sh && exec nginx -g 'daemon off;'")

    # the image server
    if 'RW_CANTALOUPE_IMAGE' not in os.environ:
      docker('build', '-q', '-t', CANTALOUPE_IMAGE, str(REPO / 'services' / 'cantaloupe'))
    docker('create', '--name', CONTAINERS[1], '--network', 'host', '-v', f'{results}:/repository{results}:ro', '-e', f'QABOARD_IMAGE_SERVER_SECRET={SECRET}',
           '-e', f'QABOARD_IMAGE_SERVER_BACKEND_URL=http://127.0.0.1:{HTTP}', CANTALOUPE_IMAGE,
           'sh', '-c', f"sed 's/^http.port = 8182/http.port = {IIIF}/; s/^http.host = .*/http.host = 127.0.0.1/' /etc/cantaloupe.properties > /tmp/c.properties; "
           'exec java -Dcantaloupe.config=/tmp/c.properties -Xms256m -Xmx1g -jar /usr/local/cantaloupe/cantaloupe-$VERSION.jar')
    docker('start', CONTAINERS[1])
    self.wait(f'{URL}/api/v1/health', 90)
    self.wait(f'http://127.0.0.1:{IIIF}/iiif/2', 90)
    self.api('POST', 'admin/settings', {"storage.export_destinations": ['zip', 'bucket']})

  def wait(self, url: str, seconds: float) -> None:
    deadline, error = time.time() + seconds, None
    while time.time() < deadline:
      try:
        if get(url, token=None)[0] < 500:
          return
      except OSError as e:
        error = e
      time.sleep(0.5)
    raise RuntimeError(f"{url} doesn't answer: {error}. Logs: {STATE}, docker logs {' '.join(CONTAINERS)}")

  def down(self) -> None:
    docker('rm', '-f', '-v', *CONTAINERS, check=False)
    pid = STATE / 'uwsgi.pid'
    if self.uwsgi is None and pid.exists():
      # what an earlier `--keep` left, if it's still that (uWSGI renames its processes: its command doesn't say)
      process = Path('/proc') / pid.read_text()
      try:
        if process.joinpath('exe').resolve().name == 'uwsgi' and process.joinpath('cwd').resolve() == (REPO / 'backend').resolve():
          os.kill(int(pid.read_text()), signal.SIGTERM)
          for _ in range(100):
            if not process.exists():
              break
            time.sleep(0.2)
      except OSError:
        pass  # it's gone
    pid.unlink(missing_ok=True)
    if self.uwsgi is not None:
      self.uwsgi.terminate()
      try:
        self.uwsgi.wait(30)
      except subprocess.TimeoutExpired:
        self.uwsgi.kill()
    subprocess.run(['uv', 'run', '--quiet', str(REPO / 'tests' / 'scripts' / 'dev.py'), 'reset'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # what the containers wrote in it is root's
    if (STATE / 'setup').exists():
      docker('run', '--rm', '-v', f'{STATE}:/state', '--entrypoint', 'rm', NGINX_IMAGE, '-rf', '/state/setup', check=False)
    for name in ('projects', 'inputs-cache', 'artifacts-cache', 'nginx', 'storage-proxy', 'setup'):
      shutil.rmtree(STATE / name, ignore_errors=True)

  def describe(self) -> str:
    running = docker('ps', '--filter', f'name={PREFIX}', '--format', '{{.Names}}').split()
    return f"{URL if self.uwsgi else 'no server'} (admin / {self.dev.ADMIN_PASSWORD}), containers {', '.join(running)}, logs in {STATE}"

  def api(self, method: str, path: str, body=None, expect: Tuple[int, ...] = (200, 201, 202)):
    status, content, _ = get(f'{URL}/api/v1/{path}', method=method, body=body, token=self.token)
    if status not in expect:
      raise AssertionError(f"{method} {path}: HTTP {status}: {content[:600].decode(errors='replace')}")
    return json.loads(content) if content else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
  def redirect_request(self, *args, **kwargs):
    return None


_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def get(url: str, method: str = 'GET', body=None, headers: Optional[dict] = None, token: Optional[str] = None):
  """(status, body, headers), redirects not followed"""
  headers = {**({'Authorization': f'Bearer {token}'} if token else {}), **({'Content-Type': 'application/json'} if body is not None else {}), **(headers or {})}
  request = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None, headers=headers)
  try:
    with _opener.open(request, timeout=120) as answer:
      return answer.status, answer.read(), answer.headers
  except urllib.error.HTTPError as e:
    return e.code, e.read(), e.headers


def quoted(path: str) -> str:
  return urllib.parse.quote(path, safe='/')
