#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   # the backend's (backend/pyproject.toml), without python-ldap and python3-saml
#   "flask",
#   "flask-cors",
#   "flask-login",
#   "flask-swagger-ui",
#   "sqlalchemy>=2.1",
#   "sqlalchemy-utils>=0.43",
#   "alembic",
#   "psycopg2-binary",
#   "greenlet",
#   "ujson",
#   "numpy",
#   "pytz",
#   "tzdata",
#   "pyyaml",
#   "requests",
#   "simplejson",
#   "gitpython",
#   "redis",
#   "click",
#   "rich",
#   "joblib",
#   "psutil",
#   "sentry-sdk[flask]",
#   "prometheus-client",
#   "celery",
#   "scipy",
#   "scikit-image",
#   "pillow",
#   "av",
#   "boto3",
#   "joserfc",
#   "google-re2",
# ]
# ///
"""
Times the endpoints the other benchmarks leave out: behind a run's page, milestones, collections, annotations, people's
pages, exploring runs, storage usage, a project's settings and access, and the admin pages. As an admin and as a
developer, on the database of bench_api.py and bench_usage.py, to which --seed adds what these pages read.

  uv run backend/benchmarks/bench_api.py --seed       # first, the runs (see there for the database)
  uv run backend/benchmarks/bench_usage.py --seed     # then users, groups, usage events
  uv run backend/benchmarks/bench_pages.py --seed     # then what these pages read, a few minutes
  uv run backend/benchmarks/bench_pages.py            # times the endpoints with this checkout's backend
  uv run backend/benchmarks/bench_pages.py --only milestones --explain
  uv run backend/benchmarks/bench_pages.py --answers /tmp/before   # saves the answers, to compare those of two versions

`cold`: the first request, when nothing is cached. Compare versions with --backend, like bench_api.py.
"""
import argparse
import datetime
import json
import logging
import os
import re
import statistics
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_api import BIG_PROJECT, setup_environment, sync_indexes  # noqa: E402


DEVELOPER = 'user0002'
SHARED_INPUTS = 20_000


def parse_args():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('--db', default=os.environ.get('BENCH_DB', 'postgresql://qaboard@localhost:5433/qaboard_bench'))
  parser.add_argument('--backend', type=Path, default=Path(__file__).resolve().parent.parent, help='the backend/ folder to benchmark')
  parser.add_argument('--seed', action='store_true', help='replace what these pages read')
  parser.add_argument('--repeat', type=int, default=5)
  parser.add_argument('--keep-indexes', action='store_true')
  parser.add_argument('--only', help='only run the cases whose name matches this regular expression')
  parser.add_argument('--explain', action='store_true', help="print the plans of the slow queries")
  parser.add_argument('--explain-ms', type=float, default=20)
  parser.add_argument('--answers', type=Path, help='save the answers in this folder')
  parser.add_argument('--json', type=Path, help='save the results there')
  return parser.parse_args()


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
# 16 characters of base32, never only digits, as public_ids.py wants them
PUBLIC_ID = "'b' || translate(substr(md5(random()::text), 1, 15), '0189', 'wxyz')"
USERS = "(SELECT count(*) FROM users)"

