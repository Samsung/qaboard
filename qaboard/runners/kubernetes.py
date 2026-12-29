"""
Run `qa run` commands as Kubernetes Jobs.

Each run is a pod of an Indexed Job (several runs per pod with `runs_per_pod`). The runs' commands are in a ConfigMap
owned by the Job: the pods run `sh /etc/qaboard/run-$JOB_COMPLETION_INDEX.sh`, which runs where `qa batch` runs and
writes each run's output live to <output_dir>/log.k8s.txt (pod logs vanish with the pod). While a pod is pending, `qa batch`
writes why in its runs' <output_dir>/log.pending.txt (a file of its own: the pods may run as another user), deleted when they start.
We assume the pods see the code, inputs and outputs at the same paths as the machine running `qa batch` (`mounts`),
or that the image has the code (an image per commit, `{commit}` in `image`) at `workdir`, and the runs send their
files to the server (`storage: upload`). Images per commit are looked up in their registry before pods start.

Setup: `pip install "qaboard[kubernetes]"`. We use your kubeconfig (the `context` option, or the current context),
or, in a pod without kubeconfig, the pod's ServiceAccount. `qa doctor --runner kubernetes` checks everything,
including the permissions you need in the namespace (and gives a Role to send your admins).

qaboard.yaml:
  runners:
    default: kubernetes
    kubernetes:
      namespace: algo-qa           # default: the context's namespace, else "default"
      # context: my-cluster        # kubeconfig context. Default: current
      image: registry.example.com/algo/qa-env:2026.11  # must have `qa` and your code's dependencies
      # image: registry.example.com/algo/qa:{commit}   # an image per commit, built by CI ({commit:.8}: its first 8 characters)
      # workdir: /src              # where the repository is in the image, for images with the code. Default: the same path as here
      # image_pull_secrets: [registry-creds]
      # queue: algo-gpu            # Kueue LocalQueue
      # priority_class: batch-low
      concurrency: 50              # pods at the same time, per `qa batch` (Job parallelism). 0: all
      # runs_per_pod: 1            # >1: each pod does several runs, one after the other
      # timeout: 3600              # seconds, per run (needs `timeout` from GNU coreutils in the image). 0: none
      # pod_timeout: 7200          # seconds, per pod, for all its runs (activeDeadlineSeconds). 0: none
      resources: {cpu: 4, memory: 16Gi}  # requests. memory and extended resources (nvidia.com/gpu) also as limits
      # node_selector: {pool: gpu}
      # tolerations: [{key: nvidia.com/gpu, operator: Exists, effect: NoSchedule}]
      # run_as: user               # user (default): your UID/GID/groups, never root | image | {uid: 1000, gid: 1000, groups: [...]}
      # run_as_non_root: true      # with run_as: image, refuse images that run as root
      # service_account: qa-runs   # the pods' ServiceAccount
      mounts:                      # the shared filesystem, at the same paths in the pods. Optional: read_only, sub_path
        - {path: /algo, pvc: algo-nfs}
        # - {path: /home, nfs: {server: nas1, path: /export/home}}
        # - {path: /data, host_path: /data}
      # env: {OMP_NUM_THREADS: "4"}
      # forward_env: true          # qa's environment, minus secrets and host-specific variables (PATH, HOME, locale...)
      # job_template: k8s/qa-job.yaml  # a batch/v1 Job, merged with what QA-Board generates (see job_body)
      # ttl_seconds_after_finished: 86400

Notes:
- Secrets (variables named like *TOKEN*, *SECRET*...) are not forwarded: the environment is stored in a ConfigMap.
  To give runs a QA-Board token, use a Kubernetes Secret in `job_template` (env.valueFrom.secretKeyRef).
- HOME is yours if it's under `mounts`, else /tmp. USER/LOGNAME are yours: pods' UIDs rarely are in the image's /etc/passwd.
  CA bundle variables (SSL_CERT_FILE...) are forwarded only if under `mounts`, proxies on localhost are not.
- Names and labels: Jobs are named qa-<command_id[:8]>-<random>-<group>-<chunk> (the random part is per `qa batch`:
  a command id can be reused, e.g. by `qa optimize`), labeled app.kubernetes.io/managed-by=qaboard, qaboard.io/command-id,
  qaboard.io/user and qaboard.io/project (detached jobs, e.g. the server's drivers, also qaboard.io/role=driver).
  Stopping a batch deletes the Jobs with its command-id.
  They're annotated with qaboard.io/invocation, a nonce per create: a 409 AlreadyExists is ours only if it's the same.
"""
import os
import re
import sys
import math
import json
import time
import shlex
import shutil
import signal
import uuid
from pathlib import Path
from copy import deepcopy
from dataclasses import dataclass, field, fields, replace
from typing import Any
from collections.abc import Iterable, Iterator

from .. import stopped, ui
from .base import BaseRunner
from .job import Job
from .env import forwarded_env
from .labels import label_value
from .registry import commit_image, has_commit, image_exists
from ..run import RunContext
from ..checks import Check, OK, WARNING, ERROR, SKIPPED


@dataclass
class KubernetesOptions:
  namespace: str | None = None
  context: str | None = None
  # {commit} (or {commit:.8}) is replaced by the commit's id: an image per commit (registry.py)
  image: str | None = None
  # Where the repository is in the image: runs `cd` there, not to where `qa batch` runs. For images with the code.
  workdir: str | None = None
  image_pull_secrets: list[str] = field(default_factory=list)
  # Kueue LocalQueue
  queue: str | None = None
  priority_class: str | None = None
  # Max number of pods of a `qa batch` running at the same time (Job parallelism). 0: all.
  concurrency: int = 0
  runs_per_pod: int = 1
  # seconds, per run, enforced in the pod by `timeout` (GNU coreutils). 0: none
  timeout: float = 0
  # seconds, per pod, for all its runs (activeDeadlineSeconds). 0: none
  pod_timeout: float = 0
  resources: dict[str, Any] = field(default_factory=dict)
  node_selector: dict[str, str] = field(default_factory=dict)
  tolerations: list[dict[str, Any]] = field(default_factory=list)
  # "user" | "image" | {"uid": 1000, "gid": 1000, "groups": [...]}
  run_as: str | dict[str, Any] = 'user'
  # e.g. with run_as: image, refuse images that run as root
  run_as_non_root: bool = False
  service_account: str | None = None
  # [{"path": "/algo", "pvc": "algo-nfs"} | {"path", "nfs": {"server", "path"}} | {"path", "host_path": "/algo"}], with optional read_only, sub_path
  mounts: list[dict[str, Any]] = field(default_factory=list)
  env: dict[str, Any] = field(default_factory=dict)
  forward_env: bool = True
  # Path to a batch/v1 Job YAML
  job_template: str | None = None
  ttl_seconds_after_finished: int = 86400
  # How long API calls are retried on errors that pass (429, 5xx, network). The server uses less.
  api_retry_seconds: float = 300
  # Set by `qa batch`
  command_id: str = ''
  batch_dir: str | None = None
  user: str | None = None
  project: str | None = None
  # the commit, for {commit} in `image`, and the repository's root, mapped to `workdir`
  commit: str | None = None
  repo_root: str | None = None
  # To look images per commit up in their registry, also use ~/.docker/config.json's credentials (not on the server)
  local_registry_credentials: bool = True

kubernetes_option_names = set(f.name for f in fields(KubernetesOptions))

def dict_to_KubernetesOptions(job_options: dict[str, Any]) -> KubernetesOptions:
  filtered_options = {k: v for k, v in job_options.items() if k in kubernetes_option_names and v is not None}
  # One secret, as a string
  if isinstance(filtered_options.get('image_pull_secrets'), str):
    filtered_options['image_pull_secrets'] = [filtered_options['image_pull_secrets']]
  return replace(KubernetesOptions(), **filtered_options)

# The types the options must have (YAML gives anything)
option_types: dict[str, tuple[type, ...]] = {
  'namespace': (str,), 'context': (str,), 'image': (str,), 'image_pull_secrets': (list,), 'queue': (str,),
  'priority_class': (str,), 'concurrency': (int,), 'runs_per_pod': (int,), 'timeout': (int, float),
  'pod_timeout': (int, float), 'resources': (dict,), 'node_selector': (dict,), 'tolerations': (list,),
  'run_as': (str, dict), 'run_as_non_root': (bool,), 'service_account': (str,), 'mounts': (list,), 'env': (dict,),
  'forward_env': (bool,), 'job_template': (str,), 'ttl_seconds_after_finished': (int,), 'api_retry_seconds': (int, float),
  'workdir': (str,), 'commit': (str,), 'repo_root': (str,), 'local_registry_credentials': (bool,),
}

type_names = {'str': 'a string', 'int': 'an integer', 'list': 'a list', 'dict': 'a mapping', 'bool': 'true or false'}

def option_errors(job_options: dict[str, Any]) -> dict[str, str]:
  """What is wrong with the options' types or shapes: {option name: message}"""
  errors: dict[str, str] = {}
  for name, types in option_types.items():
    value: Any = job_options.get(name)
    if value is None:
      continue
    if name == 'image_pull_secrets' and isinstance(value, str):
      value = [value]
    # bool is an int in Python
    if not isinstance(value, types) or (isinstance(value, bool) and bool not in types):
      expected = 'a number' if float in types else ' or '.join(type_names[t.__name__] for t in types)
      errors[name] = f'runners.kubernetes.{name} should be {expected}, not {value!r}.'
    elif name == 'image_pull_secrets' and isinstance(value, list) and not all(isinstance(s, str) for s in value):
      errors[name] = f'runners.kubernetes.image_pull_secrets should be a list of Secret names, not {value!r}.'
  if 'image' not in errors and job_options.get('image'):
    try:
      commit_image(job_options['image'], 'commit')
    except ValueError as e:
      errors['image'] = str(e)
  if 'workdir' not in errors and job_options.get('workdir') and not job_options['workdir'].startswith('/'):
    errors['workdir'] = f"runners.kubernetes.workdir should be an absolute path in the image, not {job_options['workdir']!r}."
  if 'resources' not in errors and job_options.get('resources'):
    try:
      resources_spec(job_options['resources'])
    except ValueError as e:
      errors['resources'] = str(e)
  return errors

def check_options(job_options: dict[str, Any]):
  """Raises a ValueError saying what is wrong with the options, if anything"""
  errors = option_errors(job_options)
  if errors:
    raise ValueError(' '.join(errors.values()) + ' Check with `qa doctor --runner kubernetes`.')

# Options that change the pods' spec. Runs that differ (e.g. per input type) go in different Jobs.
pod_option_names = (
  'image', 'image_pull_secrets', 'queue', 'priority_class', 'resources', 'node_selector', 'tolerations', 'run_as',
  'run_as_non_root', 'service_account', 'mounts', 'env', 'forward_env', 'job_template', 'ttl_seconds_after_finished',
  # not in the spec, but in the runs' scripts: one per Job
  'workdir',
)

# A ConfigMap must be under 1MiB
max_configmap_bytes = 900 * 1024
# How often we look at the Jobs while waiting
poll_interval = 5 # seconds
# ErrImagePull can be a registry hiccup, but not for that long
image_pull_grace = 300 # seconds
scripts_dir = '/etc/qaboard'
# While a run's pod is pending, why. Not in log.k8s.txt: pods may run as another user, who couldn't replace our file
pending_log_name = 'log.pending.txt'
# A nonce per create_job call, on the Job and its ConfigMap: on 409 AlreadyExists, the object is ours only if it has ours
invocation_annotation = 'qaboard.io/invocation'
# How long API calls are retried while we're stopped (Ctrl-C...): users wait
abort_retry_seconds = 15

def pending_log(log_file: str | Path) -> Path:
  """Where we write why the pod of a detached job is pending: log.txt -> log.pending.txt, driver.k8s.log -> driver.k8s.pending.log"""
  log_file = Path(log_file)
  return log_file.with_name(f'{log_file.stem}.pending{log_file.suffix}')

def install_hint() -> str:
  return 'pip install "qaboard[kubernetes]"   # or: uv add "qaboard[kubernetes]"'

def import_kubernetes():
  try:
    import kubernetes
  except ImportError:
    raise Exception(f'The kubernetes runner needs the kubernetes Python client: {install_hint()}') from None
  return kubernetes


###
### Names and labels
###
def dns_name(value: str) -> str:
  """A valid object name (DNS label, so that it works for Jobs: their pods get a label with it)."""
  value = re.sub(r'[^a-z0-9-]+', '-', value.lower())[:63]
  return value.strip('-')

def batch_selector(command_id: str, project: str | None = None) -> str:
  """The label selector of a batch's objects. command_id may come from untrusted input: it must already be a valid label value."""
  # valid label values are the ones label_value() keeps
  if not isinstance(command_id, str) or not command_id or label_value(command_id) != command_id:
    raise ValueError(f'Invalid command id: {command_id!r}')
  selector = f'qaboard.io/command-id={command_id}'
  if project:
    selector += f',qaboard.io/project={label_value(project)}'
  return selector

# On the Jobs of submit_detached: role=driver. The server deletes only the driver when it fails to start (stop_jobs's `role`)
role_label = 'qaboard.io/role'
driver_role = 'driver'

