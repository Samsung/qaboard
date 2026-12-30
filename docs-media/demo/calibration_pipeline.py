#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["qaboard", "requests", "pyyaml", "numpy>=1.24", "scipy>=1.10", "pillow>=10.1", "tifffile>=2023.7.10"]
#
# [tool.uv.sources]
# qaboard = { path = "../..", editable = true }
# ///
"""
A calibration pipeline of the camera ISP, for the shots commit/pipeline* (docs-media/shots/pipelines.spec.ts).

  uv run docs-media/demo/calibration_pipeline.py create    # on the restored demo stack, about 1 minute and a half
  uv run docs-media/demo/calibration_pipeline.py delete    # also stops the pipeline that runs

**Computed, not made up.** calibration/ is the example (examples/image-quality) with pipelines in its batches: they run the charts at
3 ISOs, fit the sensor's noise in their raw images, evaluate the ISP with that noise profile, and report the means. The
durations are this machine's. On a commit of its own, `calibrate-noise` on the branch `noise-profile`, with 3 batches:
- `default`: the pipeline, that succeeded,
- `publish`: with a last step, allowed to fail, that sends the profile to a service that doesn't exist,
- `running`: it still runs, until `delete`: its evaluation waits, after its first runs (CALIBRATION_HOLD).

Nothing of it is in the snapshot: pipelines.spec.ts creates it before its shots, and deletes it after.

Without the demo stack (tests/scripts/dev.py), give the server, its database and its storage. --create-people makes who
made the commit and the release it's compared with, and writes the facts in <storage>/.qaboard-demo/demo.json (DEMO_META) when there's no such file:
  uv run docs-media/demo/calibration_pipeline.py create --server http://localhost:5151 --database-url postgresql://... \\
    --storage .dev/results --t0 2026-12-03T16:00Z --create-people
"""
import argparse
import datetime
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import requests
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import annotated_photos  # noqa: E402
import stack  # noqa: E402
from annotated_photos import Api, token  # noqa: E402
from stack import log, REPO  # noqa: E402
from training_runs import Database, demo_t0, sql_str  # noqa: E402

EXAMPLE = REPO / 'examples' / 'image-quality'
OVERLAY = Path(__file__).resolve().parent / 'calibration'
PROJECT, BRANCH, USER = 'kitefin/camera-isp', 'noise-profile', 'ines'
SHA = hashlib.sha1(f"{PROJECT}:calibrate-noise".encode()).hexdigest()   # the shas of docs-media/seed.py
CHARTS = ('color-chart', 'flat-gray', 'slanted-edge', 'siemens-star', 'zone-plate')
annotated_photos.TOKEN_NAME = 'calibration-pipeline'
COMMIT = f"(SELECT id FROM ci_commits WHERE project_id = {sql_str(PROJECT)} AND hexsha = {sql_str(SHA)})"