SEED_SQL = f"""
SELECT setseed(0.42);
SET synchronous_commit = off;

TRUNCATE annotation_changes, annotations, annotation_set_names, annotation_sets, collection_pins, collection_favorites,
  collection_members, collection_versions, collections, milestone_favorites, milestone_group_favorites, milestones,
  audit_events, job_errors, jobs, job_schedules, exports, storage_scan_entries, storage_scans, storage_usage,
  storage_quotas, quota_requests, access_requests, role_grants, project_views, deleted_batches, user_sessions,
  user_identities, input_projects, input_edges, oauth_grants CASCADE;
DELETE FROM test_inputs WHERE id > 300;

-- Inputs: those of the runs, and {SHARED_INPUTS} others with metadata in the big project
INSERT INTO test_inputs (id, public_id, database, path, data)
SELECT 300 + i, {PUBLIC_ID}, '/data/raw', format('day%s/cam%s/frame_%s.raw', i % 60, i % 7, i),
  json_build_object('metadata', json_build_object('iso', (100 * (1 + i % 32)), 'camera', 'cam' || i % 7, 'scene', 'scene' || i % 400, 'lux', (random() * 1000)::int))
FROM generate_series(1, {SHARED_INPUTS}) i;
SELECT setval(pg_get_serial_sequence('test_inputs', 'id'), (SELECT max(id) FROM test_inputs));
INSERT INTO input_projects (test_input_id, project_id, first_run_at, last_run_at, runs)
SELECT o.test_input_id, c.project_id, min(o.created_date), max(o.created_date), count(*)
FROM outputs o JOIN batches b ON b.id = o.batch_id JOIN ci_commits c ON c.id = b.ci_commit_id GROUP BY 1, 2;
INSERT INTO input_projects (test_input_id, project_id, first_run_at, last_run_at, runs)
SELECT 300 + i, '{BIG_PROJECT}', now() - interval '30 days', now() - i * interval '1 minute', 0 FROM generate_series(1, {SHARED_INPUTS}) i;

-- Annotations: 60 sets, half of them in the first; some were edited many times
INSERT INTO annotation_sets (id, public_id, project_id, name, visibility, shared, editors, created_by, created_at, updated_at)
SELECT i, {PUBLIC_ID}, CASE WHEN i % 3 = 0 THEN NULL ELSE '{BIG_PROJECT}' END, 'set/' || i,
  CASE WHEN i % 3 = 0 THEN 'everyone' ELSE 'project' END, true, 'everyone', 1 + i % 50, now() - interval '90 days', now() - i * interval '1 hour'
FROM generate_series(1, 60) i;
INSERT INTO annotation_set_names (set_id, name, since) SELECT id, name, created_at FROM annotation_sets;
INSERT INTO annotations (id, public_id, set_id, input_id, region, labels, description, attributes, created_by, created_at, updated_by, updated_at, deleted_at)
SELECT i, {PUBLIC_ID}, CASE WHEN i % 2 = 0 THEN 1 ELSE 1 + (random() * 59)::int END, 301 + (random() * ({SHARED_INPUTS} - 1))::int,
  jsonb_build_object('type', 'bbox', 'x', i % 1000, 'y', i % 700, 'w', 50, 'h', 60), ARRAY['label' || (random() * 80)::int], '', jsonb_build_object('score', random()),
  1 + i % 50, now() - i * interval '10 seconds', 1 + i % 50, now() - i * interval '10 seconds', CASE WHEN random() < 0.05 THEN now() END
FROM generate_series(1, 200000) i;
INSERT INTO annotation_changes (annotation_id, version, action, changed_by, changed_at, after)
SELECT id, 1, 'created', created_by, created_at, jsonb_build_object('region', region, 'labels', labels) FROM annotations;
SELECT setval(pg_get_serial_sequence('annotation_sets', 'id'), 60), setval(pg_get_serial_sequence('annotations', 'id'), 200000);

-- Collections: 300, the first with 10k inputs and 40 versions
INSERT INTO collections (id, public_id, project_id, name, description, created_by, created_at, updated_at, latest_version)
SELECT i, {PUBLIC_ID}, CASE WHEN i <= 200 THEN '{BIG_PROJECT}' ELSE 'monorepo/algo/sub' || lpad((i % 100)::text, 3, '0') END, 'collection/' || i % 12 || '/' || i, 'What it is for', 1 + i % 50,
  now() - interval '90 days', now() - i * interval '1 hour', CASE WHEN i = 1 THEN 40 ELSE 1 + i % 8 END
FROM generate_series(1, 300) i;
INSERT INTO collection_versions (collection_id, version, created_by, created_at, size)
SELECT c.id, v, 1 + v % 50, now() - interval '90 days' + v * interval '1 day', 0 FROM collections c, generate_series(1, c.latest_version) v;
INSERT INTO collection_members (version_id, position, test_input_id)
SELECT v.id, p, 300 + ((v.collection_id * 97 + p + v.version * 5) % {SHARED_INPUTS}) + 1
FROM collection_versions v, generate_series(0, CASE WHEN v.collection_id = 1 THEN 9999 ELSE 99 + (v.collection_id % 5) * 50 END) p;
UPDATE collection_versions v SET size = (SELECT count(*) FROM collection_members m WHERE m.version_id = v.id);
INSERT INTO collection_favorites (user_id, collection_id, created_at) SELECT u, c, now() FROM generate_series(1, 400) u, generate_series(1, 300, 30) c;
SELECT setval(pg_get_serial_sequence('collections', 'id'), 300);

-- Milestones: 3000 in the big project, and favorites
INSERT INTO milestones (public_id, project_id, number, user_id, shared, label, "group", notes, commit_hexsha, commit_project_id, batch, data, created_at, updated_at)
SELECT {PUBLIC_ID}, '{BIG_PROJECT}', row_number() over (), 1 + (random() * 200)::int, random() < 0.7, 'Milestone ' || c.id, 'group/' || c.id % 30, 'Some notes',
  c.hexsha, c.project_id, 'default', jsonb_build_object('branch', c.branch, 'committer_name', c.committer_name, 'message', c.message, 'runs', '{{"total": 200}}'::jsonb), c.authored_datetime, c.authored_datetime
FROM (SELECT * FROM ci_commits WHERE project_id = '{BIG_PROJECT}' ORDER BY id LIMIT 3000) c;
INSERT INTO milestone_favorites (user_id, milestone_id, created_at)
SELECT u, m.id, now() FROM generate_series(1, 200) u, milestones m WHERE m.number % 40 = 0;

-- Who may do what
INSERT INTO role_grants (public_id, subject_type, subject_id, resource_type, resource_id, role, granted_at)
SELECT {PUBLIC_ID}, 'user', 1 + n % {USERS}, 'project', id, (ARRAY['owner', 'developer', 'viewer'])[1 + n % 3], now()
FROM (SELECT id, row_number() over (ORDER BY id) * 7 + k AS n FROM projects, generate_series(0, 5) k) p ON CONFLICT DO NOTHING;
INSERT INTO role_grants (public_id, subject_type, subject_id, resource_type, resource_id, role, granted_at)
SELECT {PUBLIC_ID}, 'user', u.id, 'project', '{BIG_PROJECT}', 'developer', now() FROM users u WHERE u.id BETWEEN 2 AND 500 ON CONFLICT DO NOTHING;
INSERT INTO role_grants (public_id, subject_type, subject_id, resource_type, resource_id, role, granted_at)
SELECT {PUBLIC_ID}, 'group', g.id, 'project', p.id, 'developer', now() FROM groups g JOIN projects p ON abs(hashtext(p.id)) % 60 = g.id ON CONFLICT DO NOTHING;
INSERT INTO role_grants (public_id, subject_type, subject_id, resource_type, role, granted_at)
SELECT {PUBLIC_ID}, 'user', 2, 'instance', 'developer', now();
INSERT INTO access_requests (public_id, user_id, kind, resource_id, role, message, status, created_at)
SELECT {PUBLIC_ID}, 1 + i % 700, 'project', '{BIG_PROJECT}', 'developer', 'Please', CASE WHEN i < 60 THEN 'pending' ELSE 'approved' END, now() - i * interval '1 hour'
FROM generate_series(1, 2000) i;
DELETE FROM tokens WHERE name LIKE 'seeded%';
INSERT INTO tokens (public_id, token_hash, prefix, kind, name, user_id, scopes, projects, created_at, last_used_at, revoked, data)
SELECT {PUBLIC_ID}, md5(i::text) || md5('x' || i), 'qab_pat_' || i % 9999, CASE WHEN i % 5 = 0 THEN 'cli' ELSE 'personal' END, 'seeded ' || i, 1 + (i % {USERS}), '["read", "ingest"]', '[]',
  now() - i * interval '10 minutes', now() - i * interval '1 minute', i % 4 = 0, '{{}}' FROM generate_series(1, 12000) i;
INSERT INTO user_sessions (public_id, id_hash, user_id, provider_id, created_at, last_seen_at, expires_at, user_agent)
SELECT {PUBLIC_ID}, md5(i::text) || md5('s' || i), 1 + (i % {USERS}), 'local', now() - i * interval '5 minutes', now() - i * interval '1 minute', now() + interval '10 days', 'Mozilla/5.0'
FROM generate_series(1, 20000) i;
INSERT INTO user_identities (public_id, user_id, provider_id, subject, email, created_at, last_login_at)
SELECT {PUBLIC_ID}, id, 'sso', user_name, email, now(), now() FROM users;
INSERT INTO project_views (user_id, project_id, last_viewed_at, views)
SELECT u.id, p.id, now() - random() * interval '100 days', 1 + (random() * 50)::int FROM users u, projects p WHERE random() < 0.05 OR p.id = '{BIG_PROJECT}';

-- What the storage is used for. Batches started by people too, not only the CI
UPDATE batches SET user_id = 1 + (id % 200), user_name = 'user' || lpad((1 + id % 200)::text, 4, '0') WHERE origin = 'local';
-- and started from QA-Board: a tuning, and what it asked for
UPDATE batches b SET data = b.data || jsonb_build_object('submissions', (
  SELECT jsonb_object_agg('s' || i, jsonb_build_object('id', 's' || i, 'created_at', to_char(b.created_date, 'YYYY-MM-DD"T"HH24:MI:SS"Z"'), 'user', b.user_name, 'status', 'done', 'runner', 'local',
    'command', 'qa --label ' || b.label || ' batch ci', 'log_dir', '/mnt/qaboard/logs/' || b.id, 'request', jsonb_build_object('batch_label', b.label, 'selected_group', '["ci"]'::jsonb,
    'tuning_search', jsonb_build_object('search_type', 'grid', 'parameter_search', (SELECT jsonb_object_agg('param' || k, '[1, 2, 3]'::jsonb) FROM generate_series(1, 20) k)))))
  FROM generate_series(1, 1 + b.id % 3) i)) WHERE b.origin = 'local';
INSERT INTO storage_usage (batch_id, user_name, project_id, ci_commit_id, hexsha, branch, batch_label, nb_runs, bytes, folder, deleted_runs, deleted_bytes, last_run_at, updated_at)
SELECT b.id, u.name, c.project_id, c.id, c.hexsha, c.branch, b.label, 20, (random() * 1e10)::bigint, c.commit_dir_override || '/output/' || b.label, 3, 1000000, b.created_date, now()
FROM batches b JOIN ci_commits c ON c.id = b.ci_commit_id, LATERAL (SELECT DISTINCT 'user' || lpad((1 + (b.id * k) % 200)::text, 4, '0') AS name FROM generate_series(1, 4) k) u;
INSERT INTO deleted_batches (ci_commit_id, label, origin, user_name, user_id, runs, latest_output_datetime, deleted_at)
SELECT c.id, 'old', 'local', 'user' || lpad((1 + c.id % 200)::text, 4, '0'), 1 + c.id % 200, 10, c.authored_datetime, now() FROM ci_commits c WHERE c.id % 3 = 0;
INSERT INTO storage_quotas (public_id, subject, scope, user_name, limit_bytes, updated_at)
SELECT {PUBLIC_ID}, 'user', '', 'user' || lpad(i::text, 4, '0'), 1e12, now() FROM generate_series(1, 200) i;
INSERT INTO storage_quotas (public_id, subject, scope, limit_bytes, updated_at) SELECT {PUBLIC_ID}, 'project', id, 1e12, now() FROM projects;
INSERT INTO quota_requests (public_id, user_id, subject, user_name, requested_bytes, status, created_at)
SELECT {PUBLIC_ID}, 1 + i % 200, 'user', 'user' || lpad((1 + i % 200)::text, 4, '0'), 1e12, CASE WHEN i < 30 THEN 'pending' ELSE 'approved' END, now() - i * interval '1 hour' FROM generate_series(1, 1000) i;
INSERT INTO exports (public_id, path, destination, state, project_id, hexsha, batch_label, created_by, owner, created_at, updated_at, bytes, files)
SELECT {PUBLIC_ID}, '/mnt/exports/user' || i % 200 || '/export-' || i, 'folder', 'done', '{BIG_PROJECT}', md5(i::text), 'default', 'user' || lpad((1 + i % 200)::text, 4, '0'),
  'user' || lpad((1 + i % 200)::text, 4, '0'), now() - i * interval '10 minutes', now(), 1000000 * (i % 1000), 100 FROM generate_series(1, 40000) i;

-- Scans of the storage: 12, of 40k entries
INSERT INTO storage_scans (id, roots, status, created_at, finished_at, totals)
SELECT i, '["/mnt/qaboard"]', 'done', now() - i * interval '7 days', now() - i * interval '7 days', '{{"bytes": 1000000000, "files": 100000, "by_kind": {{}}, "by_owner": {{}}}}' FROM generate_series(1, 12) i;
INSERT INTO storage_scan_entries (scan_id, path, parent, name, depth, is_dir, kind, bytes, files, newest_mtime, owners, owner, kinds)
SELECT s, '/mnt/qaboard/' || i % 200 || '/' || i, '/mnt/qaboard/' || i % 200, i::text, 2, true, (ARRAY['untracked_run', 'deleted_run', 'untracked_export', 'other'])[1 + i % 4],
  (random() * 1e9)::bigint, 10, now(), jsonb_build_object('user' || i % 200, 1), 'user' || lpad((1 + i % 200)::text, 4, '0'), '{{}}' FROM generate_series(1, 12) s, generate_series(1, 40000) i;
INSERT INTO storage_scan_entries (scan_id, path, parent, name, depth, is_dir, kind, bytes, files, owners, kinds)
SELECT s, '/mnt/qaboard/' || i, '/mnt/qaboard', i::text, 1, true, 'folder', 1e10, 1000, '{{}}', '{{}}' FROM generate_series(1, 12) s, generate_series(0, 199) i;
INSERT INTO storage_scan_entries (scan_id, path, name, depth, is_dir, kind, bytes, files, owners, kinds)
SELECT s, '/mnt/qaboard', 'qaboard', 0, true, 'folder', 2e12, 200000, '{{}}', '{{}}' FROM generate_series(1, 12) s;
SELECT setval(pg_get_serial_sequence('storage_scans', 'id'), 12);

-- Jobs, and the audit log
INSERT INTO job_schedules (id, name, kind, params, cron, enabled, created_at, updated_at)
SELECT i, 'schedule ' || i, 'garbage_collect', '{{}}', '0 3 * * *', true, now(), now() FROM generate_series(1, 40) i;
INSERT INTO jobs (id, public_id, kind, params, status, progress, log, created_at, created_by_id, schedule_id, started_at, finished_at)
SELECT i, {PUBLIC_ID}, (ARRAY['garbage_collect', 'delete_runs', 'export', 'storage_usage', 'hard_delete'])[1 + i % 5], jsonb_build_object('project', '{BIG_PROJECT}'),
  'succeeded', '{{"done": 100, "total": 100}}', (SELECT jsonb_agg(jsonb_build_object('at', now(), 'message', 'Something happened on the way ' || k)) FROM generate_series(1, 60) k), now() - (30000 - i) * interval '10 minutes', 1 + i % 200, 1 + i % 40, now(), now()
FROM generate_series(1, 30000) i;
INSERT INTO job_errors (job_id, created_at, kind, message, project_id, path, owner)
SELECT 29900 + i % 100, now(), (ARRAY['permission', 'missing', 'other'])[1 + i % 3], 'Could not delete it', '{BIG_PROJECT}', '/mnt/qaboard/' || i, 'user' || i % 200 FROM generate_series(1, 100000) i;
SELECT setval(pg_get_serial_sequence('jobs', 'id'), 30000), setval(pg_get_serial_sequence('job_schedules', 'id'), 40);
INSERT INTO audit_events (public_id, created_at, actor_kind, actor_user_id, actor_label, ip, action, target_type, target_id, target_label, project_id, changes, meta)
SELECT {PUBLIC_ID}, now() - (800000 - i) * interval '30 seconds', 'user', u.id, u.user_name, '10.0.0.1',
  (ARRAY['auth.login', 'auth.login', 'auth.login_failed', 'auth.logout', 'batch.start', 'batch.start', 'run.delete', 'token.create', 'milestone.create', 'settings.update'])[1 + i % 10],
  'batch', i::text, 'something', CASE WHEN i % 10 >= 4 THEN (CASE WHEN i % 3 = 0 THEN '{BIG_PROJECT}' ELSE 'group' || i % 40 || '/repo' || lpad((i % 500)::text, 3, '0') END) END, '{{}}', '{{}}'
FROM generate_series(1, 800000) i JOIN users u ON u.id = 1 + i % {USERS};
"""


