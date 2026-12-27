"""
The project's configuration follows its reference branch, also when the server already knew the commit
(backend/project_config.py): after a fast-forward merge, or when a developer's runs came before the CI's.
"""
import threading

import pytest

from .conftest import new_token, bearer
from .test_access import team, ingest, PROJECT  # noqa: F401 (fixtures)
from .test_sender_trust import service_token

# (the team's project already has a commit, 'c' * 40)
OLD, NEW, NEWER = 'a' * 40, 'b' * 40, 'e' * 40


def send(client, sha, version, branch="master", job_type="ci", token=None, **extra):
  """A run's results, with the qaboard.yaml of its commit"""
  answer = ingest(client, headers=bearer(token) if token else None, commit_sha=sha, commit_branch=branch, job_type=job_type, **{
    "qaboard_config": {"project": {"name": PROJECT, "reference_branch": "master"}, "version": version},
    "qaboard_metrics": {"main_metrics": [version]}, **extra})
  assert answer.status_code == 200, answer.get_data(as_text=True)
  return answer


def project_data():
  from backend.database import db_session
  from backend.models import Project
  db_session.remove()
  return db_session.get(Project, PROJECT).data


def version():
  data = project_data()
  assert data["qatools_metrics"] == {"main_metrics": [data["qatools_config"]["version"]]}
  return data["qatools_config"]["version"]


@pytest.fixture
def ci(team):
  return service_token(team['alice'])


def test_after_a_fast_forward_merge(client, ci):
  send(client, OLD, "old", token=ci)
  send(client, NEW, "new", branch="feature", token=ci)
  assert version() == "old"
  # merged: the CI of the reference branch runs on the same commit
  send(client, NEW, "new", token=ci)
  assert version() == "new"


def test_when_a_developers_runs_came_before_the_cis(client, team, ci, monkeypatch):
  monkeypatch.setenv('QABOARD_CONFIGURATION_FROM', 'verified')
  bob = new_token(team['bob'])["token"]
  send(client, OLD, "old", token=ci)
  send(client, NEW, "new", job_type="local", token=bob)
  assert version() == "old"
  send(client, NEW, "new", token=ci)
  assert version() == "new"


def test_old_commits_that_run_again_dont_bring_their_configuration_back(client, ci):
  send(client, OLD, "old", token=ci)
  send(client, NEW, "new", token=ci)
  send(client, OLD, "old", token=ci)
  assert version() == "new"
  # nor when they had been on another branch first
  send(client, NEWER, "newer", branch="feature", token=ci)
  send(client, OLD, "old", token=ci)
  assert version() == "new"
  send(client, NEWER, "newer", token=ci)
  send(client, NEW, "new", token=ci)
  assert version() == "newer"


@pytest.mark.parametrize('rerun', [OLD, NEW])
def test_projects_from_before_we_noted_which_commit_it_came_from(client, ci, rerun):
  from sqlalchemy import text
  from backend.database import db_session
  from backend.project_config import FROM_COMMIT
  send(client, OLD, "old", token=ci)
  send(client, NEW, "new", token=ci)
  db_session.execute(text("UPDATE projects SET data = data - :key"), {"key": FROM_COMMIT})
  db_session.commit()
  send(client, rerun, "old" if rerun == OLD else "new", token=ci)
  assert version() == "new"
  assert project_data()[FROM_COMMIT] == NEW


def test_who_doesnt_speak_for_the_project(client, team, ci, monkeypatch):
  monkeypatch.setenv('QABOARD_CONFIGURATION_FROM', 'verified')
  send(client, OLD, "old", token=ci)
  send(client, NEW, "new", branch="feature", token=ci)
  bob = new_token(team['bob'])["token"]
  answer = send(client, NEW, "new", token=bob)
  assert version() == "old" and "service account" in answer.headers['X-QABoard-Warning']
  # nothing to tell on the results of older commits, nor when nothing changed
  assert 'X-QABoard-Warning' not in send(client, OLD, "older", token=bob).headers
  assert 'X-QABoard-Warning' not in send(client, NEW, "old", token=bob).headers


