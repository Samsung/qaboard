"""
A real GitLab (Community Edition) with a runner, and QA-Board from this checkout (tests/scripts/dev.py), all on localhost: browsers, CI jobs,
GitLab and QA-Board call each other by the same addresses. GitLab is on HTTPS, with a certificate of our own CA like many self-hosted
ones: signing in with it and its jobs' ID tokens need HTTPS. stories.py checks things on them.
"""
import json
import os
import re
import secrets
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
STATE = HERE / '.state'
WHEELS = STATE / 'wheels'
TLS = STATE / 'tls'
CA = TLS / 'ca.crt'

GITLAB_VERSION = '19.7.0'
GITLAB_IMAGE = f'gitlab/gitlab-ce:{GITLAB_VERSION}-ce.0'
RUNNER_IMAGE = f'gitlab/gitlab-runner:alpine-v{GITLAB_VERSION}'
# what website/snippets/ci/gitlab-ci*.yml use
JOB_IMAGE = 'python:3.12'
PREFIX = 'rw-gitlab-'
SERVER, RUNNER, FORWARD = PREFIX + 'server', PREFIX + 'runner', PREFIX + 'forward'
GITLAB_PORT = int(os.environ.get('RW_GITLAB_PORT', 5480))
QABOARD_PORT = int(os.environ.get('RW_QABOARD_PORT', 5450))
GITLAB = f'https://localhost:{GITLAB_PORT}'
QABOARD = f'http://localhost:{QABOARD_PORT}'

# https://docs.gitlab.com/omnibus/settings/memory_constrained_envs/
OMNIBUS = f"""
external_url '{GITLAB}'
letsencrypt['enable'] = false
puma['worker_processes'] = 0
sidekiq['concurrency'] = 5
prometheus_monitoring['enable'] = false
registry['enable'] = false
gitlab_kas['enable'] = false
gitlab_rails['usage_ping_enabled'] = false
gitlab_rails['gitlab_default_can_create_group'] = true
gitlab_rails['env'] = {{'MALLOC_CONF' => 'dirty_decay_ms:1000,muzzy_decay_ms:1000'}}
gitaly['env'] = {{'MALLOC_CONF' => 'dirty_decay_ms:1000,muzzy_decay_ms:1000', 'GITALY_COMMAND_SPAWN_MAX_PARALLEL' => '2'}}
"""

def say(message: str) -> None:
  print(f"\033[2m{time.strftime('%H:%M:%S')}\033[0m {message}", flush=True)


def sh(*command, check: bool = True, **kwargs) -> subprocess.CompletedProcess:
  kwargs = {'text': True, 'capture_output': True, **kwargs}
  result = subprocess.run([str(c) for c in command], **kwargs)
  if check and result.returncode:
    # not the arguments: some have tokens
    raise RuntimeError(f"`{command[0]} {command[1] if len(command) > 1 else ''}` failed ({result.returncode}):\n{(result.stdout or '')[-3000:]}\n{(result.stderr or '')[-3000:]}")
  return result


def docker(*args, **kwargs) -> str:
  return sh('docker', *args, **kwargs).stdout.strip()


def opener(*handlers) -> urllib.request.OpenerDirector:
  """Never through the environment's proxy: everything is on this machine"""
  return urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(CA))), *handlers)


def http(method: str, url: str, headers: Optional[dict] = None, body: Any = None, timeout: float = 120) -> Tuple[int, Any, Any]:
  """(status, the JSON or text, headers)"""
  data = json.dumps(body).encode() if body is not None else None
  request = urllib.request.Request(url, method=method, data=data, headers={**({'Content-Type': 'application/json'} if data else {}), **(headers or {})})
  try:
    with opener().open(request, timeout=timeout) as r:
      status, content, answered = r.status, r.read(), r.headers
  except urllib.error.HTTPError as e:
    status, content, answered = e.code, e.read(), e.headers
  try:
    return status, json.loads(content) if content else None, answered
  except ValueError:
    return status, content.decode(errors='replace'), answered


