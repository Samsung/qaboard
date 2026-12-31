"""
The latest migration, down and up, on a database with data. Databases created by the app are stamped at the head
by backend/migrate.sh, like here.
"""
from pathlib import Path

import pytest

from .conftest import bearer


PREVIOUS_HEAD = 'f2c8d4a6b1e9'


@pytest.fixture
def alembic(app):
  from alembic.config import Config
  from alembic import command
  from backend.database import db_session, engine
  directory = Path(__file__).parent.parent / 'backend'
  config = Config(str(directory / 'alembic.ini'))
  config.set_main_option('script_location', str(directory / 'alembic'))
  def run(name, *args):
    db_session.remove()
    engine.dispose()
    getattr(command, name)(config, *args)
  run('stamp', 'head')
  yield run
  # the other tests need the latest schema
  run('upgrade', 'head')


def sql(statement, **params):
  from sqlalchemy import text
  from backend.database import engine
  with engine.begin() as connection:
    result = connection.execute(text(statement), params)
    return result.fetchall() if result.returns_rows else None


def test_tokens_in_clear_are_hashed_and_keep_working(alembic, make_user, make_client):
  make_user('alice')
  alembic('downgrade', PREVIOUS_HEAD)
  assert 'token_hash' not in {r[0] for r in sql("SELECT column_name FROM information_schema.columns WHERE table_name = 'tokens'")}
  legacy = 'ab' * 32
  # like databases created by the 2024 migration: no `data`, `expires_at` required
  sql("ALTER TABLE tokens DROP COLUMN data")
  sql("ALTER TABLE tokens ALTER COLUMN expires_at SET NOT NULL")
  sql("INSERT INTO tokens (user_id, token, expires_at, revoked, created_at) VALUES (1, :token, now() + interval '1 year', false, now())", token=legacy)
  sql("INSERT INTO tokens (user_id, token, expires_at, revoked, created_at) VALUES (1, :token, now() + interval '1 year', true, now())", token='cd' * 32)

  alembic('upgrade', 'head')
  rows = sql("SELECT token, token_hash, prefix, kind, revoked_at IS NOT NULL FROM tokens ORDER BY id")
  assert [(r[0], r[2], r[3], r[4]) for r in rows] == [(None, 'abababab', 'legacy', False), (None, 'cdcdcdcd', 'legacy', True)]
  from backend.tokens import hash_token
  assert rows[0][1] == hash_token(legacy)
  sql("INSERT INTO tokens (user_id, created_at) VALUES (1, now())")  # `expires_at` can be empty now

  me = make_client().get('/api/v1/user/me/', headers=bearer(legacy)).get_json()
  assert me["user_name"] == "alice" and me["token"]["kind"] == "legacy" and me["token"]["scopes"] == ["read", "ingest", "act"]
  assert make_client().get('/api/v1/user/me/', headers=bearer('cd' * 32)).status_code == 401


def test_users_keep_working(alembic, make_user, client):
  make_user('alice')
  alembic('downgrade', PREVIOUS_HEAD)
  assert not sql("SELECT 1 FROM information_schema.tables WHERE table_name = 'audit_events'")
  alembic('upgrade', 'head')
  assert sql("SELECT status, is_admin, kind, preferences::text FROM users") == [('active', False, 'human', '{}')]
  assert client.post('/api/v1/user/auth/', data={"username": "alice", "password": "password"}).status_code == 200


def test_identities_are_backfilled(alembic, make_user, client):
  """Users get an identity per their login type: the sign-in methods they have"""
  from backend.database import db_session
  from backend.models import User
  make_user('alice')
  make_user('bob', login_type='LDAP')
  alembic('downgrade', 'c3d5e7f9a1b2')
  assert not sql("SELECT 1 FROM information_schema.tables WHERE table_name = 'user_sessions'")
  alembic('upgrade', 'head')
  rows = sql("SELECT u.user_name, i.provider_id, i.subject FROM user_identities i JOIN users u ON u.id = i.user_id ORDER BY u.user_name")
  assert rows == [('alice', 'local', 'alice'), ('bob', 'ldap', 'bob')]
  assert client.post('/api/v1/user/auth/', data={"username": "alice", "password": "password"}).status_code == 200


def test_roles_groups_and_visibility(alembic, make_user, client):
  """Additive: the tables come and go, existing access requests keep working, nothing is seeded"""
  make_user('alice')
  alembic('downgrade', 'b8c0d2e4f6a8')
  assert not sql("SELECT 1 FROM information_schema.tables WHERE table_name = 'role_grants'")
  assert 'resource_id' not in {r[0] for r in sql("SELECT column_name FROM information_schema.columns WHERE table_name = 'access_requests'")}
  sql("INSERT INTO access_requests (user_id, kind, message, status, created_at) VALUES (1, 'instance', 'hi', 'pending', now())")
  alembic('upgrade', 'head')
  for table in ('groups', 'group_members', 'group_rules', 'role_grants', 'project_visibility'):
    assert sql("SELECT 1 FROM information_schema.tables WHERE table_name = :table", table=table), table
  assert sql("SELECT count(*) FROM role_grants")[0][0] == 0
  assert sql("SELECT kind, resource_id, role FROM access_requests") == [('instance', None, None)]
  assert client.post('/api/v1/user/auth/', data={"username": "alice", "password": "password"}).status_code == 200


def test_runs_activity_columns_and_indexes(alembic, make_user):
  """Nullable columns (no table rewrite) and partial indexes built CONCURRENTLY: the migration works again if it was interrupted"""
  alembic('downgrade', 'c1e3a5b7d9f2')
  assert 'finished_at' not in {r[0] for r in sql("SELECT column_name FROM information_schema.columns WHERE table_name = 'outputs'")}
  alembic('upgrade', 'head')
  assert {'queued_at', 'started_at', 'finished_at'} <= {r[0] for r in sql("SELECT column_name FROM information_schema.columns WHERE table_name = 'outputs'")}
  indexes = dict(sql("SELECT indexname, indexdef FROM pg_indexes WHERE indexname IN ('ix_outputs_active', 'ix_outputs_finished_at', 'ix_batches_submissions')"))
  assert 'WHERE is_pending' in indexes['ix_outputs_active']
  assert 'WHERE (finished_at IS NOT NULL)' in indexes['ix_outputs_finished_at']
  assert "WHERE (data ? 'submissions'::text)" in indexes['ix_batches_submissions']
  # an interrupted CONCURRENTLY build leaves an invalid index: it's built again
  sql("UPDATE pg_index SET indisvalid = false WHERE indexrelid = 'ix_outputs_active'::regclass")
  alembic('stamp', 'c1e3a5b7d9f2')
  alembic('upgrade', 'head')
  assert sql("SELECT indisvalid FROM pg_index WHERE indexrelid = 'ix_outputs_active'::regclass") == [(True,)]


