"""
The small clusters: this machine's QA-Board server, a shared folder with qa and a project, and a scheduler in containers.
run.py checks things on them.
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
# Mounted at the same path in the containers: what `qa` prints is right on both sides
WORK = HERE / '.work'
VENV, PYTHONS, HOME = WORK / 'venv', WORK / 'python', WORK / 'home'
PROJECT = HOME / 'image-pipeline'
SERVER_PORT = int(os.environ.get('REALWORLD_PORT', 5171))
SERVER = f"http://localhost:{SERVER_PORT}"
# as whom jobs run. Schedulers refuse root
ALICE_UID = os.getuid() or 1000


def sh(*command, check=True, **kwargs):
  kwargs = {"text": True, "capture_output": True, **kwargs}
  result = subprocess.run([str(c) for c in command], **kwargs)
  if check and result.returncode:
    raise RuntimeError(f"`{shlex.join(map(str, command))}` failed ({result.returncode}):\n{(result.stdout or '')[-3000:]}\n{(result.stderr or '')[-3000:]}")
  return result


def say(message):
  print(f"\033[2m{time.strftime('%H:%M:%S')}\033[0m {message}", flush=True)


# --- the server ---------------------------------------------------------------------------------------------------------
class Server:
  """tests/scripts/dev.py's: the real backend and its PostgreSQL. We stop it only if we started it"""
  def __init__(self, tools: Path):
    self.tools = tools  # scancel, qdel... for the server, in front of its PATH
    self.started = False

  def up(self):
    if self.answers():
      say(f"QA-Board already answers at {SERVER}")
    else:
      say(f"starting QA-Board at {SERVER}")
      env = {**os.environ, 'PATH': f"{self.tools}:{os.environ['PATH']}"}
      sh('uv', 'run', REPO / 'tests/scripts/dev.py', 'up', '--no-web', '--port', SERVER_PORT, '--web-port', SERVER_PORT + 10, env=env)
      self.started = True
    self.token = (REPO / '.dev/token').read_text().strip()

  def answers(self):
    try:
      with urllib.request.urlopen(f"{SERVER}/api/v1/health", timeout=20) as r:
        return r.status == 200
    except OSError:
      return False

  def api(self, path, method='GET', body=None):
    request = urllib.request.Request(f"{SERVER}/api/v1/{path}", method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={'Authorization': f'Bearer {self.token}', 'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=120) as r:
      return json.loads(r.read() or 'null')

  def file(self, url):
    """A run's JSON file, as the web app reads it"""
    with urllib.request.urlopen(SERVER + urllib.parse.quote(urllib.parse.unquote(url)), timeout=60) as r:
      return json.loads(r.read())

  def down(self):
    if self.started:
      sh('uv', 'run', REPO / 'tests/scripts/dev.py', 'down', check=False)


# --- the shared folder --------------------------------------------------------------------------------------------------
def make_shared_folder():
  """A python, a venv with this checkout's qa, and alice's home, that all the cluster's machines see"""
  HOME.mkdir(parents=True, exist_ok=True)
  env = {**os.environ, 'UV_PYTHON_INSTALL_DIR': str(PYTHONS)}
  if not (VENV / 'bin/python').exists():
    say("python and a virtual environment for the cluster (once)")
    sh('uv', 'venv', '--managed-python', '--python', '3.13', VENV, env=env)
  say("installing qaboard[dask] from this checkout in it")
  sh('uv', 'pip', 'install', '--python', VENV / 'bin/python', '--reinstall-package', 'qaboard', f"{REPO}[dask]", env=env)


def owned_by_alice(path: Path):
  if os.getuid() == 0:
    sh('chown', '-R', f'{ALICE_UID}:{ALICE_UID}', path)


# --- the clusters -------------------------------------------------------------------------------------------------------
class Cluster:
  name: str               # its folder here
  nodes = ('node1', 'node2')
  login = 'login'
  others = ('controller',)
  docker_options: tuple = ()
  # folders its machines share: {name: path}
  volumes: dict = {}
  # the commands the server needs to stop batches
  server_tools: tuple = ()
  tools_user = 'root'
  # what the scheduler calls things, for the checks
  job_id_variable: str
  list_jobs: str
  cancel_job: str
  show_jobs: str  # everything it says of the jobs, to anyone
  says_memory: str
  says_refused: str
  bad_settings = {'queue': 'no-such-queue'}
  time_setting, short_time = 'walltime', '00:01:00'
  skipped: tuple = ()

  def __init__(self):
    self.prefix = f"rw-sched-{self.name}"
    self.sockets = Path(tempfile.mkdtemp(prefix='qaboard-realworld-'))
    self.sockets.chmod(0o755)
    self.forwarder = None

  def container(self, machine):
    return f"{self.prefix}-{machine}"

  @property
  def image(self):
    return f"qaboard-realworld-{self.name}"

  def build(self):
    say(f"building the image of {self.name}")
    # REALWORLD_BUILD_ARGS: e.g. `--network host --build-arg HTTPS_PROXY=...` behind a proxy
    sh('docker', 'build', '--quiet', *shlex.split(os.environ.get('REALWORLD_BUILD_ARGS', '')), '-t', self.image, HERE / self.name)

  def start(self, machine):
    role = 'node' if machine in self.nodes else machine
    sh('docker', 'run', '--detach', '--name', self.container(machine), '--hostname', machine, '--network', self.prefix,
       '--privileged', '--cgroupns', 'private', '--init', '--memory', '4g', '--shm-size', '256m',
       '-v', f'{WORK}:{WORK}', '-v', f'{HERE}/common:{HERE}/common:ro', '-v', f'{self.sockets}:/run/qaboard',
       '-e', f'ROLE={role}', '-e', f'COMMON={HERE}/common', '-e', f'PYTHON={VENV}/bin/python',
       '-e', f'ALICE_UID={ALICE_UID}', '-e', f'ALICE_HOME={HOME}', '-e', f'SERVER_PORT={SERVER_PORT}', '-e', f"MACHINES={' '.join([*self.others, self.login, *self.nodes])}",
       *[o for name, path in self.volumes.items() for o in ('-v', f'{self.prefix}-{name}:{path}')], *self.docker_options, self.image)

  def up(self):
    self.down()
    self.sockets.mkdir(exist_ok=True)
    self.forwarder = subprocess.Popen([sys.executable, str(HERE / 'common/forward.py'), 'unix', str(SERVER_PORT), str(self.sockets / 'server.sock')])
    self.build()
    sh('docker', 'network', 'create', self.prefix)
    say(f"starting {self.name}: {', '.join([*self.others, self.login, *self.nodes])}")
    for machine in (*self.others, self.login, *self.nodes):
      self.start(machine)
    self.wait_ready()

  def wait_ready(self):
    self.wait_for(self.is_ready, "the cluster to be ready", 90)

  def is_ready(self) -> bool:
    raise NotImplementedError

  def wait_for(self, condition, what, timeout, every=1.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
      try:
        if value := condition():
          return value
      except (RuntimeError, subprocess.TimeoutExpired):
        pass
      time.sleep(every)
    raise TimeoutError(f"waited {timeout}s for {what}")

  def down(self):
    if self.forwarder:
      self.forwarder.terminate()
    names = sh('docker', 'ps', '-aq', '--filter', f'name=^{self.prefix}-').stdout.split()
    if names:
      sh('docker', 'rm', '-f', '-v', *names)
    sh('docker', 'network', 'rm', self.prefix, check=False)
    for name in self.volumes:
      sh('docker', 'volume', 'rm', '-f', f'{self.prefix}-{name}')
    shutil.rmtree(self.sockets, ignore_errors=True)

  def root(self, machine, command, check=True, timeout=120):
    return sh('docker', 'exec', self.container(machine), 'bash', '-c', command, check=check, timeout=timeout)

  def alice_command(self, command, cwd=None, env=None, machine=None, tty=False):
    """`command` in alice's shell on the login node, with the virtual environment, like after `source venv/bin/activate`"""
    environment = {'PATH': f"{VENV}/bin:{self.path}", 'VIRTUAL_ENV': VENV, 'HOME': HOME, 'USER': 'alice', 'LOGNAME': 'alice', 'LANG': 'C.UTF-8',
                   'QABOARD_URL': SERVER, 'QABOARD_TOKEN': self.token, **(env or {})}
    options = [o for k, v in environment.items() for o in ('-e', f'{k}={v}')]
    return ['docker', 'exec', *(['-t'] if tty else []), '-u', 'alice', '-w', str(cwd or PROJECT), *options, self.container(machine or self.login), 'bash', '-c', command]

  path = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'
  token = ''

  def alice(self, command, check=False, timeout=300, **kwargs):
    return sh(*self.alice_command(command, **kwargs), check=check, timeout=timeout)

  def version(self) -> str:
    raise NotImplementedError

  def jobs(self) -> set[str]:
    return set(self.root(self.login, self.list_jobs).stdout.split())

  def cancel(self, job_id):
    self.alice(self.cancel_job.format(job_id), check=True)

  def kill_node(self, node):
    sh('docker', 'kill', self.container(node))

  def start_node(self, node):
    sh('docker', 'start', self.container(node))
    self.wait_ready()

  def make_server_tools(self, directory: Path):
    """The scheduler's commands for the QA-Board server, that isn't in the cluster: they run on the login node"""
    directory.mkdir(parents=True, exist_ok=True)
    for tool in directory.iterdir():
      tool.unlink()
    for tool in self.server_tools:
      script = directory / tool
      script.write_text(f'#!/bin/sh\nexec docker exec -u {self.tools_user} -e PATH={self.path} {self.container(self.login)} {tool} "$@"\n')
      script.chmod(0o755)


class Slurm(Cluster):
  name = 'slurm'
  server_tools = ('scancel',)
  job_id_variable = 'SLURM_JOB_ID'
  list_jobs = 'squeue --noheader --user alice --format=%i'
  cancel_job = 'scancel {}'
  show_jobs = 'scontrol show job --details'
  says_memory = 'out of memory: killed by the kernel'
  says_refused = r'sbatch: error: [^\\\n]*'

  def is_ready(self):
    return self.root(self.login, 'sinfo --noheader --Node --states=idle --format=%N | sort -u').stdout.split() == list(self.nodes)

  def version(self):
    return self.root(self.login, 'sinfo --version').stdout.strip().capitalize()


class Pbs(Cluster):
  name = 'pbs'
  server_tools = ('qselect', 'qdel')
  path = f"{Cluster.path}:/opt/pbs/bin"
  job_id_variable = 'PBS_JOBID'
  list_jobs = '/opt/pbs/bin/qselect -u alice'
  cancel_job = '/opt/pbs/bin/qdel {}'
  show_jobs = '/opt/pbs/bin/qstat -f'
  says_memory = 'PBS: job killed: mem'
  says_refused = r'qsub: [^\\\n]*'

  def is_ready(self):
    return self.root(self.login, '/opt/pbs/bin/pbsnodes -a | grep -c "state = free"').stdout.strip() == str(len(self.nodes))

  def version(self):
    return 'OpenPBS ' + self.root(self.login, '/opt/pbs/bin/qstat --version').stdout.split()[-1]


class GridEngine(Cluster):
  name = 'sge'
  # the cell's common folder is shared, as on most sites: qacct reads the accounting there
  volumes = {'common': '/var/lib/gridengine/default/common'}
  server_tools = ('qdel',)
  job_id_variable = 'JOB_ID'
  list_jobs = "qstat -u alice | awk '$1 ~ /^[0-9]+$/ {print $1}'"
  cancel_job = 'qdel {}'
  show_jobs = 'qstat -j "*"'
  says_memory = 'MemoryError|h_vmem limit'
  says_refused = r'Unable to run job: .*'

  def is_ready(self):
    return self.root(self.login, 'qstat -f | grep -c "short.q@node.* lx-"').stdout.strip() == str(len(self.nodes))

  def version(self):
    return self.root(self.login, 'qstat -help | head -1').stdout.strip()


class HTCondor(Cluster):
  name = 'htcondor'
  server_tools = ('condor_rm',)
  job_id_variable = '_CONDOR_JOB_AD'
  list_jobs = "condor_q -allusers -constraint 'JobStatus =!= 3 && JobStatus =!= 4' -autoformat ClusterId"
  cancel_job = 'condor_rm {}'
  show_jobs = 'condor_q -allusers -long'
  says_memory = 'memory'
  says_refused = r'Usage: condor_submit'
  bad_settings = {'submit_command_extra': ['-no-such-option']}  # it has no queues
  time_setting, short_time = 'allowed_execute_duration', 60

  def is_ready(self):
    return self.root(self.login, 'condor_status -autoformat Machine | sort -u | wc -l').stdout.strip() == str(len(self.nodes))

  def version(self):
    return 'HTCondor ' + self.root(self.login, 'condor_version').stdout.split()[1]


class Oar(Cluster):
  name = 'oar'
  server_tools = ('oardel',)
  job_id_variable = 'OAR_JOB_ID'
  list_jobs = "oarstat -u alice | awk '$1 ~ /^[0-9]+$/ {print $1}'"
  cancel_job = 'oardel {}'
  show_jobs = 'oarstat -f'
  says_refused = r'[^\\\n]*no-such-queue[^\\\n]*'
  # OAR doesn't limit jobs' memory
  skipped = ('too_much_memory',)

  def is_ready(self):
    return self.root(self.login, "oarnodes --sql \"state = 'Alive'\" | grep -c '^resource_id'").stdout.strip() == str(4 * len(self.nodes))

  def version(self):
    return self.root(self.login, 'oarsub --version').stdout.strip().replace('version', '').replace(':', '')


CLUSTERS = {c.name: c for c in (Slurm, Pbs, GridEngine, HTCondor, Oar)}