def seed(args):
  import psycopg2
  start = time.time()
  conn = psycopg2.connect(args.db)
  cursor = conn.cursor()
  for statement in SEED_SQL.split(';\n'):
    if statement.strip():
      cursor.execute(statement)
  conn.commit()
  conn.autocommit = True
  cursor.execute("VACUUM ANALYZE")
  print(f"Seeded in {time.time() - start:.0f}s", file=sys.stderr)


# ---------------------------------------------------------------------------
# Timing
# ---------------------------------------------------------------------------
def ids():
  """What the URLs need"""
  from sqlalchemy import text
  from backend.database import db_session
  one = lambda sql: db_session.execute(text(sql), {'project': BIG_PROJECT}).scalar()
  found = {
    'sha': one("SELECT hexsha FROM ci_commits c WHERE project_id = :project AND EXISTS (SELECT 1 FROM batches b WHERE b.ci_commit_id = c.id) ORDER BY authored_datetime DESC LIMIT 1"),
    'output': one("SELECT max(id) FROM outputs"),
    'runs': [str(id) for id in db_session.execute(text("""
      SELECT o.id FROM outputs o JOIN batches b ON b.id = o.batch_id JOIN ci_commits c ON c.id = b.ci_commit_id WHERE c.project_id = :project ORDER BY o.id DESC LIMIT 200"""), {'project': BIG_PROJECT}).scalars()],
    'small_project': one("SELECT project_id FROM ci_commits WHERE project_id <> :project GROUP BY project_id ORDER BY count(*) DESC, project_id LIMIT 1"),
    'batch_label': 'default',
    'milestone': one("SELECT max(id) FROM milestones"),
    'milestone_label': one("SELECT label FROM milestones WHERE shared AND project_id = :project ORDER BY created_at LIMIT 1"),
    'annotation': one("SELECT max(id) FROM annotations"),
    'job': one("SELECT max(job_id) FROM job_errors"),
    'exported_runs': db_session.execute(text("""
      SELECT coalesce(o.public_id, o.id::text) FROM outputs o JOIN batches b ON b.id = o.batch_id JOIN ci_commits c ON c.id = b.ci_commit_id
      WHERE c.project_id = :project ORDER BY o.id DESC LIMIT 500"""), {'project': BIG_PROJECT}).scalars().all(),
  }
  db_session.remove()
  return found