def wait_for(what: str, ready, seconds: float, every: float = 2):
  """Until `ready()` answers something true, and that"""
  deadline = time.time() + seconds
  while True:
    if value := ready():
      return value
    if time.time() > deadline:
      raise TimeoutError(f"{what}: nothing after {seconds:.0f}s")
    time.sleep(every)


class GitLab:
  """Its API, as one person"""
  def __init__(self, token: str, header: str = 'PRIVATE-TOKEN'):
    self.token, self.header = token, header

  def ask(self, method: str, path: str, body: Any = None) -> Tuple[int, Any]:
    status, answer, _ = http(method, f'{GITLAB}/api/v4/{path}', {self.header: self.token} if self.token else {}, body)
    return status, answer

  def __call__(self, method: str, path: str, body: Any = None) -> Any:
    status, answer = self.ask(method, path, body)
    if status >= 400:
      raise RuntimeError(f"GitLab: {method} {path}: HTTP {status}: {str(answer)[:600]}")
    return answer


def make_certificates() -> None:
  """A CA, and GitLab's certificate"""
  if CA.exists():
    return
  TLS.mkdir(parents=True, exist_ok=True)
  openssl = lambda *args: sh('openssl', *args, cwd=TLS)
  openssl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '30', '-keyout', 'ca.key', '-out', 'ca.pem', '-subj', '/CN=QA-Board realworld CA',
          '-addext', 'basicConstraints=critical,CA:TRUE', '-addext', 'keyUsage=critical,keyCertSign')
  openssl('req', '-newkey', 'rsa:2048', '-nodes', '-keyout', 'localhost.key', '-out', 'localhost.csr', '-subj', '/CN=localhost')
  (TLS / 'extensions').write_text('subjectAltName=DNS:localhost\nbasicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\n'
                                  'extendedKeyUsage=serverAuth\nauthorityKeyIdentifier=keyid\nsubjectKeyIdentifier=hash\n')
  openssl('x509', '-req', '-in', 'localhost.csr', '-CA', 'ca.pem', '-CAkey', 'ca.key', '-CAcreateserial', '-days', '30', '-extfile', 'extensions', '-out', 'localhost.crt')
  (TLS / 'ca.pem').rename(CA)


# --- GitLab ---------------------------------------------------------------------------------------------------------
def answers(url: str, status: int = 200) -> bool:
  try:
    return http('GET', url, timeout=10)[0] == status
  except OSError:
    return False


def gitlab_up() -> GitLab:
  STATE.mkdir(exist_ok=True)
  token_file = STATE / 'root-token'
  if not docker('ps', '-q', '--filter', f'name=^{SERVER}$'):
    docker('rm', '-f', '-v', SERVER, check=False)
    token_file.unlink(missing_ok=True)
    say(f"starting GitLab CE {GITLAB_VERSION} at {GITLAB}: 3 to 6 minutes")
    docker('create', '--name', SERVER, '--shm-size', '256m', '-p', f'127.0.0.1:{GITLAB_PORT}:{GITLAB_PORT}', '-e', f'GITLAB_OMNIBUS_CONFIG={OMNIBUS}', GITLAB_IMAGE)
    (STATE / 'ssl').mkdir(exist_ok=True)
    for name in ('localhost.crt', 'localhost.key'):
      shutil.copy(TLS / name, STATE / 'ssl')
    docker('cp', '-q', STATE / 'ssl', f'{SERVER}:/etc/gitlab/')
    docker('start', SERVER)
  started = time.time()
  wait_for('GitLab', lambda: answers(f'{GITLAB}/-/readiness?all=1') or answers(f'{GITLAB}/users/sign_in'), 900, 5)
  if not token_file.exists():
    say(f"GitLab answers after {time.time() - started:.0f}s: making a token of its admin")
    token = 'glpat-' + secrets.token_hex(12)
    # the rails console reads the token from its input: it's in no command line
    ruby = ("t = User.find_by_username('root').personal_access_tokens.create!(scopes: ['api', 'sudo', 'admin_mode'], name: 'realworld', expires_at: 30.days.from_now); "
            "t.set_token(STDIN.read.strip); t.save!; "
            "ApplicationSetting.current.update!(allow_local_requests_from_web_hooks_and_services: true, auto_devops_enabled: false)")
    sh('docker', 'exec', '-i', SERVER, 'gitlab-rails', 'runner', ruby, input=token)
    token_file.touch(mode=0o600)
    token_file.write_text(token)
  gitlab = GitLab(token_file.read_text())
  gitlab('GET', 'version')
  return gitlab