def test_batches_get_their_origin_and_user(alembic, make_user):
  """e9b1c3d5f7a2: old batches get an origin and a user from what they have (backend/origins.py), malformed data included"""
  bob = make_user('bob')
  bob_id = bob.id
  sql("INSERT INTO projects (id, data) VALUES ('p', '{}')")
  sql("INSERT INTO ci_commits (hexsha, project_id, authored_datetime, committer_name, data) VALUES ('a', 'p', now(), 'Bob', '{}')")
  alembic('downgrade', 'd2f4a6b8c0e1')
  batches = {
    # created by a submission (CI=true: type ci)
    'tuning': ('2026-10-01 12:00:00', {"type": "ci", "submissions": {"s1": {"created_at": "2026-10-01T12:00:10Z", "user": "bob"}}}),
    # its first submissions are gone: its runs say they belong to one, or come from clients too old to say
    'sweep': ('2026-09-01 12:00:00', {"type": "ci", "submissions": {"s2": {"created_at": "2026-10-01T12:00:00Z", "user": "bob"}}}),
    'old-sweep': ('2026-09-01 12:00:00', {"type": "ci", "submissions": {"s4": {"created_at": "2026-10-01T12:00:00Z", "user": "bob"}}}),
    # the CI's with a custom label, with a redo from the web app later
    'matrix': ('2026-09-01 12:00:00', {"type": "ci", "submissions": {"s5": {"created_at": "not a date", "user": "bob"}}}),
    'broken': ('2026-09-01 12:00:00', {"type": "ci", "submissions": None}),
    # the CI's, with a redo from the web app later
    'default': ('2026-09-01 12:00:00', {"type": "ci", "submissions": {"s3": {"created_at": "2026-10-01T12:00:00Z", "user": "bob"}}}),
    'nightly': ('2026-09-01 12:00:00', {"type": "ci"}),
    '@bob| try': ('2026-09-01 12:00:00', {}),
    'mine': ('2026-09-01 12:00:00', {"type": "local"}),
  }
  import json
  for label, (created, data) in batches.items():
    sql("INSERT INTO batches (ci_commit_id, label, created_date, data) VALUES ((SELECT id FROM ci_commits), :label, :created, CAST(:data AS jsonb))",
        label=label, created=created, data=json.dumps(data))
  runs = [
    ('nightly', {"user": 'qaboard', "root_command_id": "pipeline"}),
    ('@bob| try', {"user": 'bob'}),
    ('mine', {"user": 'carol', "submitted_by": {"user_id": bob_id, "user_name": "bob"}}),
    ('sweep', {"user": 'bob', "root_command_id": "s2"}),
    ('old-sweep', {"user": 'bob'}),
    ('matrix', {"user": 'qaboard', "root_command_id": "pipeline"}),
  ]
  for label, data in runs:
    sql("INSERT INTO outputs (batch_id, created_date, data, metrics, configurations, extra_parameters) VALUES ((SELECT id FROM batches WHERE label = :label), '2026-10-02 08:00:00', CAST(:data AS json), '{}', '[]', '{}')",
        label=label, data=json.dumps(data))

  alembic('upgrade', 'head')
  rows = {r[0]: r[1:] for r in sql("SELECT label, origin, user_name, user_id, latest_output_datetime = created_date FROM batches")}
  assert rows == {
    'tuning': ('webapp', 'bob', bob_id, True),
    'sweep': ('webapp', 'bob', bob_id, True),
    'old-sweep': ('webapp', 'bob', bob_id, True),
    'matrix': ('ci', 'qaboard', None, True),
    'broken': ('ci', None, None, True),
    'default': ('ci', None, None, True),
    'nightly': ('ci', 'qaboard', None, True),
    '@bob| try': ('local', 'bob', None, True),
    'mine': ('local', 'bob', bob_id, True),
  }
  assert sql("SELECT author_email FROM ci_commits") == [(None,)]
  assert sql("SELECT convalidated FROM pg_constraint WHERE conname = 'fk_batches_user_id'") == [(True,)]


def test_project_views(alembic, make_user):
  """f1d3b5a7c9e2: a new table"""
  alembic('downgrade', 'e9b1c3d5f7a2')
  assert not sql("SELECT 1 FROM information_schema.tables WHERE table_name = 'project_views'")
  alembic('upgrade', 'head')
  assert sql("SELECT 1 FROM information_schema.tables WHERE table_name = 'project_views'")


def test_live_run_folders_index(alembic):
  """It finds the folders that start with a path, whatever the collation, and is built again if it was interrupted"""
  alembic('downgrade', 'c8e0a2b4d6f9')
  assert not sql("SELECT 1 FROM pg_indexes WHERE indexname = 'idx_outputs_live_folder'")
  alembic('upgrade', 'd1f3b5c7e9a0')
  [(definition,)] = sql("SELECT indexdef FROM pg_indexes WHERE indexname = 'idx_outputs_live_folder'")
  assert 'text_pattern_ops' in definition and 'WHERE (deleted IS NOT TRUE)' in definition
  sql("UPDATE pg_index SET indisvalid = false WHERE indexrelid = 'idx_outputs_live_folder'::regclass")
  sql("UPDATE alembic_version SET version_num = 'c8e0a2b4d6f9'")
  alembic('upgrade', 'd1f3b5c7e9a0')
  assert sql("SELECT indisvalid FROM pg_index WHERE indexrelid = 'idx_outputs_live_folder'::regclass") == [(True,)]


def test_redundant_commits_index_is_dropped(alembic):
  def commits_indexes():
    return {r[0] for r in sql("SELECT indexname FROM pg_indexes WHERE tablename = 'ci_commits'")}
  alembic('downgrade', 'a3c5e7f9b1d4')
  assert 'ix_ci_commits_project_id' in commits_indexes()
  alembic('upgrade', 'head')
  assert 'ix_ci_commits_project_id' not in commits_indexes()
  assert 'ix_ci_commits_project_id_authored_datetime' in commits_indexes()
  # we keep it while what replaces it isn't there
  alembic('downgrade', 'a3c5e7f9b1d4')
  sql("DROP INDEX ix_ci_commits_project_id_authored_datetime")
  alembic('upgrade', 'head')
  assert 'ix_ci_commits_project_id' in commits_indexes()
  # once it's there (e.g. e7f3b2a91c40 again), the migration drops it
  sql("CREATE INDEX ix_ci_commits_project_id_authored_datetime ON ci_commits (project_id, authored_datetime DESC)")
  alembic('stamp', 'a3c5e7f9b1d4')
  alembic('upgrade', 'head')
  assert 'ix_ci_commits_project_id' not in commits_indexes()


def test_audit_events_are_indexed_by_project(alembic):
  def audit_indexes():
    return {r[0] for r in sql("SELECT indexname FROM pg_indexes WHERE tablename = 'audit_events'")}
  assert 'ix_audit_events_project' in audit_indexes()
  alembic('downgrade', 'f4b6d8a0c2e4')
  assert 'ix_audit_events_project' not in audit_indexes()
  alembic('upgrade', 'head')
  assert 'ix_audit_events_project' in audit_indexes()


def test_audit_events_are_indexed_by_actor(alembic):
  """c3e5a7b9d1f4: and it's built again if it was interrupted"""
  valid = lambda: sql("SELECT indisvalid FROM pg_index JOIN pg_class ON pg_class.oid = indexrelid WHERE relname = 'ix_audit_events_actor_label'")
  assert valid() == [(True,)]
  alembic('downgrade', 'a9c1e3f5b7d8')
  assert not valid()
  alembic('upgrade', 'c3e5a7b9d1f4')
  sql("UPDATE pg_index SET indisvalid = false WHERE indexrelid = 'ix_audit_events_actor_label'::regclass")
  sql("UPDATE alembic_version SET version_num = 'a9c1e3f5b7d8'")
  alembic('upgrade', 'c3e5a7b9d1f4')
  assert valid() == [(True,)]