def cases():
  known = ids()
  project = {'project': BIG_PROJECT}
  now = datetime.datetime.now(datetime.timezone.utc)
  month = {'since': (now - datetime.timedelta(days=30)).date().isoformat(), 'until': now.date().isoformat()}
  few_days = {'since': (now - datetime.timedelta(days=4)).date().isoformat(), 'until': now.date().isoformat()}
  sha, output = known['sha'], known['output']
  admin, developer = 'admin', 'developer'
  export = {**project, 'runs': [{'id': id} for id in known['exported_runs']], 'files': '*.json'}
  small = {'project': known['small_project']}
  scenes = [{'database': '/data/raw', 'path': f'day{i % 60}/cam{i % 7}/frame_{i}.raw'} for i in range(1, 2001)]
  # (name, who asks, path, parameters[, the JSON body of a POST]). POSTs that write do it the first time only: sent again, they change nothing
  return [
    # a run's page, exploring runs
    ('output', developer, f'/api/v1/output/{output}', {}),
    ('runs: latest', developer, '/api/v1/runs', project),
    ('runs: sorted by a metric', developer, '/api/v1/runs', {**project, 'sort': '-metrics.psnr'}),
    ('runs: sorted by duration', developer, '/api/v1/runs', {**project, 'sort': '-duration'}),
    ('runs: oldest first', developer, '/api/v1/runs', {**project, 'sort': 'started'}),
    ('runs: far', developer, '/api/v1/runs', {**project, 'offset': 50000}),
    ('runs: failed', developer, '/api/v1/runs', {**project, 'status': 'failed'}),
    ('runs: running', developer, '/api/v1/runs', {**project, 'status': 'running'}),
    ('runs: local, and how many older', developer, '/api/v1/runs', {**project, 'origin': 'local', 'since_days': 7}),
    ('runs: of someone', developer, '/api/v1/runs', {**project, 'user': 'user0007'}),
    ('runs: of an experiment', developer, '/api/v1/runs', {**project, 'experiment': 'tuning-hdr-1'}),
    ('runs: text nothing has', developer, '/api/v1/runs', {**project, 'q': 'nothing_like_it'}),
    ('runs: ids', developer, '/api/v1/runs', {**project, 'ids': ','.join(known['runs'])}),
    ('runs: small project', developer, '/api/v1/runs', small),
    ('runs: small project, metric', developer, '/api/v1/runs', {**small, 'sort': '-metrics.psnr'}),
    ('runs: what deleting would do', developer, '/api/v1/runs/delete', {}, {**project, 'origin': 'local', 'since_days': 30, 'dry_run': True}),
    ('experiments', developer, '/api/v1/experiments', project),
    ('experiments: failed', developer, '/api/v1/experiments', {**project, 'status': 'failed'}),
    ('experiments: small project', developer, '/api/v1/experiments', small),
    ('commit-projects', developer, '/api/v1/commit-projects', {'commit': sha}),
    ('compare', developer, f'/api/v1/commit/{sha}/compare', project),
    ('compare: with a milestone', developer, f'/api/v1/commit/{sha}/compare', {**project, 'reference': known['milestone_label']}),
    ('point-of-view', developer, f'/api/v1/commit/{sha}/point-of-view', project),
    ('tuning history', developer, '/api/v1/tuning/history', {**project, 'scope': 'all'}),
    ('tuning history: mine', developer, '/api/v1/tuning/history', project),
    # what people save
    ('milestones', developer, '/api/v1/milestones', project),
    ('milestones: one', developer, f"/api/v1/milestones/{known['milestone']}", {}),
    ('collections', developer, '/api/v1/collections', project),
    ('collections: one', developer, '/api/v1/collections/1', {}),
    ('collections: inputs', developer, '/api/v1/collections/1/inputs', {}),
    ('collections: changed regions', developer, '/api/v1/collections/1/changed-regions', {}),
    ('collections: export', developer, '/api/v1/collections/1/export.yaml', {}),
    ('collections: resolve', developer, '/api/v1/collections/resolve', {**project, 'ref': 'collection/1/1'}),
    ('collections: resolve, metadata', developer, '/api/v1/collections/resolve', {**project, 'ref': 'collection/1/1', 'metadata': 1}),
    ('collections: inputs, search', developer, '/api/v1/collections/1/inputs', {'q': 'cam3 frame_1'}),
    ('annotation sets', developer, '/api/v1/annotation-sets', project),
    ('annotation sets: one', developer, '/api/v1/annotation-sets/1', project),
    ('annotation sets: labels', developer, '/api/v1/annotation-sets/1/labels', project),
    ('annotations: of an input', developer, '/api/v1/inputs/5000/annotations', project),
    ('annotations: annotated inputs', developer, '/api/v1/inputs/annotated', project),
    ('annotations: find, a page', developer, '/api/v1/annotations/find', {}, {**project, 'limit': 1000}),
    ('annotations: find, a label', developer, '/api/v1/annotations/find', {}, {**project, 'labels': ['label7'], 'limit': 1000}),
    ('annotations: find, of inputs', developer, '/api/v1/annotations/find', {}, {**project, 'sets': ['set/1'], 'inputs': scenes[:100]}),
    ('annotations: import', developer, '/api/v1/annotations/import', {}, {**project, 'set': 'bench/imported', 'inputs': [
      {'input': 5000 + i, 'annotations': [{'id': k, 'region': {'x': k, 'y': k, 'w': 5, 'h': 5}, 'labels': ['car']} for k in range(5)]} for i in range(1000)]}),
    ('annotations: history', developer, f"/api/v1/annotations/{known['annotation']}/history", project),
    ('input', developer, '/api/v1/inputs/5000', project),
    ('input: with runs', developer, '/api/v1/inputs/5', project),
    ('input: by path', developer, '/api/v1/inputs/by-path', {**project, 'path': scenes[41]['path']}),
    ('input: metadata values', developer, '/api/v1/inputs/metadata-values', {**project, 'key': 'scene', 'search': '12'}),
    ('input: add', developer, '/api/v1/inputs', {}, {**project, 'inputs': [{**i, 'path': f"added/{i['path']}", 'metadata': {'iso': 100}} for i in scenes]}),
    ('input: check files', developer, '/api/v1/inputs/check-files', project, {}),
    # people, what they may do
    ('person', developer, '/api/v1/people/user0005', {}),
    ('person: projects', developer, '/api/v1/people/user0005/projects', {}),
    ('directory', developer, '/api/v1/directory', {'q': 'user', **project}),
    ('my groups', developer, '/api/v1/user/groups', {}),
    ('my tokens', developer, '/api/v1/user/tokens', {}),
    ('my sessions', developer, '/api/v1/user/sessions', {}),
    ('my audit', developer, '/api/v1/user/audit', {}),
    ('my limits', developer, '/api/v1/limits/me', {}),
    # a project's settings
    ('project: access', admin, '/api/v1/project/access', project),
    ('project: settings', admin, '/api/v1/project/settings', project),
    ('project: metrics', developer, '/api/v1/project/metrics', project),
    ('project: audit', admin, '/api/v1/project/audit', project),
    ('project: audit, action', admin, '/api/v1/project/audit', {**project, 'action': 'milestone.create'}),
    ('project: lifecycle', admin, '/api/v1/project/lifecycle', project),
    ('project: storage', admin, '/api/v1/project/storage', project),
    ('project: agents', admin, '/api/v1/agents', project),
    ('project: service accounts', admin, '/api/v1/service-accounts', project),
    # storage usage
    ('storage: overview', developer, '/api/v1/storage/overview', {}),
    ('storage: overview, project', admin, '/api/v1/storage/overview', project),
    ('storage: overview, all', admin, '/api/v1/storage/overview', {'user': '*'}),
    ('storage: overview, everyone', admin, '/api/v1/storage/overview', {'scope': 'all'}),
    ('storage: overview, everyone I see', developer, '/api/v1/storage/overview', {'scope': 'all'}),
    ('storage: items', admin, '/api/v1/storage/items', {'user': '*'}),
    ('storage: items by commit', admin, '/api/v1/storage/items', {'user': '*', 'group': 'commit'}),
    ('storage: items, everyone', admin, '/api/v1/storage/items', {'scope': 'all'}),
    ('storage: items by commit, everyone', admin, '/api/v1/storage/items', {'scope': 'all', 'group': 'commit'}),
    ('storage: items by branch, everyone', admin, '/api/v1/storage/items', {'scope': 'all', 'group': 'branch'}),
    ('storage: items, project', admin, '/api/v1/storage/items', {'scope': 'all', **project}),
    ('storage: folders', admin, '/api/v1/storage/folders', {'user': '*'}),
    ('storage: folders, everyone', admin, '/api/v1/storage/folders', {'scope': 'all'}),
    ('storage: preview', developer, '/api/v1/storage/preview', {}, {'scope': 'me', 'filters': {'older_than_days': 1}}),
    ('storage: preview, everyone', admin, '/api/v1/storage/preview', {}, {'scope': 'all', 'filters': {'older_than_days': 1}}),
    ('storage: preview, project', admin, '/api/v1/storage/preview', {}, {'scope': 'all', 'filters': project}),
    ('storage: users', admin, '/api/v1/storage/users', {}),
    ('storage: untracked', admin, '/api/v1/storage/untracked', {'user': '*'}),
    ('storage: exports', admin, '/api/v1/storage/exports', {'user': '*'}),
    ('storage: exports, everyone', admin, '/api/v1/storage/exports', {'scope': 'all'}),
    ('storage: export preview', developer, '/api/v1/exports/preview', {}, export),
    ('storage: export zip preview', developer, '/api/v1/exports/zip/preview', {}, export),
    ('storage: bucket preview', admin, '/api/v1/project/storage/preview', {}, {'scope': BIG_PROJECT, 'provider': 'aws', 'bucket': 'team-files', 'region': 'eu-west-1', 'credentials': 'keys', 'access_key_id': 'AKIAEXAMPLE'}),
    ('storage: retention preview', admin, '/api/v1/project/settings/retention/preview', {}, {**project, 'retention': {'results': '1month'}}),
    ('storage: hard delete estimate', admin, '/api/v1/admin/jobs/estimate', {}, {'kind': 'hard_delete', 'params': {}}),
    ('storage: hard delete estimate, both', admin, '/api/v1/admin/jobs/estimate', {}, {'kind': 'hard_delete', 'params': {'runs': 'both'}}),
    ('storage: rules', admin, '/api/v1/storage/rules', {}),
    ('storage: jobs', developer, '/api/v1/storage/jobs', {}),
    ('storage: quotas', developer, '/api/v1/storage/quotas', {}),
    ('storage: quotas, project', admin, '/api/v1/storage/quotas/project', project),
    # admin pages
    ('admin: overview', admin, '/api/v1/admin/overview', {}),
    ('admin: overview usage', admin, '/api/v1/admin/overview/usage', {}),
    ('admin: security', admin, '/api/v1/admin/security', {}),
    ('admin: users', admin, '/api/v1/admin/users', {}),
    ('admin: users, search', admin, '/api/v1/admin/users', {'search': 'user00'}),
    ('admin: users, 500', admin, '/api/v1/admin/users', {'limit': 500}),
    ('admin: users, last seen first', admin, '/api/v1/admin/users', {'sort': '-last_seen_at'}),
    ('admin: user', admin, '/api/v1/admin/users/5', {}),
    ('admin: tokens', admin, '/api/v1/admin/tokens', {}),
    ('admin: tokens, active', admin, '/api/v1/admin/tokens', {'status': 'active'}),
    ('admin: service accounts', admin, '/api/v1/service-accounts', {}),
    ('admin: groups', admin, '/api/v1/admin/groups', {}),
    ('admin: group', admin, '/api/v1/admin/groups/5', {}),
    ('admin: grants', admin, '/api/v1/admin/grants', {}),
    ('admin: grants, projects', admin, '/api/v1/admin/grants', {'resource_type': 'project'}),
    ('admin: audit', admin, '/api/v1/admin/audit', {}),
    ('admin: audit, by actor', admin, '/api/v1/admin/audit', {'actor': 'nobody-has-this-name'}),
    ('admin: audit, failed sign-ins', admin, '/api/v1/admin/audit', {'action': 'auth.login_failed'}),
    ('admin: audit, about a target', admin, '/api/v1/admin/audit', {'target_id': '777'}),
    ('admin: audit, before a date', admin, '/api/v1/admin/audit', {'until': month['since']}),
    ('admin: audit, exported', admin, '/api/v1/admin/audit', {'format': 'csv', **few_days}),
    ('admin: audit actions', admin, '/api/v1/admin/audit/actions', {}),
    ('admin: jobs', admin, '/api/v1/admin/jobs', {}),
    ('admin: job', admin, f"/api/v1/admin/jobs/{known['job']}", {}),
    ('admin: job errors', admin, f"/api/v1/admin/jobs/{known['job']}/errors", {}),
    ('admin: job estimate', admin, '/api/v1/admin/jobs/estimate', {}, {'kind': 'hard_delete', 'params': {'projects': ['*']}}),
    ('admin: job schedules', admin, '/api/v1/admin/job-schedules', {}),
    ('admin: job projects', admin, '/api/v1/admin/jobs/projects', {}),
    ('admin: projects', admin, '/api/v1/admin/projects', {}),
    ('admin: scans', admin, '/api/v1/admin/scans', {}),
    ('admin: scan', admin, '/api/v1/admin/scans/1', {}),
    ('admin: scan entries', admin, '/api/v1/admin/scans/1/entries', {'parent': '/mnt/qaboard'}),
    ('admin: scan entries, kind', admin, '/api/v1/admin/scans/1/entries', {'flat': '1', 'kind': 'untracked_run'}),
    ('admin: database', admin, '/api/v1/admin/database', {}),
    ('admin: storage quotas', admin, '/api/v1/admin/storage/quotas', {}),
    ('admin: buckets', admin, '/api/v1/admin/buckets', {}),
    ('admin: settings', admin, '/api/v1/admin/settings', {}),
    ('admin: sign-in', admin, '/api/v1/admin/sign-in', {}),
    ('admin: access requests', admin, '/api/v1/admin/access-requests', {}),
    ('admin: access requests, all', admin, '/api/v1/admin/access-requests', {'status': 'all'}),
    ('admin: smart search', admin, '/api/v1/admin/smart-search', {}),
    ('admin: usage people', admin, '/api/v1/admin/usage/people', {**month, 'activity': 'milestones'}),
    ('admin: usage events', admin, '/api/v1/admin/usage/events', {}),
  ]