def runner_up(root: GitLab) -> None:
  """An instance runner with the docker executor. Jobs are on this machine's network, to call GitLab and QA-Board by the same names"""
  if docker('ps', '-q', '--filter', f'name=^{RUNNER}$'):
    return
  docker('rm', '-f', '-v', RUNNER, check=False)
  token = root('POST', 'user/runners', {'runner_type': 'instance_type', 'description': 'realworld', 'run_untagged': True})['token']
  folder = STATE / 'runner'
  folder.mkdir(exist_ok=True)
  config = folder / 'config.toml'
  config.touch(mode=0o600)
  # `pip install qaboard` in the jobs gives this checkout's, and needs no network
  wheel = next(WHEELS.glob('qaboard-*.whl')).name
  (WHEELS / 'constraints.txt').write_text(f'qaboard @ file:///wheels/{wheel}\n')
  shutil.copy(CA, folder / 'ca.crt')
  # what the jobs trust. This CA is all they need: they call nothing outside of this machine
  shutil.copy(CA, WHEELS / 'ca.crt')
  config.write_text(f'''concurrent = 3
check_interval = 1
[[runners]]
  name = "realworld"
  url = "{GITLAB}"
  tls-ca-file = "/etc/gitlab-runner/ca.crt"
  token = "{token}"
  executor = "docker"
  environment = ["PIP_NO_INDEX=1", "PIP_FIND_LINKS=/wheels", "PIP_CONSTRAINT=/wheels/constraints.txt", "PIP_DISABLE_PIP_VERSION_CHECK=1", "PIP_ROOT_USER_ACTION=ignore", "REQUESTS_CA_BUNDLE=/wheels/ca.crt", "GIT_SSL_CAINFO=/wheels/ca.crt", "QA_NO_CHECK_FOR_UPDATES=1", "QA_NO_ANALYTICS=1"]
  [runners.docker]
    image = "{JOB_IMAGE}"
    network_mode = "host"
    pull_policy = "if-not-present"
    disable_cache = true
    volumes = ["{WHEELS}:/wheels:ro"]
''')
  docker('run', '-d', '--name', RUNNER, '--network', 'host', '-v', f'{folder}:/etc/gitlab-runner', '-v', '/var/run/docker.sock:/var/run/docker.sock', RUNNER_IMAGE)


def make_wheels() -> None:
  """This checkout's qaboard, and what it needs, for the jobs' python"""
  WHEELS.mkdir(parents=True, exist_ok=True)
  for old in WHEELS.glob('qaboard-*.whl'):
    old.unlink()
  sh('uv', 'build', '--quiet', '--wheel', '--out-dir', WHEELS, REPO)
  if not (WHEELS / 'complete').exists():
    say("downloading the wheels that qaboard needs (once)")
    wheel = next(WHEELS.glob('qaboard-*.whl'))
    sh('uv', 'run', '--no-project', '--with', 'pip', 'python', '-m', 'pip', 'download', '--quiet', '--dest', WHEELS, '--python-version', '3.12', '--only-binary', ':all:',
       '--platform', 'manylinux_2_28_x86_64', '--platform', 'manylinux_2_17_x86_64', '--platform', 'manylinux2014_x86_64', wheel, 'pytest')
    (WHEELS / 'complete').touch()