def test_outputs_metrics_become_jsonb(alembic):
  """d3f5b7c9e1a4: online, through a new column. It does nothing when metrics is already jsonb, and resumes"""
  def metrics_column():
    return tuple(sql("SELECT data_type, is_nullable, column_default FROM information_schema.columns WHERE table_name = 'outputs' AND column_name = 'metrics'")[0])
  def leftovers():
    return (sql("SELECT column_name FROM information_schema.columns WHERE table_name = 'outputs' AND column_name LIKE 'metrics_%'"),
            sql("SELECT proname FROM pg_proc WHERE proname LIKE 'qaboard_%metrics_jsonb'"),
            sql("SELECT tgname FROM pg_trigger WHERE tgname LIKE 'qaboard_%'"))
  # created by the app: already jsonb, and older versions' queries work on it (models/Output.py)
  assert metrics_column() == ('jsonb', 'NO', "'{}'::jsonb")
  assert sql("SELECT json_typeof('1'::jsonb)") == [('number',)]
  alembic('downgrade', 'a7c9e1b3d5f6')
  assert metrics_column() == ('json', 'NO', "'{}'::json")
  sql("INSERT INTO projects (id, data) VALUES ('p', '{}')")
  sql("INSERT INTO ci_commits (hexsha, project_id, authored_datetime, committer_name, data) VALUES ('a', 'p', now(), 'Bob', '{}')")
  sql("INSERT INTO batches (ci_commit_id, label, created_date, data) VALUES ((SELECT id FROM ci_commits), 'default', now(), '{}')")
  values = ['{"loss": 1.5, "a": 2, "loss": 3}', '{}', '{"text": "x\\u0000y", "escaped": "\\\\u0000"}', '{"compute_time": 1e2}']
  for metrics in values:
    sql("INSERT INTO outputs (batch_id, created_date, data, metrics, configurations, extra_parameters) "
        "VALUES ((SELECT id FROM batches), now(), '{}', CAST(:metrics AS json), '[]', '{}')", metrics=metrics)
  # an index admins may have added: it's built again on the new column.
  # (json's operators fail on NUL characters too: id 3 can't be indexed)
  sql("CREATE INDEX ix_outputs_loss ON outputs ((metrics->>'loss')) WHERE id <> 3")

  alembic('upgrade', 'head')
  assert metrics_column() == ('jsonb', 'NO', "'{}'::jsonb")
  assert leftovers() == ([], [], [])
  # duplicate keys: the last one wins, like in Python. jsonb can't store NUL characters
  assert [r[0] for r in sql("SELECT metrics FROM outputs ORDER BY id")] == [
    {"loss": 3, "a": 2}, {}, {"text": "x�y", "escaped": "\\u0000"}, {"compute_time": 100}]
  assert "((metrics ->> 'loss'::text))" in sql("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_outputs_loss'")[0][0]
  # older versions' queries keep working
  assert sql("SELECT json_typeof(metrics->'loss') FROM outputs ORDER BY id LIMIT 1") == [('number',)]
  sql("INSERT INTO outputs (batch_id, created_date, data, configurations, extra_parameters) VALUES ((SELECT id FROM batches), now(), '{}', '[]', '{}')")
  assert sql("SELECT metrics FROM outputs ORDER BY id DESC LIMIT 1") == [({},)]

  # converted by hand: nothing to convert
  alembic('stamp', 'a7c9e1b3d5f6')
  sql("ALTER TABLE outputs ALTER COLUMN metrics DROP DEFAULT")
  alembic('upgrade', 'head')
  assert metrics_column() == ('jsonb', 'NO', "'{}'::jsonb")
  assert len(sql("SELECT 1 FROM outputs")) == len(values) + 1

  # interrupted during the backfill: it resumes
  alembic('downgrade', 'a7c9e1b3d5f6')
  sql("ALTER TABLE outputs ADD COLUMN metrics_jsonb jsonb")
  sql("UPDATE outputs SET metrics_jsonb = '{\"kept\": 1}' WHERE id = 1")  # e.g. by the trigger
  alembic('upgrade', 'head')
  assert metrics_column() == ('jsonb', 'NO', "'{}'::jsonb")
  assert leftovers() == ([], [], [])
  assert [r[0] for r in sql("SELECT metrics FROM outputs ORDER BY id LIMIT 2")] == [{"kept": 1}, {}]
  sql("DROP INDEX ix_outputs_loss")


def test_namespaces_and_repository_links_are_backfilled(alembic):
  """e2f4a6c8b0d1: a legacy namespace per first segment, without members; repository links from data.git or the id"""
  alembic('downgrade', 'd6f8a0c2e4b7')
  assert not sql("SELECT 1 FROM information_schema.columns WHERE table_name = 'projects' AND column_name = 'namespace_id'")
  sql("""INSERT INTO projects (id, data) VALUES
         ('dvs/psp_swip', '{"git": {"path_with_namespace": "dvs/psp_swip", "host": "GitLab.example.com"}}'),
         ('dvs/psp_swip/libs/isp', '{"git": {"path_with_namespace": "dvs/psp_swip"}}'),
         ('solo', '{}'),
         ('cde/x_y/sub', '{"git": {"path_with_namespace": "cde/x"}}')""")
  alembic('upgrade', 'head')
  assert sql("SELECT path, kind, legacy FROM namespaces ORDER BY path") == [('cde', 'org', True), ('dvs', 'org', True), ('solo', 'org', True)]
  assert sql("SELECT count(*) FROM projects p JOIN namespaces n ON n.id = p.namespace_id AND n.path = split_part(p.id, '/', 1)") == [(4,)]
  assert sql("SELECT project_id, git_host, repo_path, subdir FROM project_repos ORDER BY project_id") == [
    ('cde/x_y/sub', '', 'cde/x_y', 'sub'),
    ('dvs/psp_swip', 'gitlab.example.com', 'dvs/psp_swip', ''),
    ('dvs/psp_swip/libs/isp', '', 'dvs/psp_swip', 'libs/isp'),
  ]
  # nobody got a role
  assert sql("SELECT count(*) FROM role_grants") == [(0,)]


def test_unlinked_sign_in_methods_leave_users_data(make_user, alembic):
  """a7c9e1b3d5f8: users.data.unlinked_sign_in moves to its own column; LDAP's lists are left alone"""
  for name in ('alice', 'bob', 'carol'):
    make_user(name)
  alembic('downgrade', 'f1a3c5e7b9d2')
  sql("""UPDATE users SET data = CASE user_name
           WHEN 'alice' THEN '{"unlinked_sign_in": ["local"], "kept": 1}'::jsonb
           WHEN 'bob' THEN '[["CN=bob,DC=example,DC=com", {"mail": ["bob@example.com"]}]]'::jsonb
           ELSE '{}'::jsonb END""")
  alembic('upgrade', 'head')
  assert sql("SELECT user_name, data, unlinked_sign_in FROM users ORDER BY user_name") == [
    ('alice', {"kept": 1}, ["local"]),
    ('bob', [["CN=bob,DC=example,DC=com", {"mail": ["bob@example.com"]}]], []),
    ('carol', {}, []),
  ]
  alembic('downgrade', 'f1a3c5e7b9d2')
  assert sql("SELECT data FROM users WHERE user_name = 'alice'") == [({"kept": 1, "unlinked_sign_in": ["local"]},)]


def test_running_runs_are_pending(alembic):
  """c1e3a5b7d9f0: runs that older Batch.stop() ended but left running stop running, and a constraint keeps it so"""
  from sqlalchemy.exc import IntegrityError
  sql("INSERT INTO projects (id, data) VALUES ('p', '{}')")
  sql("INSERT INTO ci_commits (hexsha, project_id, authored_datetime, committer_name, data) VALUES ('a', 'p', now(), 'Bob', '{}')")
  sql("INSERT INTO batches (ci_commit_id, label, created_date, data) VALUES ((SELECT id FROM ci_commits), 'default', now(), '{}')")
  def insert(is_pending, is_running):
    sql("INSERT INTO outputs (batch_id, created_date, data, configurations, extra_parameters, is_pending, is_running, is_failed) "
        "VALUES ((SELECT id FROM batches), now(), '{}', '[]', '{}', :is_pending, :is_running, false)", is_pending=is_pending, is_running=is_running)
  with pytest.raises(IntegrityError):
    insert(False, True)
  alembic('downgrade', 'a7c9e1b3d5f8')
  for status in [(False, True), (None, True), (True, True), (True, False), (False, False), (None, None)]:
    insert(*status)
  alembic('upgrade', 'head')
  assert sql("SELECT is_pending, is_running FROM outputs ORDER BY id") == [
    (False, False), (None, False), (True, True), (True, False), (False, False), (None, None)]
  with pytest.raises(IntegrityError):
    sql("UPDATE outputs SET is_pending = false WHERE is_running")
  # it runs again on a database already fixed
  alembic('stamp', 'a7c9e1b3d5f8')
  alembic('upgrade', 'head')


