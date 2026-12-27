"""The branches and tags commits were seen on (backend/git_refs.py)"""
import pytest

from .conftest import new_token, bearer
from .test_access import team, ingest, PROJECT  # noqa: F401 (fixture)
from .test_sender_trust import service_token


A, B, C = 'a' * 40, 'b' * 40, 'c' * 40
CI = {"job_type": "ci", "run_context": {"origin": "ci"}}
CONFIG = {"qaboard_config": {"project": {"name": PROJECT, "reference_branch": "main"}}}


def saved(project=PROJECT):
  """{commit: {(kind, name)}}, from the tables"""
  from sqlalchemy import text
  from backend.database import db_session
  db_session.remove()
  found = {}
  for hexsha, kind, name in db_session.execute(text("""
    SELECT c.hexsha, r.kind, r.name FROM ci_commits c LEFT JOIN commit_refs cr ON cr.ci_commit_id = c.id LEFT JOIN git_refs r ON r.id = cr.ref_id
    WHERE c.project_id = :project"""), {"project": project}):
    found.setdefault(hexsha, set()).update({(kind, name)} if kind else ())
  db_session.remove()
  return found


def forget(*hexshas):
  """As if a server of the previous version had created these commits"""
  from sqlalchemy import text
  from backend.database import db_session
  db_session.execute(text("DELETE FROM commit_refs WHERE ci_commit_id IN (SELECT id FROM ci_commits WHERE hexsha = ANY(:h))"), {"h": list(hexshas)})
  db_session.execute(text("UPDATE ci_commits SET refs_saved = NULL WHERE hexsha = ANY(:h)"), {"h": list(hexshas)})
  db_session.commit()
  db_session.remove()


def fill_all(limit=2000):
  from backend import git_refs
  from backend.database import db_session
  done = []
  while n := git_refs.fill(db_session, limit):
    done.append(n)
  return done


def send(client, sha, branch, day=1, **fields):
  response = ingest(client, commit_sha=sha, commit_branch=branch, commit_authored_datetime=f"2026-10-{day:02}T12:00:00+00:00", **{**CONFIG, **CI, **fields})
  assert response.status_code == 200, response.get_json()


def listed(client, branch, project=PROJECT):
  found = client.get(f'/api/v1/commits/{branch}', query_string={"project": project, "from": "2026-09-01T00:00:00.000Z", "to": "2026-11-30T00:00:00.000Z"})
  assert found.status_code == 200, found.get_json()
  return {c['id'] for c in found.get_json()}


def branches(client, **params):
  return client.get('/api/v1/project/branches', query_string={"project": PROJECT, **params}).get_json()


def test_a_commit_stays_on_its_branch_after_the_merge(client):
  send(client, A, 'feature/x')
  send(client, B, 'feature/x', day=2)
  send(client, B, 'main', day=2)
  assert saved() == {A: {('branch', 'feature/x')}, B: {('branch', 'feature/x'), ('branch', 'main')}}
  assert listed(client, 'feature/x') == listed(client, 'origin/feature/x') == {A, B}
  assert listed(client, 'main') == {B}
  assert branches(client) == ['feature/x', 'main']
  # the other way: a branch created from the reference branch, before its first commit
  send(client, B, 'feature/y', day=2)
  assert listed(client, 'feature/y') == {B} and listed(client, 'main') == {B}
  assert branches(client, q='FEATURE') == ['feature/x', 'feature/y']
  assert branches(client, limit=1) == ['feature/x']
  batches = client.get('/api/v1/batches', query_string={"project": PROJECT, "branch": 'feature/y'}).get_json()
  assert {b['commit']['id'] for b in (batches['batches'] if isinstance(batches, dict) else batches)} == {B}


def test_tags(client):
  send(client, A, 'main')
  send(client, B, 'main', day=2)
  send(client, A, 'v1.0', commit_tag='v1.0')
  # first seen in the tag's job
  send(client, C, 'v2.0', day=3, commit_tag='v2.0')
  # then from someone's computer, who doesn't say it's a tag
  send(client, C, '', day=3, job_type='local', run_context={"origin": "local"})
  assert saved() == {A: {('branch', 'main'), ('tag', 'v1.0')}, B: {('branch', 'main')}, C: {('tag', 'v2.0')}}
  for name, commit in (('v1.0', A), ('v2.0', C), ('main', B)):
    assert client.get(f'/api/v1/commit/{name}?project={PROJECT}').get_json()['id'] == commit
  assert client.get(f'/api/v1/commit/v3.0?project={PROJECT}').status_code == 404
  assert branches(client) == ['main']
  assert listed(client, 'v2.0') == {C}


def test_who_adds_refs(team, client):
  ci, bob = service_token(team['alice']), new_token(team['bob'])["token"]
  send(client, A, 'feature/x', headers=bearer(ci))
  # someone's checkout of a known commit, or a batch from QA-Board: their branch may be temporary
  send(client, A, 'tmp', headers=bearer(new_token(team['alice'])["token"]), job_type='local', run_context={"origin": "local"})
  send(client, A, 'tmp', headers=bearer(ci), run_context={"origin": "webapp"})
  assert saved()[A] == {('branch', 'feature/x')}
  # the CI does, also when it runs as a developer
  send(client, A, 'release', headers=bearer(bob))
  send(client, A, 'v1.0', headers=bearer(bob), commit_tag='v1.0')
  assert saved()[A] == {('branch', 'feature/x'), ('branch', 'release'), ('tag', 'v1.0')}
  send(client, A, 'main', headers=bearer(bob))
  assert ('branch', 'main') in saved()[A]