def run(args):
  import backend  # noqa: F401
  from backend import tokens
  from backend.flask_app import app
  from backend.database import db_session, engine, Base
  from backend.models import User
  from sqlalchemy import event, text
  logging.getLogger('backend.requests').setLevel(logging.WARNING)
  if not args.keep_indexes:
    sync_indexes(engine, Base.metadata)

  headers = {}
  for who, condition, scopes in [
    ('admin', User.is_admin.is_(True), ['read', 'ingest', 'act', 'manage', 'admin']),
    ('developer', User.user_name == DEVELOPER, ['read', 'ingest', 'act', 'manage']),
  ]:
    user = User.query.filter(condition).order_by(User.id).first()
    if user is None:
      raise SystemExit("Run bench_usage.py --seed, then this with --seed, first")
    _, secret = tokens.mint(user, 'bench', scopes)
    headers[who] = {'Authorization': f'Bearer {secret}'}
  db_session.commit()
  db_session.remove()

  queries = []
  def before(conn, cursor, statement, parameters, context, executemany):
    context._bench_start = time.perf_counter()
  def after(conn, cursor, statement, parameters, context, executemany):
    queries.append((1000 * (time.perf_counter() - context._bench_start), statement, parameters))
  event.listen(engine, "before_cursor_execute", before)
  event.listen(engine, "after_cursor_execute", after)

  client = app.test_client()
  results = []
  print(f"{'case':<34} {'cold':>10} {'median':>10} {'min':>10} {'queries':>8} {'in SQL':>10} {'size':>9}", file=sys.stderr)
  for name, who, url, params, *body in cases():
    if args.only and not re.search(args.only, name):
      continue
    full_url = f"{url}?{urlencode(params)}" if params else url
    timings, first = [], []
    for i in range(args.repeat + 1):
      queries.clear()
      start = time.perf_counter()
      response = client.post(full_url, headers=headers[who], json=body[0]) if body else client.get(full_url, headers=headers[who])
      size = len(response.data)
      timings.append(1000 * (time.perf_counter() - start))
      first = first or list(queries)
    if response.status_code != 200:
      print(f"{name:<34} {response.status_code} {response.data[:160]!r}", file=sys.stderr)
      continue
    result = {
      'case': name, 'url': full_url, 'cold_ms': round(timings[0], 1),
      'median_ms': round(statistics.median(timings[1:]), 1), 'min_ms': round(min(timings[1:]), 1),
      'queries': len(queries), 'sql_ms': round(sum(q[0] for q in queries), 1), 'bytes': size,
    }
    results.append(result)
    print(f"{name:<34} {result['cold_ms']:>8.1f}ms {result['median_ms']:>8.1f}ms {result['min_ms']:>8.1f}ms {result['queries']:>8} {result['sql_ms']:>8.1f}ms {size / 1000:>7.1f}kB", file=sys.stderr)
    if args.answers:
      args.answers.mkdir(parents=True, exist_ok=True)
      body = response.get_json(silent=True)
      (args.answers / f"{re.sub('[^a-z0-9]+', '-', name.lower())}.json").write_text(
        json.dumps(body, indent=1, sort_keys=True) if body is not None else response.get_data(as_text=True))
    if args.explain:
      for ms, statement, parameters in sorted(first, key=lambda q: -q[0]):
        if ms < args.explain_ms or not statement.lstrip().upper().startswith(('SELECT', 'WITH')) or re.search(r'\b(INSERT|UPDATE|DELETE)\b', statement):
          continue
        with engine.connect() as conn:
          raw = conn.connection.cursor()
          raw.execute(f"EXPLAIN (ANALYZE, BUFFERS) {statement}", parameters)
          plan = "\n".join(f"      {row[0]}" for row in raw.fetchall())
        print(f"    {ms:.0f}ms: {' '.join(statement.split())[:400]}\n{plan}", file=sys.stderr)
  with engine.begin() as conn:
    conn.execute(text("DELETE FROM tokens WHERE name = 'bench'"))
  if args.json:
    args.json.write_text(json.dumps(results, indent=2))


if __name__ == '__main__':
  args = parse_args()
  # both, to preview both
  os.environ.setdefault('QABOARD_EXPORT_DESTINATIONS', 'folder,zip')
  setup_environment(args)
  if args.seed:
    import backend  # noqa: F401 creates the tables
    seed(args)
  run(args)