def test_input_metadata_is_backfilled_and_kept(alembic):
  """c4e6a8b0d2f4: the inputs' metadata as rows (backend/inputs/metadata_sync.py), filled, then kept by triggers"""
  def rows():
    return sql("""
      SELECT t.path, k.key, v.value, im.type FROM input_metadata im JOIN test_inputs t ON t.id = im.test_input_id
      JOIN metadata_keys k ON k.id = im.key_id JOIN metadata_values v ON v.id = im.value_id ORDER BY 1, 2
    """)
  alembic('downgrade', 'b9d1f3a5c7e2')
  assert not sql("SELECT 1 FROM information_schema.tables WHERE table_name = 'input_metadata'")
  sql("""INSERT INTO test_inputs (database, path, data) VALUES ('/d', 'a.png', '{"metadata": {"iso": 800, "mode": "800"}}'),
         ('/d', 'b.png', '{"metadata": {"iso": "n/a", "x": null}}'), ('/d', 'c.png', '{}')""")
  alembic('upgrade', 'head')
  assert rows() == [('a.png', 'iso', '800', 1), ('a.png', 'mode', '800', 2), ('b.png', 'iso', 'n/a', 2)]
  # b7d9f1a3c5e8: with a Unicode space next to a number too
  sql("""UPDATE test_inputs SET data = json_build_object('metadata', json_build_object('iso', U&'\\2003800')) WHERE path = 'c.png'""")
  assert rows()[-1] == ('c.png', 'iso', '\u2003800', 2)
  sql("""UPDATE test_inputs SET data = '{"metadata": {"iso": 100}}' WHERE path = 'c.png'""")
  assert rows()[-1] == ('c.png', 'iso', '100', 1)
  # the app created the tables (and the triggers) before the migration ran: inputs written since are kept, the others filled
  alembic('downgrade', 'b9d1f3a5c7e2')
  from backend.database import engine
  from backend.models import Base
  Base.metadata.create_all(engine)
  sql("""INSERT INTO test_inputs (database, path, data) VALUES ('/d', 'd.png', '{"metadata": {"camera": "A"}}')""")
  assert rows() == [('d.png', 'camera', 'A', 2)]
  alembic('upgrade', 'head')
  assert [r[:2] for r in rows()] == [('a.png', 'iso'), ('a.png', 'mode'), ('b.png', 'iso'), ('c.png', 'iso'), ('d.png', 'camera')]


def test_inputs_get_a_scope(alembic):
  """d6f8b0c2e4a7: inputs are unique per (scope, database, path); those that exist are shared by the server"""
  from sqlalchemy.exc import IntegrityError
  from backend.inputs import scopes as input_scopes
  # as before the migration: tests of inputs with scopes dropped the constraint (input_scopes.ensure_scoped_uniqueness),
  # which is checked again by the next one
  sql('ALTER TABLE test_inputs DROP CONSTRAINT IF EXISTS "_database_path"')
  sql('ALTER TABLE test_inputs ADD CONSTRAINT "_database_path" UNIQUE (database, path)')
  input_scopes._checked.clear()
  alembic('downgrade', 'c4e6a8b0d2f4')
  assert 'scope' not in {r[0] for r in sql("SELECT column_name FROM information_schema.columns WHERE table_name = 'test_inputs'")}
  sql("INSERT INTO test_inputs (database, path, data) VALUES ('/d', 'a.png', '{}')")
  alembic('upgrade', 'head')
  assert sql("SELECT scope, database, path FROM test_inputs") == [('', '/d', 'a.png')]
  with pytest.raises(IntegrityError):
    sql("INSERT INTO test_inputs (scope, database, path, data) VALUES ('', '/d', 'a.png', '{}')")
  # the code of the previous version still finds its constraint
  sql("INSERT INTO test_inputs (database, path, data) VALUES ('/d', 'a.png', '{}') ON CONFLICT (database, path) DO NOTHING")
  # it runs again
  alembic('stamp', 'c4e6a8b0d2f4')
  alembic('upgrade', 'head')
  assert sql("SELECT count(*) FROM test_inputs") == [(1,)]
  # a first input with a scope drops the constraint
  from backend.database import db_session
  input_scopes.ensure_scoped_uniqueness(db_session)
  db_session.commit()
  sql("INSERT INTO test_inputs (scope, database, path, data) VALUES ('ns/acme', '/d', 'a.png', '{}'), ('ns/other', '/d', 'a.png', '{}')")
  sql("TRUNCATE test_inputs CASCADE")


def test_public_ids_of_batches_users_and_the_rest(alembic, make_user):
  """c8e2a4f6b1d3: nullable public_id columns with a unique index, filled by the app for new rows only"""
  from backend.public_ids import TABLES
  tables = [t for t in TABLES if t != 'outputs']
  def columns():
    return {r[0] for r in sql("SELECT table_name FROM information_schema.columns WHERE column_name = 'public_id' AND table_name = ANY(:tables)", tables=tables)}
  def indexes():
    return {r[0] for r in sql("SELECT indexname FROM pg_indexes WHERE indexname = ANY(:names)", names=[f'ix_{t}_public_id' for t in tables])}
  make_user('older')
  assert columns() == set(tables) and len(indexes()) == len(tables)
  alembic('downgrade', 'a7c3e5f1b9d2')
  assert columns() == set() and indexes() == set()
  alembic('upgrade', 'head')
  assert columns() == set(tables) and len(indexes()) == len(tables)
  # rows from before keep working without one, until the `public_ids` job
  assert sql("SELECT public_id FROM users WHERE user_name = 'older'") == [(None,)]
  # down and up again (a rollback, then the deploy again): the indexes are built again, valid and unique
  alembic('downgrade', 'a7c3e5f1b9d2')
  alembic('upgrade', 'head')
  assert sql("SELECT count(*) FROM pg_index JOIN pg_class ON pg_class.oid = pg_index.indexrelid WHERE pg_class.relname = ANY(:names) AND pg_index.indisvalid",
             names=[f'ix_{t}_public_id' for t in tables]) == [(len(tables),)]
  make_user('newer')
  sql("UPDATE users SET public_id = 'abcdefghijklmnop' WHERE user_name = 'older'")
  from sqlalchemy.exc import IntegrityError
  with pytest.raises(IntegrityError):
    sql("UPDATE users SET public_id = 'abcdefghijklmnop' WHERE user_name = 'newer'")