@pytest.mark.parametrize('ref, tag, speaks', [
  ('refs/tags/v1', 'v1', True), ('v1', 'v1', True), (None, 'v1', True),  # GitHub, GitLab, others
  ('refs/tags/v2', 'v1', False), ('refs/heads/v1', 'v1', False), ('main', 'v1', False),
])
def test_ci_jobs_speak_for_their_tag(app, ref, tag, speaks):
  from types import SimpleNamespace
  from backend import sender_trust
  actor = SimpleNamespace(user=SimpleNamespace(kind='service', user_name='ci'), token=SimpleNamespace(kind='ci', data={"ref": ref}))
  assert sender_trust.ran_elsewhere(tag, actor, tag=True) is not speaks


def test_unknown_branches_and_odd_names(client):
  """`qa` says the commit's id, or nothing, when it doesn't know the branch"""
  send(client, A, A)
  send(client, B, None)
  send(client, C, 'x' * 1500)
  assert saved() == {A: set(), B: set(), C: set()}
  assert branches(client) == []
  # it learns it later, from anybody
  send(client, A, 'feature/x', job_type='local', run_context={"origin": "local"})
  assert saved()[A] == {('branch', 'feature/x')}


def test_history(client):
  """Commits from before are found at once, and their branches are saved by the worker"""
  from backend import git_refs
  from backend.database import db_session
  from backend.models import CiCommit
  send(client, A, 'main')
  send(client, B, 'feature/x', day=2)
  send(client, C, C, day=3)
  forget(A, B, C)
  CiCommit.query.filter(CiCommit.hexsha == A).one().branch = 'origin/main'  # from the server's clone
  db_session.commit()

  def check():
    assert listed(client, 'main') == {A} and listed(client, 'feature/x') == {B} and listed(client, 'x') == set()
    assert branches(client) == ['feature/x', 'main']
    assert branches(client, limit=5) == ['feature/x', 'main']
  assert not git_refs.all_saved(db_session, [PROJECT]) and git_refs.all_saved(db_session, ['another/project'])
  check()
  # new results meanwhile: a merge keeps the branch it's from
  send(client, B, 'main', day=2)
  assert saved() == {A: set(), B: {('branch', 'feature/x'), ('branch', 'main')}, C: set()}
  assert listed(client, 'main') == {A, B}
  assert fill_all(limit=1) == [1, 1] and fill_all() == []
  assert saved() == {A: {('branch', 'main')}, B: {('branch', 'feature/x'), ('branch', 'main')}, C: set()}
  assert git_refs.all_saved(db_session)
  assert listed(client, 'main') == {A, B} and listed(client, 'feature/x') == {B}


def test_the_worker_fills_the_history(client):
  from backend import git_refs
  from backend.database import db_session
  from backend.jobs.worker import Worker
  send(client, A, 'main')
  forget(A)
  worker = Worker(echo=False)
  worker.fill_refs()
  assert saved() == {A: {('branch', 'main')}} and worker.refs_at is not None
  # it doesn't look again at each housekeeping
  forget(A)
  worker.fill_refs()
  assert not git_refs.all_saved(db_session)
  worker.refs_at -= 3600
  worker.fill_refs()
  assert git_refs.all_saved(db_session)


def test_subprojects_share_the_refs_but_not_their_commits(client):
  from backend.models import GitRef
  for project in ('group/mono/a', 'group/mono/b', 'group/other'):
    config = {"qaboard_config": {"project": {"name": "group/mono"}}, "project_root": "group/mono"}
    send(client, A, 'main', project=project, **config)
  send(client, B, 'feature/a', project='group/mono/a')
  assert sorted((r.repo, r.name) for r in GitRef.query.all()) == [('group/mono', 'feature/a'), ('group/mono', 'main'), ('group/other', 'main')]
  assert client.get('/api/v1/project/branches?project=group/mono/b').get_json() == ['main']
  assert client.get('/api/v1/project/branches?project=group/mono/a').get_json() == ['feature/a', 'main']
  assert listed(client, 'feature/a', project='group/mono/b') == set()


def test_cleanups_keep_what_is_on_protected_branches_and_tags(client, monkeypatch):
  from backend.database import db_session
  from backend.jobs.common import Protection
  from backend.models import CiCommit, Project
  config = {"qaboard_config": {"project": {"name": PROJECT, "reference_branch": "main", "milestones": ["v1.0"]}}}
  send(client, A, 'feature/x', **config)
  send(client, A, 'v1.0', commit_tag='v1.0', **config)
  send(client, B, 'feature/x', **config)
  # those only the column knows are on it, too
  send(client, C, 'main', **config)
  forget(C)
  monkeypatch.setattr(Project, 'repo', property(lambda self: object()))
  monkeypatch.setattr(Project, 'protected_ref_commits', property(lambda self: []))
  protection = Protection(Project.query.filter(Project.id == PROJECT).one())
  assert [c.hexsha for c in db_session.query(CiCommit).filter(protection.outside_protected_branches())] == [B]


def test_deleting_a_commit_deletes_its_refs(client):
  from sqlalchemy import text
  from backend.database import db_session
  from backend.models import CiCommit
  send(client, A, 'main')
  db_session.delete(CiCommit.query.one())
  db_session.commit()
  assert db_session.execute(text("SELECT count(*) FROM commit_refs")).scalar() == 0


def test_results_sent_at_once(client, app):
  """CI jobs that start together send the first results of the same commit and branch"""
  from concurrent.futures import ThreadPoolExecutor
  def job(i):
    return ingest(app.test_client(), commit_sha=[A, B][i % 2], commit_branch=['feature/x', 'main'][i // 2 % 2], rel_input_path=f'{i}.txt', **CONFIG, **CI).status_code
  with ThreadPoolExecutor(4) as pool:
    assert set(pool.map(job, range(16))) == {200}
  assert saved() == {sha: {('branch', 'feature/x'), ('branch', 'main')} for sha in (A, B)}