def workspace(args) -> Path:
  """The example's code with the pipelines, and the charts they use"""
  folder = args.cache / 'project'
  shutil.rmtree(folder / 'qa', ignore_errors=True)
  shutil.copytree(EXAMPLE / 'qa', folder / 'qa', ignore=shutil.ignore_patterns('__pycache__'))
  (folder / 'qa' / 'main.py').rename(folder / 'qa' / 'example_main.py')
  shutil.copytree(OVERLAY, folder, dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__'))

  config = yaml.safe_load((EXAMPLE / 'qaboard.yaml').read_text())
  config['storage'] = {'linux': str(args.storage)}
  config['pipelines'] = {'engine': 'builtin'}
  config['outputs']['visualizations'].insert(0, {'name': 'Noise profile', 'path': 'noise-profile.plotly.json', 'side_by_side': False})
  for unused in ('artifacts', 'gate'):
    config.pop(unused, None)
  (folder / 'qaboard.yaml').write_text(yaml.safe_dump(config, sort_keys=False, allow_unicode=True))
  metrics = yaml.safe_load((EXAMPLE / 'qa' / 'metrics.yaml').read_text())
  # the report's own: the others are declared in the example's measures.py
  metrics['available_metrics'] = {'worst_psnr': {
    'label': 'Worst PSNR', 'short_label': 'Worst PSNR', 'suffix': ' dB', 'smaller_is_better': False, 'description': 'The lowest PSNR of the evaluation runs.'}}
  metrics['main_metrics'] = ['psnr', 'worst_psnr', 'ssim', 'overshoot', 'mtf50', 'runtime']
  (folder / 'qa' / 'metrics.yaml').write_text(yaml.safe_dump(metrics, sort_keys=False, allow_unicode=True))

  sys.path.insert(0, str(folder / 'qa'))
  import make_charts
  for chart in CHARTS:
    path = folder / 'inputs' / 'charts' / f'{chart}.png'
    if not path.exists():
      make_charts.save(*make_charts.GENERATORS[chart](), path)
  return folder


def qa_batch(args, folder: Path, label: str, batch: str, **env) -> subprocess.Popen:
  """`qa batch`, as the CI of the commit"""
  kept = {k: v for k, v in os.environ.items() if not k.startswith(('GITHUB_', 'GITLAB_', 'GIT_', 'CI', 'QA_', 'QABOARD_'))}
  # the steps' `python` and `qa`: this script's
  bin_dir = Path(sys.executable).parent
  return subprocess.Popen(
    [str(bin_dir / 'qa'), '--label', label, 'batch', batch], cwd=folder, start_new_session=True,
    stdout=(args.cache / f'{label}.log').open('w'), stderr=subprocess.STDOUT,
    env={
      **kept, 'PATH': f"{bin_dir}:{kept['PATH']}", 'CI': 'true', 'GITHUB_SHA': SHA, 'GITHUB_REF': f'refs/heads/{BRANCH}', 'QABOARD_URL': args.server,
      'QABOARD_TOKEN': token(args, USER), 'QA_USER': USER, 'QA_BATCH_RUNNER': 'local', 'QA_NO_CHECK_FOR_UPDATES': '1', 'TZ': 'UTC', 'PYTHONUNBUFFERED': '1',
      'NO_PROXY': 'localhost,127.0.0.1', 'no_proxy': 'localhost,127.0.0.1', **env,
    })


def pipeline_state(db: Database, label: str) -> dict:
  """pipeline.json of the batch's pipeline"""
  folder = db.sql(f"""SELECT o.output_dir_override FROM outputs o JOIN batches b ON o.batch_id = b.id
    WHERE b.ci_commit_id = {COMMIT} AND b.label = {sql_str(label)} AND o.output_type = 'pipeline'""")
  path = Path(folder) / 'pipeline.json' if folder else None
  return json.loads(path.read_text()) if path and path.exists() else {}


def statuses(state: dict) -> list[str]:
  return [step['status'] for step in state.get('steps', [])]


def move_dates(db: Database, args):
  """The finished pipelines ran before T0, not when this ran"""
  ran = sql_str((args.t0 - datetime.timedelta(hours=5)).astimezone(datetime.timezone.utc).replace(tzinfo=None).isoformat())
  batches = f"(SELECT id FROM batches WHERE ci_commit_id = {COMMIT})"
  db.sql(f"""
    UPDATE outputs SET finished_at = {ran}::timestamp + (finished_at - started_at), created_date = {ran}, queued_at = {ran}, started_at = {ran}, reported_at = NULL
      WHERE batch_id IN {batches} AND NOT is_pending;
    UPDATE batches SET created_date = {ran}, latest_output_datetime = {ran} WHERE id IN {batches};
    UPDATE ci_commits SET latest_output_datetime = {ran} WHERE id = {COMMIT};
  """)


def stop_running(args):
  pid_file = args.cache / 'running.pid'
  if not pid_file.exists():
    return
  pid = int(pid_file.read_text())
  command = Path(f'/proc/{pid}/cmdline')
  # ours, not another program that got its id since
  if command.exists() and b'calibration' in command.read_bytes():
    os.killpg(pid, signal.SIGTERM)
    for _ in range(100):
      if not command.exists() or not command.read_bytes():
        break
      time.sleep(0.1)
    else:
      os.killpg(pid, signal.SIGKILL)
  # the batches of its steps are in sessions of their own: they're ours by their folder
  subprocess.run(['pkill', '-f', f"{sys.executable}.*{args.cache / 'project'}"], check=False)
  pid_file.unlink()


def delete(db: Database, args):
  stop_running(args)
  for folder in filter(None, db.sql(f"SELECT DISTINCT output_dir_override FROM outputs WHERE batch_id IN (SELECT id FROM batches WHERE ci_commit_id = {COMMIT})").splitlines()):
    parts = Path(folder).parts
    # <storage>/<project>/<sha>/output/...: the commit is ours, its folder too
    if 'output' in parts and args.storage in Path(folder).parents:
      shutil.rmtree(Path(*parts[:parts.index('output')]), ignore_errors=True)
  database = sql_str(str(args.cache / 'project' / 'inputs'))
  db.sql(f"""
    DELETE FROM outputs WHERE batch_id IN (SELECT id FROM batches WHERE ci_commit_id = {COMMIT});
    DELETE FROM batches WHERE ci_commit_id = {COMMIT};
    DELETE FROM ci_commits WHERE id = {COMMIT};
    DELETE FROM test_inputs i WHERE database = {database} AND NOT EXISTS (SELECT 1 FROM outputs o WHERE o.test_input_id = i.id);
    DELETE FROM tokens WHERE name = {sql_str(annotated_photos.TOKEN_NAME)};
  """)


def create(args):
  db = Database(args.database_url)
  args.cache.mkdir(parents=True, exist_ok=True)
  delete(db, args)
  if args.create_people:
    create_people(args)
  folder = workspace(args)
  Api(args.server, USER).call('POST', 'commit/', json={
    'project': PROJECT, 'project_root': PROJECT, 'commit_sha': SHA, 'commit_branch': BRANCH, 'commit_parents': [],
    'commit_committer_name': 'Ines Marchetti', 'commit_committer_email': 'ines@kitefin.example',
    'commit_authored_datetime': (args.t0 - datetime.timedelta(hours=6)).isoformat(),
    'commit_message': 'calibration: fit the noise profile per ISO from the gray patches',
  })
  # what each pipeline should end with: only the last step of `publish` fails
  for label, batch, expected in (('default', 'calibration', ['success'] * 4), ('publish', 'calibration-publish', ['success'] * 4 + ['failed'])):
    log(f"  qa --label {label} batch {batch}", 'dim')
    qa_batch(args, folder, label, batch).wait()
    if statuses(pipeline_state(db, label)) != expected:
      raise SystemExit(f"ERROR: the steps of {batch}: {pipeline_state(db, label)}\n{(args.cache / f'{label}.log').read_text()[-6000:]}")
  move_dates(db, args)
  log('  qa --label running batch calibration', 'dim')
  running = qa_batch(args, folder, 'running', 'calibration', CALIBRATION_HOLD='1')
  (args.cache / 'running.pid').write_text(str(running.pid))
  for _ in range(120):
    if statuses(pipeline_state(db, 'running')) == ['success', 'success', 'running', 'pending'] or running.poll() is not None:
      break
    time.sleep(0.5)
  if running.poll() is not None or statuses(pipeline_state(db, 'running'))[2:3] != ['running']:
    raise SystemExit(f"ERROR: the pipeline that runs: {pipeline_state(db, 'running')}\n{(args.cache / 'running.log').read_text()[-6000:]}")
  log('Created the pipelines', 'green')


def create_people(args):
  """What the snapshot has: who made the commit, and the demo facts"""
  http = requests.Session()
  http.trust_env = False
  r = http.post(f"{args.server}/api/v1/user/signup/", data={'user_name': USER, 'password': annotated_photos.PASSWORD, 'full_name': 'Ines Marchetti', 'email': 'ines@kitefin.example'}, timeout=60)
  if r.status_code not in (200, 409):
    raise SystemExit(f"ERROR: could not create {USER}: {r.status_code} {r.text[:300]}")
  # the release the shots compare with
  Api(args.server, USER).call('POST', 'commit/', json={
    'project': PROJECT, 'project_root': PROJECT, 'commit_sha': hashlib.sha1(f"{PROJECT}:isp-4-2".encode()).hexdigest(), 'commit_branch': 'main', 'commit_parents': [],
    'commit_committer_name': 'Ines Marchetti', 'commit_committer_email': 'ines@kitefin.example', 'commit_message': 'ISP 4.2',
    'commit_authored_datetime': (args.t0 - datetime.timedelta(days=7)).isoformat(),
  })
  facts = args.storage / '.qaboard-demo' / 'demo.json'
  if not facts.exists():
    facts.parent.mkdir(parents=True, exist_ok=True)
    facts.write_text(json.dumps({'t0': args.t0.isoformat(), 'base_url': args.server, 'storage': str(args.storage), 'projects': {}}, indent=2))


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('command', choices=['create', 'delete'])
  parser.add_argument('--server', default=stack.server_url())
  parser.add_argument('--storage', type=Path, default=stack.results_root(), help="the server's storage folder ($QABOARD_DEMO_RESULTS)")
  parser.add_argument('--database-url', help="the server's PostgreSQL, when it isn't the demo stack's")
  parser.add_argument('--t0', type=lambda v: datetime.datetime.fromisoformat(v.replace('Z', '+00:00')), help="default: the demo stack's (demo.json)")
  parser.add_argument('--create-people', action='store_true', help='create who made the commit (a server without the demo data)')
  args = parser.parse_args()
  args.server, args.storage = args.server.rstrip('/'), args.storage.resolve()
  args.cache = args.storage / '.qaboard-demo-runs' / 'calibration'
  if args.command == 'delete':
    delete(Database(args.database_url), args)
  else:
    args.t0 = args.t0 or demo_t0()
    create(args)


if __name__ == '__main__':
  main()
