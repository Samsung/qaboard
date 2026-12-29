#!/usr/bin/env python3
# /// script
# requires-python = ">=3.8"
# dependencies = []
# ///
"""
The kubernetes runner for real, on a kind cluster: `qa batch --runner kubernetes` (offline, no QA-Board server).
Usage: kubernetes_runner_e2e.py [--python "uv run --project . --extra kubernetes python"] [--keep]
Needs docker, kind and kubectl.

1. A kind cluster whose node sees a temporary folder at the same path: the pods mount it with host_path, like the
   shared filesystem of a real cluster. The project (a copy of qaboard/sample_project), inputs and outputs are there.
2. An image with this repository's qaboard, loaded in the node (no registry).
3. Checks that, with run_as: user (your UID; as root, an explicit UID, since pods never run as root as "user"):
   - runs succeed, 2 per pod (runs_per_pod), their outputs are owned by the user, their output in log.k8s.txt
   - a failed run fails `qa batch`, and the other run of its pod still runs
   - a run that takes longer than `timeout` fails, the other run of its pod still runs
   - pods that can't start (invalid image) fail the batch quickly, and say why in the runs' log.pending.txt
   - pods that are pending for a while (a node_selector no node matches, until we label the node) say why in
     log.pending.txt, written by `qa batch` (as root, when the pods run as uid 1000), then run and write their logs
   - a Job whose name is taken, with the same command id, isn't reused (create_job refuses it)
   - `qa batch --no-wait`, then KubernetesRunner.stop_jobs (what the server calls) deletes the Jobs: their pods get
     SIGTERM, which reaches `qa run`, which marks its run as failed
   - KubernetesRunner.submit_detached runs a script in a pod, also after a pending phase (why: in log.pending.txt)
   - KubernetesRunner.doctor(..., test_job=True) has no errors, and its test pod ran as the user
Behind a TLS-intercepting proxy, the CA bundle at $SSL_CERT_FILE (or $PIP_CERT) is added to the image build.
"""
import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CLUSTER = "qaboard-runner-e2e"
IMAGE = "qaboard-runner-e2e:dev"  # not :latest, so that pods don't try to pull it
NODE = f"{CLUSTER}-control-plane"
# Pods with node_selector {NODE_LABEL: ready} are pending until we label the node
NODE_LABEL = "qaboard-e2e"

# The node sees `shared` at the same path.
# - failCgroupV1: kubelets >=1.35 refuse cgroup v1 hosts by default
# - restrict_oom_score_adj: in containers without CAP_SYS_RESOURCE (e.g. some CI sandboxes), runc can't lower it
KIND_CONFIG = """kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
containerdConfigPatches:
  - |
    [plugins."io.containerd.grpc.v1.cri"]
      restrict_oom_score_adj = true
nodes:
  - role: control-plane
    extraMounts:
      - hostPath: {shared}
        containerPath: {shared}
    kubeadmConfigPatches:
      - |
        kind: KubeletConfiguration
        failCgroupV1: false
"""

DOCKERFILE = """ARG BASE=python:3.12-slim
FROM ${BASE}
COPY extra-ca.crt /tmp/extra-ca.crt
COPY src /src
RUN if [ -s /tmp/extra-ca.crt ]; then export PIP_CERT=/tmp/extra-ca.crt; fi \\
 && pip install --no-cache-dir --disable-pip-version-check /src && rm -rf /src
"""

failures = []


def log(message):
  print(f"\n=== {message}", flush=True)


def check(condition, message):
  print(f"{'ok  ' if condition else 'FAIL'} {message}", flush=True)
  if not condition:
    failures.append(message)
  return condition


def run(*command, check=True, **kwargs):
  print(f"$ {' '.join(shlex.quote(str(c)) for c in command)}", flush=True)
  return subprocess.run([str(c) for c in command], check=check, **kwargs)


def kubectl_json(*args):
  out = run('kubectl', *args, '-o', 'json', stdout=subprocess.PIPE, encoding='utf-8')
  return json.loads(out.stdout)