def test_what_isnt_the_reference_branchs_ci(client, ci):
  send(client, OLD, "old", token=ci)
  send(client, NEW, "new", branch="feature", token=ci)
  # someone's computer: maybe with changes in qaboard.yaml that aren't committed
  send(client, NEW, "mine", job_type="local", token=ci)
  # batches started from the web app run in a CI's environment
  send(client, NEW, "theirs", token=ci, run_context={"origin": "webapp"})
  send(client, NEW, "new", branch="other", token=ci)
  # which one is the reference: the project says, not a commit of another branch
  send(client, NEW, "new", branch="other", token=ci, qaboard_config={"project": {"name": PROJECT, "reference_branch": "other"}, "version": "new"})
  # jobs of tags send their tag as their branch
  send(client, NEW, "new", token=ci, commit_tag="master")
  assert version() == "old"


def test_batch_tokens_change_nothing(client, ci):
  from backend.models import CiCommit
  from backend.database import db_session
  send(client, OLD, "old", token=ci)
  send(client, NEW, "new", branch="feature", token=ci)
  CiCommit.get_or_create(session=db_session, hexsha=NEW, project_id=PROJECT, existing_only=True, data={
    "commit_branch": "master", "job_type": "ci", "qaboard_config": {"project": {"reference_branch": "master"}, "version": "new"},
    "qaboard_metrics": {"main_metrics": ["new"]}})
  db_session.commit()
  assert version() == "old"


def test_the_results_that_follow_cost_nothing(client, ci):
  """Once per commit: a commit has thousands of runs, whose results come at the same time"""
  from sqlalchemy import event
  from backend.database import engine
  send(client, OLD, "old", token=ci)
  send(client, NEW, "new", branch="feature", token=ci)
  send(client, NEW, "new", token=ci)
  statements = []
  listener = lambda conn, cursor, statement, *args: statements.append(statement)  # noqa: E731
  event.listen(engine, 'before_cursor_execute', listener)
  try:
    send(client, NEW, "new", token=ci)
  finally:
    event.remove(engine, 'before_cursor_execute', listener)
  assert not [s for s in statements if 'projects' in s and 'UPDATE' in s.split('WHERE')[-1]]
  assert version() == "new"


def test_results_of_two_commits_at_once(make_client, client, ci):
  """Whichever comes last, the project ends with the newest commit's"""
  send(client, OLD, "old", token=ci)
  send(client, NEW, "new", branch="feature", token=ci)
  send(client, NEWER, "newer", branch="feature", token=ci)
  errors = []

  def results(sha, of):
    try:
      for i in range(5):
        send(make_client(), sha, of, token=ci, rel_input_path=f"{of}/{i}")
    except BaseException as e:
      errors.append(e)
  threads = [threading.Thread(target=results, args=args) for args in [(NEW, "new"), (NEWER, "newer"), (NEW, "new"), (NEWER, "newer")]]
  for thread in threads:
    thread.start()
  for thread in threads:
    thread.join()
  assert not errors, errors
  assert version() == "newer"


@pytest.mark.parametrize('config', ["oops", ["oops"], {"project": "oops"}, {"project": ["name"]}])
@pytest.mark.parametrize('sha', [NEW, NEWER])
def test_configurations_that_arent_one(client, team, ci, config, sha):
  """From other clients than `qa`, which refuses to load them. The results are saved, and the project's pages still work"""
  from backend.models import CiCommit
  send(client, OLD, "old", token=ci)
  send(client, NEW, "new", branch="feature", token=ci)
  send(client, sha, "new", token=ci, qaboard_config=config)
  assert version() == "old"
  assert not CiCommit.query.filter(CiCommit.hexsha == NEWER, CiCommit.data['qatools_config'].astext.like('%oops%')).count()
  for url in ('projects', f'commits?project={PROJECT}', f'project?project={PROJECT}', f'commit/{sha}?project={PROJECT}'):
    assert team['root'].get(f'/api/v1/{url}').status_code == 200, url
  # and the next ones are read
  send(client, 'f' * 40, "next", token=ci)
  assert version() == "next"


def test_results_dont_wait_for_new_commits(client, ci):
  """Inserting a commit locks its project's key until the transaction ends: following the project doesn't change its key"""
  from sqlalchemy import text
  from backend.database import engine
  send(client, OLD, "old", token=ci)
  send(client, NEW, "new", branch="feature", token=ci)
  with engine.connect() as connection, connection.begin():
    connection.execute(text("SELECT 1 FROM projects WHERE id = :id FOR KEY SHARE"), {"id": PROJECT})
    results = threading.Thread(target=send, args=(client, NEW, "new"), kwargs={"token": ci})
    results.start()
    results.join(timeout=5)
    waited = results.is_alive()
  results.join()
  assert not waited
  assert version() == "new"
