#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["requests"]
# ///
"""
A run done three times, for the shots of a run's attempts (docs-media/shots.yaml: commit/attempt-tag, logs/attempts).

  uv run docs-media/demo/done_again.py create     # on the restored demo stack, about 1 minute (cargo's build aside)
  uv run docs-media/demo/done_again.py delete

**Computed, not made up.** The inference gateway's benchmark (examples/serving-latency) really runs steady-high three
times with this checkout's `qa`, at the head of main at T0 (tuned-batching), in its own batch, `done-again`. The first
time, it's stopped once its first repeat is over, like a CI job someone cancels. The numbers are this machine's.

Nothing of it is in the snapshot: the specs create it before their shots, and delete it after.

Without the demo stack (tests/scripts/dev.py), give the server, its database and its storage. --create-commit
makes the commit, and writes its facts in <storage>/.qaboard-demo/demo.json (DEMO_META) when there's no such file:
  uv run docs-media/demo/done_again.py create --server http://localhost:5151 --database-url postgresql://... \\
    --storage .dev/results --t0 2026-12-03T16:00Z --create-commit
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import annotated_photos  # noqa: E402
import stack  # noqa: E402
from annotated_photos import Api, token  # noqa: E402
from stack import log, REPO  # noqa: E402
from training_runs import Database, demo_t0, sql_str  # noqa: E402

EXAMPLE = REPO / 'examples' / 'serving-latency'
PROJECT, COMMIT, LABEL, USER = 'kitefin/inference-gateway', 'tuned-batching', 'done-again', 'kaito'
SHA = hashlib.sha1(f"{PROJECT}:{COMMIT}".encode()).hexdigest()   # docs-media/seed.py
annotated_photos.TOKEN_NAME = 'done-again'
# minutes before T0 of each attempt
ATTEMPTS = (95, 88, 34)


def run(args, stop_after: str | None = None):
  """`qa run`, as the CI of the commit. With `stop_after`, it's stopped (SIGTERM) after its log has the text"""
  scrubbed = re.compile(r'^(CI|CI_.*|GITHUB_.*|GITLAB_.*|GIT_.*|QA_.*|QABOARD_.*|VIRTUAL_ENV)$')
  env = {k: v for k, v in os.environ.items() if not scrubbed.match(k)}
  env.update({
    'CI': 'true', 'GITHUB_SHA': SHA, 'GITHUB_REF': 'refs/heads/main', 'QABOARD_URL': args.server, 'QABOARD_TOKEN': token(args, USER),
    'QA_USER': USER, 'QA_STORAGE': str(args.storage), 'QA_NO_CHECK_FOR_UPDATES': '1', 'PYTHONUNBUFFERED': '1', 'TZ': 'UTC',
    'NO_PROXY': 'localhost,127.0.0.1', 'no_proxy': 'localhost,127.0.0.1',
  })
  command = ['uv', 'run', '-q', '--no-project', '--with-editable', str(REPO), '--with-requirements', 'requirements.txt',
             'qa', '--share', '--label', LABEL, 'run', '--input', 'profiles/steady-high.yaml']
  # its own process group: stopping it stops qa and gateway-bench
  process = subprocess.Popen(command, cwd=EXAMPLE, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
  output, stopped = '', False
  for line in process.stdout:
    output += line
    if stop_after and not stopped and re.search(stop_after, line):
      stopped = True
      time.sleep(1.5)
      os.killpg(process.pid, signal.SIGTERM)
  returncode = process.wait()
  if stop_after and not stopped:
    raise SystemExit(f"ERROR: the first attempt ended before it was stopped:\n{output}")
  if not stop_after and returncode:
    raise SystemExit(f"ERROR: qa run failed ({returncode}):\n{output}")


OUTPUTS = f"""(SELECT o.id FROM outputs o JOIN batches b ON o.batch_id = b.id JOIN ci_commits c ON b.ci_commit_id = c.id
  WHERE c.project_id = {sql_str(PROJECT)} AND c.hexsha = {sql_str(SHA)} AND b.label = {sql_str(LABEL)})"""


def move_dates(db: Database, args):
  """The attempts made before T0, not when this ran"""
  at = [(args.t0 - datetime.timedelta(minutes=m)).astimezone(datetime.timezone.utc) for m in ATTEMPTS]
  data = json.loads(db.sql(f"SELECT data FROM outputs WHERE id IN {OUTPUTS}"))
  previous = data.get('previous_attempts') or []
  if [a['status'] for a in previous] != ['failed', 'success'] or data.get('attempt') != 3:
    raise SystemExit(f"ERROR: expected a failed attempt, one that succeeded, then the third: {json.dumps(data)[:2000]}")
  for attempt, when in zip(previous, at):
    took = datetime.datetime.fromisoformat(attempt['finished_at']) - datetime.datetime.fromisoformat(attempt['started_at'])
    attempt['started_at'] = when.isoformat()
    attempt['finished_at'] = (when + took).isoformat()
  when = sql_str(at[-1].replace(tzinfo=None).isoformat())
  db.sql(f"""
    UPDATE outputs SET data = jsonb_set(data::jsonb, '{{previous_attempts}}', {sql_str(json.dumps(previous))}::jsonb),
      finished_at = {when}::timestamp + (finished_at - started_at), created_date = {when}, queued_at = {when}, started_at = {when}, reported_at = NULL
      WHERE id IN {OUTPUTS};
    UPDATE batches SET created_date = {when}, latest_output_datetime = {when} WHERE id IN (SELECT batch_id FROM outputs WHERE id IN {OUTPUTS});
  """)


def create_commit(args):
  """What the snapshot has: the person, the commit and the demo facts"""
  import requests
  http = requests.Session()
  http.trust_env = False
  r = http.post(f"{args.server}/api/v1/user/signup/", data={'user_name': USER, 'password': annotated_photos.PASSWORD, 'full_name': 'Kaito', 'email': f'{USER}@kitefin.example'}, timeout=60)
  if r.status_code not in (200, 409):
    raise SystemExit(f"ERROR: could not create {USER}: {r.status_code} {r.text[:300]}")
  Api(args.server, USER).call('POST', 'commit/', json={
    'project': PROJECT, 'project_root': PROJECT, 'commit_sha': SHA, 'commit_branch': 'main', 'commit_parents': [],
    'commit_committer_name': 'Kaito', 'commit_committer_email': f'{USER}@kitefin.example',
    'commit_authored_datetime': (args.t0 - datetime.timedelta(hours=3)).isoformat(), 'commit_message': 'batching: tuned for the sharded cache',
  })
  facts = args.storage / '.qaboard-demo' / 'demo.json'
  if not facts.exists():
    facts.parent.mkdir(parents=True, exist_ok=True)
    facts.write_text(json.dumps({'t0': args.t0.isoformat(), 'base_url': args.server, 'storage': str(args.storage), 'projects': {}}, indent=2))


def delete(db: Database, args):
  for batch in {Path(d).parent.parent for d in filter(None, db.sql(f"SELECT output_dir_override FROM outputs WHERE id IN {OUTPUTS}").splitlines())}:
    # .../output/done-again/profiles/<run>: only a folder of ours
    if LABEL in batch.parts and args.storage in batch.parents:
      shutil.rmtree(Path(*batch.parts[:batch.parts.index(LABEL) + 1]), ignore_errors=True)
  db.sql(f"""
    DELETE FROM outputs WHERE id IN {OUTPUTS};
    DELETE FROM batches b USING ci_commits c WHERE b.ci_commit_id = c.id AND c.project_id = {sql_str(PROJECT)} AND c.hexsha = {sql_str(SHA)} AND b.label = {sql_str(LABEL)};
    DELETE FROM tokens WHERE name = {sql_str(annotated_photos.TOKEN_NAME)};
  """)


def create(args):
  db = Database(args.database_url)
  delete(db, args)
  if args.create_commit:
    create_commit(args)
  # gateway-bench, once per checkout (cargo, about 2 minutes): else the first attempt's log would start with its build
  subprocess.run(['uv', 'run', '-q', 'qa/build.py'], cwd=EXAMPLE, check=True)
  run(args, stop_after=r'repeat 1')
  run(args)
  run(args)
  move_dates(db, args)
  log('Created the run done three times', 'green')


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('command', choices=['create', 'delete'])
  parser.add_argument('--server', default=stack.server_url())
  parser.add_argument('--storage', type=Path, default=stack.results_root(), help="the server's storage folder ($QABOARD_DEMO_RESULTS)")
  parser.add_argument('--database-url', help="the server's PostgreSQL, when it isn't the demo stack's")
  parser.add_argument('--t0', type=lambda v: datetime.datetime.fromisoformat(v.replace('Z', '+00:00')), help="default: the demo stack's (demo.json)")
  parser.add_argument('--create-commit', action='store_true', help='create the person and the commit (a server without the demo data)')
  args = parser.parse_args()
  args.server, args.storage = args.server.rstrip('/'), args.storage.resolve()
  if args.command == 'delete':
    delete(Database(args.database_url), args)
  else:
    args.t0 = args.t0 or demo_t0()
    create(args)


if __name__ == '__main__':
  main()