def create_cluster(shared: Path):
  run('kind', 'delete', 'cluster', '--name', CLUSTER, check=False)
  config = shared.parent / f"{shared.name}-kind.yaml"
  config.write_text(KIND_CONFIG.format(shared=shared))
  run('kind', 'create', 'cluster', '--name', CLUSTER, '--config', config, '--wait', '180s')
  config.unlink()


def build_image():
  with tempfile.TemporaryDirectory() as context:
    context = Path(context)
    src = context / 'src'
    src.mkdir()
    for name in ('pyproject.toml', 'README.md', 'LICENSE'):
      shutil.copy(REPO / name, src / name)
    ignore = shutil.ignore_patterns('__pycache__', 'output', '*.batches.yaml', '*.pyc')
    for name in ('qaboard', 'qatools'):
      shutil.copytree(REPO / name, src / name, ignore=ignore)
    ca = os.environ.get('SSL_CERT_FILE') or os.environ.get('PIP_CERT')
    (context / 'extra-ca.crt').write_bytes(Path(ca).read_bytes() if ca and Path(ca).is_file() else b'')
    (context / 'Dockerfile').write_text(DOCKERFILE)
    base = os.environ.get('E2E_BASE_IMAGE', 'python:3.12-slim')
    # host network: proxies listening on the host's loopback work
    run('docker', 'build', '--network', 'host', '--build-arg', f'BASE={base}', '-t', IMAGE, context)
  run('kind', 'load', 'docker-image', '--name', CLUSTER, IMAGE)


