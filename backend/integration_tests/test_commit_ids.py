"""
Commits looked up by their id, or the start of it (backend/commit_ids.py), and the branch they're saved on when several
CI jobs send results for the same one (CiCommit.update_branch).
"""
import pytest

from .conftest import new_token, bearer
from .test_access import team, ingest, PROJECT  # noqa: F401 (fixture)
from .test_sender_trust import service_token


COMMIT = 'abc1' + '0' * 36
OTHER = 'abc1' + 'f' * 36


def commits():
  from backend.database import db_session
  from backend.models import CiCommit
  db_session.remove()
  return {c.hexsha: c for c in CiCommit.query.filter(CiCommit.project_id == PROJECT).all()}


def get(client, ref):
  response = client.get(f'/api/v1/commit/{ref}?project={PROJECT}')
  return response.get_json()['id'] if response.status_code == 200 else response.status_code


def test_lookups(client):
  assert ingest(client, commit_sha=COMMIT, commit_authored_datetime="2026-10-01T12:00:00+00:00").status_code == 200
  assert get(client, COMMIT) == get(client, COMMIT[:8]) == get(client, 'abc1') == COMMIT
  assert get(client, OTHER) == get(client, 'abc2') == 404
  # neither LIKE patterns, nor what's too short to be an id
  assert get(client, '%25') == get(client, '_bc1') == get(client, 'abc') == 404
  # results of the start of an id are the commit's
  assert ingest(client, commit_sha=COMMIT[:10]).status_code == 200
  assert list(commits()) == [COMMIT]
  # unless several start with it
  assert ingest(client, commit_sha=OTHER).status_code == 200
  ambiguous = ingest(client, commit_sha='abc1')
  assert ambiguous.status_code == 404 and "several commits" in ambiguous.get_json()["error"]
  assert set(commits()) == {COMMIT, OTHER}


def test_runs_outside_git_stay_their_senders(client):
  """`_` matches any character in LIKE: the runs of a_c went to abc's commit"""
  assert ingest(client, commit_sha='<local:abc>', commit_branch='<local:abc>').status_code == 200
  assert ingest(client, commit_sha='<local:a_c>', commit_branch='<local:a_c>').status_code == 200
  assert set(commits()) == {'<local:abc>', '<local:a_c>'}


def test_search_by_id(client):
  assert ingest(client, commit_sha=COMMIT).status_code == 200
  assert ingest(client, commit_sha='<local:alice>').status_code == 200

  def found(query):
    listed = client.get('/api/v1/commits', query_string={"project": PROJECT, "q": query, "from": "2026-09-01T00:00:00.000Z", "to": "2026-11-01T00:00:00.000Z"})
    assert listed.status_code == 200, listed.get_json()
    return {c['id'] for c in listed.get_json()}
  assert found('id:abc1') == found('id:ABC1') == found('abc1') == found(f'id:{COMMIT}') == {COMMIT}
  assert found('id:<local') == found('-id:abc1') == {'<local:alice>'}
  assert found('id:abc2') == set()