def test_milestones_get_numbers(alembic, make_user):
  """d5a7c9e1f3b4: milestones' numbers in their project, their id for older ones (their links keep working)"""
  def index_is_valid():
    return sql("SELECT pg_index.indisvalid, pg_index.indisunique FROM pg_index JOIN pg_class ON pg_class.oid = pg_index.indexrelid "
               "WHERE pg_class.relname = 'ix_milestones_project_number'")
  alembic('downgrade', 'c8e2a4f6b1d3')
  assert index_is_valid() == []
  assert not sql("SELECT 1 FROM information_schema.columns WHERE table_name = 'milestones' AND column_name = 'number'")
  for project in ('a/one', 'a/two'):
    sql("INSERT INTO projects (id, data) VALUES (:id, '{}')", id=project)
  for project in ('a/one', 'a/two', 'a/one'):
    sql("INSERT INTO milestones (project_id, label, commit_hexsha, data, created_at, updated_at) VALUES (:p, 'm', 'abc', '{}', now(), now())", p=project)
  sql("INSERT INTO projects (id, data) VALUES ('a/none', '{}')")
  def counters():
    return sql("SELECT id, last_milestone_number FROM projects WHERE id LIKE 'a/%' ORDER BY id")
  alembic('upgrade', 'head')
  rows = sql("SELECT id, number FROM milestones ORDER BY id")
  assert len(rows) == 3 and all(number == id for id, number in rows)
  assert index_is_valid() == [(True, True)]
  # each project's counter starts at its highest number
  expected = [('a/none', None), ('a/one', rows[2][0]), ('a/two', rows[1][0])]
  assert counters() == expected
  # down and up again (a rollback, then the deploy again)
  alembic('downgrade', 'c8e2a4f6b1d3')
  assert not sql("SELECT 1 FROM information_schema.columns WHERE table_name = 'projects' AND column_name = 'last_milestone_number'")
  alembic('upgrade', 'head')
  assert sql("SELECT id, number FROM milestones ORDER BY id") == rows and index_is_valid() == [(True, True)]
  assert counters() == expected
  # up again on the new columns (the app created them on a new database, or a deploy ran it already): keeps the
  # numbers, never lowers a counter
  sql("UPDATE projects SET last_milestone_number = 1000 WHERE id = 'a/two'")
  alembic('stamp', 'c8e2a4f6b1d3')
  alembic('upgrade', 'head')
  assert sql("SELECT id, number FROM milestones ORDER BY id") == rows and index_is_valid() == [(True, True)]
  assert counters() == [('a/none', None), ('a/one', rows[2][0]), ('a/two', 1000)]
  # unique in a project
  from sqlalchemy.exc import IntegrityError
  first, _, third = rows
  with pytest.raises(IntegrityError):
    sql("UPDATE milestones SET number = :number WHERE id = :id", number=first[1], id=third[0])
  sql("DELETE FROM milestones")
  sql("DELETE FROM projects WHERE id LIKE 'a/%'")


def test_commits_keep_a_latest_output_datetime_only_if_they_got_runs(alembic):
  """bc0e3a61e1fa: commits took their authored date as latest_output_datetime; runs moved it"""
  sql("INSERT INTO projects (id, data) VALUES ('p', '{}')")
  for hexsha, latest in [('never', "'2026-10-01'"), ('ran', "'2026-10-02'"), ('unknown', 'NULL')]:
    sql(f"INSERT INTO ci_commits (hexsha, project_id, authored_datetime, latest_output_datetime, committer_name, data) "
        f"VALUES ('{hexsha}', 'p', '2026-10-01', {latest}, 'Bob', '{{}}')")
  alembic('downgrade', 'f3c5e7a9b1d4')
  alembic('upgrade', 'head')
  assert sql("SELECT hexsha, latest_output_datetime IS NOT NULL FROM ci_commits ORDER BY hexsha") == [
    ('never', False), ('ran', True), ('unknown', False)]
  alembic('downgrade', 'f3c5e7a9b1d4')
  assert sql("SELECT count(*) FROM ci_commits WHERE latest_output_datetime IS NULL") == [(0,)]
  alembic('upgrade', 'head')


def test_input_edges(alembic):
  """e7b3d9f1a5c2: the lineage of inputs, a new table; databases the app created have it already"""
  def tables():
    return {r[0] for r in sql("SELECT table_name FROM information_schema.tables WHERE table_name = 'input_edges'")}
  alembic('downgrade', '9d1e4c7a2b35')
  assert tables() == set()
  alembic('upgrade', 'head')
  assert tables() == {'input_edges'}
  indexes = {r[0] for r in sql("SELECT indexname FROM pg_indexes WHERE tablename = 'input_edges'")}
  assert {'ix_input_edges_child_input_id', 'ix_input_edges_parent_input_id', 'ix_input_edges_output_id'} <= indexes
  # created by the app, then stamped before it: upgrading again changes nothing
  alembic('stamp', '9d1e4c7a2b35')
  alembic('upgrade', 'head')
  assert tables() == {'input_edges'}


def test_sets_of_annotations_seen_from_everywhere(alembic, make_user):
  """b8d0f2a4c6e8 (then named facts): existing sets keep who sees them, and are edited by their creator; back down, every set has a project"""
  from sqlalchemy.exc import IntegrityError
  make_user('alice'), make_user('bob')
  alembic('downgrade', 'a6c8e0f2b4d6')
  # tables the app creates have no defaults for the dates
  for table in ('fact_sets', 'facts'):
    sql(f"ALTER TABLE {table} ALTER created_at SET DEFAULT now(), ALTER updated_at SET DEFAULT now()")
  sql("INSERT INTO projects (id) VALUES ('a'), ('b')")
  sql("""INSERT INTO fact_sets (id, project_id, name, kind, shared, created_by) VALUES
         (1, 'a', 'shared', 'project', true, 1), (2, 'a', 'mine', 'personal', false, 1), (3, 'b', 'mine', 'personal', false, 1), (4, 'b', 'left', 'project', true, NULL)""")
  rows = lambda: [tuple(r) for r in sql("SELECT id, project_id, name, kind, shared FROM fact_sets ORDER BY id")]
  before = rows()
  alembic('upgrade', 'd2f4b6c8e0a3')
  assert rows() == before
  assert [r[0] for r in sql("SELECT others_can_edit FROM fact_sets")] == [False] * 4
  # names, among the sets the same people see
  sql("""INSERT INTO fact_sets (id, project_id, name, kind, shared, others_can_edit, created_by) VALUES
         (5, NULL, 'shared', 'everyone', true, true, 1), (6, NULL, 'mine', 'personal', false, false, 2), (7, NULL, 'mine', 'personal', false, false, 1),
         (8, NULL, 'noise/flat', 'everyone', true, false, 2)""")
  for taken in ("(NULL, 'shared', 'everyone', true, 2)", "('a', 'shared', 'project', true, 2)", "(NULL, 'mine', 'personal', false, 2)", "(NULL, 'x', 'project', true, 2)"):
    with pytest.raises(IntegrityError):
      sql(f"INSERT INTO fact_sets (project_id, name, kind, shared, created_by) VALUES {taken}")
  # created by the app, then stamped before it: upgrading again changes nothing
  alembic('stamp', 'a6c8e0f2b4d6')
  alembic('upgrade', 'd2f4b6c8e0a3')
  # 8's annotations are about an input of b: it goes there, the others to the first project
  sql("INSERT INTO test_inputs (id, database, path) VALUES (900, '/d', 'x.png')")
  sql("INSERT INTO input_projects (project_id, test_input_id, runs, first_run_at, last_run_at) VALUES ('b', 900, 1, now(), now())")
  sql("INSERT INTO facts (set_id, input_id) VALUES (8, 900)")
  alembic('downgrade', 'a6c8e0f2b4d6')
  assert rows() == [*before, (5, 'a', 'shared-5', 'project', True), (6, 'a', 'mine-6', 'personal', False), (7, 'a', 'mine-7', 'personal', False), (8, 'b', 'noise/flat', 'project', True)]
  alembic('upgrade', 'd2f4b6c8e0a3')
  assert len(rows()) == 8


def test_notes_of_annotations_become_descriptions(alembic, make_user):
  """d2f4b6c8e0a3 (then named facts): in the boxes and in their history; nothing else changes"""
  make_user('alice')
  alembic('downgrade', 'b8d0f2a4c6e8')
  sql("INSERT INTO fact_sets (id, name, kind, shared, description, created_at, updated_at) VALUES (1, 'x', 'everyone', true, '', now(), now())")
  sql("INSERT INTO test_inputs (id, database, path) VALUES (900, '/d', 'x.png')")
  sql("""INSERT INTO facts (id, set_id, input_id, value, created_at, updated_at) VALUES
         (1, 1, 900, '{"note": "n", "labels": ["a"]}', now(), now()), (2, 1, 900, '{"labels": ["a"]}', now(), now()), (3, 1, 900, NULL, now(), now())""")
  sql("""INSERT INTO fact_changes (fact_id, version, action, changed_at, before, after) VALUES
         (1, 1, 'create', now(), NULL, '{"key": "k", "value": {"note": "m"}}'), (1, 2, 'update', now(), '{"key": "k", "value": {"note": "m"}}', '{"key": "k", "value": null}')""")
  alembic('upgrade', 'd2f4b6c8e0a3')
  values = lambda: [r[0] for r in sql("SELECT value FROM facts ORDER BY id")]
  changes = lambda: [(r[0], r[1]) for r in sql("SELECT before, after FROM fact_changes ORDER BY id")]
  assert values() == [{"description": "n", "labels": ["a"]}, {"labels": ["a"]}, None]
  said = {"key": "k", "value": {"description": "m"}}
  assert changes() == [(None, said), (said, {"key": "k", "value": None})]
  sql("UPDATE facts SET value = '{\"color\": \"red\"}' WHERE id = 2")
  alembic('downgrade', 'b8d0f2a4c6e8')
  assert values() == [{"note": "n", "labels": ["a"]}, None, None] and changes()[0][1] == {"key": "k", "value": {"note": "m"}}


