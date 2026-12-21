"""
projects.hide_from_outsiders (QABOARD_HIDE_FROM_OUTSIDERS): who can't see a project gets the answers they would get
if it didn't exist, status and body, on the project endpoints, the New project dialog's check, ingest (signed in or
not) and access requests. Off, the answers say which projects exist, as before.
"""
import json
import re

import pytest

from .conftest import new_token, bearer
from .test_access import ingest, team, PROJECT, SHA  # noqa: F401 (fixture)
from .test_public_ids import setting  # noqa: F401 (fixture)


MISSING = 'group/absent'
NAMES = {PROJECT: 'secret', MISSING: 'absent'}


def same(response, project) -> str:
  """The answer, with the project's name replaced: what must be identical for a hidden project and a missing one"""
  body = response.get_data(as_text=True)
  try:
    body = json.dumps(json.loads(body), sort_keys=True)
  except ValueError:
    pass
  body = body.replace(project, '<project>')
  body = re.sub(rf'\b{NAMES[project]}\b', '<name>', body)
  return f"{response.status_code} {body}"


def endpoints(project):
  """(method, url, json) of what takes a project, other than ingest and access requests"""
  return {
    "project": ("GET", f'/api/v1/project?project={project}', None),
    "lifecycle": ("GET", f'/api/v1/project/lifecycle?project={project}', None),
    "archive": ("POST", '/api/v1/project/archive', {"project": project, "archived": True}),
    "commits": ("GET", f'/api/v1/commits?project={project}', None),
    "commit": ("GET", f'/api/v1/commit/{SHA}?project={project}', None),
    "compare": ("GET", f'/api/v1/commit/{SHA}/compare?project={project}', None),
    "branches": ("GET", f'/api/v1/project/branches?project={project}', None),
    "milestones": ("GET", f'/api/v1/milestones?project={project}', None),
    "groups": ("GET", f'/api/v1/tests/groups?project={project}&name=extra-batches', None),
    "storage rules": ("GET", f'/api/v1/storage/rules?project={project}', None),
    "access": ("GET", f'/api/v1/project/access?project={project}', None),
    "save groups": ("POST", f'/api/v1/tests/groups?project={project}&name=extra-batches', {"groups": {}}),
    "milestone": ("POST", '/api/v1/milestones', {"project": project, "label": "m", "commit_hexsha": SHA, "commit_project_id": project, "batch": "default"}),
    "create": ("POST", '/api/v1/projects', {"project": project}),
    "check": ("GET", f'/api/v1/projects/check?project={project}', None),
  }


def call(client, method, url, body, headers=None):
  return client.open(url, method=method, json=body, headers=headers or {})


@pytest.mark.parametrize('create', ['namespace-members', 'admins'])
def test_hidden_projects_answer_like_missing_ones(team, client, setting, create):
  setting('QABOARD_HIDE_FROM_OUTSIDERS', '1')
  setting('QABOARD_PROJECTS_CREATE', create)
  for who, caller in (('anonymous', client), ('outsider', team['dave'])):
    hidden, missing = endpoints(PROJECT), endpoints(MISSING)
    for name in hidden:
      answers = [same(call(caller, *endpoint), project) for endpoint, project in ((hidden[name], PROJECT), (missing[name], MISSING))]
      assert answers[0] == answers[1], (who, name)
      assert 'alice' not in answers[0], (who, name)
    # the web app says that it may not exist (NoProjectAccess.jsx)
    refused = caller.get(f'/api/v1/project?project={PROJECT}').get_json()
    assert refused["may_not_exist"] is True, who
  # members still see it
  assert team['carol'].get(f'/api/v1/project?project={PROJECT}').status_code == 200
  check = team['carol'].get(f'/api/v1/projects/check?project={PROJECT}').get_json()
  assert check["exists"] and check["can_read"]