# --- QA-Board ---------------------------------------------------------------------------------------------------------
class QABoard:
  """tests/scripts/dev.py's server, with its state apart from your development server's"""
  def __init__(self):
    self.env = {**os.environ, 'QABOARD_DEV_DIR': str(STATE / 'dev'), 'NO_PROXY': 'localhost,127.0.0.1', 'no_proxy': 'localhost,127.0.0.1',
                # GitLab's CA: for the server's requests, and for git (dev.py doesn't pass GIT_* variables)
                'REQUESTS_CA_BUNDLE': str(CA), 'XDG_CONFIG_HOME': str(STATE / 'config')}
    self.token = ''

  def dev(self, *args, check: bool = True):
    return sh('uv', 'run', '--quiet', REPO / 'tests' / 'scripts' / 'dev.py', *args, env=self.env, check=check)

  def up(self) -> None:
    say(f"starting QA-Board at {QABOARD}")
    config = STATE / 'config' / 'git' / 'config'
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f'[http]\n\tsslCAInfo = {CA}\n')
    self.dev('up', '--no-web', '--port', QABOARD_PORT, '--web-port', QABOARD_PORT + 5)
    self.token = (STATE / 'dev' / 'token').read_text().strip()

  def ask(self, method: str, path: str, body: Any = None, token: Optional[str] = None) -> Tuple[int, Any]:
    status, answer, _ = http(method, f'{QABOARD}/{path}', {'Authorization': f'Bearer {self.token if token is None else token}'}, body)
    return status, answer

  def __call__(self, method: str, path: str, body: Any = None) -> Any:
    status, answer = self.ask(method, f'api/v1/{path}', body)
    if status >= 400:
      raise RuntimeError(f"QA-Board: {method} {path}: HTTP {status}: {str(answer)[:600]}")
    return answer

  def reachable_from_gitlab(self) -> None:
    """GitLab's container has its own localhost: there too, QA-Board's port goes to QA-Board (for webhooks)"""
    forward = HERE.parent / 'schedulers' / 'common' / 'forward.py'
    sockets = STATE / 'sockets'
    sockets.mkdir(exist_ok=True)
    # a unix socket's path can't be long
    socket = Path(os.path.relpath(sockets / 'qaboard', STATE))
    pid = STATE / 'forward.pid'
    if pid.exists() and Path('/proc', pid.read_text()).exists():
      return
    process = subprocess.Popen([sys.executable, str(forward), 'unix', str(QABOARD_PORT), str(socket)], cwd=STATE, start_new_session=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pid.write_text(str(process.pid))
    docker('rm', '-f', FORWARD, check=False)
    docker('run', '-d', '--name', FORWARD, '--network', f'container:{SERVER}', '-v', f'{forward}:/forward.py:ro', '-v', f'{sockets}:/sockets', JOB_IMAGE,
           'python', '/forward.py', 'tcp', str(QABOARD_PORT), '/sockets/qaboard')


def job_containers() -> List[str]:
  """The containers of our runner's jobs, also those that a runner we stop leaves. Other runners may use this Docker: only ours"""
  config = STATE / 'runner' / 'config.toml'
  match = re.search(r'token = "glrt-(?:t\d_)?([\w-]{9})', config.read_text()) if config.exists() else None
  return docker('ps', '-a', '-q', '--filter', f'label=com.gitlab.gitlab-runner.runner.id={match[1]}').split() if match else []


def down() -> None:
  pid = STATE / 'forward.pid'
  if pid.exists():
    process = Path('/proc') / pid.read_text()
    if process.exists() and b'forward.py' in (process / 'cmdline').read_bytes():
      os.kill(int(pid.read_text()), 15)
    pid.unlink()
  docker('rm', '-f', '-v', RUNNER, FORWARD, check=False)
  if left := job_containers():
    docker('rm', '-f', '-v', *left, check=False)
  docker('rm', '-f', '-v', SERVER, check=False)
  if (STATE / 'dev').exists():
    QABoard().dev('reset', check=False)
  if not STATE.exists():
    return
  # the runner writes as root
  if (STATE / 'runner').exists() and os.getuid():
    docker('run', '--rm', '-v', f'{STATE}:/state', '--entrypoint', 'rm', JOB_IMAGE, '-rf', '/state/runner', check=False)
  for path in STATE.iterdir():
    if path.name != 'wheels':
      shutil.rmtree(path) if path.is_dir() else path.unlink()