def test_agents_accounts_become_developers(alembic, make_user):
  """9d1e4c7a2b35: agents need runs.ingest where they run batches: their accounts' viewer roles there become developer"""
  ids = {name: make_user(name).id for name in ('everywhere', 'scoped', 'wider', 'owner', 'not_agent', 'revoked')}
  def token(user, projects='[]', scopes='["agent"]', revoked=False):
    sql("INSERT INTO tokens (user_id, kind, name, scopes, projects, revoked) VALUES (:u, 'service', 'agent', CAST(:s AS jsonb), CAST(:p AS jsonb), :r)",
        u=ids[user], s=scopes, p=projects, r=revoked)
  def grant(user, resource_id, role, resource_type='project', expires_at=None):
    sql("INSERT INTO role_grants (subject_type, subject_id, resource_type, resource_id, role, source, granted_at, expires_at) "
        "VALUES ('user', :u, :t, :r, :role, 'manual', now(), :e)", u=ids[user], t=resource_type, r=resource_id, role=role, e=expires_at)
  def grants(user):
    return sorted(sql("SELECT resource_type, resource_id, role FROM role_grants WHERE subject_type = 'user' AND subject_id = :u", u=ids[user]))
  token('everywhere'); grant('everywhere', 'a', 'viewer'); grant('everywhere', '', 'viewer', resource_type='instance')
  token('scoped', '["a/x", "b/*", "c/y*"]'); grant('scoped', 'a/x', 'viewer'); grant('scoped', 'b/sub', 'viewer')
  grant('scoped', 'c', 'viewer'); grant('scoped', 'z', 'viewer')
  token('wider', '["a/x"]'); grant('wider', 'a', 'viewer', expires_at='2030-01-01')
  token('owner'); grant('owner', 'a', 'owner')
  token('not_agent', scopes='["read"]'); grant('not_agent', 'a', 'viewer')
  token('revoked', revoked=True); grant('revoked', 'a', 'viewer')
  alembic('downgrade', 'e7b9d1f3a5c8')
  alembic('upgrade', 'head')
  # a token without projects: all the account's roles
  assert grants('everywhere') == [('instance', '', 'developer'), ('project', 'a', 'developer')]
  # a token's projects: their grants and those under them; other wildcards, and other projects, stay
  assert grants('scoped') == [('project', 'a/x', 'developer'), ('project', 'b/sub', 'developer'), ('project', 'c', 'viewer'), ('project', 'z', 'viewer')]
  # a viewer through a wider grant: developer on the token's project alone, until the wider one expires
  assert grants('wider') == [('project', 'a', 'viewer'), ('project', 'a/x', 'developer')]
  assert sql("SELECT expires_at FROM role_grants WHERE subject_id = :u AND resource_id = 'a/x'", u=ids['wider'])[0][0].year == 2030
  # nothing lowered; other tokens, revoked agents unchanged
  assert grants('owner') == [('project', 'a', 'owner')]
  assert grants('not_agent') == [('project', 'a', 'viewer')] and grants('revoked') == [('project', 'a', 'viewer')]
  # again (the deploy again after a rollback): nothing changes
  alembic('downgrade', 'e7b9d1f3a5c8')
  alembic('upgrade', 'head')
  assert grants('wider') == [('project', 'a', 'viewer'), ('project', 'a/x', 'developer')]


def test_migrations_release_their_locks_before_the_next_one(alembic):
  """
  A page reads outputs, then test_inputs, while a migration changes test_inputs and the next one waits for outputs.
  In a single transaction, both wait for each other: PostgreSQL stops one (env.py's transaction_per_migration).
  """
  from threading import Thread
  from time import monotonic, sleep
  from sqlalchemy import text
  from backend.database import make_engine
  alembic('downgrade', 'e9b1d3f5a7c9')  # before f3a5c7d9e1b4 (test_inputs) and c8e0a2b4d6f9 (outputs)
  errors = []
  def upgrade():
    try:
      alembic('upgrade', 'head')
    except Exception as e:
      errors.append(e)
  page_engine = make_engine()  # the fixture disposes of the app's
  migrations = Thread(target=upgrade)
  try:
    with page_engine.connect() as page:
      page.execute(text("SELECT count(*) FROM outputs"))
      migrations.start()
      deadline = monotonic() + 20
      while not sql("SELECT 1 FROM pg_locks WHERE relation = 'outputs'::regclass AND NOT granted"):
        assert monotonic() < deadline and migrations.is_alive(), f"the migration never waited for outputs: {errors}"
        sleep(0.02)
      page.execute(text("SET LOCAL lock_timeout = '2s'"))
      page.execute(text("SELECT count(*) FROM test_inputs"))
  finally:
    page_engine.dispose()
    if migrations.ident:
      migrations.join(30)
  assert not errors
  assert sql("SELECT 1 FROM information_schema.columns WHERE table_name = 'outputs' AND column_name = 'missed'")


def test_branches_of_commits(alembic):
  """a4c6e8b0d2f5: the previous version's commits, and those it creates during the upgrade, are left to the worker"""
  from backend import git_refs
  from backend.database import db_session
  alembic('downgrade', '928ba1f0b313')
  sql("INSERT INTO projects (id, data) VALUES ('group/repo', '{}')")
  insert = "INSERT INTO ci_commits (hexsha, project_id, branch, authored_datetime, data) VALUES (:sha, 'group/repo', 'main', now(), '{}')"
  sql(insert, sha='a' * 40)
  alembic('upgrade', 'head')
  sql(insert, sha='b' * 40)
  assert not git_refs.all_saved(db_session, ['group/repo'])
  assert git_refs.fill(db_session) == 2 and git_refs.fill(db_session) == 0
  assert git_refs.all_saved(db_session, ['group/repo'])
  assert [tuple(r) for r in sql("SELECT r.repo, r.kind, r.name, count(*) FROM git_refs r JOIN commit_refs c ON c.ref_id = r.id GROUP BY 1, 2, 3")] == [('group/repo', 'branch', 'main', 2)]