def object_labels(options: KubernetesOptions, role: str = '') -> dict[str, str]:
  labels = {
    'app.kubernetes.io/managed-by': 'qaboard',
    'qaboard.io/command-id': label_value(options.command_id),
    'qaboard.io/user': label_value(options.user or ''),
    'qaboard.io/project': label_value(options.project or ''),
    role_label: label_value(role),
  }
  return {k: v for k, v in labels.items() if v}


###
### The scripts the pods run
###
k8s_excluded_env = {
  'PATH', 'HOME', 'USER', 'LOGNAME', 'SHELL', 'TERM', 'DISPLAY', 'LANG', 'LANGUAGE', 'MAIL', 'PS1',
  'LD_LIBRARY_PATH', 'VIRTUAL_ENV', 'PYTHONHOME', 'KUBECONFIG',
}
k8s_excluded_env_prefixes = ('LC_', 'XDG_', 'SSH_', 'KUBERNETES_', 'CONDA_', 'DBUS_')
# Paths: forwarded only if the pods see them (another image's python would also break on our PYTHONPATH)
path_env = ('SSL_CERT_FILE', 'SSL_CERT_DIR', 'REQUESTS_CA_BUNDLE', 'CURL_CA_BUNDLE', 'PIP_CERT', 'NODE_EXTRA_CA_CERTS', 'GIT_SSL_CAINFO', 'AWS_CA_BUNDLE', 'PYTHONPATH')
proxy_env = ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY')

def run_env(options: KubernetesOptions, keep_secrets: bool = False) -> dict[str, str]:
  """
  The runs' environment. The pods run another image: what is specific to our machine (PATH, locale...) stays here.
  From lowest to highest precedence: qa's environment (forward_env), what pods need (headless, UTF-8, HOME, USER), `env`.
  `keep_secrets`: when it isn't stored in a ConfigMap (e.g. dask tasks).
  """
  def is_shared(path: str) -> bool:
    return any(is_under(path, m.get('path', '')) for m in options.mounts)
  env: dict[str, str] = {}
  if options.forward_env:
    for k, v in forwarded_env(k8s_excluded_env, k8s_excluded_env_prefixes, keep_secrets=keep_secrets).items():
      if k in path_env and not all(is_shared(p) for p in v.split(os.pathsep) if p):
        continue
      # e.g. a proxy on our machine
      if k.upper() in proxy_env and re.search(r'//(localhost|127\.|\[::1\])', v):
        continue
      env[k] = v
  home = os.environ.get('HOME', '')
  user = options.user or os.environ.get('USER') or os.environ.get('LOGNAME')
  if not user and options.forward_env:
    import getpass
    try:
      user = getpass.getuser()
    except Exception:
      pass
  env.update({
    # click needs a UTF-8 locale, C.UTF-8 is in all images
    'LANG': 'C.UTF-8',
    'LC_ALL': 'C.UTF-8',
    # Runs are headless, e.g. even if we use MPLBACKEND=MacOSX
    'MPLBACKEND': 'agg',
    # The pods' user often has no home: tools would fail writing their caches in /
    'HOME': home if options.forward_env and home and is_shared(home) else '/tmp',
    # Nor an entry in the image's /etc/passwd: without them, getpass.getuser() fails (qa uses it)
    **({'USER': user, 'LOGNAME': user} if user else {}),
  })
  env.pop('DISPLAY', None)
  env.update({k: str(v) for k, v in options.env.items()})
  return env

def is_under(path: str, directory: str) -> bool:
  directory = directory.rstrip('/')
  return bool(directory) and (path == directory or path.startswith(directory + '/'))

def logical_path(path: str | Path) -> str:
  """
  `path`, absolute, as the user sees it: with symlinks of $PWD kept. The pods see the mounts' paths, e.g. /algo,
  while qa may have resolved it to where it points (/nfs2/algo). If none of $PWD's folders leads there, `path` as is.
  """
  path = os.path.abspath(str(path))
  pwd = os.environ.get('PWD')
  if not pwd or not os.path.isabs(pwd):
    return path
  candidate = os.path.normpath(pwd)
  while True:
    real = os.path.realpath(candidate)
    if real != candidate and real != '/' and (path == real or path.startswith(real + '/')):
      return candidate + path[len(real):]
    parent = os.path.dirname(candidate)
    if parent == candidate:
      return path
    candidate = parent