def make_project(shared: Path, kubernetes: dict) -> Path:
  project = shared / 'project'
  shutil.copytree(REPO / 'qaboard/sample_project', project, ignore=shutil.ignore_patterns('output', '*.batches.yaml', '__pycache__'))
  inputs = shared / 'inputs'
  inputs.mkdir()
  for name in ('a', 'b', 'c', 'ok'):
    (inputs / f'{name}.txt').write_text(f'{name}\n')
  (inputs / 'fail.txt').write_text('fail\n')
  database = f"{{linux: {inputs}}}"
  (project / 'e2e.batches.yaml').write_text('\n'.join([
    f"ok: {{database: {database}, inputs: [a.txt, b.txt, c.txt]}}",
    # in the same pod
    f"fails: {{database: {database}, inputs: [fail.txt, ok.txt]}}",
    f"slow: {{database: {database}, inputs: [a.txt]}}",
    f"pending: {{database: {database}, inputs: [ok.txt], kubernetes: {{node_selector: {{{NODE_LABEL}: ready}}}}}}",
    f"timeout: {{database: {database}, inputs: [fail.txt, ok.txt], kubernetes: {{timeout: 5}}}}",
    f"invalid-image: {{database: {database}, inputs: [a.txt], kubernetes: {{image: 'INVALID::image'}}}}",
    '',
  ]))
  qaboard_yaml = project / 'qaboard.yaml'
  # JSON is YAML
  # the sample sets `default: local`: a second `default` key would lose to it
  sample = qaboard_yaml.read_text()
  assert '\n  default: local\n' in sample, "qaboard/sample_project/qaboard.yaml no longer sets runners.default: local"
  qaboard_yaml.write_text(sample.replace('\n  default: local\n', f'\n  default: kubernetes\n  kubernetes: {json.dumps(kubernetes)}\n', 1))
  return project


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('--python', default=f'uv run --project {REPO} --extra kubernetes python', help='A Python with qaboard[kubernetes]')
  parser.add_argument('--keep', action='store_true', help="Don't delete the cluster and the shared folder")
  args = parser.parse_args()
  python = shlex.split(args.python)
  for tool in ('docker', 'kind', 'kubectl'):
    if not shutil.which(tool):
      sys.exit(f"{tool} is needed")

  shared = Path(tempfile.mkdtemp(prefix='qaboard-k8s-e2e-', dir='/tmp')).resolve()
  uid = os.getuid() if os.getuid() != 0 else 1000
  gid = os.getgid() if os.getuid() != 0 else 1000
  run_as = 'user' if os.getuid() != 0 else {'uid': uid, 'gid': gid}
  if os.getuid() == 0:
    # the pods' user writes there
    shared.chmod(0o777)
  kubernetes = {
    'namespace': 'default',
    'image': IMAGE,
    'run_as': run_as,
    'runs_per_pod': 2,
    'concurrency': 2,
    'resources': {'cpu': '100m', 'memory': '256Mi'},
    'mounts': [{'path': str(shared), 'host_path': str(shared)}],
    # per run
    'timeout': 120,
    'pod_timeout': 600,
  }
  env = {**os.environ, 'QA_OFFLINE': 'true', 'QA_BATCH_QUIET': '1'}
  env.pop('QA_TESTING', None)
  # Not as the CI: in CI (CI=true, set by GitHub Actions) qa saves results in the storage, not in the shared folder
  for name in ('CI', 'GIT_COMMIT'):
    env.pop(name, None)

  try:
    log(f"kind cluster {CLUSTER}, shared folder {shared}")
    create_cluster(shared)
    log(f"image {IMAGE}")
    build_image()
    project = make_project(shared, kubernetes)
    if os.getuid() == 0:
      for path in [project, *project.rglob('*')]:
        os.chown(path, uid, gid)

    def qa_batch(*batch_args, command_id=None):
      run_env = {**env, **({'QA_BATCH_COMMAND_ID': command_id} if command_id else {})}
      start = time.time()
      out = run(*python, '-m', 'qaboard', 'batch', '--batches-file', 'e2e.batches.yaml', *batch_args, cwd=project, env=run_env, check=False)
      print(f"(exit code {out.returncode}, {time.time() - start:.0f}s)", flush=True)
      return out.returncode

    def output_dir(name):
      dirs = [p for p in (project / 'output').rglob(name) if p.is_dir()]
      return dirs[0] if dirs else project / 'output' / 'missing' / name

    def delete_jobs():
      run('kubectl', 'delete', 'jobs', '-l', 'app.kubernetes.io/managed-by=qaboard', '--wait=true', check=False)

    def label_node(ready: bool):
      run('kubectl', 'label', 'node', NODE, f'{NODE_LABEL}=ready' if ready else f'{NODE_LABEL}-', '--overwrite')

    def wait_for(condition, seconds):
      deadline = time.time() + seconds
      while time.time() < deadline:
        if condition():
          return True
        time.sleep(2)
      return condition()

    log("runs succeed, 2 per pod, as the user")
    reused_command_id = str(uuid.uuid4())
    returncode = qa_batch('ok', '--', 'cp {input_path} {output_dir}/out.txt && id -u > {output_dir}/uid.txt && echo from-the-run', command_id=reused_command_id)
    check(returncode == 0, "qa batch succeeds")
    for name in ('a', 'b', 'c'):
      out = output_dir(name)
      check((out / 'out.txt').is_file() and (out / 'out.txt').read_text() == f'{name}\n', f"{name}: the run wrote its output")
      check((out / 'uid.txt').is_file() and (out / 'uid.txt').read_text().strip() == str(uid), f"{name}: the run ran as uid {uid}")
      check((out / 'out.txt').is_file() and (out / 'out.txt').stat().st_uid == uid, f"{name}: its outputs are owned by uid {uid}")
      check((out / 'log.k8s.txt').is_file() and 'from-the-run' in (out / 'log.k8s.txt').read_text(), f"{name}: its output is in log.k8s.txt")
    jobs = kubectl_json('get', 'jobs', '-l', 'app.kubernetes.io/managed-by=qaboard')['items']
    check([(j['spec']['completionMode'], j['spec']['completions'], j['spec']['parallelism']) for j in jobs] == [('Indexed', 2, 2)], "1 Indexed Job: 3 runs in 2 pods")
    configmaps = kubectl_json('get', 'configmaps', '-l', 'app.kubernetes.io/managed-by=qaboard')['items']
    check(len(configmaps) == 1 and configmaps[0]['metadata']['ownerReferences'][0]['kind'] == 'Job', "the scripts' ConfigMap is owned by the Job")
    check(len(configmaps) == 1 and configmaps[0].get('immutable') is True, "and immutable")
    # `qa optimize` runs batches with the same command id, while the previous Jobs are kept (TTL)
    returncode = qa_batch('ok', '--', 'true', command_id=reused_command_id)
    check(returncode == 0, "a batch with the same command id succeeds too")
    check(len(kubectl_json('get', 'jobs', '-l', f'qaboard.io/command-id={reused_command_id}')['items']) == 2, "with its own Job")
    delete_jobs()

    log("a failed run fails the batch, the other run of its pod still runs")
    returncode = qa_batch('fails', '--', '! grep -q fail {input_path} && cp {input_path} {output_dir}/out.txt')
    check(returncode != 0, "qa batch fails")
    check((output_dir('ok') / 'out.txt').is_file(), "the run after the failed one, in the same pod, ran")
    check((output_dir('fail') / 'log.k8s.txt').is_file(), "the failed run has its log.k8s.txt")
    delete_jobs()

    log("a run longer than `timeout` fails, the other run of its pod still runs")
    start = time.time()
    returncode = qa_batch('timeout', '--', 'if grep -q fail {input_path}; then sleep 600; fi; cp {input_path} {output_dir}/out.txt')
    check(returncode != 0 and time.time() - start < 300, "qa batch fails, without waiting for the slow run")
    log_k8s = output_dir('fail') / 'log.k8s.txt'
    check(log_k8s.is_file() and 'timed out after 5s' in log_k8s.read_text(), "the run's log.k8s.txt says it timed out")
    check((output_dir('ok') / 'out.txt').is_file(), "the run after it, in the same pod, ran")
    delete_jobs()

    log("pods that can't start fail the batch, and say why")
    start = time.time()
    returncode = qa_batch('invalid-image', '--', 'true')
    check(returncode != 0 and time.time() - start < 180, "qa batch fails quickly")
    pending_log = output_dir('a') / 'log.pending.txt'
    check(pending_log.is_file() and 'InvalidImageName' in pending_log.read_text(), "the run's log.pending.txt says why its pod is pending")
    check(not kubectl_json('get', 'jobs', '-l', 'app.kubernetes.io/managed-by=qaboard')['items'], "its Jobs were deleted")

    log("pods pending for a while say why in log.pending.txt, then run")
    label_node(True)
    returncode = qa_batch('pending', '--', 'cp {input_path} {output_dir}/out.txt && echo from-the-run')
    check(returncode == 0, "the batch runs on the labeled node")
    out = output_dir('ok')
    # e.g. the pods run as another user than `qa batch`: it must not create the file they write
    (out / 'log.k8s.txt').unlink(missing_ok=True)
    label_node(False)
    process = subprocess.Popen([*python, '-m', 'qaboard', 'batch', '--batches-file', 'e2e.batches.yaml', 'pending', '--', 'cp {input_path} {output_dir}/out.txt && echo from-the-run-again'], cwd=project, env=env)
    pending_log = out / 'log.pending.txt'
    check(wait_for(pending_log.is_file, 120), "qa batch wrote why the pod is pending in log.pending.txt")
    check(pending_log.is_file() and 'node_selector' in pending_log.read_text(), "it says to check node_selector")
    label_node(True)
    try:
      returncode = process.wait(timeout=300)
    except subprocess.TimeoutExpired:
      process.kill()
      returncode = -1
    check(returncode == 0, "then the run ran, and succeeded")
    log_k8s = out / 'log.k8s.txt'
    check(log_k8s.is_file() and 'from-the-run-again' in log_k8s.read_text(), "and wrote its log.k8s.txt")
    check(log_k8s.is_file() and log_k8s.stat().st_uid == uid, f"as uid {uid}")
    check(not pending_log.exists(), "the pod deleted log.pending.txt")
    label_node(False)
    delete_jobs()

    log("a Job whose name is taken isn't reused, even with the same command id")
    taken = "\n".join([
      "from qaboard.runners.kubernetes import connect, create_job, dict_to_KubernetesOptions",
      f"options = dict_to_KubernetesOptions({{**{kubernetes!r}, 'command_id': 'e2e-same-name'}})",
      "kube = connect(options)",
      "create_job(kube, options, 'default', 'qa-e2e-same-name', {'run.sh': 'echo old'}, ['sh', '/etc/qaboard/run.sh'])",
      "try:",
      "  create_job(kube, options, 'default', 'qa-e2e-same-name', {'run.sh': 'echo new'}, ['sh', '/etc/qaboard/run.sh'])",
      "  print('REUSED')",
      "except Exception as e:",
      "  print('REFUSED', e)",
    ])
    out = run(*python, '-c', taken, check=False, stdout=subprocess.PIPE, encoding='utf-8', cwd=project)
    print(out.stdout)
    check('REFUSED' in out.stdout and 'already exists' in out.stdout, "the second create_job is refused")
    configmap = kubectl_json('get', 'configmap', 'qa-e2e-same-name')
    check(configmap['data'] == {'run.sh': 'echo old'}, "the existing Job and its scripts are left as they were")
    delete_jobs()

    log("qa batch --no-wait, then the server stops it")
    command_id = str(uuid.uuid4())
    selector = f'qaboard.io/command-id={command_id}'
    # the run prints run-42 (its command, which `qa run` prints first, doesn't)
    returncode = qa_batch('--no-wait', 'slow', '--', 'echo run-$((40 + 2)) && sleep 600', command_id=command_id)
    check(returncode == 0, "qa batch --no-wait returns")
    check(len(kubectl_json('get', 'jobs', '-l', selector)['items']) == 1, "its Job is labeled with the command id")
    slow_log = output_dir('a') / 'log.k8s.txt'
    check(wait_for(lambda: slow_log.is_file() and 'run-42' in slow_log.read_text(), 180), "the run started")
    stop = "from qaboard.runners.kubernetes import KubernetesRunner; KubernetesRunner.stop_jobs([], {'type': 'kubernetes', 'command_id': %r})" % command_id
    out = run(*python, '-c', stop, check=False, cwd=project)
    check(out.returncode == 0, "stop_jobs succeeds")
    check(not kubectl_json('get', 'jobs', '-l', selector)['items'], "the Jobs are deleted")
    for _ in range(60):
      if not kubectl_json('get', 'pods', '-l', selector)['items']:
        break
      time.sleep(2)
    check(not kubectl_json('get', 'pods', '-l', selector)['items'], "and their pods")
    # the pod's PID 1 (its script) forwarded SIGTERM to `qa run`, and waited for it to say the run failed
    # it gets SIGTERM twice: from the pod's script, which signals every process, and from `timeout`
    if not check(slow_log.is_file() and 'marked as failed' in slow_log.read_text(), "qa run got SIGTERM: its log says the run was aborted"):
      print(slow_log.read_text()[-3000:] if slow_log.is_file() else f"no {slow_log}", flush=True)
    metrics = output_dir('a') / 'metrics.json'
    check(metrics.is_file() and json.loads(metrics.read_text()).get('is_failed') is True, "and its metrics.json is_failed")

    log("submit_detached")
    detached_log = shared / 'detached' / 'log.txt'
    submit = "\n".join([
      "import json; from pathlib import Path; from qaboard.runners.kubernetes import KubernetesRunner",
      f"options = {{**{kubernetes!r}, 'command_id': {command_id!r}}}",
      f"print(json.dumps(KubernetesRunner.submit_detached('echo detached as $(id -u)', 'abcdefgh_e2e_driver', Path({str(detached_log)!r}), options)))",
    ])
    out = run(*python, '-c', submit, check=False, stdout=subprocess.PIPE, encoding='utf-8', cwd=project)
    print(out.stdout)
    info = json.loads(out.stdout.strip().splitlines()[-1]) if out.returncode == 0 else {}
    check(info.get('kubernetes_job', '').startswith('qa-abcdefgh-e2e-driver-'), "it returns the Job")
    for _ in range(90):
      if detached_log.is_file() and 'detached' in detached_log.read_text():
        break
      time.sleep(2)
    check(detached_log.is_file() and f'detached as {uid}' in detached_log.read_text(), "its script ran, and wrote its log")
    out = run(*python, '-c', stop, check=False, cwd=project)
    check(not kubectl_json('get', 'jobs', '-l', selector)['items'], "stop_jobs deletes it too")

    log("submit_detached, pending for a while, as another user than the submitter")
    # like the server's log directories
    detached_dir = shared / 'detached-pending'
    detached_dir.mkdir()
    detached_dir.chmod(0o777)
    detached_log = detached_dir / 'log.txt'
    submit = "\n".join([
      "import json; from pathlib import Path; from qaboard.runners.kubernetes import KubernetesRunner",
      f"options = {{**{kubernetes!r}, 'command_id': {command_id!r}, 'node_selector': {{{NODE_LABEL!r}: 'ready'}}}}",
      f"print(json.dumps(KubernetesRunner.submit_detached('#!/bin/bash\\necho \"detached with bash $BASH_VERSION as $(id -u)\"', 'qa-abcdefgh-driver', Path({str(detached_log)!r}), options)))",
    ])
    out = run(*python, '-c', submit, check=False, stdout=subprocess.PIPE, encoding='utf-8', cwd=project)
    check(out.returncode == 0, "it returns while the pod is pending")
    detached_pending = detached_dir / 'log.pending.txt'
    check(detached_pending.is_file() and 'node_selector' in detached_pending.read_text(), "why it's pending is in log.pending.txt")
    check(not detached_log.exists(), "not in log.txt")
    label_node(True)
    check(wait_for(lambda: detached_log.is_file() and 'detached with bash' in detached_log.read_text(), 180), "then its script ran, with bash")
    check(detached_log.is_file() and f'as {uid}' in detached_log.read_text() and detached_log.stat().st_uid == uid, f"as uid {uid}, and wrote its log")
    check(not detached_pending.exists(), "the pod deleted log.pending.txt")
    label_node(False)
    run(*python, '-c', stop, check=False, cwd=project)

    log("doctor, with a test job")
    doctor = "\n".join([
      "import json; from qaboard.runners.kubernetes import KubernetesRunner",
      f"options = {{**{kubernetes!r}, 'type': 'kubernetes', 'batch_dir': {str(shared / 'outputs')!r}}}",
      "checks = list(KubernetesRunner.doctor(options, test_job=True))",
      "print(json.dumps([c.__dict__ for c in checks]))",
    ])
    out = run(*python, '-c', doctor, check=False, stdout=subprocess.PIPE, encoding='utf-8', cwd=project)
    checks = json.loads(out.stdout.strip().splitlines()[-1]) if out.returncode == 0 else []
    for c in checks:
      print(f"  [{c['status']}] {c['name']}: {c['message']}" + (f"\n    fix: {c['fix']}" if c.get('fix') else ''))
    check(bool(checks) and not [c for c in checks if c['status'] == 'error'], "no errors")
    test_job = next((c for c in checks if c['name'] == 'Kubernetes: test job'), {})
    check(test_job.get('status') == 'ok' and f'uid={uid}' in test_job.get('message', ''), "the test pod ran as the user")
  finally:
    if failures:
      run('kubectl', 'get', 'jobs,pods', '-A', check=False)
    if not args.keep:
      run('kind', 'delete', 'cluster', '--name', CLUSTER, check=False)
      shutil.rmtree(shared, ignore_errors=True)

  if failures:
    print(f"\n{len(failures)} check(s) failed:\n" + "\n".join(f"- {f}" for f in failures))
    sys.exit(1)
  print("\nAll checks passed.")


if __name__ == '__main__':
  main()