@pytest.mark.parametrize('auth', ['off', 'warn', 'token'])
@pytest.mark.parametrize('create', ['namespace-members', 'admins'])
def test_results_for_hidden_projects_are_refused_like_for_missing_ones(team, client, setting, auth, create):
  setting('QABOARD_HIDE_FROM_OUTSIDERS', '1')
  setting('QABOARD_PROJECTS_CREATE', create)
  setting('QABOARD_INGEST_AUTH', auth)
  token = new_token(team['dave'])["token"]
  # what `qa` sends: a run, its commit, its batch
  sends = {
    "run": lambda p, headers: ingest(client, project=p, headers=headers),
    "commit": lambda p, headers: client.post('/api/v1/commit/', json={"project": p, "commit_sha": SHA}, headers=headers or {}),
    "batch": lambda p, headers: client.post('/api/v1/batch/', json={"project": p, "commit_sha": SHA, "batch_label": "default"}, headers=headers or {}),
  }
  for who, headers in (('anonymous', None), ('outsider', bearer(token))):
    for what, send in sends.items():
      hidden, missing = (send(p, headers) for p in (PROJECT, MISSING))
      assert hidden.status_code in (401, 403), (who, what, hidden.get_json())
      assert same(hidden, PROJECT) == same(missing, MISSING), (who, what)
      assert hidden.headers.get('X-QABoard-Warning') == missing.headers.get('X-QABoard-Warning')
      assert 'alice' not in hidden.get_data(as_text=True)
  # nothing was saved, nothing was created
  from backend.database import db_session
  from backend.models import Output, Project
  db_session.remove()
  assert Output.query.count() == 1
  assert db_session.get(Project, MISSING) is None
  # members still send results
  assert ingest(client, headers=bearer(new_token(team['bob'])["token"]), rel_input_path="inputs/b.txt").status_code == 200


def test_anonymous_results_where_outsiders_create_projects(team, client, setting):
  """projects.create: anywhere: a name that's taken can't be hidden from who could create it (docs: what outsiders can still tell)"""
  setting('QABOARD_HIDE_FROM_OUTSIDERS', '1')
  setting('QABOARD_INGEST_AUTH', 'off')
  for project in (PROJECT, MISSING):
    assert ingest(client, project=project, rel_input_path="inputs/c.txt").status_code == 200


def test_access_requests_are_answered_the_same(team, client, setting):
  setting('QABOARD_HIDE_FROM_OUTSIDERS', '1')
  dave = team['dave']
  answers = []
  for project in (PROJECT, MISSING):
    response = dave.post('/api/v1/project/access/requests', json={"project": project, "role": "viewer"})
    body = {k: v for k, v in response.get_json().items() if k not in ('id', 'public_id', 'created_at')}
    answers.append((response.status_code, json.dumps(body, sort_keys=True).replace(project, '<project>')))
    # again: updates the request
    again = dave.post('/api/v1/project/access/requests', json={"project": project, "role": "developer"})
    answers.append((again.status_code, again.get_json()["role"]))
  assert answers[:2] == answers[2:]
  assert answers[0][0] == 201 and answers[1] == (200, "developer")
  # anonymous callers sign in first, for both
  hidden, missing = (client.post('/api/v1/project/access/requests', json={"project": p, "role": "viewer"}) for p in (PROJECT, MISSING))
  assert same(hidden, PROJECT) == same(missing, MISSING)


def test_off_by_default_answers_say_which_projects_exist(team, client, setting):
  dave = team['dave']
  hidden, missing = (dave.get(f'/api/v1/project?project={p}') for p in (PROJECT, MISSING))
  assert (hidden.status_code, missing.status_code) == (403, 404)
  assert [o["name"] for o in hidden.get_json()["owners"]] == ['alice']
  assert "may_not_exist" not in hidden.get_json()
  assert missing.get_json()["error"] == f"There is no project {MISSING}."
  assert client.get(f'/api/v1/project?project={PROJECT}').status_code == 401
  check = dave.get(f'/api/v1/projects/check?project={PROJECT}').get_json()
  assert (check["exists"], check["can_read"]) == (True, False)
  assert dave.post('/api/v1/project/access/requests', json={"project": MISSING, "role": "viewer"}).status_code == 404
  assert dave.post('/api/v1/project/access/requests', json={"project": PROJECT, "role": "viewer"}).status_code == 201
  # results sent without sign-in, or by outsiders, are saved as unverified where ingest.auth allows them
  setting('QABOARD_PROJECTS_CREATE', 'namespace-members')
  for headers in (None, bearer(new_token(dave)["token"])):
    response = ingest(client, headers=headers, rel_input_path="inputs/d.txt")
    assert response.status_code == 200, response.get_json()
  missing = ingest(client, project=MISSING)
  assert missing.status_code == 401 and missing.get_json()["reason"] == "sign_in_required"
  setting('QABOARD_INGEST_AUTH', 'token')
  refused = ingest(client, headers=bearer(new_token(dave)["token"]), rel_input_path="inputs/e.txt")
  assert refused.status_code == 403 and refused.get_json()["reason"] == "missing_role"