def env_script(env: dict[str, str]) -> str:
  lines = [f'export {k}={shlex.quote(v)}' for k, v in sorted(env.items()) if re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', k)]
  return '\n'.join(lines) + '\n'

def redirect_output(log_file: str, pending_file: str) -> list[str]:
  """
  sh lines that send the rest of the script's output to `log_file`, or exit 1 saying why on stderr (in the pod's logs).
  We check first: a failed `exec >` exits sh (POSIX), but not bash, which would go on with the output lost.
  Then `pending_file`, what `qa batch` wrote while the pod was pending, is obsolete.
  """
  quoted = shlex.quote(log_file)
  fail = f'{{ echo "[qaboard] ERROR: can not write" {quoted}" as uid $(id -u), gid $(id -g): is it under runners.kubernetes.mounts, and writable by this user?" >&2; exit 1; }}'
  return [
    f'mkdir -p {shlex.quote(os.path.dirname(log_file) or ".")} 2>/dev/null || {fail}',
    f'( : > {quoted} ) 2>/dev/null || {fail}',
    f'exec > {quoted} 2>&1',
    f'rm -f {shlex.quote(pending_file)} 2>/dev/null',
  ]

def detached_files(files: dict[str, str]) -> tuple[dict[str, str], list[str]]:
  """
  `files` ({absolute path in the pod: content}) as ConfigMap entries (file-<i>), and the sh lines that copy them
  there, or exit 1 saying why.
  """
  data, lines = {}, []
  for i, (path, content) in enumerate(files.items()):
    if not os.path.isabs(path):
      raise ValueError(f"Files of detached jobs need absolute paths, not {path!r}")
    data[f'file-{i}'] = content
    lines.append(f'path={shlex.quote(path)}; mkdir -p "$(dirname "$path")" && cp "$(dirname "$0")/file-{i}" "$path" '
                 '|| { echo "[qaboard] ERROR: can not write $path as uid $(id -u), gid $(id -g)" >&2; exit 1; }')
  return data, lines

# sh: is `timeout` GNU coreutils' (`timeout (GNU coreutils) 9.4`, or uutils'), not e.g. BusyBox's?
has_coreutils_timeout = 'timeout --version 2>/dev/null | grep -q coreutils'
timeout_missing = "runners.kubernetes.timeout needs the timeout command of GNU coreutils in the image, not BusyBox's"

def run_script(runs: list[dict[str, Any]]) -> str:
  """
  Runs a pod's runs one after the other, each with its output live in <output_dir>/log.k8s.txt, even if one fails.
  Fails if any failed. `runs`: [{"command", "cwd", "output_dir", "timeout"}], with `timeout` in seconds (0: none).
  With "artifacts": {"project", "commit"}, `cwd` and `output_dir` are relative to the commit's artifacts, fetched from
  QA-Board first (`qa fetch-artifacts`, once per cache: the other runs of the pod find them there).
  Only needs a POSIX sh, and for runs with a timeout, `timeout` from GNU coreutils.
  Note: `qa run` cleans its output directory but keeps the file its output goes to.

  Stopped runs: the script is the pod's PID 1, which Kubernetes stops with SIGTERM. It sends SIGTERM to its process
  group, so that `qa run` and what it started get it as with Ctrl+C in a terminal, and to `timeout`, which has its own
  process group and forwards it to it. Then it waits for the run, which ends as failed, and exits without starting
  the next ones. In pods, $$ is 1 and `kill -- -1` signals every process of the pod, `timeout`'s group too: `qa run`
  gets SIGTERM twice, and ignores the second while it saves that the run failed (utils.interrupted_by_sigterm).
  - Each run is a subshell in the background: `wait` returns when a trapped signal arrives, a foreground command
    wouldn't let the trap run before it ends.
  - The shells between us and `qa run` (the subshell, `sh -c` under `timeout`; sh doesn't always `exec` the last
    command) catch SIGTERM to exit once their command ends (sh runs traps after it), rather than first: we'd exit, and
    the pod's end would kill `qa run` before it says the run failed. And they don't go on with the next commands.
  - The same on SIGINT: background commands of sh ignore SIGINT, and some shells (dash) can't undo it, so we send
    SIGTERM too. Their stdin is /dev/null, as in pods.
  """
  wait_then_exit = 'trap "exit 143" TERM'
  lines = [
    '#!/bin/sh',
    '# QA-Board runs, see qaboard/runners/kubernetes.py',
    '. "$(dirname "$0")/env.sh"',
    'failed=0 pid= stopped=',
    '# Kubernetes stops pods with SIGTERM to their PID 1, this script: we forward it to the run (see run_script)',
    'stop() { [ -z "$stopped" ] || return 0; stopped=$1; kill -s TERM -- "-$$" 2>/dev/null; [ -z "$pid" ] || kill -s TERM "$pid" 2>/dev/null; }',
    "trap 'stop TERM' TERM",
    "trap 'stop INT' INT",
  ]
  for index, run in enumerate(runs, start=1):
    output_dir = run.get('output_dir')
    name = shlex.quote(output_dir or run['command'])
    timeout = int(math.ceil(float(run.get('timeout') or 0)))
    log_file = os.path.join(output_dir, 'log.k8s.txt') if output_dir else None
    lines.append(f'echo "[qaboard] run {index}/{len(runs)}:" {name}')
    lines.append('(')
    lines.append(f'  {wait_then_exit}')
    artifacts = run.get('artifacts')
    if artifacts:
      # the paths are relative to the copy
      fetch = f"qa fetch-artifacts --project {shlex.quote(artifacts['project'])} --commit {shlex.quote(artifacts['commit'])} --root"
      lines.append(f'  artifacts="$({fetch})" && cd "$artifacts" || {{ echo "[qaboard] ERROR: could not fetch the commit\'s artifacts from QA-Board: does the image have qa, and can it reach the server?" >&2; exit 1; }}')
    if output_dir and log_file:
      lines.extend(f'  {line}' for line in redirect_output(log_file, os.path.join(output_dir, pending_log_name)))
    lines.append(f'  cd {shlex.quote(run["cwd"])} || {{ echo "[qaboard] ERROR: can not cd to" {shlex.quote(run["cwd"])}": is it under runners.kubernetes.mounts, or in the image (workdir)?" >&2; exit 1; }}')
    if timeout > 0:
      # coreutils' timeout signals the process group (qa run and what it started), and kills it if it's still there
      # 60s later. Not BusyBox's: it may accept -k, but signals only its child, and its exit code isn't always 124
      lines.append(f'  {has_coreutils_timeout} || {{ echo "[qaboard] ERROR: {timeout_missing}" >&2; exit 1; }}')
      # exec: `pid` is timeout's
      command = shlex.quote(f'{wait_then_exit}; {run["command"]}')
      lines.append(f'  exec timeout -k 60 {timeout} sh -c {command}')
    else:
      lines.append(f'  {run["command"]}')
    lines.append(') &')
    # a signal that came before `pid` was set
    lines.append('pid=$!; [ -z "$stopped" ] || kill -s TERM "$pid" 2>/dev/null')
    # `wait` returns early when a trapped signal arrives: we wait again until the run is over
    lines.append('while :; do wait "$pid"; code=$?; kill -0 "$pid" 2>/dev/null || break; done; pid=')
    # a stopped run failed because we stopped it, whatever it returned: some versions of timeout exit 124 on SIGTERM
    lines.append('if [ -n "$stopped" ] && [ "$code" -ne 0 ]; then code=143; fi')
    if timeout > 0:
      timed_out = shlex.quote(f'[qaboard] ERROR: the run timed out after {timeout}s (runners.kubernetes.timeout)')
      to = f'>> {shlex.quote(log_file)} 2>/dev/null' if log_file else '>&2'
      lines.append(f'if [ "$code" -eq 124 ]; then echo {timed_out} {to}; fi')
    lines.append(f'if [ "$code" -ne 0 ]; then failed=$((failed + 1)); echo "[qaboard] run {index}/{len(runs)} failed with exit code $code:" {name}; fi')
    lines.append(f'if [ -n "$stopped" ]; then echo "[qaboard] stopped by SIG$stopped during run {index}/{len(runs)}"; [ "$stopped" = INT ] && exit 130; exit 143; fi')
  lines.append('[ "$failed" -eq 0 ]')
  return '\n'.join(lines) + '\n'

def in_pods(path: str | Path, options: KubernetesOptions) -> str:
  """
  Where the pods see `path` (a path here): the same path, except with `workdir` (the image has the code), where
  what is in the repository is under `workdir`.
  """
  path = logical_path(path)
  if options.workdir and options.repo_root:
    root = logical_path(options.repo_root)
    if is_under(path, root):
      return options.workdir.rstrip('/') + path[len(root.rstrip('/')):] if path != root else options.workdir
  return path

def fetched_artifacts(cwd: str) -> dict[str, Any] | None:
  """Where a commit's artifacts fetched from QA-Board are, if `cwd` is in them (qaboard/commit_artifacts.py)"""
  from ..commit_artifacts import read_marker
  marker = read_marker(Path(cwd))
  return marker if marker and marker.get('project') and marker.get('commit') else None

def job_to_run(job: Job, options: KubernetesOptions | None = None) -> dict[str, Any]:
  options = options or dict_to_KubernetesOptions(job.run_context.job_options)
  output_dir = job.run_context.output_dir
  run = {
    "command": job.run_context.command or 'echo OK',
    # Like other runners, we run where `qa batch` runs: the root of the project (it changes directory there).
    # Commands start with "cd {subproject}" if needed. The paths are the ones the pods see, not resolved.
    "cwd": in_pods(os.getcwd(), options),
    "output_dir": in_pods(output_dir, options) if output_dir else None,
    # seconds, 0: none. Per run: runs can have their own (e.g. per input type)
    "timeout": job.run_context.job_options.get('timeout') or 0,
  }
  # `qa batch` in a commit's artifacts it fetched from QA-Board (a batch the server started, without a shared storage):
  # its pods fetch them too, and run in their copy. Not with `workdir`: the image has the code
  fetched = fetched_artifacts(os.getcwd()) if not options.workdir else None
  if fetched:
    root = fetched['root']
    relative = lambda path: os.path.relpath(path, root) if is_under(os.path.abspath(path), root) else None
    cwd, output = relative(os.getcwd()), relative(output_dir) if output_dir else None
    if cwd is not None and (output_dir is None or output is not None):
      run.update(cwd=cwd, output_dir=output, artifacts={"project": fetched['project'], "commit": fetched['commit']})
  return run


###
### Specs
###
def deep_merge(base: Any, override: Any) -> Any:
  """
  `override` merged into `base`:
  - dicts are merged key by key,
  - lists of named objects (containers, volumes, env...) are merged by name,
  - other lists of objects (tolerations...) are concatenated,
  - otherwise (values, lists of strings like a command) `override` wins.
  """
  if isinstance(base, dict) and isinstance(override, dict):
    merged = dict(base)
    for k, v in override.items():
      merged[k] = deep_merge(base[k], v) if k in base else deepcopy(v)
    return merged
  if isinstance(base, list) and isinstance(override, list) and all(isinstance(x, dict) for x in base + override):
    if all('name' in x for x in base + override):
      merged_list = [dict(x) for x in base]
      for item in override:
        index = next((i for i, x in enumerate(merged_list) if x['name'] == item['name']), None)
        if index is None:
          merged_list.append(deepcopy(item))
        else:
          merged_list[index] = deep_merge(merged_list[index], item)
      return merged_list
    return [*base, *[deepcopy(x) for x in override if x not in base]]
  return deepcopy(override)

def load_job_template(path: str | None) -> dict[str, Any]:
  if not path:
    return {}
  import yaml
  try:
    with open(path, encoding='utf-8') as f:
      template = yaml.safe_load(f) or {}
  except OSError as e:
    raise Exception(f"Can't read runners.kubernetes.job_template ({e}). Relative paths are relative to the project's root.") from None
  if not isinstance(template, dict):
    raise Exception(f'runners.kubernetes.job_template ({path}) must be a batch/v1 Job, as YAML.')
  return template

def run_as_ids(run_as: str | dict[str, Any]) -> tuple[int | None, int | None, list[int]]:
  """(uid, gid, supplemental groups) the pods run as. None: the image's."""
  if run_as == 'image':
    return None, None, []
  if run_as == 'user':
    if not hasattr(os, 'getuid'):
      raise Exception('runners.kubernetes.run_as: "user" needs a POSIX system. Use run_as: image, or {uid: ..., gid: ...}.')
    uid = os.getuid()
    if uid == 0:
      raise Exception('runners.kubernetes.run_as is "user" but you are root: we never start pods as root. Use run_as: image (the image\'s user), or {uid: ..., gid: ...}.')
    gid = os.getgid()
    return uid, gid, sorted(set(g for g in os.getgroups() if g != 0))
  if isinstance(run_as, dict) and 'uid' in run_as:
    explicit_gid = run_as.get('gid')
    return int(run_as['uid']), int(explicit_gid) if explicit_gid is not None else None, [int(g) for g in run_as.get('groups') or []]
  raise Exception(f'Unknown runners.kubernetes.run_as: {run_as!r}. Use "user", "image" or {{uid: 1000, gid: 1000}}.')

def security_context(run_as: str | dict[str, Any] | None) -> dict[str, Any]:
  """The pod's securityContext for `run_as`. We never set fsGroup: it would chown the shared volumes."""
  uid, gid, groups = run_as_ids(run_as or 'user')
  context: dict[str, Any] = {}
  if uid is not None:
    context.update({'runAsUser': uid, 'runAsNonRoot': uid != 0})
  if gid is not None:
    context['runAsGroup'] = gid
  if groups:
    context['supplementalGroups'] = groups
  return context

# What the "restricted" Pod Security Standard needs, it doesn't get in the way of `qa run`. Also for Dask's pods.
pod_security_defaults: dict[str, Any] = {'seccompProfile': {'type': 'RuntimeDefault'}}
container_security_defaults: dict[str, Any] = {'allowPrivilegeEscalation': False, 'capabilities': {'drop': ['ALL']}}

def pod_security_context(run_as: str | dict[str, Any] | None, run_as_non_root: bool = False) -> dict[str, Any]:
  """The pods' securityContext: the defaults, and who they run as (`run_as`, `run_as_non_root`)"""
  context = {**deepcopy(pod_security_defaults), **security_context(run_as)}
  if run_as_non_root:
    context['runAsNonRoot'] = True
  return context

resources_usage = 'Use requests, e.g. {cpu: 4, memory: 16Gi, nvidia.com/gpu: 1} (memory and extended resources are also limits), or {requests: {cpu: 4, memory: 16Gi}, limits: {memory: 32Gi}}.'

def resources_spec(resources: dict[str, Any] | None) -> dict[str, Any]:
  """
  {cpu: 4, memory: 16Gi, nvidia.com/gpu: 1} are requests, and all but cpu also limits.
  {requests: {...}, limits: {...}} are used as they are. Anything else (e.g. both forms) raises a ValueError.
  """
  if not resources:
    return {}
  if not isinstance(resources, dict):
    raise ValueError(f'runners.kubernetes.resources: {resources!r} is not a mapping. {resources_usage}')
  def quantities(values: Any, what: str) -> dict[str, str]:
    if not isinstance(values, dict) or not all(isinstance(v, (str, int, float)) and not isinstance(v, bool) for v in values.values()):
      raise ValueError(f'runners.kubernetes.resources{what}: {values!r} should map resource names to quantities. {resources_usage}')
    return {str(k): str(v) for k, v in values.items()}
  explicit = {'requests', 'limits'} & set(resources)
  if explicit:
    if set(resources) != explicit:
      others = ', '.join(sorted(str(k) for k in set(resources) - explicit))
      raise ValueError(f'runners.kubernetes.resources mixes requests ({others}) with `{"`, `".join(sorted(explicit))}`. {resources_usage}')
    return {k: quantities(resources[k], f'.{k}') for k in ('requests', 'limits') if k in resources}
  requests = quantities(resources, '')
  # Memory over the request gets the pod OOM-killed anyway, better know it. Extended resources need limits.
  limits = {k: v for k, v in requests.items() if k != 'cpu'}
  return {'requests': requests, **({'limits': limits} if limits else {})}

mount_keys = {'path', 'pvc', 'nfs', 'host_path', 'read_only', 'sub_path'}

def mounts_spec(mounts: list[dict[str, Any]] | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
  """
  The shared filesystem, at the same paths in the pods: [{path, pvc | nfs: {server, path} | host_path, read_only, sub_path}]
  -> volumes, volumeMounts. Other keys are refused: mounts are the only volumes options can add.
  """
  volumes, volume_mounts = [], []
  for index, mount in enumerate(mounts or []):
    usage = f'runners.kubernetes.mounts[{index}]: {mount!r} needs an absolute `path`, and one of `pvc`, `nfs: {{server, path}}` or `host_path`'
    if not isinstance(mount, dict):
      raise ValueError(usage)
    unknown = set(mount) - mount_keys
    if unknown:
      raise ValueError(f"{usage}. Unknown: {', '.join(sorted(unknown))}.")
    sources = [k for k in ('pvc', 'nfs', 'host_path') if mount.get(k)]
    nfs = mount.get('nfs')
    if len(sources) != 1 or not str(mount.get('path', '')).startswith('/') or (nfs and not (isinstance(nfs, dict) and set(nfs) == {'server', 'path'})):
      raise ValueError(usage + '.')
    volume: dict[str, Any] = {'name': f'qa-mount-{index}'}
    if mount.get('pvc'):
      volume['persistentVolumeClaim'] = {'claimName': str(mount['pvc'])}
    elif nfs:
      volume['nfs'] = {'server': str(nfs['server']), 'path': str(nfs['path'])}
    else:
      volume['hostPath'] = {'path': str(mount['host_path'])}
    volumes.append(volume)
    volume_mounts.append({
      'name': volume['name'], 'mountPath': mount['path'],
      **({'readOnly': True} if mount.get('read_only') else {}),
      **({'subPath': str(mount['sub_path'])} if mount.get('sub_path') else {}),
    })
  return volumes, volume_mounts

def job_body(options: KubernetesOptions, name: str, namespace: str, command: list[str], completions: int = 1, indexed: bool = False, deadline: float = 0, invocation: str = '', role: str = '') -> dict[str, Any]:
  """
  The Job we create. With a `job_template`, from lowest to highest precedence:
  1. QA-Board's defaults: no retries (except when pods are evicted), TTL, a restricted-compatible security context...
  2. the template: it can change any of those defaults, and add anything (init containers, env from Secrets, affinity...),
  3. what the qaboard.yaml options set (image, resources, run_as, mounts...),
  4. what QA-Board must control: name, our labels, the command, completions/parallelism, the scripts' ConfigMap.
  Objects are merged recursively, lists of named objects (containers, volumes, env) by name. Our container is the
  template's first container.
  `deadline`: the pods' activeDeadlineSeconds (0: none). `invocation`: our nonce for this create, see create_job.
  `role`: the `role_label`, e.g. "driver" for submit_detached.
  """
  template = load_job_template(options.job_template)
  template_containers = template.get('spec', {}).get('template', {}).get('spec', {}).get('containers') or []
  container_name = template_containers[0].get('name', 'qa') if template_containers else 'qa'
  labels = object_labels(options, role)

  pod_failure_policy = {'rules': [
    # Evicted or preempted pods (node drained, Kueue preemption...) are retried
    {'action': 'Ignore', 'onPodConditions': [{'type': 'DisruptionTarget'}]},
  ]}
  defaults = {
    'spec': {
      **({'backoffLimitPerIndex': 0} if indexed else {'backoffLimit': 0}),
      'podFailurePolicy': pod_failure_policy,
      'ttlSecondsAfterFinished': options.ttl_seconds_after_finished,
      'template': {'spec': {
        'restartPolicy': 'Never',
        'securityContext': deepcopy(pod_security_defaults),
        'containers': [{
          'name': container_name,
          'securityContext': deepcopy(container_security_defaults),
        }],
      }},
    },
  }

  run_as = security_context(options.run_as)
  if options.run_as_non_root:
    run_as['runAsNonRoot'] = True
  container: dict[str, Any] = {'name': container_name}
  if options.image:
    container['image'] = commit_image(options.image, options.commit)
  if options.resources:
    container['resources'] = resources_spec(options.resources)
  volumes, volume_mounts = mounts_spec(options.mounts)
  if volume_mounts:
    container['volumeMounts'] = volume_mounts
  pod_spec: dict[str, Any] = {'containers': [container]}
  if run_as:
    pod_spec['securityContext'] = run_as
  if volumes:
    pod_spec['volumes'] = volumes
  if options.image_pull_secrets:
    pod_spec['imagePullSecrets'] = [{'name': s} for s in options.image_pull_secrets]
  if options.node_selector:
    pod_spec['nodeSelector'] = {k: str(v) for k, v in options.node_selector.items()}
  if options.tolerations:
    pod_spec['tolerations'] = options.tolerations
  if options.priority_class:
    pod_spec['priorityClassName'] = options.priority_class
  if options.service_account:
    pod_spec['serviceAccountName'] = options.service_account
  if deadline:
    pod_spec['activeDeadlineSeconds'] = int(math.ceil(deadline))
  from_options = {'spec': {'template': {'spec': pod_spec}}}

  job_labels = {**labels, **({'kueue.x-k8s.io/queue-name': options.queue} if options.queue else {})}
  controlled: dict[str, Any] = {
    'apiVersion': 'batch/v1',
    'kind': 'Job',
    'metadata': {'name': name, 'namespace': namespace, 'labels': job_labels, **invocation_annotations(invocation)},
    'spec': {
      'completions': completions,
      'template': {
        'metadata': {'labels': labels},
        'spec': {
          'containers': [{
            'name': container_name,
            'command': command,
            'args': [],
            'volumeMounts': [{'name': 'qaboard-scripts', 'mountPath': scripts_dir, 'readOnly': True}],
          }],
          'volumes': [{'name': 'qaboard-scripts', 'configMap': {'name': name}}],
        },
      },
    },
  }
  if indexed:
    controlled['spec'] = {**controlled['spec'], 'completionMode': 'Indexed', 'maxFailedIndexes': completions}
  merged = deep_merge(deep_merge(deep_merge(defaults, template), from_options), controlled)
  if 'image' not in merged['spec']['template']['spec']['containers'][0]:
    raise Exception('Set runners.kubernetes.image in qaboard.yaml: an image with `qa` and what your code needs.')
  return merged

def invocation_annotations(invocation: str) -> dict[str, Any]:
  return {'annotations': {invocation_annotation: invocation}} if invocation else {}

def configmap_body(name: str, namespace: str, labels: dict[str, str], data: dict[str, str], owner: dict[str, Any], invocation: str = '') -> dict[str, Any]:
  return {
    'apiVersion': 'v1', 'kind': 'ConfigMap',
    'metadata': {'name': name, 'namespace': namespace, 'labels': labels, 'ownerReferences': [owner], **invocation_annotations(invocation)},
    # What the pods run can't change
    'immutable': True,
    'data': data,
  }

def size(data: dict[str, str]) -> int:
  return sum(len(k) + len(v.encode('utf-8')) for k, v in data.items())

def chunk_pods(pods: list[list[dict[str, Any]]], env_sh: str, max_bytes: int | None = None) -> list[list[list[dict[str, Any]]]]:
  """Pods (lists of runs) by Jobs whose ConfigMap stays under max_bytes."""
  max_bytes = max_bytes or max_configmap_bytes
  chunks: list[list[list[dict[str, Any]]]] = []
  current: list[list[dict[str, Any]]] = []
  current_size = len(env_sh.encode('utf-8'))
  for pod in pods:
    pod_size = len(run_script(pod).encode('utf-8')) + 16
    if len(env_sh.encode('utf-8')) + pod_size > max_bytes:
      raise Exception(f"The commands of a pod's {len(pod)} runs are too long for Kubernetes ({pod_size // 1024} KiB in a ConfigMap, at most {max_bytes // 1024} KiB with the environment): lower runners.kubernetes.runs_per_pod, or the environment (forward_env, env).")
    if current and current_size + pod_size > max_bytes:
      chunks.append(current)
      current, current_size = [], len(env_sh.encode('utf-8'))
    current.append(pod)
    current_size += pod_size
  if current:
    chunks.append(current)
  return chunks


###
### Talking to the cluster
###
def kubeconfig_location() -> str:
  # The client reads $KUBECONFIG when it's imported: we read it when we connect
  return os.environ.get('KUBECONFIG') or '~/.kube/config'

def kubeconfig_paths() -> list[Path]:
  return [Path(p).expanduser() for p in kubeconfig_location().split(os.pathsep) if p and Path(p).expanduser().exists()]

def in_cluster() -> bool:
  """In a pod (e.g. a driver started from the web app) without kubeconfig, we use the pod's ServiceAccount"""
  return not kubeconfig_paths() and bool(os.environ.get('KUBERNETES_SERVICE_HOST'))

service_account_namespace = Path('/var/run/secrets/kubernetes.io/serviceaccount/namespace')

def kubeconfig_context(context: str | None) -> dict[str, Any]:
  """The kubeconfig's context: {"name", "context": {"cluster", "user", "namespace"}}"""
  kubernetes = import_kubernetes()
  contexts, active = kubernetes.config.list_kube_config_contexts(config_file=kubeconfig_location())
  if not context:
    return active
  for c in contexts:
    if c['name'] == context:
      return c
  raise Exception(f'No context "{context}" in your kubeconfig. Available: {", ".join(c["name"] for c in contexts)}. Fix runners.kubernetes.context.')


class Kube:
  """
  The Kubernetes API, with the results as plain dicts (like YAML).
  - Reconnects on 401: tokens expire during long batches.
  - Retries for `retry_for` seconds on errors that pass (429, 5xx, network): a batch can wait for hours.
  """
  def __init__(self, context: str | None = None, retry_for: float = 300):
    self.context = context
    self.retry_for = retry_for
    self.kubernetes = import_kubernetes()
    self.connect()

  def connect(self):
    k = self.kubernetes
    configuration = k.client.Configuration()
    if in_cluster():
      k.config.load_incluster_config(client_configuration=configuration)
      self.default_namespace = service_account_namespace.read_text().strip() if service_account_namespace.exists() else 'default'
    else:
      if not kubeconfig_paths():
        raise Exception('No kubeconfig: ask your cluster admins for one, save it as ~/.kube/config or set $KUBECONFIG. Then check with `kubectl get pods`.')
      k.config.load_kube_config(config_file=kubeconfig_location(), context=self.context, client_configuration=configuration)
      self.default_namespace = kubeconfig_context(self.context).get('context', {}).get('namespace') or 'default'
    self.host = configuration.host
    self.api_client = k.client.ApiClient(configuration)
    self.apis = {
      'core': k.client.CoreV1Api(self.api_client),
      'batch': k.client.BatchV1Api(self.api_client),
      'custom': k.client.CustomObjectsApi(self.api_client),
      'authz': k.client.AuthorizationV1Api(self.api_client),
      'authn': k.client.AuthenticationV1Api(self.api_client),
      'version': k.client.VersionApi(self.api_client),
    }

  def call(self, api: str, method: str, *args, **kwargs) -> Any:
    """Note: a create retried after a lost response can get 409 AlreadyExists: see create_job"""
    import urllib3
    deadline = time.monotonic() + self.retry_for
    delay = 1.0
    reconnected = False
    while True:
      try:
        result = getattr(self.apis[api], method)(*args, **kwargs)
        return result if isinstance(result, str) else self.api_client.sanitize_for_serialization(result)
      except self.kubernetes.client.ApiException as e:
        if e.status == 401 and not reconnected:
          self.connect()
          reconnected = True
          continue
        error = ApiError(e.status, api_error_message(e), method)
        if not (e.status == 429 or (e.status or 0) >= 500):
          raise error from None
      except (OSError, urllib3.exceptions.HTTPError) as e:
        error = ApiError(None, f'{type(e).__name__}: {e}', method)
      if time.monotonic() + delay > deadline:
        raise error
      ui.echo(f"Kubernetes API: {error}. Retrying in {delay:.0f}s...", dim=True)
      time.sleep(delay)
      delay = min(2 * delay, 30)

def connect(options: KubernetesOptions, retry_for: float | None = None) -> Kube:
  """`retry_for`: at most, how long calls are retried. Default: the `api_retry_seconds` option"""
  retry_seconds = float(options.api_retry_seconds)
  return Kube(options.context, retry_for=retry_seconds if retry_for is None else min(retry_for, retry_seconds))


# While we clean up, signals that come this soon after it started are ignored: LSF and some supervisors send SIGINT
# and SIGTERM together (see utils.ignored_signals), and only the first one meant "stop"
cleanup_signal_grace = 2 # seconds

class cleaning_up:
  """
  While we delete what we created because we're stopped or failed: API calls are retried briefly (users wait), and
  a second Ctrl-C/SIGTERM exits right away, saying how to delete what's left, unless it comes in the first
  `cleanup_signal_grace` seconds. Signals can only be handled in the main thread.
  """
  def __init__(self, kube: Kube, what: str):
    self.kube, self.what = kube, what
    self.previous_handlers: dict[int, Any] = {}

  def __enter__(self):
    self.previous_retry_for = self.kube.retry_for
    self.kube.retry_for = min(self.kube.retry_for, abort_retry_seconds)
    started = time.monotonic()
    def exit_now(_signo=None, _stackframe=None):
      if time.monotonic() - started < cleanup_signal_grace:
        return
      sys.stderr.write(f"\nStopped before the cleanup was done. To delete what is left: {self.what}\n")
      sys.stderr.flush()
      os._exit(1)
    try:
      self.previous_handlers = {s: signal.signal(s, exit_now) for s in (signal.SIGINT, signal.SIGTERM)}
    except ValueError: # not in the main thread
      self.previous_handlers = {}
    return self

  def __exit__(self, *exc_info):
    self.kube.retry_for = self.previous_retry_for
    for s, handler in self.previous_handlers.items():
      signal.signal(s, handler)
    return False

def delete_batch_jobs(kube: Kube, created: list['BatchJob'], selector: str):
  """Deletes the Jobs we created, quickly"""
  namespaces = sorted(set(j.namespace for j in created))
  with cleaning_up(kube, '; '.join(f'kubectl delete jobs -n {n} -l {selector}' for n in namespaces)):
    for j in created:
      delete_jobs(kube, j.namespace, [j.name])


class ApiError(Exception):
  def __init__(self, status: int | None, message: str, method: str = ''):
    super().__init__(f'{method}: {status} {message}' if method else f'{status} {message}')
    self.status = status
    self.message = message

def api_error_message(e) -> str:
  try:
    return json.loads(e.body)['message']
  except Exception:
    return str(e.reason)

def namespace_of(kube: Kube, options: KubernetesOptions) -> str:
  return options.namespace or kube.default_namespace

def batch_target(job_options: dict[str, Any]) -> dict[str, str]:
  """Where a batch's Jobs are: {"namespace", "context"}, so that the server can stop it. Reads the kubeconfig, no network."""
  options = dict_to_KubernetesOptions(job_options)
  target = {'context': options.context} if options.context else {}
  namespace = options.namespace
  if not namespace:
    try:
      if in_cluster():
        namespace = service_account_namespace.read_text().strip()
      else:
        namespace = kubeconfig_context(options.context).get('context', {}).get('namespace') or 'default'
    except Exception:
      pass # `qa batch` will say what's wrong
  return {**target, **({'namespace': namespace} if namespace else {})}


###
### Why pods are pending
###
@dataclass
class Finding:
  # The Job, and the pod's completion index, or None if about the whole Job (e.g. it can't create pods)
  job: str
  index: int | None
  reason: str
  message: str
  hint: str
  fatal: bool = False
  # The pod it's about, if any
  pod_uid: str | None = None
  # For how long it's been failing (image pulls), shown but not in `hint`: what we print once must not change
  failing_minutes: int | None = None

  def __str__(self):
    where = f'{self.job}' + (f' (pod {self.index})' if self.index is not None else '')
    hint = ' '.join(part for part in (self.hint, f'Failing for {self.failing_minutes} minutes.' if self.failing_minutes is not None else '') if part)
    return f'{where}: {self.reason}: {self.message}' + (f'\n  → {hint}' if hint else '')

  def key(self) -> tuple[str, str, bool]:
    """What it says, without what changes as it goes on: we print and log each once"""
    return (self.reason, self.hint or self.message, self.fatal)

image_pull_reasons = ('ErrImagePull', 'ImagePullBackOff')

def parse_quantity(quantity: str) -> float:
  """A Kubernetes quantity: 4, 500m, 16Gi, 1e3..."""
  suffixes = {'m': 1e-3, 'k': 1e3, 'M': 1e6, 'G': 1e9, 'T': 1e12, 'P': 1e15, 'E': 1e18,
              'Ki': 2**10, 'Mi': 2**20, 'Gi': 2**30, 'Ti': 2**40, 'Pi': 2**50, 'Ei': 2**60}
  match = re.fullmatch(r'([0-9.eE+-]+?)(m|k|M|G|T|P|E|Ki|Mi|Gi|Ti|Pi|Ei)?', quantity.strip())
  if not match:
    raise ValueError(quantity)
  return float(match.group(1)) * suffixes.get(match.group(2) or '', 1)

def quota_never_fits(message: str) -> list[str]:
  """
  The resources a pod requests above what the quota allows at all, from an "exceeded quota" message, e.g.
  'exceeded quota: compute, requested: limits.memory=16Gi,requests.cpu=4, used: requests.cpu=0, limited: requests.cpu=2'
  """
  match = re.search(r'requested: (.*?), used: .*?, limited: ([^\s]*)', message)
  if not match:
    return []
  def parse(values: str) -> dict[str, float]:
    parsed = {}
    for value in values.split(','):
      name, _, quantity = value.partition('=')
      try:
        parsed[name.strip()] = parse_quantity(quantity)
      except ValueError:
        pass
    return parsed
  requested, limited = parse(match.group(1)), parse(match.group(2))
  return sorted(k for k, v in requested.items() if k in limited and v > limited[k])

def classify(reason: str, message: str, count: int = 1) -> tuple[str, bool]:
  """
  What to do about a pod that is pending, or a Job that can't create pods. Returns (hint, whether it won't fix itself).
  `count`: how many times the event happened. We only give up on what won't fix itself: a batch that waits a bit
  too long costs less than one we wrongly stop.
  """
  m = message or ''
  if reason == 'InvalidImageName':
    return 'The image name is invalid: fix runners.kubernetes.image.', True
  if reason in image_pull_reasons or (reason in ('Failed', 'BackOff') and 'pull' in m.lower()):
    return "Kubernetes can't pull the image: check runners.kubernetes.image (name and tag), and that the nodes can reach its registry. Private registries need `image_pull_secrets`.", False
  if reason == 'CreateContainerConfigError':
    return "The pod can't start: a Secret or ConfigMap it uses is missing, or the image runs as root while the pod must not (use `run_as`).", True
  # Often transient, e.g. "forbidden ... no relationship found between node" right after the pod is scheduled
  if reason in ('FailedMount', 'FailedAttachVolume'):
    return 'A volume could not be mounted: check `mounts` (PVC names, NFS server and path, host paths).', False
  if 'exceeded quota' in m:
    too_large = quota_never_fits(m)
    if too_large:
      return f"A pod requests more than the namespace's ResourceQuota allows at all ({', '.join(too_large)}): lower `resources`, or ask your admins for more quota.", True
    return "The namespace's ResourceQuota is used up: pods start when others end. Lower `concurrency` or `resources`, or ask your admins for more quota.", False
  if reason == 'FailedCreate':
    # Errors of the API server or its webhooks pass, refusals stay
    transient = any(s in m for s in ('Internal error', 'failed calling webhook', 'deadline exceeded', 'timeout', 'connection refused', 'please try again'))
    refused = 'denied the request' in m or 'violates PodSecurity' in m or 'forbidden' in m
    if refused and not transient:
      return "The cluster refuses the pods (admission policy, Pod Security Standard...). Ask your admins what pods may do in the namespace: `run_as`, `mounts` (host_path, nfs), resources...", count >= 3
    return "Kubernetes can't create the pods for now.", False
  if reason == 'FailedScheduling':
    hints = []
    if 'Insufficient' in m:
      hints.append('No node has enough free ' + ', '.join(sorted(set(re.findall(r'Insufficient ([\w./-]+)', m)))) + ' right now: pods start when resources free up. If none ever could, lower `resources`.')
    if 'node affinity/selector' in m:
      hints.append('Check `node_selector` (`kubectl get nodes --show-labels`).')
    if 'taint' in m:
      hints.append('Nodes have taints the pods do not tolerate: add `tolerations`.')
    if 'persistentvolumeclaim' in m.lower() and 'not found' in m:
      hints.append('A PVC in `mounts` does not exist in the namespace.')
    if 'unbound' in m:
      hints.append('A PVC in `mounts` is not bound to a volume yet.')
    return ' '.join(hints) or 'No node can run the pods for now.', False
  if reason == 'Kueue':
    return '', False
  return '', False


def clean_message(message: str) -> str:
  # Events about containers start with "spec.containers{qa}: "
  return re.sub(r'^spec\.\w+\{[^}]*\}: ', '', (message or '').strip())


def parse_time(value: str | None) -> float | None:
  """A Kubernetes timestamp (RFC 3339, e.g. 2026-11-09T12:00:00Z or with microseconds) as seconds since the epoch"""
  if not value:
    return None
  import datetime
  try:
    return datetime.datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp()
  except ValueError:
    return None

def event_time(event: dict[str, Any]) -> float | None:
  """When the event last happened (by the API server's clock)"""
  for value in ((event.get('series') or {}).get('lastObservedTime'), event.get('lastTimestamp'), event.get('eventTime'), (event.get('metadata') or {}).get('creationTimestamp')):
    parsed = parse_time(value)
    if parsed is not None:
      return parsed
  return None


class PendingDiagnostics:
  """Why the pods of our Jobs are pending, from their status and events."""
  def __init__(self):
    # pod uid -> when we saw it fail to pull its image
    self.image_pull_since: dict[str, float] = {}
    # The last event we saw, by the API server's clock: what happened before doesn't happen anymore
    self.events_seen_until: float | None = None

  def check(self, jobs: list[dict[str, Any]], pods: list[dict[str, Any]], events: list[dict[str, Any]], now: float | None = None) -> list[Finding]:
    """`events`: the namespace's, or [] if they weren't read this time."""
    now = now if now is not None else time.time()
    findings: list[Finding] = []
    job_names = {j['metadata']['name'] for j in jobs}
    # Events name objects that may be gone and replaced by others with the same name (e.g. a reused command id): we match uids
    job_uids = {j['metadata'].get('uid'): j['metadata']['name'] for j in jobs}
    created_at = {j['metadata']['name']: parse_time(j['metadata'].get('creationTimestamp')) for j in jobs}
    # Jobs with pods that run or ran: their image can be pulled, a pod that can't is a node's problem, not fatal
    pulled: set[str] = {j['metadata']['name'] for j in jobs if (j.get('status') or {}).get('succeeded') or (j.get('status') or {}).get('completedIndexes')}
    # pod uid -> (job name, completion index)
    pending_pods: dict[str, tuple[str, int | None]] = {}
    for pod in pods:
      labels = pod['metadata'].get('labels') or {}
      job_name = labels.get('batch.kubernetes.io/job-name') or labels.get('job-name') or ''
      phase = pod.get('status', {}).get('phase')
      if job_name in job_names and phase in ('Running', 'Succeeded'):
        pulled.add(job_name)
      if job_name not in job_names or phase != 'Pending':
        continue
      index_label = labels.get('batch.kubernetes.io/job-completion-index')
      index = int(index_label) if index_label is not None else None
      uid = pod['metadata'].get('uid')
      pending_pods[uid] = (job_name, index)
      for condition in pod.get('status', {}).get('conditions') or []:
        if condition.get('type') == 'PodScheduled' and condition.get('status') == 'False' and condition.get('message'):
          findings.append(self.finding(job_name, index, 'FailedScheduling', condition['message'], now, pod_uid=uid))
      for status in pod.get('status', {}).get('containerStatuses') or []:
        waiting = (status.get('state') or {}).get('waiting') or {}
        if waiting.get('reason') and waiting['reason'] not in ('ContainerCreating', 'PodInitializing'):
          findings.append(self.finding(job_name, index, waiting['reason'], waiting.get('message', ''), now, pod_uid=uid))
    for job in jobs:
      queue = (job['metadata'].get('labels') or {}).get('kueue.x-k8s.io/queue-name')
      if queue and job.get('spec', {}).get('suspend'):
        findings.append(Finding(job['metadata']['name'], None, 'Kueue', f'waiting for Kueue to admit the Job in the queue "{queue}"', ''))
    seen_until = self.events_seen_until
    for event in events:
      involved = event.get('involvedObject') or {}
      if event.get('type') != 'Warning':
        continue
      count = int(event.get('count') or (event.get('series') or {}).get('count') or 1)
      happened_at = event_time(event)
      # Repeated refusals are fatal only if they still happen: since we last looked
      if seen_until is not None and happened_at is not None and happened_at <= seen_until:
        count = 1
      if involved.get('kind') == 'Pod' and involved.get('uid') in pending_pods:
        # We create the scripts' ConfigMap right after the Job: the first pods may not find it, then do
        if event.get('reason') == 'FailedMount' and '"qaboard-scripts"' in (event.get('message') or '') and 'not found' in event['message']:
          continue
        job_name, index = pending_pods[involved['uid']]
        findings.append(self.finding(job_name, index, event.get('reason', ''), event.get('message', ''), now, count, pod_uid=involved['uid']))
      elif involved.get('kind') == 'Job' and involved.get('uid') in job_uids:
        job_name = job_uids[involved['uid']]
        job_created_at = created_at.get(job_name)
        if job_created_at is not None and happened_at is not None and happened_at < job_created_at:
          continue
        findings.append(self.finding(job_name, None, event.get('reason', ''), event.get('message', ''), now, count))
    times = [t for t in (event_time(e) for e in events) if t is not None]
    if times:
      self.events_seen_until = max([*times, *([seen_until] if seen_until is not None else [])])
    # Pods that pull their image now, or are gone, start over
    pulling = {f.pod_uid or f'{f.job}/{f.index}' for f in findings if f.reason in image_pull_reasons}
    for uid in set(self.image_pull_since) - pulling:
      self.image_pull_since.pop(uid, None)
    for f in findings:
      if f.reason in image_pull_reasons and f.job in pulled and f.fatal:
        f.fatal = False
        f.hint += " Other pods of the Job could pull it: it may be a node's problem."
    # The same problem is often both in the status and in events
    unique: dict[tuple[str, int | None, str], Finding] = {}
    for f in findings:
      unique.setdefault((f.job, f.index, f.hint or f.message), f)
    return list(unique.values())

  def finding(self, job: str, index: int | None, reason: str, message: str, now: float, count: int = 1, pod_uid: str | None = None) -> Finding:
    message = clean_message(message)
    hint, fatal = classify(reason, message, count)
    failing_minutes = None
    if reason in image_pull_reasons:
      since = self.image_pull_since.setdefault(pod_uid or f'{job}/{index}', now)
      if now - since >= image_pull_grace:
        fatal = True
        failing_minutes = int(now - since) // 60
    return Finding(job, index, reason, message, hint, fatal, pod_uid, failing_minutes)


###
### The runner
###
@dataclass
class BatchJob:
  """A Job we created: the runs of each of its pods"""
  namespace: str
  name: str
  pods: list[list[dict[str, Any]]]
  # Whether we may create the runs' output directories (to write why their pods are pending): only if the pods run
  # as us. Otherwise, they couldn't write in the directories we create.
  pods_run_as_us: bool = True

  def runs(self, index: int | None) -> list[dict[str, Any]]:
    if index is None:
      return [run for pod in self.pods for run in pod]
    return self.pods[index] if 0 <= index < len(self.pods) else []


def create_job(kube: Kube, options: KubernetesOptions, namespace: str, name: str, data: dict[str, str], command: list[str], completions: int = 1, indexed: bool = False, parallelism: int | None = None, deadline: float = 0, role: str = '') -> dict[str, Any]:
  """
  Creates the Job, then its scripts' ConfigMap, owned by the Job (deleted with it), and immutable.
  The pods wait for the ConfigMap a moment: creating it first would need a patch to set its owner.
  `deadline`: the pods' activeDeadlineSeconds (0: none).
  Both get a nonce (`invocation_annotation`): a create retried after its response was lost gets 409 AlreadyExists,
  and the object is ours only if it has this call's nonce. Not just our command id: command ids are reused (e.g.
  `qa optimize`'s iterations), and an old Job with the same name would run its old scripts instead of ours.
  """
  invocation = uuid.uuid4().hex
  body = job_body(options, name, namespace, command, completions=completions, indexed=indexed, deadline=deadline, invocation=invocation, role=role)
  if parallelism:
    body['spec']['parallelism'] = parallelism
  try:
    job = kube.call('batch', 'create_namespaced_job', namespace, body)
  except ApiError as e:
    job = read_own(kube, 'read_namespaced_job', name, namespace, invocation) if e.status == 409 else None
    if not job:
      error = NameTaken if e.status == 409 else Exception
      raise error(f"Could not create the Job {name} in namespace {namespace}: {e.message}.{permissions_hint(e)}") from None
  if indexed and job.get('spec', {}).get('backoffLimitPerIndex') is None:
    # Before Kubernetes 1.29 it's dropped: one failed run would make the Job retry all, then fail them all
    delete_quietly(kube, 'batch', 'delete_namespaced_job', name, namespace, propagation_policy='Background')
    raise Exception("This Kubernetes cluster ignores backoffLimitPerIndex: the kubernetes runner needs Kubernetes 1.29 or later.")
  owner = {'apiVersion': 'batch/v1', 'kind': 'Job', 'name': name, 'uid': job['metadata']['uid']}
  try:
    kube.call('core', 'create_namespaced_config_map', namespace, configmap_body(name, namespace, object_labels(options, role), data, owner, invocation))
  except ApiError as e:
    if not (e.status == 409 and read_own(kube, 'read_namespaced_config_map', name, namespace, invocation)):
      delete_quietly(kube, 'batch', 'delete_namespaced_job', name, namespace, propagation_policy='Background')
      error = NameTaken if e.status == 409 else Exception
      raise error(f"Could not create the ConfigMap {name} in namespace {namespace}: {e.message}.{permissions_hint(e)}") from None
  return job

class NameTaken(Exception):
  """Another object has the name: it's not ours, we must not delete it"""


class NoImageForCommit(Exception):
  """The registry doesn't have the commit's image (`{commit}` in runners.kubernetes.image)"""

def pull_secret_configs(kube: Kube, namespace: str, secrets: list[str]) -> list[dict[str, Any]]:
  """The docker configs in the image pull secrets we can read (it needs `get secrets`, often not allowed)"""
  import base64
  configs = []
  for name in secrets:
    try:
      secret = kube.call('core', 'read_namespaced_secret', name, namespace)
      data = secret.get('data') or {}
      encoded = data.get('.dockerconfigjson') or data.get('.dockercfg')
      if not encoded:
        continue
      config = json.loads(base64.b64decode(encoded))
      # .dockercfg is the old format, without "auths"
      configs.append(config if '.dockerconfigjson' in data else {'auths': config})
    except (ApiError, ValueError, TypeError):
      continue
  return configs

def check_commit_images(kube: Kube, namespace: str, all_options: Iterable[KubernetesOptions]):
  """
  Before starting pods with an image per commit (`{commit}` in `image`): is it in its registry? Raises
  NoImageForCommit if it isn't, rather than pods in ImagePullBackOff. When we can't tell, says so and goes on.
  """
  from .registry import local_docker_config
  checked: set[str] = set()
  for options in all_options:
    if not has_commit(options.image):
      continue
    assert options.image
    image = commit_image(options.image, options.commit)
    if image in checked:
      continue
    checked.add(image)
    configs = pull_secret_configs(kube, namespace, options.image_pull_secrets)
    if options.local_registry_credentials:
      configs.append(local_docker_config())
    found = image_exists(image, configs)
    if found.exists is False:
      raise NoImageForCommit(
        f"No image for this commit: {image} is not in its registry ({found.why}). runners.kubernetes.image is {options.image}: "
        "did the CI build and push it? If it's still running, try again when it's done."
      )
    if found.exists is None:
      ui.warning(f"Can't check that {image} exists: {found.why}. Starting anyway.")

def read_own(kube: Kube, method: str, name: str, namespace: str, invocation: str) -> dict[str, Any] | None:
  """The object, if this create_job call created it: it has its nonce"""
  try:
    found = kube.call('core' if 'config_map' in method else 'batch', method, name, namespace)
  except ApiError:
    return None
  annotations = found.get('metadata', {}).get('annotations') or {}
  return found if invocation and annotations.get(invocation_annotation) == invocation else None

def permissions_hint(e: ApiError) -> str:
  if e.status in (401, 403):
    return ' Check your access with `qa doctor --runner kubernetes`.'
  return ''

def delete_quietly(kube: Kube, api: str, method: str, name: str, namespace: str, **kwargs):
  try:
    kube.call(api, method, name, namespace, **kwargs)
  except ApiError as e:
    if e.status != 404:
      ui.warning(f"Could not delete {name}: {e.message}")

def delete_jobs(kube: Kube, namespace: str, names: Iterable[str]):
  for name in names:
    # The pods and the ConfigMap go with the Job. If we failed to make it own the ConfigMap, we delete it too.
    delete_quietly(kube, 'batch', 'delete_namespaced_job', name, namespace, propagation_policy='Background')
    delete_quietly(kube, 'core', 'delete_namespaced_config_map', name, namespace)

def parse_indexes(indexes: str | None) -> set[int]:
  """The indexes in "1,3-5" (Job.status.completedIndexes)"""
  parsed: set[int] = set()
  for part in (indexes or '').split(','):
    if '-' in part:
      start, end = part.split('-')
      parsed.update(range(int(start), int(end) + 1))
    elif part:
      parsed.add(int(part))
  return parsed

def count_indexes(indexes: str | None) -> int:
  return len(parse_indexes(indexes))

def is_finished(job: dict[str, Any]) -> bool:
  return any(c.get('type') in ('Complete', 'Failed') and c.get('status') == 'True' for c in job.get('status', {}).get('conditions') or [])


def unique_suffix() -> str:
  """
  Command ids can be reused (e.g. `qa optimize` runs batches with the same), names must not. Finished Jobs are kept
  for a day (TTL): with 48 bits, collisions don't happen.
  """
  import secrets
  return secrets.token_hex(6)

def create_group(kube: Kube, job_options: dict[str, Any], jobs: list[Job], group_index: int, created: list[BatchJob], suffix: str):
  """
  Creates the Jobs of a group, and adds them to `created`: one Job per set of runs with the same pod spec
  (e.g. per input type), split so that their ConfigMap stays small enough.
  They are added before they're created: if we're stopped meanwhile, we still delete them.
  """
  check_options(job_options)
  group_options = dict_to_KubernetesOptions(job_options)
  namespace = namespace_of(kube, group_options)
  by_pod_spec: dict[str, list[Job]] = {}
  for job in jobs:
    own = {k: v for k, v in job.run_context.job_options.items() if k in pod_option_names}
    by_pod_spec.setdefault(json.dumps(own, sort_keys=True, default=str), []).append(job)
    for key in ('namespace', 'context'):
      if job.run_context.job_options.get(key) and job.run_context.job_options.get(key) != job_options.get(key):
        # The server stops a batch in one place
        ui.warning(f"runners.kubernetes.{key} is per batch: {job.run_context.rel_input_path} runs with {job_options.get(key) or 'the default'}, not {job.run_context.job_options[key]}.")
  nb_jobs = 0
  for same_pod_spec in by_pod_spec.values():
    own = {k: v for k, v in same_pod_spec[0].run_context.job_options.items() if k in pod_option_names}
    check_options(own)
    options = dict_to_KubernetesOptions({**job_options, **own})
    uid = run_as_ids(options.run_as)[0]
    pods_run_as_us = uid is not None and hasattr(os, 'getuid') and uid == os.getuid()
    runs = [job_to_run(job, options) for job in same_pod_spec]
    runs_per_pod = max(1, int(options.runs_per_pod))
    pods = [runs[i:i + runs_per_pod] for i in range(0, len(runs), runs_per_pod)]
    env_sh = env_script(run_env(options))
    for chunk in chunk_pods(pods, env_sh):
      name = dns_name(f'qa-{options.command_id[:8]}-{suffix}-{group_index}-{nb_jobs}')
      nb_jobs += 1
      data = {'env.sh': env_sh, **{f'run-{i}.sh': run_script(pod) for i, pod in enumerate(chunk)}}
      concurrency = int(options.concurrency or 0)
      created.append(BatchJob(namespace, name, chunk, pods_run_as_us))
      try:
        create_job(
          kube, options, namespace, name, data,
          command=['sh', '-c', f'exec sh {scripts_dir}/run-$JOB_COMPLETION_INDEX.sh'],
          completions=len(chunk), indexed=True, parallelism=min(concurrency, len(chunk)) if concurrency > 0 else len(chunk),
          deadline=options.pod_timeout,
        )
      except NameTaken:
        created.pop()
        raise
  if nb_jobs > 1 and group_options.concurrency:
    ui.warning(f"The runs need {nb_jobs} Kubernetes Jobs (different pod specs, or too many runs for 1 ConfigMap). The concurrency limit ({group_options.concurrency}) applies to each Job.")


def wait_jobs(kube: Kube, created: list[BatchJob], selector: str):
  """Waits until all the Jobs are finished, printing progress, and why pods are pending. Exits if they can't run."""
  by_name = {j.name: j for j in created}
  namespaces = sorted(set(j.namespace for j in created))
  total = sum(len(j.pods) for j in created)
  diagnostics = PendingDiagnostics()
  reported: set = set()
  logged: set = set()
  last_progress = None
  events_read_at = 0.0
  no_diagnostics = False
  while True:
    jobs: list[dict[str, Any]] = []
    for namespace in namespaces:
      namespace_jobs = [j for j in kube.call('batch', 'list_namespaced_job', namespace, label_selector=selector)['items'] if j['metadata']['name'] in by_name]
      jobs.extend(namespace_jobs)
      unfinished = [j for j in namespace_jobs if not is_finished(j)]
      if not unfinished or no_diagnostics:
        continue
      # Only to explain pending pods: if we can't read them, we just wait
      try:
        pods = kube.call('core', 'list_namespaced_pod', namespace, label_selector=selector)['items']
        # A Job's "active" pods include the pending ones: without, it can't create them (quota, admission...) or Kueue holds it
        has_pending = any(p.get('status', {}).get('phase') == 'Pending' for p in pods) or any(not j.get('status', {}).get('active') for j in unfinished)
        events = []
        if has_pending and time.time() - events_read_at > 3 * poll_interval:
          events_read_at = time.time()
          events = kube.call('core', 'list_namespaced_event', namespace)['items']
      except ApiError as e:
        no_diagnostics = True
        ui.warning(f"Can't read the pods or events ({e}): qa won't say why pods are pending.", hint="`qa doctor --runner kubernetes` tells what you can't do")
        continue
      for finding in diagnostics.check(unfinished, pods, events):
        report(finding, by_name[finding.job], reported, logged, started_indexes(finding.job, namespace_jobs, pods))
        if finding.fatal:
          # All of them: like when it's stopped, the batch fails as a whole, with nothing left running
          ui.error(f"The runs of {finding.job} can't start ({finding.reason}): the batch fails. Deleting all its {len(created)} Kubernetes Job(s), including those whose pods run.")
          delete_batch_jobs(kube, created, selector)
          sys.exit(1)

    missing = set(by_name) - {j['metadata']['name'] for j in jobs}
    failed = sum(count_indexes(j.get('status', {}).get('failedIndexes')) for j in jobs)
    done = failed + sum(count_indexes(j.get('status', {}).get('completedIndexes')) for j in jobs)
    active = sum(j.get('status', {}).get('active') or 0 for j in jobs)
    progress = (done, failed, active)
    if progress != last_progress:
      last_progress = progress
      ui.echo(f"Kubernetes: {done}/{total} pods done" + (f", {failed} failed" if failed else '') + f", {active} running or pending")
    if all(is_finished(j) for j in jobs):
      if missing:
        # e.g. the batch was stopped from the web app
        ui.warning(f"Some of the batch's Kubernetes Jobs were deleted: {', '.join(sorted(missing))}")
      if failed:
        # The runs' own logs are in their output directories, unless the pods couldn't write there
        for namespace in namespaces:
          ui.show_hint(f"See the pods' logs with `kubectl logs -n {namespace} -l {selector} --prefix --tail 20`")
      return
    time.sleep(poll_interval)


def started_indexes(job_name: str, jobs: list[dict[str, Any]], pods: list[dict[str, Any]]) -> set[int]:
  """The completion indexes of a Job whose pods exist or existed"""
  started: set[int] = set()
  for pod in pods:
    labels = pod['metadata'].get('labels') or {}
    if (labels.get('batch.kubernetes.io/job-name') or labels.get('job-name')) == job_name and labels.get('batch.kubernetes.io/job-completion-index') is not None:
      started.add(int(labels['batch.kubernetes.io/job-completion-index']))
  for job in jobs:
    if job['metadata']['name'] == job_name:
      status = job.get('status', {})
      started |= parse_indexes(status.get('completedIndexes')) | parse_indexes(status.get('failedIndexes'))
  return started


def wait_until_started(kube: Kube, namespace: str, job: dict[str, Any], log_file: Path, polls: int = 10):
  """
  Nobody watches a detached job: we wait a little (polls * 2s) for its pod to start. If it's pending, we write why
  next to its log file, in pending_log(log_file), where users look: not in the log file, that the pod, maybe as
  another user, must be able to replace. If it can't ever start, we delete it and raise. If it fails right away
  (e.g. it can't write its log file), we raise with its logs.
  """
  name = job['metadata']['name']
  selector = f'batch.kubernetes.io/job-name={name}'
  diagnostics = PendingDiagnostics()
  findings: list[Finding] = []
  running = 0
  for _ in range(polls):
    time.sleep(2)
    try:
      pods = kube.call('core', 'list_namespaced_pod', namespace, label_selector=selector)['items']
      phases = [p.get('status', {}).get('phase') for p in pods]
      if 'Failed' in phases:
        failed = next(p for p in pods if p.get('status', {}).get('phase') == 'Failed')
        try:
          logs = kube.call('core', 'read_namespaced_pod_log', failed['metadata']['name'], namespace, tail_lines=20)
        except ApiError as e:
          logs = f'(no logs: {e.message})'
        raise Exception(f"The Kubernetes Job {name} failed as it started:\n{(logs or '').strip()}")
      if 'Succeeded' in phases:
        return
      # Errors writing the log file are immediate: we wait one more poll
      if 'Running' in phases:
        running += 1
        if running >= 2:
          return
        continue
      events = kube.call('core', 'list_namespaced_event', namespace)['items']
    except ApiError:
      return # we can't tell
    findings = diagnostics.check([job], pods, events)
    if any(f.fatal for f in findings):
      break
  if not findings or running:
    return
  message = '\n'.join(str(f) for f in findings)
  try:
    with pending_log(log_file).open('a') as f:
      f.write(f"[qaboard] {time.strftime('%Y-%m-%d %H:%M:%S')} The Kubernetes Job {name} is pending:\n{message}\n")
  except OSError:
    pass
  if any(f.fatal for f in findings):
    delete_jobs(kube, namespace, [name])
    raise Exception(f"The Kubernetes Job {name} can't start, we deleted it:\n{message}")
  ui.echo(f"Kubernetes: pending: {message}", fg='yellow')


def report(finding: Finding, batch_job: BatchJob, reported: set, logged: set, started: set[int] | None = None):
  """
  Prints why pods are pending, once, and writes it in their runs' log.pending.txt so that it shows in QA-Board.
  Not in log.k8s.txt: the pods may run as another user, who couldn't replace our file. They delete it when they start.
  About the whole Job (e.g. it can't create pods): only in the runs whose pod didn't start (`started` indexes).
  """
  key = finding.key()
  if key not in reported:
    reported.add(key)
    if finding.fatal:
      ui.error(f"Kubernetes: pending: {finding}")
    else:
      ui.echo(f"Kubernetes: pending: {finding}", fg='blue' if finding.reason == 'Kueue' else 'yellow')
  if finding.index is not None:
    runs = batch_job.runs(finding.index)
  else:
    runs = [run for index, pod in enumerate(batch_job.pods) if index not in (started or set()) for run in pod]
  for run in runs:
    if not run.get('output_dir') or (run['output_dir'], key) in logged:
      continue
    logged.add((run['output_dir'], key))
    output_dir = Path(run['output_dir'])
    try:
      if batch_job.pods_run_as_us:
        output_dir.mkdir(parents=True, exist_ok=True)
      elif not output_dir.is_dir():
        continue
      with (output_dir / pending_log_name).open('a') as f:
        f.write(f"[qaboard] {time.strftime('%Y-%m-%d %H:%M:%S')} the run's pod is pending. {finding}\n")
    except OSError:
      pass


###
### qa doctor
###
needed_permissions: list[tuple[str, str, list[str]]] = [
  # (api group, resource, verbs)
  ('batch', 'jobs', ['create', 'get', 'list', 'watch', 'delete']),
  ('', 'configmaps', ['create', 'get', 'delete']),
  ('', 'pods', ['get', 'list', 'watch']),
  ('', 'events', ['get', 'list', 'watch']),
  ('', 'pods/log', ['get']),
]
kueue_permissions = ('kueue.x-k8s.io', 'localqueues', ['get'])

def rbac_yaml(namespace: str, username: str | None, with_queue: bool = False) -> str:
  """A Role with what the kubernetes runner needs in the namespace, and its RoleBinding for the user."""
  import yaml
  permissions = needed_permissions + ([kueue_permissions] if with_queue else [])
  role = {
    'apiVersion': 'rbac.authorization.k8s.io/v1',
    'kind': 'Role',
    'metadata': {'name': 'qaboard-runner', 'namespace': namespace},
    'rules': [{'apiGroups': [group], 'resources': [resource], 'verbs': verbs} for group, resource, verbs in permissions],
  }
  service_account = re.match(r'^system:serviceaccount:([^:]+):([^:]+)$', username or '')
  if service_account:
    subject = {'kind': 'ServiceAccount', 'name': service_account.group(2), 'namespace': service_account.group(1)}
  else:
    subject = {'kind': 'User', 'name': username or '<your user name>', 'apiGroup': 'rbac.authorization.k8s.io'}
  binding_name = f'qaboard-runner-{label_value(username or "user")}'[:63]
  binding = {
    'apiVersion': 'rbac.authorization.k8s.io/v1',
    'kind': 'RoleBinding',
    'metadata': {'name': binding_name, 'namespace': namespace},
    'subjects': [subject],
    'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Role', 'name': 'qaboard-runner'},
  }
  return yaml.safe_dump_all([role, binding], sort_keys=False)

def exec_command(context: dict[str, Any]) -> str | None:
  """The credential plugin (e.g. kubelogin, gke-gcloud-auth-plugin) of the context's user, from the kubeconfig files."""
  import yaml
  user = context.get('context', {}).get('user')
  for path in kubeconfig_paths():
    try:
      kubeconfig = yaml.safe_load(path.read_text()) or {}
    except Exception:
      continue
    for u in kubeconfig.get('users') or []:
      if u.get('name') == user:
        return ((u.get('user') or {}).get('exec') or {}).get('command')
  return None

def doctor_test_script(options: KubernetesOptions) -> str:
  lines = [
    'echo "user: $(id)"',
    'failed=0',
  ]
  for mount in options.mounts:
    path = shlex.quote(mount['path'])
    lines.append(f'if [ -d {path} ]; then echo "mount {mount["path"]}: ok"; else echo "mount {mount["path"]}: MISSING"; failed=1; fi')
  # The paths the runs' scripts use
  project = logical_path(os.getcwd())
  lines.append(f'if [ -d {shlex.quote(project)} ]; then echo "project {project}: ok"; else echo "project {project}: MISSING"; failed=1; fi')
  if options.batch_dir:
    batch_dir = logical_path(options.batch_dir)
    # In the closest folder that exists: we leave nothing behind
    lines.append(f'd={shlex.quote(batch_dir)}; while [ ! -d "$d" ] && [ "$d" != / ]; do d=$(dirname "$d"); done')
    lines.append('probe="$d/.qaboard-doctor-$HOSTNAME-$$"')
    lines.append(f'if touch "$probe" && rm "$probe"; then echo "outputs: can write in $d"; else echo "outputs: can NOT write in $d (for {batch_dir})"; failed=1; fi')
  # Older qa have no --version
  lines.append('if qa --version 2>/dev/null || qa --help > /dev/null; then echo "qa: ok"; else echo "qa: NOT working in the image"; failed=1; fi')
  # Runs with a timeout need GNU coreutils' timeout
  if options.timeout:
    lines.append(f'if {has_coreutils_timeout}; then echo "timeout: ok"; else echo "timeout: MISSING: {timeout_missing}"; failed=1; fi')
  lines.append('exit $failed')
  return '\n'.join(lines) + '\n'


class Doctor:
  """The checks of `qa doctor` for the kubernetes runner"""
  def __init__(self, job_options: dict[str, Any], test_job: bool):
    self.option_errors = option_errors(job_options)
    # Checks use the valid ones
    self.options = dict_to_KubernetesOptions({k: v for k, v in job_options.items() if k not in self.option_errors})
    if not self.options.command_id:
      self.options.command_id = str(uuid.uuid4())
    self.test_job = test_job
    self.kube: Kube | None = None
    self.namespace = self.options.namespace or 'default'
    self.namespace_labels: dict[str, str] = {}
    self.username: str | None = None
    # Once a check fails, those that need it are skipped
    self.blocked = False

  def checks(self) -> Iterator[Check]:
    for check in (self.check_options, self.check_client, self.check_kubeconfig, self.check_exec_plugin, self.check_api, self.check_namespace,
                  self.check_permissions, self.check_queue, self.check_image, self.check_pull_secrets, self.check_mounts,
                  self.check_run_as, self.check_test_job):
      try:
        yield from check()
      except Exception as e:
        self.blocked = True
        yield Check(f'Kubernetes: {check.__name__.replace("check_", "").replace("_", " ")}', ERROR, f'Unexpected error: {type(e).__name__}: {e}')

  def check_options(self):
    if self.option_errors:
      yield Check('Kubernetes: options', ERROR, '\n'.join(self.option_errors.values()), fix='Fix runners.kubernetes in qaboard.yaml, see https://samsung.github.io/qaboard/docs/kubernetes-runner')

  def check_client(self):
    try:
      import kubernetes
    except ImportError:
      self.blocked = True
      yield Check('Kubernetes: Python client', ERROR, 'The kubernetes Python client is not installed.', fix=install_hint())
      return
    yield Check('Kubernetes: Python client', OK, f'kubernetes {kubernetes.__version__}')

  def check_kubeconfig(self):
    if self.blocked:
      return
    if in_cluster():
      self.kube = connect(self.options, retry_for=10)
      self.namespace = namespace_of(self.kube, self.options)
      yield Check('Kubernetes: credentials', OK, f"In a pod, with its ServiceAccount (namespace {self.kube.default_namespace})")
      return
    if not kubeconfig_paths():
      self.blocked = True
      yield Check('Kubernetes: kubeconfig', ERROR, f"No kubeconfig: {os.environ.get('KUBECONFIG') or '~/.kube/config'} doesn't exist.",
                  fix='Ask your cluster admins for a kubeconfig, save it as ~/.kube/config (or set $KUBECONFIG), then check with `kubectl get pods`.')
      return
    try:
      context = kubeconfig_context(self.options.context)
    except Exception as e:
      self.blocked = True
      yield Check('Kubernetes: kubeconfig', ERROR, str(e), fix='List the contexts with `kubectl config get-contexts`.')
      return
    self.context = context
    self.kube = connect(self.options, retry_for=10)
    self.namespace = namespace_of(self.kube, self.options)
    c = context.get('context', {})
    yield Check('Kubernetes: kubeconfig', OK, f"context {context['name']} (cluster {c.get('cluster')}, user {c.get('user')}), namespace {self.namespace}")

  def check_exec_plugin(self):
    if self.blocked or in_cluster():
      return
    command = exec_command(self.context)
    if not command:
      return
    found = os.path.exists(command) if os.path.isabs(command) else shutil.which(command)
    if not found:
      self.blocked = True
      yield Check('Kubernetes: credential plugin', ERROR, f"Your kubeconfig gets credentials with `{command}`, which is not on the PATH.",
                  fix=f'Install {command} (your admins know where to get it: kubelogin, gke-gcloud-auth-plugin, aws...), then check with `kubectl get pods`.')
      return
    yield Check('Kubernetes: credential plugin', OK, f'{command}: {found}')

  def check_api(self):
    if self.blocked or not self.kube:
      return
    try:
      version = self.kube.call('version', 'get_code')
    except ApiError as e:
      self.blocked = True
      fix = 'Your credentials expired or are refused: sign in again (e.g. run `kubectl get pods`), or ask your admins.' if e.status in (401, 403) else None
      yield Check('Kubernetes: API', ERROR, f"The API server refused us: {e}", fix=fix)
      return
    except Exception as e:
      self.blocked = True
      host = self.kube.host
      yield Check('Kubernetes: API', ERROR, f"Can't reach the API server at {host}: {type(e).__name__}: {e}",
                  fix='Check your network (VPN, proxy: NO_PROXY), and that the cluster is up: `kubectl version`.')
      return
    git_version = version.get('gitVersion') or ''
    match = re.match(r'v?(\d+)\.(\d+)', git_version)
    if match and (int(match.group(1)), int(match.group(2))) < (1, 29):
      self.blocked = True
      yield Check('Kubernetes: API', ERROR, f"Kubernetes {git_version} at {self.kube.host}: the kubernetes runner needs 1.29 or later (Indexed Jobs' backoffLimitPerIndex).",
                  fix='Ask your admins to upgrade the cluster, or use another runner.')
      return
    yield Check('Kubernetes: API', OK, f"Kubernetes {git_version} at {self.kube.host}")

  def check_namespace(self):
    if self.blocked or not self.kube:
      return
    try:
      namespace = self.kube.call('core', 'read_namespace', self.namespace)
    except ApiError as e:
      if e.status == 404:
        self.blocked = True
        yield Check(f'Kubernetes: namespace {self.namespace}', ERROR, "The namespace doesn't exist.",
                    fix='Set runners.kubernetes.namespace to a namespace where you can run pods: `kubectl get namespaces`, or ask your admins for one.')
      else:
        # Users often can't read namespaces: the permission checks below tell more
        yield Check(f'Kubernetes: namespace {self.namespace}', SKIPPED, f"Can't read it ({e.message}).")
      return
    self.namespace_labels = namespace['metadata'].get('labels') or {}
    yield Check(f'Kubernetes: namespace {self.namespace}', OK, 'exists')

  def can(self, group: str, resource: str, verb: str) -> bool:
    assert self.kube
    resource, _, subresource = resource.partition('/')
    review = {
      'apiVersion': 'authorization.k8s.io/v1',
      'kind': 'SelfSubjectAccessReview',
      'spec': {'resourceAttributes': {'namespace': self.namespace, 'verb': verb, 'group': group, 'resource': resource, **({'subresource': subresource} if subresource else {})}},
    }
    return bool(self.kube.call('authz', 'create_self_subject_access_review', review).get('status', {}).get('allowed'))

  def check_permissions(self):
    if self.blocked or not self.kube:
      return
    try:
      review = self.kube.call('authn', 'create_self_subject_review', {'apiVersion': 'authentication.k8s.io/v1', 'kind': 'SelfSubjectReview'})
      self.username = review.get('status', {}).get('userInfo', {}).get('username')
    except Exception:
      pass # Kubernetes <1.28
    permissions = needed_permissions + ([kueue_permissions] if self.options.queue else [])
    missing = [f'{verb} {resource}' for group, resource, verbs in permissions for verb in verbs if not self.can(group, resource, verb)]
    who = self.username or 'you'
    if missing:
      fix = '\n'.join([
        f'Ask your cluster admins to give {who} these permissions in the namespace {self.namespace}, e.g. with (kubectl apply -f):',
        rbac_yaml(self.namespace, self.username, with_queue=bool(self.options.queue)),
      ])
      yield Check(f'Kubernetes: permissions in namespace {self.namespace}', ERROR, f"{who} can't: {', '.join(missing)}", fix=fix)
      return
    yield Check(f'Kubernetes: permissions in namespace {self.namespace}', OK, f'{who} can create and watch Jobs')

  def check_queue(self):
    if self.blocked or not self.kube or not self.options.queue:
      return
    error = None
    for version in ('v1beta2', 'v1beta1'):
      try:
        self.kube.call('custom', 'get_namespaced_custom_object', 'kueue.x-k8s.io', version, self.namespace, 'localqueues', self.options.queue)
        yield Check(f'Kubernetes: Kueue queue {self.options.queue}', OK, 'exists')
        return
      except ApiError as e:
        error = e
    assert error
    if error.status == 404:
      yield Check(f'Kubernetes: Kueue queue {self.options.queue}', ERROR, f"No LocalQueue {self.options.queue} in namespace {self.namespace} (or Kueue isn't installed).",
                  fix=f'List the queues with `kubectl get localqueues -n {self.namespace}` and fix runners.kubernetes.queue, or remove it.')
    else:
      yield Check(f'Kubernetes: Kueue queue {self.options.queue}', WARNING, f"Can't check it: {error.message}")

  def check_image(self):
    if not self.options.image:
      yield Check('Kubernetes: image', ERROR, 'No image: the pods need one with `qa` and what your code needs.',
                  fix='runners:\n  kubernetes:\n    image: registry.example.com/your/image:tag')
      return
    if not has_commit(self.options.image):
      yield Check('Kubernetes: image', OK, self.options.image)
      return
    try:
      image = commit_image(self.options.image, self.options.commit)
    except ValueError as e:
      yield Check('Kubernetes: image', ERROR, str(e))
      return
    configs = pull_secret_configs(self.kube, self.namespace, self.options.image_pull_secrets) if self.kube and not self.blocked else []
    from .registry import local_docker_config
    found = image_exists(image, [*configs, local_docker_config()])
    if found.exists:
      yield Check('Kubernetes: image', OK, f'{image}, this commit\'s image, is in its registry')
    elif found.exists is False:
      yield Check('Kubernetes: image', WARNING, f"No image for this commit yet: {found.why}. `qa batch` will refuse to start until the CI pushes {image}.")
    else:
      yield Check('Kubernetes: image', WARNING, f"Can't check that this commit's image exists ({image}): {found.why}.")

  def check_pull_secrets(self):
    if self.blocked or not self.kube:
      return
    for secret in self.options.image_pull_secrets:
      try:
        self.kube.call('core', 'read_namespaced_secret', secret, self.namespace)
        yield Check(f'Kubernetes: image pull secret {secret}', OK, 'exists')
      except ApiError as e:
        if e.status == 404:
          yield Check(f'Kubernetes: image pull secret {secret}', ERROR, f"No Secret {secret} in namespace {self.namespace}.",
                      fix=f'kubectl create secret docker-registry {secret} -n {self.namespace} --docker-server=... --docker-username=... --docker-password=...')
        else:
          yield Check(f'Kubernetes: image pull secret {secret}', SKIPPED, f"Can't check it: {e.message}")

  def check_mounts(self):
    try:
      mounts_spec(self.options.mounts)
    except ValueError as e:
      yield Check('Kubernetes: mounts', ERROR, str(e), fix='mounts:\n  - {path: /algo, pvc: algo-nfs}   # or nfs: {server, path}, or host_path. Optional: read_only, sub_path')
      return
    for mount in self.options.mounts:
      if not mount.get('pvc') or self.blocked or not self.kube:
        continue
      name = f"Kubernetes: mount {mount['path']} (PVC {mount['pvc']})"
      try:
        pvc = self.kube.call('core', 'read_namespaced_persistent_volume_claim', mount['pvc'], self.namespace)
      except ApiError as e:
        if e.status == 404:
          yield Check(name, ERROR, f"No PersistentVolumeClaim {mount['pvc']} in namespace {self.namespace}.", fix=f'List them with `kubectl get pvc -n {self.namespace}`, or ask your admins to create it.')
        else:
          yield Check(name, SKIPPED, f"Can't check it: {e.message}")
        continue
      phase = pvc.get('status', {}).get('phase')
      if phase == 'Bound':
        yield Check(name, OK, 'Bound')
      else:
        yield Check(name, WARNING, f'{phase}: pods will wait until it is bound to a volume (fine with a WaitForFirstConsumer storage class).')
    # The pods run where `qa batch` runs, and write the outputs: they must see both
    for what, path in (('the project', logical_path(os.getcwd())), ('the outputs', logical_path(self.options.batch_dir) if self.options.batch_dir else None)):
      if path and not any(is_under(path, m.get('path', '')) for m in self.options.mounts):
        yield Check('Kubernetes: mounts', WARNING, f"The pods won't see {what} ({path}): it's not under `mounts` (unless the image has it, at the same path).",
                    fix='Add the shared filesystem to runners.kubernetes.mounts, at the same path.')

  def check_run_as(self):
    try:
      uid, gid, groups = run_as_ids(self.options.run_as)
    except Exception as e:
      yield Check('Kubernetes: run as', ERROR, str(e))
      return
    level = self.namespace_labels.get('pod-security.kubernetes.io/enforce')
    who = f'uid {uid}, gid {gid}' + (f', groups {groups}' if groups else '') if uid is not None else "the image's user"
    problems = []
    if level in ('baseline', 'restricted') and any(m.get('host_path') for m in self.options.mounts):
      problems.append(f'host_path mounts are refused by the "{level}" Pod Security Standard of the namespace: use a PVC.')
    if level == 'restricted' and any(m.get('nfs') for m in self.options.mounts):
      problems.append('nfs mounts are refused by the "restricted" Pod Security Standard of the namespace: use a PVC.')
    if problems:
      yield Check('Kubernetes: run as', ERROR, f'Pods run as {who}. ' + ' '.join(problems), fix='Ask your admins for a PVC of the shared filesystem, or an exemption.')
      return
    if level == 'restricted' and uid is None:
      yield Check('Kubernetes: run as', WARNING, f'Pods run as {who}: the "restricted" Pod Security Standard refuses pods whose image runs as root.', fix='Use run_as: user, or {uid: ..., gid: ...}.')
      return
    yield Check('Kubernetes: run as', OK, f'Pods run as {who}' + (f' (Pod Security Standard: {level})' if level else ''))

  def check_test_job(self, timeout: float = 300):
    if not self.test_job:
      return
    name = 'Kubernetes: test job'
    if self.blocked or not self.kube or not self.options.image:
      yield Check(name, SKIPPED, 'Fix the errors above first.')
      return
    kube = self.kube
    job_name = dns_name(f'qa-{self.options.command_id[:8]}-doctor-{unique_suffix()}')
    data = {'env.sh': env_script(run_env(self.options)), 'run.sh': '. "$(dirname "$0")/env.sh"\n' + doctor_test_script(self.options)}
    try:
      # Same pod as the runs, with the resources they request, so that scheduling is realistic
      create_job(kube, self.options, self.namespace, job_name, data, command=['sh', f'{scripts_dir}/run.sh'], deadline=timeout)
      diagnostics = PendingDiagnostics()
      findings: dict[str, Finding] = {}
      start = time.time()
      job: dict[str, Any] = {}
      selector = f'batch.kubernetes.io/job-name={job_name}'
      while time.time() - start < timeout:
        job = kube.call('batch', 'read_namespaced_job', job_name, self.namespace)
        if is_finished(job):
          break
        pods = kube.call('core', 'list_namespaced_pod', self.namespace, label_selector=selector)['items']
        events = kube.call('core', 'list_namespaced_event', self.namespace)['items']
        current = diagnostics.check([job], pods, events)
        for finding in current:
          findings.setdefault(finding.hint or finding.message, finding)
        if any(f.fatal for f in current):
          break
        time.sleep(poll_interval)
      pods = kube.call('core', 'list_namespaced_pod', self.namespace, label_selector=selector)['items']
      log = ''
      for pod in pods:
        try:
          log += kube.call('core', 'read_namespaced_pod_log', pod['metadata']['name'], self.namespace)
        except ApiError:
          pass
      pending = '\n'.join(str(f) for f in findings.values())
      succeeded = bool(job.get('status', {}).get('succeeded'))
      if succeeded:
        yield Check(name, OK, f"The test pod ran (it requested the runs' resources):\n{log.strip()}")
      elif not is_finished(job):
        yield Check(name, ERROR, f"The test pod didn't finish in {int(timeout)}s." + (f"\n{pending}" if pending else '') + (f"\n{log.strip()}" if log.strip() else ''),
                    fix=f'See `kubectl describe pods -n {self.namespace} -l {selector}`')
      else:
        yield Check(name, ERROR, "The test pod failed:\n" + (log.strip() or pending or '(no logs)'), fix=f'See `kubectl describe pods -n {self.namespace} -l {selector}`')
    finally:
      delete_jobs(kube, self.namespace, [job_name])



class KubernetesRunner(BaseRunner):
  """Start runs as pods of Kubernetes Indexed Jobs."""
  type = "kubernetes"
  # Batches with their own get their own Jobs. `timeout` is per run, in its script: runs can have their own.
  group_options = ('concurrency', 'runs_per_pod', 'pod_timeout')

  @staticmethod
  def installed() -> bool:
    """Whether the kubernetes Python client is installed (an extra: qaboard[kubernetes])"""
    import importlib.util
    return importlib.util.find_spec('kubernetes') is not None

  def __init__(self, run_context: RunContext):
    self.run_context = run_context

  def start(self, blocking=True):
    raise NotImplementedError("Use start_jobs")

  @staticmethod
  def start_jobs(jobs: list[Job], job_options: dict[str, Any], blocking=True):
    KubernetesRunner.start_groups([(job_options, jobs)], blocking)

  @classmethod
  def start_groups(cls, groups: list[tuple[dict[str, Any], list[Job]]], blocking=True):
    """Creates the Jobs of all groups, then waits for all of them."""
    groups = [(o, j) for o, j in groups if j]
    if not groups:
      return
    options = dict_to_KubernetesOptions(groups[0][0])
    selector = batch_selector(options.command_id)
    for job_options, _ in groups:
      check_options(job_options)
    kube = connect(options)
    created: list[BatchJob] = []
    def delete_created():
      delete_batch_jobs(kube, created, selector)
    if blocking:
      # When `qa batch` is stopped, we delete the Jobs we created, then exit: JobGroup marks the stopped runs as failed.
      # Quickly: users wait. Stopped again, we exit at once.
      def abort(_signo=None, _stackframe=None):
        stopped.note(_signo)
        ui.echo('Aborted. Deleting the Kubernetes Jobs (stop again to quit now)...')
        delete_created()
        sys.exit(1)
      signal.signal(signal.SIGTERM, abort)
      signal.signal(signal.SIGINT, abort)

    suffix = unique_suffix()
    pod_options = [
      dict_to_KubernetesOptions({**job_options, **{k: v for k, v in job.run_context.job_options.items() if k in pod_option_names}})
      for job_options, jobs in groups for job in jobs
    ]
    check_commit_images(kube, namespace_of(kube, options), pod_options)
    try:
      for group_index, (job_options, jobs) in enumerate(groups):
        create_group(kube, job_options, jobs, group_index, created, suffix)
    except BaseException:
      # Some runs would start, others not, and pods may wait forever for their ConfigMap
      delete_created()
      raise
    nb_runs = sum(len(jobs) for _, jobs in groups)
    ui.echo(f"Started {nb_runs} run(s) in {sum(len(j.pods) for j in created)} pod(s), {len(created)} Kubernetes Job(s). See them with:")
    for namespace in sorted(set(j.namespace for j in created)):
      ui.echo(f"  kubectl get jobs -n {namespace} -l {selector}")
    if blocking:
      wait_jobs(kube, created, selector)

  @staticmethod
  def stop_jobs(jobs: list[Job], job_options: dict[str, Any]) -> int:
    """
    Deletes the Jobs with the batch's command-id (and project, if given), and returns how many there were.
    The server calls it with few options: type, command_id, maybe namespace, context, project, api_retry_seconds,
    and `role` ("driver": only the Job of submit_detached).
    """
    options = dict_to_KubernetesOptions(job_options)
    # before connecting: the command id may come from untrusted input
    selector = batch_selector(options.command_id, options.project)
    role = job_options.get('role')
    if role:
      if not isinstance(role, str) or label_value(role) != role:
        raise ValueError(f'Invalid role: {role!r}')
      selector += f',{role_label}={role}'
    kube = connect(options)
    namespace = namespace_of(kube, options)
    batch_jobs = kube.call('batch', 'list_namespaced_job', namespace, label_selector=selector)['items']
    names = [j['metadata']['name'] for j in batch_jobs]
    if names:
      ui.echo(f"Deleting {len(names)} Kubernetes Job(s) in namespace {namespace}: {' '.join(names)}")
    else:
      ui.warning(f"No Kubernetes Job to delete in namespace {namespace} ({selector}): they ended, or are elsewhere.")
    delete_jobs(kube, namespace, names)
    return len(names)

  @classmethod
  def submit_detached(cls, script: str, name: str, log_file: Path, job_options: dict[str, Any],
                      files: dict[str, str] | None = None, log_to_file: bool = True) -> dict[str, Any]:
    """
    A 1-pod Job running `script` with sh, or with the interpreter of its #! line (e.g. #!/bin/bash: the image needs
    bash), with the batch's labels. No deadline. See BaseRunner.submit_detached.
    It's named qa-<name>-<random> (or <name>-<random> if `name` starts with qa-): the same name can be submitted again.
    While it's pending, why is in pending_log(log_file), e.g. log.pending.txt for log.txt.
    Without a storage both see (the server's batches of projects without one):
    - `files`: {absolute path in the pod: content}, written there before the script starts (e.g. the batches file);
    - `log_to_file=False`: the pod doesn't write `log_file`, its output is in its logs, and the script sends it.
    """
    check_options(job_options)
    options = dict_to_KubernetesOptions(job_options)
    batch_selector(options.command_id) # it must be valid to stop it
    kube = connect(options)
    namespace = namespace_of(kube, options)
    check_commit_images(kube, namespace, [options])
    suffix = unique_suffix()
    job_name = dns_name(name if name.startswith('qa-') else f'qa-{name}')[:63 - len(suffix) - 1].rstrip('-') + f'-{suffix}'
    log_file = Path(log_file)
    shebang = script.split('\n', 1)[0]
    interpreter = shlex.split(shebang[2:]) if shebang.startswith('#!') and shebang[2:].strip() else ['sh']
    files_data, write_files = detached_files(files or {})
    run_sh = '\n'.join([
      '#!/bin/sh',
      '# A detached QA-Board job, see qaboard/runners/kubernetes.py',
      *(redirect_output(str(log_file), str(pending_log(log_file))) if log_to_file else []),
      *write_files,
      '. "$(dirname "$0")/env.sh"',
      f'exec {" ".join(shlex.quote(a) for a in interpreter)} "$(dirname "$0")/script"',
    ]) + '\n'
    data = {'env.sh': env_script(run_env(options)), 'run.sh': run_sh, 'script': script, **files_data}
    try:
      job = create_job(kube, options, namespace, job_name, data, command=['sh', f'{scripts_dir}/run.sh'], role=driver_role)
    except NameTaken:
      raise
    except BaseException:
      with cleaning_up(kube, f'kubectl delete job -n {namespace} {job_name}'):
        delete_jobs(kube, namespace, [job_name])
      raise
    logs = log_file if log_to_file else f"kubectl logs -n {namespace} job/{job_name}"
    ui.echo(f"Started the Kubernetes Job {job_name} in namespace {namespace}. Logs: {logs}")
    wait_until_started(kube, namespace, job, log_file)
    return {'kubernetes_job': job_name, 'namespace': namespace, **({'context': options.context} if options.context else {})}

  @classmethod
  def doctor(cls, job_options: dict[str, Any], test_job: bool = False) -> Iterator[Check]:
    return Doctor(job_options, test_job).checks()
