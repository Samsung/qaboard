"""
Servers whose users don't trust each other: runs' public ids (backend/public_ids.py), the same answer for what
exists and what can't be seen, projects hidden from outsiders, the users' directory.
"""
import pytest

from .test_access import ingest, team, PROJECT  # noqa: F401 (fixture)
from .test_jobs import run_jobs, start, job


def run_of(project=PROJECT):
  from backend.database import db_session
  from backend.models import Output, Batch, CiCommit
  db_session.remove()
  return Output.query.join(Batch).join(CiCommit).filter(CiCommit.project_id == project).first()


@pytest.fixture
def setting(monkeypatch):
  def set_(env, value):
    from backend import settings
    monkeypatch.setenv(env, value)
    settings.invalidate_cache()
  return set_


def test_runs_have_public_ids_and_are_found_by_both_ids(client):
  answer = ingest(client).get_json()
  public_id = answer["public_id"]
  assert len(public_id) == 16 and not public_id.isdigit()
  for ref in (answer["id"], public_id):
    response = client.get(f'/api/v1/output/{ref}/')
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["public_id"] == public_id
  assert client.get('/api/v1/output/abcdefghijklmnop/').status_code == 404
  # larger than the database's integers: not found, not an error
  assert client.get('/api/v1/output/99999999999/').status_code == 404


def test_runs_that_cant_be_seen_look_like_runs_that_dont_exist(team, client):
  run = run_of()
  for who in (client, team['dave']):
    hidden = who.get(f'/api/v1/output/{run.id}/')
    missing = who.get(f'/api/v1/output/{run.id + 1000}/')
    assert hidden.status_code == missing.status_code == 404
    assert hidden.get_json()["error"].replace(str(run.id), 'X') == missing.get_json()["error"].replace(str(run.id + 1000), 'X')
    assert PROJECT not in hidden.get_data(as_text=True)
  # a batch too
  stop = lambda id: team['dave'].post('/api/v1/batch/stop', json={"id": id})  # noqa: E731
  assert stop(run.batch_id).status_code == stop(run.batch_id + 1000).status_code == 404
  assert PROJECT not in stop(run.batch_id).get_data(as_text=True)
  assert team['carol'].get(f'/api/v1/output/{run.public_id}/').status_code == 200


def test_the_job_gives_public_ids_to_older_runs(team):
  from sqlalchemy import text
  from backend.database import db_session
  for n in range(5):
    assert ingest(team['root'], rel_input_path=f"inputs/{n}.txt").status_code == 200
  db_session.execute(text("UPDATE outputs SET public_id = NULL WHERE id % 2 = 0"))
  db_session.commit()
  started = start(team['root'], kind='public_ids', page=2)
  run_jobs()
  done = job(team['root'], started["id"])
  assert done["status"] == "done", done
  db_session.remove()
  ids = [i for (i,) in db_session.execute(text("SELECT public_id FROM outputs"))]
  assert len(ids) == 6 and all(ids) and len(set(ids)) == 6
  assert done["progress"]["runs_left"] == 0


def test_projects_hidden_from_outsiders(team, client, setting):
  nothing = 'group/nothing'
  dave = team['dave']
  # by default, outsiders learn which projects exist
  assert dave.get(f'/api/v1/project?project={PROJECT}').status_code == 403
  assert dave.get(f'/api/v1/project?project={nothing}').status_code == 404
  setting('QABOARD_HIDE_FROM_OUTSIDERS', '1')
  for who in (client, dave):
    hidden, missing = (who.get(f'/api/v1/project?project={p}') for p in (PROJECT, nothing))
    assert hidden.status_code == missing.status_code
    hidden, missing = hidden.get_json(), missing.get_json()
    assert hidden["error"].replace(PROJECT, 'X') == missing["error"].replace(nothing, 'X')
    # and not who to ask
    assert not hidden.get("owners") and not missing.get("owners")
    assert hidden.keys() == missing.keys()
  # the New project dialog doesn't tell either, when outsiders can't create projects in the namespace (when they
  # can, it must say that the name is taken)
  setting('QABOARD_PROJECTS_CREATE', 'namespace-members')
  hidden, missing = (dave.get(f'/api/v1/projects/check?project={p}').get_data(as_text=True) for p in (PROJECT, nothing))
  assert hidden.replace('secret', 'X') == missing.replace('nothing', 'X')
  assert '"exists":false' in hidden.replace(' ', '')
  # members see their project
  assert team['carol'].get(f'/api/v1/project?project={PROJECT}').status_code == 200
  # a request for access is answered the same, and nobody is told about the one that doesn't exist
  for project in (PROJECT, nothing):
    response = dave.post('/api/v1/project/access/requests', json={"project": project, "role": "viewer"})
    assert response.status_code in (200, 201), response.get_json()


def test_the_directory_can_show_only_people_one_works_with(team, setting):
  def found(client, q):
    return {u["user_name"] for u in client.get(f'/api/v1/directory?q={q}').get_json()["users"]}
  assert 'bob' in found(team['dave'], 'bo')
  setting('QABOARD_USERS_DIRECTORY', 'shared')
  # alice shares a project with bob, dave shares nothing
  assert 'bob' in found(team['alice'], 'bo')
  assert 'bob' not in found(team['dave'], 'bo')
  # whom one already knows: by their exact user name or verified email
  assert 'bob' in found(team['dave'], 'bob')
  assert 'bob' not in found(team['dave'], 'bob@example.com')
  from backend.database import db_session
  from backend.models import User
  User.query.filter_by(user_name='bob').one().verified_email = 'bob@example.com'
  db_session.commit()
  assert 'bob' in found(team['dave'], 'BOB@example.com')
  # admins find everyone
  assert 'dave' in found(team['root'], 'dav')