@pytest.mark.parametrize('collation', ['C', 'en_US.utf8', 'en-US-x-icu', 'C.utf8'])
def test_uses_the_index_in_any_collation(app, collation):
  """PostgreSQL's image creates databases in en_US.utf8, where LIKE 'abc%' reads the whole table"""
  from sqlalchemy import text, column, select, table
  from sqlalchemy.dialects import postgresql
  from backend.commit_ids import id_filter
  from backend.database import engine
  with engine.connect() as connection:
    if not connection.execute(text("SELECT 1 FROM pg_collation WHERE collname = :name"), {"name": collation}).first():
      pytest.skip(f"This PostgreSQL doesn't have {collation}")
    connection.execute(text(f'CREATE TEMPORARY TABLE ids (hexsha varchar COLLATE "{collation}")'))
    connection.execute(text("INSERT INTO ids SELECT md5(i::text) || '00000000' FROM generate_series(1, 20000) i"))
    # what some collations sort among the ids, ignoring the punctuation
    known = connection.execute(text("SELECT min(hexsha) FROM ids")).scalar()
    odd = [known[:4] + '-x', known[:4].upper() + 'A', '<' + known]
    for value in odd:
      connection.execute(text("INSERT INTO ids VALUES (:value)"), {"value": value})
    connection.execute(text("CREATE INDEX ids_hexsha ON ids (hexsha)"))
    connection.execute(text("ANALYZE ids"))
    for commit_id, length in ((known, 40), (known[:8], 8), (known[:4], 4), (odd[0], None)):
      query = select(column('hexsha')).select_from(table('ids')).where(id_filter(column('hexsha'), commit_id))
      sql = str(query.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
      found = {row[0] for row in connection.exec_driver_sql(sql.replace('%%', '%').replace('%', '%%'))}
      everything = {row[0] for row in connection.execute(text("SELECT hexsha FROM ids"))}
      assert found == {h for h in everything if (h.startswith(commit_id) if length else h == commit_id)}
      plan = '\n'.join(row[0] for row in connection.exec_driver_sql('EXPLAIN ' + sql.replace('%%', '%').replace('%', '%%')))
      assert 'Index Cond' in plan and 'Seq Scan' not in plan, plan
    connection.rollback()


CI = {"job_type": "ci", "run_context": {"origin": "ci", "provider": "gitlab"}}


def test_fast_forward_merge(team, client):
  """The commit was tested on its branch, then on the reference branch: it's the same one"""
  from backend.database import db_session
  from backend.jobs.common import Protection
  from backend.models import CiCommit, Project
  ci = bearer(service_token(team['alice']))
  config = {"qaboard_config": {"project": {"name": PROJECT, "reference_branch": "main"}}}
  before, merged = '1' * 40, '2' * 40
  assert ingest(client, headers=ci, commit_sha=before, commit_branch='main', commit_authored_datetime="2026-10-02T12:00:00+00:00", **config, **CI).status_code == 200
  feature = dict(headers=ci, commit_sha=merged, commit_authored_datetime="2026-10-03T12:00:00+00:00", **config, **CI)
  assert ingest(client, commit_branch='feature/x', **feature).status_code == 200
  assert get(team['alice'], 'main') == before

  assert ingest(client, commit_branch='main', **feature).status_code == 200
  assert commits()[merged].branch == 'main'
  assert get(team['alice'], 'main') == merged
  # cleanups keep it like the reference branch's others
  protection = Protection(Project.query.filter(Project.id == PROJECT).one())
  unprotected = {c.hexsha for c in CiCommit.query.filter(CiCommit.project_id == PROJECT, protection.outside_protected_branches())}
  assert merged not in unprotected and before not in unprotected
  db_session.remove()
  # and it stays there
  assert ingest(client, commit_branch='release/2', **feature).status_code == 200
  assert ingest(client, commit_branch='feature/x', **feature).status_code == 200
  assert commits()[merged].branch == 'main'


def test_who_moves_a_commit_to_the_reference_branch(team, client):
  ci, bob = service_token(team['alice']), new_token(team['bob'])["token"]
  config = {"qaboard_config": {"project": {"name": PROJECT, "reference_branch": "main"}}}
  sha = '3' * 40

  def branch_after(token, branch='main', **fields):
    assert ingest(client, headers=bearer(token), commit_sha=sha, commit_branch=branch, **{**config, **CI, **fields}).status_code == 200
    return commits()[sha].branch
  assert branch_after(ci, 'feature/x') == 'feature/x'
  # the reference branch is the project's, whatever a commit says
  assert branch_after(bob, 'mine', qaboard_config={"project": {"name": PROJECT, "reference_branch": "mine"}}) == 'feature/x'
  # someone's checkout, and a batch started from QA-Board, aren't the CI
  alice = new_token(team['alice'])["token"]
  assert branch_after(alice, job_type='local', run_context={"origin": "local"}) == 'feature/x'
  assert branch_after(alice, run_context={"origin": "webapp"}) == 'feature/x'
  # a tag named like the branch
  assert branch_after(ci, commit_tag='main') == 'feature/x'
  # any CI job, also one that runs as a developer: its environment variables say the branch
  assert branch_after(bob) == 'main'


def test_a_ci_job_that_ran_elsewhere_doesnt_move_a_commit(team, client):
  from backend.database import db_session
  from backend.models import Token
  ci, sha = service_token(team['alice']), '5' * 40
  config = {"qaboard_config": {"project": {"name": PROJECT, "reference_branch": "main"}}}
  send = lambda branch: ingest(client, headers=bearer(ci), commit_sha=sha, commit_branch=branch, **config, **CI)
  assert send('feature/x').status_code == 200
  # the token of a job, exchanged from its ID token (backend/ci_trust.py)
  token = Token.query.order_by(Token.id.desc()).first()
  token.kind, token.data = 'ci', {**(token.data or {}), "ref": "refs/heads/feature/x"}
  db_session.commit()
  assert send('main').status_code == 200
  assert commits()[sha].branch == 'feature/x'
  token = Token.query.order_by(Token.id.desc()).first()
  token.data = {**token.data, "ref": "refs/heads/main"}
  db_session.commit()
  assert send('main').status_code == 200
  assert commits()[sha].branch == 'main'


def test_commits_whose_branch_we_didnt_know(client):
  sha = '4' * 40
  # older versions of `qa` send the commit's id as its branch, from detached checkouts
  assert ingest(client, commit_sha=sha, commit_branch=sha).status_code == 200
  assert commits()[sha].branch is None
  # not a tag's name: the commit has a branch, that another job may tell
  assert ingest(client, commit_sha=sha, commit_branch='v1', commit_tag='v1').status_code == 200
  assert commits()[sha].branch is None
  assert ingest(client, commit_sha=sha, commit_branch='feature/x').status_code == 200
  assert ingest(client, commit_sha=sha, commit_branch='feature/y').status_code == 200
  assert commits()[sha].branch == 'feature/x'
  # those saved with their id as branch
  from backend.database import db_session
  commit = commits()[sha]
  commit.branch = sha
  db_session.commit()
  assert ingest(client, commit_sha=sha, commit_branch='feature/z').status_code == 200
  assert commits()[sha].branch == 'feature/z'