def test_runs_from_before_are_counted(alembic):
  """c7e9a1b3d5f8: batch_run_counts has the runs from before and after it, also when the app created the table first"""
  from backend import run_counts
  from backend.database import db_session
  sql("INSERT INTO projects (id, data) VALUES ('p', '{}')")
  sql("INSERT INTO ci_commits (hexsha, project_id, authored_datetime, committer_name, data) VALUES ('a', 'p', now(), 'Bob', '{}')")
  # ids in several of its chunks, and some past the last of the 1000
  for id in (1, 1000, 1001, 2500):
    sql("INSERT INTO batches (id, ci_commit_id, label, created_date, data) VALUES (:id, (SELECT id FROM ci_commits), :label, now(), '{}')", id=id, label=f'{id}')
  def insert(batch):
    sql("INSERT INTO outputs (batch_id, created_date, data, configurations, extra_parameters, is_pending, is_running, is_failed, metrics) "
        "VALUES (:batch, now(), '{}', '[]', '{}', false, false, false, '{\"loss\": 1}')", batch=batch)
  def counted():
    db_session.remove()
    return {id: counts['valid'] for id, counts in run_counts.read(db_session, [1, 1000, 1001, 2500]).items()}
  alembic('downgrade', 'a9c1e3f5b7d2')
  assert sql("SELECT to_regclass('batch_run_counts'), (SELECT count(*) FROM pg_trigger WHERE tgname LIKE 'outputs_counts_%')") == [(None, 0)]
  for batch in (1, 1000, 1001, 1001, 2500):
    insert(batch)
  alembic('upgrade', 'head')
  assert counted() == {1: 1, 1000: 1, 1001: 2, 2500: 1}
  insert(1)
  assert counted() == {1: 2, 1000: 1, 1001: 2, 2500: 1}
  # again, on a database that has it all: like after a migration that stopped, or a table the app created
  alembic('stamp', 'a9c1e3f5b7d2')
  alembic('upgrade', 'head')
  assert counted() == {1: 2, 1000: 1, 1001: 2, 2500: 1}


def test_when_runs_from_before_started(alembic):
  """4b19e7d2a6c5: also the runs from before, and back"""
  known = lambda: sql("SELECT sum(runs), sum(plain), min(first_started)::text, max(last_started)::text FROM batch_run_counts")  # noqa: E731
  insert = lambda day: sql("INSERT INTO outputs (batch_id, created_date, data, configurations, extra_parameters, is_pending, is_running, is_failed, metrics) "  # noqa: E731
                           "VALUES (1, CAST(:day AS timestamp), '{}', '[]', '{}', false, false, false, '{}')", day=day)
  sql("INSERT INTO projects (id, data) VALUES ('p', '{}')")
  sql("INSERT INTO ci_commits (hexsha, project_id, authored_datetime, committer_name, data) VALUES ('a', 'p', now(), 'Bob', '{}')")
  sql("INSERT INTO batches (id, ci_commit_id, label, created_date, data) VALUES (1, (SELECT id FROM ci_commits), 'x', now(), '{}')")
  alembic('downgrade', 'a9c1e3f5b7d8')
  assert not sql("SELECT 1 FROM information_schema.columns WHERE table_name = 'batch_run_counts' AND column_name IN ('plain', 'first_started', 'last_started')")
  # the triggers of before still count
  insert('2026-01-10'), insert('2026-01-12')
  assert sql("SELECT sum(runs) FROM batch_run_counts") == [(2,)]
  alembic('upgrade', '4b19e7d2a6c5')
  assert known() == [(2, 2, '2026-01-10 00:00:00', '2026-01-12 00:00:00')]
  insert('2026-01-08')
  assert known() == [(3, 3, '2026-01-08 00:00:00', '2026-01-12 00:00:00')]
  # again, e.g. after it stopped
  alembic('stamp', 'a9c1e3f5b7d8')
  alembic('upgrade', '4b19e7d2a6c5')
  assert known() == [(3, 3, '2026-01-08 00:00:00', '2026-01-12 00:00:00')]


def test_what_was_stored_is_in_the_totals(alembic):
  """d5f7b9c1e3a6: also the usage from before, when the app created the table first, and back"""
  totals = lambda: sql("SELECT project_id, user_name, sum(runs), sum(server) FROM storage_totals GROUP BY 1, 2 ORDER BY 1, 2")  # noqa: E731
  insert = lambda user: sql("INSERT INTO storage_usage (batch_id, user_name, project_id, ci_commit_id, hexsha, batch_label, nb_runs, bytes, updated_at) "  # noqa: E731
                            "VALUES (1, :user, 'p', (SELECT id FROM ci_commits), 'a', 'x', 2, 10, now())", user=user)
  sql("INSERT INTO projects (id, data) VALUES ('p', '{}')")
  sql("INSERT INTO ci_commits (hexsha, project_id, authored_datetime, committer_name, data) VALUES ('a', 'p', now(), 'Bob', '{}')")
  sql("INSERT INTO batches (id, ci_commit_id, label, created_date, data) VALUES (1, (SELECT id FROM ci_commits), 'x', now(), '{}')")
  alembic('downgrade', 'c4e6a8b0d2f5')
  assert sql("SELECT to_regclass('storage_totals'), (SELECT count(*) FROM pg_trigger WHERE tgname LIKE 'storage_totals_%')") == [(None, 0)]
  insert('alice')
  alembic('upgrade', 'd5f7b9c1e3a6')
  insert('bob')
  assert totals() == [('p', 'alice', 2, 10), ('p', 'bob', 2, 10)]
  # again, on a database that has it all
  alembic('stamp', 'c4e6a8b0d2f5')
  alembic('upgrade', 'd5f7b9c1e3a6')
  assert totals() == [('p', 'alice', 2, 10), ('p', 'bob', 2, 10)]


def test_names_of_sets_are_unique(alembic, make_user):
  """f6b8d0e2a4c7: sets that had the same name get another one, but the one most people see; and it can be undone"""
  from sqlalchemy.exc import IntegrityError
  make_user('alice'), make_user('bob')
  indexes = lambda: {r[0] for r in sql("SELECT indexname FROM pg_indexes WHERE tablename IN ('annotation_sets', 'annotations')")}
  made_by_the_app = indexes()
  alembic('downgrade', 'e4a6c8d0f2b5')
  sql("INSERT INTO projects (id) VALUES ('a'), ('b')")
  sql("""INSERT INTO annotation_sets (id, project_id, name, kind, shared, description, created_by, created_at, updated_at, archived_at) VALUES
         (1, NULL, 'x', 'personal', false, '', 1, now(), now(), NULL), (2, 'a', 'x', 'project', true, '', 1, now(), now(), NULL),
         (3, NULL, 'x', 'everyone', true, '', 2, now(), now(), NULL), (4, NULL, 'x', 'personal', false, '', 2, now(), now(), NULL),
         (5, NULL, 'x-2', 'personal', false, '', 2, now(), now(), NULL), (6, NULL, 'y', 'everyone', true, '', 2, now(), now(), now()),
         (7, 'b', 'y', 'project', true, '', 2, now(), now(), NULL)""")
  names = lambda: dict(tuple(r) for r in sql("SELECT id, name FROM annotation_sets"))
  alembic('upgrade', 'head')
  # not a name that another set has
  assert names() == {1: 'x-3', 2: 'x-4', 3: 'x', 4: 'x-5', 5: 'x-2', 6: 'y-2', 7: 'y'}
  assert indexes() == made_by_the_app
  with pytest.raises(IntegrityError):
    sql("UPDATE annotation_sets SET name = 'x' WHERE id = 1")
  # whoever sees them, they keep it
  sql("UPDATE annotation_sets SET visibility = 'everyone', shared = true WHERE id = 1")
  alembic('downgrade', 'e4a6c8d0f2b5')
  assert names()[1] == 'x-3' and 'uq_annotation_sets_everyone_name' in indexes()
  # where namespaces don't share their inputs, each has its names: what a set is about says whose it is
  sql("UPDATE annotation_sets SET name = 'z' WHERE id IN (2, 7)")
  sql("INSERT INTO test_inputs (id, scope, database, path) VALUES (900, 'ns/b', '/d', 'x.png')")
  sql("INSERT INTO annotations (set_id, input_id, labels, description, method, version, created_at, updated_at) VALUES (3, 900, '{}', '', 'manual', 1, now(), now())")
  alembic('upgrade', 'head')
  assert dict(tuple(r) for r in sql("SELECT id, scope || ' ' || name FROM annotation_sets WHERE id IN (2, 3, 6, 7)")) == {2: 'ns/a z', 3: 'ns/b x', 6: ' y-2', 7: 'ns/b z'}
  # nothing to do when the app made them all
  alembic('stamp', 'e4a6c8d0f2b5')
  alembic('upgrade', 'head')
  assert indexes() == made_by_the_app


def test_who_sees_and_edits_sets_and_their_old_names(alembic, make_user):
  """a9c1e3f5b7d8: kind and others_can_edit are renamed, names lead to their set, and sets are their namespace's; and it can be undone"""
  make_user('alice')
  shape = lambda: sorted(tuple(r) for r in sql("""
    SELECT table_name::text, column_name::text, data_type::text, is_nullable::text, coalesce(column_default, '') FROM information_schema.columns WHERE table_name IN ('annotation_sets', 'annotation_set_names')
    UNION ALL SELECT tablename::text, indexname::text, '', '', '' FROM pg_indexes WHERE tablename IN ('annotation_sets', 'annotation_set_names')
    UNION ALL SELECT conrelid::regclass::text, conname::text, '', '', '' FROM pg_constraint WHERE conrelid::regclass::text IN ('annotation_sets', 'annotation_set_names') AND contype <> 'n'"""))
  made_by_the_app = shape()
  alembic('downgrade', 'f6b8d0e2a4c7')
  sql("INSERT INTO projects (id) VALUES ('a')")
  long = 'n' * 200
  sql("""INSERT INTO annotation_sets (id, project_id, scope, name, kind, shared, others_can_edit, description, created_by, created_at, updated_at) VALUES
         (1, NULL, '', 'x', 'everyone', true, true, '', 1, '2026-01-02', now()), (2, 'a', 'ns/a', 'x', 'project', true, false, '', 1, now(), now()),
         (3, NULL, '', :long, 'personal', false, true, '', 1, now(), now()), (4, NULL, '', :longer, 'everyone', true, false, '', 1, now(), now()),
         (5, NULL, '', 'none', 'everyone', true, false, '', 1, now(), now())""", long=long, longer=f'{long}-2')
  sql("INSERT INTO test_inputs (id, scope, database, path) VALUES (900, 'repo/a/b', 'data', 'x.png'), (901, 'ns/a', '/d', 'x.png')")
  sql("INSERT INTO annotations (set_id, input_id, labels, description, method, version, created_at, updated_at) SELECT 1, id, '{}', '', 'manual', 1, now(), now() FROM test_inputs WHERE id IN (900, 901)")
  alembic('upgrade', 'head')
  assert shape() == made_by_the_app
  sets = {r[0]: tuple(r)[1:] for r in sql("SELECT id, scope, name, visibility, editors FROM annotation_sets")}
  # about the files of a's repository and folders: a's. Its name was taken there
  assert sets == {1: ('ns/a', 'x-2', 'everyone', 'everyone'), 2: ('ns/a', 'x', 'project', 'creator'), 3: ('', long, 'personal', 'creator'), 4: ('', f"{long[:198]}-2", 'everyone', 'creator'),
                  5: ('', 'none', 'everyone', 'creator')}
  assert {tuple(r) for r in sql("SELECT set_id, scope, name FROM annotation_set_names WHERE until IS NULL")} == {(id, scope, name) for id, (scope, name, *_) in sets.items()}
  assert str(sql("SELECT since FROM annotation_set_names WHERE set_id = 1")[0][0]).startswith('2026-01-02')
  alembic('downgrade', 'f6b8d0e2a4c7')
  assert [tuple(r) for r in sql("SELECT id, kind, others_can_edit FROM annotation_sets ORDER BY id")] == [(1, 'everyone', True), (2, 'project', False), (3, 'personal', False), (4, 'everyone', False), (5, 'everyone', False)]
  alembic('upgrade', 'head')
  # nothing to do when the app made them all
  alembic('stamp', 'f6b8d0e2a4c7')
  alembic('upgrade', 'head')
  assert shape() == made_by_the_app


def test_annotations_have_their_own_names(alembic, make_user):
  """e4a6c8d0f2b5: tables, indexes and columns are renamed as the models have them, what annotations say is kept, and it can be undone"""
  make_user('alice')
  names = lambda: {r[0] for r in sql("""
    SELECT tablename || '.' || indexname FROM pg_indexes WHERE tablename ~ 'fact|annotation' UNION SELECT conrelid::regclass || '.' || conname FROM pg_constraint
    WHERE conrelid::regclass::text ~ 'fact|annotation' UNION SELECT relname FROM pg_class WHERE relkind = 'S' AND relname ~ 'fact|annotation'""")}
  made_by_the_app = names()
  alembic('downgrade', 'd2f4b6c8e0a3')
  assert not any('annotation' in name for name in names())
  sql("INSERT INTO fact_sets (id, name, kind, shared, description, created_at, updated_at) VALUES (1, 'x', 'everyone', true, '', now(), now())")
  sql("INSERT INTO test_inputs (id, database, path) VALUES (900, '/d', 'x.png')")
  sql("""INSERT INTO facts (id, set_id, input_id, key, value, created_at, updated_at) VALUES
         (1, 1, 900, 'car', '{"labels": ["red"], "description": "d", "color": "tomato", "attributes": {"score": 0.5}}', now(), now()),
         (2, 1, 900, 'car', NULL, now(), now()), (3, 1, 900, '', NULL, now(), now())""")
  sql("""INSERT INTO fact_changes (fact_id, version, action, changed_at, before, after) VALUES
         (1, 1, 'create', now(), NULL, '{"key": "", "value": null, "method": "manual"}'),
         (1, 2, 'update', now(), '{"key": "", "value": null, "method": "manual"}', '{"key": "car", "value": {"labels": ["red"], "color": "tomato"}, "method": "manual"}')""")
  sql("INSERT INTO projects (id) VALUES ('p')")
  sql("INSERT INTO collections (id, project_id, name, created_at, updated_at) VALUES (1, 'p', 'c', now(), now())")
  sql("INSERT INTO collection_versions (id, collection_id, version, created_at) VALUES (1, 1, 1, now())")
  regions = ['{"x": 1, "fact": "f1", "annotation": {"labels": ["car"], "version": 2}}', '{"x": 2, "fact": "f2"}', '{"x": 3}']
  for position, region in enumerate(regions):
    sql("INSERT INTO collection_members (version_id, position, test_input_id, region) VALUES (1, :p, 900, CAST(:r AS jsonb))", p=position, r=region)
  old = lambda: [[tuple(r) for r in sql(q)] for q in ("SELECT key, value FROM facts ORDER BY id", "SELECT before, after FROM fact_changes ORDER BY id", "SELECT region FROM collection_members ORDER BY position")]
  before = old()
  alembic('upgrade', 'head')
  assert names() == made_by_the_app
  assert [tuple(r) for r in sql("SELECT labels, description, color, attributes FROM annotations ORDER BY id")] == [(['car', 'red'], 'd', 'tomato', {"score": 0.5}), (['car'], '', None, None), ([], '', None, None)]
  empty = {"labels": [], "description": "", "color": None, "attributes": None, "method": "manual"}
  assert [(r[0], r[1]) for r in sql("SELECT before, after FROM annotation_changes ORDER BY id")] == [(None, empty), (empty, {**empty, "labels": ["car", "red"], "color": "tomato"})]
  assert [r[0] for r in sql("SELECT region FROM collection_members ORDER BY position")] == [
    {"x": 1, "annotation": {"id": "f1", "labels": ["car"], "version": 2}}, {"x": 2, "annotation": {"id": "f2"}}, {"x": 3}]
  alembic('downgrade', 'd2f4b6c8e0a3')
  assert old() == before
  # a new server that started before the migration made its tables, empty
  from backend.database import Base, engine
  Base.metadata.create_all(engine)
  alembic('upgrade', 'head')
  assert names() == made_by_the_app and [r[0] for r in sql("SELECT id FROM annotations ORDER BY id")] == [1, 2, 3]
  # and nothing to do when the app made them all
  alembic('stamp', 'd2f4b6c8e0a3')
  alembic('upgrade', 'head')
  assert len(sql("SELECT 1 FROM annotations")) == 3
