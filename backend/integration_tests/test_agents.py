"""
Agents (backend/agents.py, docs/design/batch-agents.md): a team's `qa agent run` asks for the batches people start
in its projects, and runs them. The server keeps requests; an agent's token does nothing else.
"""
import datetime

import pytest

from .conftest import new_token, bearer
from .test_access import team, ingest, PROJECT, SHA  # noqa: F401 (fixtures)
from .test_jobs import storage  # noqa: F401 (fixture)


@pytest.fixture(autouse=True)
def no_server_runner(monkeypatch):
  monkeypatch.delenv('QABOARD_TUNING_RUNNER', raising=False)


@pytest.fixture(autouse=True)
def accepts_uploads(storage, monkeypatch):
  """Agents' runs send their files: the server takes them"""
  from backend import config
  root = storage / "uploads"
  root.mkdir(exist_ok=True)
  monkeypatch.setattr(config, "upload_root", root)
  return root


def agent_for(owner, project, make_client, name='runner', role='developer'):
  """A service account of the project (or folder) with an agent's token: (headers, the account)"""
  account = owner.post('/api/v1/service-accounts', json={"name": name, "project": project, "role": role})
  assert account.status_code == 201, account.get_json()
  token = owner.post(f"/api/v1/service-accounts/{account.get_json()['id']}/tokens", json={"name": name, "scopes": ["agent"]})
  assert token.status_code == 201, token.get_json()
  return bearer(token.get_json()["token"]), account.get_json()


def claim(client, headers, **info):
  response = client.post('/api/v1/agents/claim', json={"version": "1.0", "refs": ["main"], **info}, headers=headers)
  assert response.status_code == 200, response.get_json()
  return response.get_json()["request"]


def start(client, label='tune', **body):
  return client.post(f'/api/v1/commit/{SHA}/batch', query_string={"project": PROJECT}, json={"batch_label": label, "selected_group": "images", **body})


def check(client, label='tune', **body):
  return client.post(f'/api/v1/commit/{SHA}/batch/check', query_string={"project": PROJECT}, json={"batch_label": label, "selected_group": "images", **body}).get_json()


def test_an_agents_token_does_nothing_else(team, client, make_client):
  headers, account = agent_for(team['alice'], PROJECT, make_client)
  for method, url in (('get', '/api/v1/projects'), ('get', f'/api/v1/commits?project={PROJECT}'), ('get', '/api/v1/user/me'),
                      ('post', '/api/v1/commit/'), ('get', f'/api/v1/agents?project={PROJECT}')):
    refused = getattr(client, method)(url, headers=headers)
    assert refused.status_code == 403 and refused.get_json()["reason"] == 'agent_token', (url, refused.get_json())
  # alone on a service account's token; not on people's tokens
  mixed = team['alice'].post(f"/api/v1/service-accounts/{account['id']}/tokens", json={"name": "both", "scopes": ["agent", "read"]})
  assert mixed.status_code == 400 and "alone" in mixed.get_json()["error"]
  assert team['alice'].post('/api/v1/user/tokens', json={"name": "mine", "scopes": ["agent"]}).status_code == 400
  # other tokens don't claim
  mine = bearer(new_token(team['bob'])["token"])
  assert client.post('/api/v1/agents/claim', json={}, headers=mine).get_json()["reason"] == 'agent_token_required'
  assert client.post('/api/v1/agents/claim', json={}).status_code in (401, 403)
  # developers don't create agents: the project's owners do
  assert team['bob'].post('/api/v1/service-accounts', json={"name": "mine", "project": PROJECT, "role": "viewer"}).status_code == 403


def test_without_an_agent_nothing_changes(team):
  refused = start(team['bob'])
  assert refused.status_code == 400 and refused.get_json()["reason"] == 'no_server_runner'


def test_a_batch_waits_for_an_agent_that_runs_it(team, client, make_client):
  from backend.models import Batch, AuditEvent
  from backend.api.tuning import get_groups_path
  # other tests save the project's shared batches, on the disk: requests would bring them
  get_groups_path(PROJECT, create=False).unlink(missing_ok=True)
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  # the agent never asked: people are told before they start anything
  checked = check(team['bob'])
  assert "No agent of group/secret is running (runner)" in checked["errors"][0] and "qa agent run" in checked["errors"][0]
  # (the web app says it in its own words, before people fill the form)
  assert checked["runner_problems"] == checked["errors"][:1]
  assert start(team['bob']).status_code == 400
  assert claim(client, headers) is None

  checked = check(team['bob'])
  assert checked["errors"] == [] and checked["runner_problems"] == [] and checked["agents"] == ["runner"] and checked["batches"] == ["images"]
  started = start(team['bob'], tuning_search={"search_type": "grid", "parameter_search": {"threshold": [1, 2]}}, platform="linux")
  assert started.status_code == 200, started.get_json()
  submission = started.get_json()["submission"]
  assert (submission["runner"], submission["status"], submission["agent_status"], submission["user"]) == ("agent", "submitting", "waiting", "bob")

  request = claim(client, headers)
  assert request["id"] == submission["id"] and request["project"] == PROJECT and request["commit"] == SHA
  assert (request["batch_label"], request["batches"], request["platform"], request["overwrite"]) == ("tune", ["images"], "linux", False)
  assert request["tuning_search"] == {"search_type": "grid", "parameter_search": {"threshold": [1, 2]}}
  assert request["requested_by"] == "bob" and request["repository"]["path"] == PROJECT
  # data only: no command, no file
  assert set(request) == {"id", "claim_id", "project", "commit", "repository", "requested_by", "token", "batch_label", "batches", "platform", "tuning_search", "overwrite"}
  # claimed once
  assert claim(client, headers) is None

  # the batch's token: bob's, for this batch only
  batch_token = bearer(request["token"])
  assert ingest(client, headers=batch_token, batch_label="tune").status_code == 200
  assert ingest(client, headers=batch_token, batch_label="other").status_code == 403

  def report(**body):
    return client.post(f"/api/v1/agents/requests/{request['id']}/report", json={"claim_id": request["claim_id"], **body}, headers=headers)
  # only with the claim's id
  assert client.post(f"/api/v1/agents/requests/{request['id']}/report", json={"claim_id": "guess", "status": "done"}, headers=headers).status_code == 404
  assert report(status="paused").status_code == 400
  assert report(status="running").get_json() == {"status": "running", "stop": False}
  assert report(status="done", exit_code=0, log="x" * 10).get_json() == {"status": "done", "stop": False}
  # once over, the agent is told to stop whatever it still runs
  assert report(status="running").get_json() == {"status": "done", "stop": True}

  batch = Batch.query.filter(Batch.label == 'tune').one()
  saved = batch.data["submissions"][request["id"]]
  assert (saved["status"], saved["agent"], saved["agent_status"], saved["exit_code"]) == ("done", "runner", "done", 0)
  listed = team['carol'].get(f'/api/v1/agents?project={PROJECT}').get_json()
  assert listed["enabled"] and listed["agents"][0]["name"] == "runner" and listed["agents"][0]["online"] and listed["agents"][0]["refs"] == ["main"]
  assert listed["requests"][0]["status"] == "done"
  assert team['dave'].get(f'/api/v1/agents?project={PROJECT}').status_code in (401, 403)
  actions = [e.action for e in AuditEvent.query.filter(AuditEvent.action.in_(('batch.start', 'batch.claim'))).order_by(AuditEvent.id)]
  assert actions == ['batch.start', 'batch.claim']


def test_an_agent_runs_automated_tunings(team, client, make_client):
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers)
  config = "evaluations: 3\nobjective: {loss: {}}\nsearch_space:\n  - Integer: {name: threshold, low: 1, high: 9}\n"
  started = start(team['bob'], tuning_search={"search_type": "optimize", "parameter_search": config})
  assert started.status_code == 200, started.get_json()
  request = claim(client, headers)
  # the search's configuration as data: the agent writes it for its own `qa optimize`
  assert request["tuning_search"] == {"search_type": "optimize", "parameter_search": config}
  # the batch's token also sends the iterations' batches, and nothing else
  batch_token = bearer(request["token"])
  assert ingest(client, headers=batch_token, batch_label="tune").status_code == 200
  assert ingest(client, headers=batch_token, batch_label="tune|iter2").status_code == 200
  assert ingest(client, headers=batch_token, batch_label="tune2|iter2").status_code == 403
  # `qa optimize` waits for its runs: when it is done its token is too
  report = client.post(f"/api/v1/agents/requests/{request['id']}/report", json={"claim_id": request["claim_id"], "status": "done", "exit_code": 0}, headers=headers)
  assert report.get_json()["status"] == "done"
  assert ingest(client, headers=batch_token, batch_label="tune|iter3").status_code in (401, 403)
  # the search it sent is where the same tuning continues, on any agent: here another one
  def report(request, **body):
    return client.post(f"/api/v1/agents/requests/{request['id']}/report", json={"claim_id": request["claim_id"], **body}, headers=headers)
  assert "journal" not in request
  assert start(team['bob'], tuning_search={"search_type": "optimize", "parameter_search": config}).status_code == 200
  second = claim(client, headers)
  assert "journal" not in second
  assert report(second, status="running", journal="trial 1\n").status_code == 200
  assert report(second, status="stopped", journal="trial 1\ntrial 2\n").status_code == 200
  other, _ = agent_for(team['alice'], PROJECT, make_client, name='other-site')
  assert start(team['bob'], tuning_search={"search_type": "optimize", "parameter_search": config}).status_code == 200
  assert claim(client, other)["journal"] == "trial 1\ntrial 2\n"
  # another tuning (its label), and batches that aren't tunings, start from nothing
  assert start(team['bob'], label='elsewhere', tuning_search={"search_type": "optimize", "parameter_search": config}).status_code == 200
  assert "journal" not in claim(client, other)


def test_an_agent_gives_back_what_another_one_runs(team, client, make_client):
  """Two agents of a project, e.g. at two sites or for two repositories: one that isn't the one to run a batch doesn't fail it"""
  from backend.models import BatchRequest
  from backend.database import db_session
  first, _ = agent_for(team['alice'], PROJECT, make_client, name='first')
  second, _ = agent_for(team['alice'], PROJECT, make_client, name='second')
  claim(client, first), claim(client, second)
  assert start(team['bob']).status_code == 200
  request = claim(client, first)
  declined = client.post(f"/api/v1/agents/requests/{request['id']}/report", headers=first,
                         json={"claim_id": request["claim_id"], "status": "declined", "message": "This agent doesn't run code of github.com/acme/app."})
  assert declined.get_json() == {"status": "waiting", "stop": True}
  # its token for the batch doesn't work anymore, it isn't offered the request again, the other agent is
  assert ingest(client, headers=bearer(request["token"]), batch_label="tune").status_code in (401, 403)
  assert claim(client, first) is None
  again = claim(client, second)
  assert again["id"] == request["id"] and again["claim_id"] != request["claim_id"] and "declined" not in again
  # nobody is left: it fails, with what the last one said
  client.post(f"/api/v1/agents/requests/{again['id']}/report", headers=second,
              json={"claim_id": again["claim_id"], "status": "declined", "message": "The commit isn't on main."})
  db_session.remove()
  failed = BatchRequest.query.one()
  assert failed.status == 'failed' and "first, second" in failed.message and "isn't on main" in failed.message


def test_agents_whose_token_expired_say_so(team, client, make_client):
  from backend import agents
  from backend.models import Token
  from backend.database import db_session
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers)
  token = Token.query.filter(Token.kind == 'service').one()
  token.expires_at = agents.utcnow() - datetime.timedelta(days=1)
  db_session.commit()
  assert client.post('/api/v1/agents/claim', json={}, headers=headers).status_code in (401, 403)
  # still listed, as expired: not as if the project never had an agent
  listed = team['bob'].get(f'/api/v1/agents?project={PROJECT}').get_json()["agents"]
  assert [(a["name"], a["online"], a["expired"]) for a in listed] == [("runner", False, True)]
  assert "expired" in check(team['bob'])["errors"][0] and "Access page" in check(team['bob'])["errors"][0]


def test_an_agent_learns_which_projects_give_it_nothing(team, client, make_client, monkeypatch):
  from backend import agents
  from backend.database import db_session
  from backend.models import Project, RoleGrant, Token, User
  headers, account = agent_for(team['alice'], PROJECT, make_client, role='viewer')
  def ask(**info):
    return client.post('/api/v1/agents/claim', json={"version": "1.0", **info}, headers=headers).get_json()
  assert ask(check_access=True) == {"request": None, "interval": 5, "not_allowed": {"account": account["user_name"], "projects": [PROJECT]}}
  # only when asked, once: agents ask for work every few seconds
  assert ask() == {"request": None, "interval": 5}
  # an account of the whole server, viewer of the project and of public ones: no word of private projects it can't read,
  # nor of those its token isn't for
  db_session.add_all([Project(id=id, data={}) for id in ('acme/cam1', 'acme/cam2', 'other/open')])
  db_session.commit()
  assert team['root'].post('/api/v1/project/access/visibility', json={"project": 'acme/cam1', "visibility": "private"}).status_code == 200
  monkeypatch.setenv('QABOARD_SIGNED_IN_ROLE', 'viewer')
  token = Token.query.filter(Token.kind == 'service').one()
  user = db_session.get(User, token.user_id)
  user.owner_type, user.owner_id, token.projects = 'instance', None, ['acme/cam*', PROJECT, 'gone/project']
  db_session.commit()
  assert agents.not_allowed(token)["projects"] == ['acme/cam2', PROJECT]
  # a developer in one of a pattern's projects: the pattern works
  db_session.add(RoleGrant(subject_type='user', subject_id=user.id, role='developer', resource_type='project', resource_id='acme/cam1'))
  db_session.commit()
  assert ask(check_access=True)["not_allowed"]["projects"] == [PROJECT]
  RoleGrant.query.filter(RoleGrant.subject_id == user.id, RoleGrant.resource_id == PROJECT).update({"role": "developer"})
  db_session.commit()
  assert ask(check_access=True)["not_allowed"] is None


def test_runs_that_could_not_send_their_files_are_refused_before_they_start(team, client, make_client, monkeypatch):
  from backend import config
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers)
  monkeypatch.setattr(config, "upload_root", None)
  assert "send their files" in check(team['bob'])["errors"][0]
  assert start(team['bob']).status_code == 400


def test_an_agent_redoes_runs(team, client, make_client):
  from backend.models import Batch, BatchRequest, Output
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers)
  # runs of a batch (here sent by anyone), that bob asks to do again
  assert ingest(client, batch_label="tune", rel_input_path="inputs/a.txt").status_code == 200
  assert ingest(client, batch_label="tune", rel_input_path="inputs/b.txt", data={"job_options": {"type": "lsf", "queue": "evil; id", "max_memory": 4000}}).status_code == 200
  batch_id = Batch.query.filter(Batch.label == 'tune').one().id
  default_id = Batch.query.filter(Batch.label == 'default').one().id
  redo = team['bob'].post('/api/v1/batch/redo', json={"id": batch_id})
  assert redo.status_code == 200, redo.get_json()
  assert redo.get_json()["submission"]["runner"] == "agent" and redo.get_json()["submission"]["runs"] == 2
  request = claim(client, headers)
  assert (request["kind"], request["batch_label"], request["batches"]) == ("redo", "tune", [])
  runs = sorted(request["runs"], key=lambda run: run["input_path"])
  assert [run["input_path"] for run in runs] == ["inputs/a.txt", "inputs/b.txt"] and runs[0]["database"]
  # which runs is ours to say; where they go isn't: no runner, no queue
  assert runs[1]["job_options"] == {"max_memory": 4000}
  # its token changes those runs only (tokens.run_allowed): not the others of the batch, nor new ones
  from backend.models import Token
  redone = {o.id for o in Output.query.filter(Output.batch_id == batch_id).all()}
  assert "run_ids" not in request
  assert set(Token.query.filter(Token.kind == 'batch').one().data["runs"]) == redone
  # viewers don't, the CI's batch isn't an agent's to replace
  assert team['carol'].post('/api/v1/batch/redo', json={"id": batch_id}).status_code == 403
  assert "the CI's" in team['bob'].post('/api/v1/batch/redo', json={"id": default_id}).get_json()["error"]
  assert BatchRequest.query.count() == 1 and Output.query.count() >= 2


def test_what_agents_dont_run(team, client, make_client):
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers)
  assert "the CI's" in start(team['bob'], label='default').get_json()["error"]
  assert "commit's own batch files" in start(team['bob'], batches_files=[{"path": "mine.yaml", "content": "x: {}"}]).get_json()["error"]
  # unless who runs an agent chose to take batches that aren't the commit's (--server-batches): they come as data
  claim(client, headers, server_batches=True)
  assert team['bob'].get(f'/api/v1/agents?project={PROJECT}').get_json()["agents"][0]["server_batches"] is True
  # the form then lists the batches kept in QA-Board; the commit's own are still typed
  saved = team['bob'].post('/api/v1/tests/groups', query_string={"project": PROJECT, "name": "bob"}, json={"project": PROJECT, "groups": "kept:\n  inputs: [a.jpg]\n"})
  assert saved.status_code == 200, saved.get_json()
  listed = team['bob'].post('/api/v1/tests/batches', query_string={"project": PROJECT, "commit": SHA}, json={"groups": ["bob"]}).get_json()
  assert listed["agents"] is True and [b["name"] for b in listed["batches"]] == ["kept"]
  assert start(team['bob'], label='kept-batch', selected_group='kept', groups=["bob"]).status_code == 200
  kept = claim(client, headers, server_batches=True)
  assert kept["batches"] == ["kept"] and kept["batches_files"] == [{"path": "qaboard/bob.yml", "content": "kept:\n  inputs: [a.jpg]\n"}]
  assert start(team['bob'], label='mine', batches_files=[{"path": "mine.yaml", "content": "x: {}"}]).status_code == 200
  # (after those kept in QA-Board: read last, the ones sent for this run win)
  assert claim(client, headers, server_batches=True)["batches_files"][-1] == {"path": "mine.yaml", "content": "x: {}"}
  claim(client, headers)
  # an automated tuning's configuration is checked before it waits, like `qa optimize` checks it
  assert "evaluations" in start(team['bob'], tuning_search={"search_type": "optimize", "parameter_search": "objective: {loss: {}}"}).get_json()["error"]
  assert start(team['bob'], selected_group=None).status_code == 400
  # viewers don't start batches
  assert start(team['carol']).status_code == 403
  # a few waiting at most per person
  for i in range(5):
    assert start(team['bob'], label=f'tune{i}').status_code == 200
  refused = start(team['bob'], label='more')
  assert refused.status_code == 429 and refused.get_json()["reason"] == 'rate_limited'


def test_agents_serve_their_projects_only(team, client, make_client, logged_in):
  from .conftest import make_projects
  make_projects('other/repo')
  root = team['root']
  other, _ = agent_for(root, 'other', make_client, name='others')
  folder, _ = agent_for(root, 'group', make_client, name='group-runner')
  claim(client, folder)
  assert start(team['bob']).status_code == 200
  # another team's agent sees nothing; the folder's agent serves the projects under it
  assert claim(client, other) is None
  request = claim(client, folder)
  assert request["project"] == PROJECT
  # and another agent can't report on it, even with the claim's id
  stolen = client.post(f"/api/v1/agents/requests/{request['id']}/report", json={"claim_id": request["claim_id"], "status": "done"}, headers=other)
  assert stolen.status_code == 404


def test_an_agents_account_needs_a_role_in_the_project(team, client, make_client):
  """Its token's patterns aren't enough: the agent of an account that lost its role gets nothing (agents.covers)"""
  from backend.database import db_session
  from backend.models import Token
  from backend.service_accounts import grant_of
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers)
  assert start(team['bob']).status_code == 200
  db_session.delete(grant_of(Token.query.filter(Token.kind == 'service').one().user))
  db_session.commit()
  assert claim(client, headers) is None


def test_an_agents_account_must_be_a_developer(team, client, make_client):
  """It sends results as the people who start batches: a viewer's agent gets nothing, until owners make it a developer"""
  headers, account = agent_for(team['alice'], PROJECT, make_client, role='viewer')
  assert claim(client, headers) is None
  # not one of the project's agents: nobody runs its batches
  refused = start(team['bob'])
  assert refused.status_code == 400 and refused.get_json()["reason"] == 'no_server_runner'
  changed = team['alice'].post(f"/api/v1/service-accounts/{account['id']}", json={"role": "developer"})
  assert changed.status_code == 200, changed.get_json()
  claim(client, headers)
  assert start(team['bob']).status_code == 200
  assert claim(client, headers)["project"] == PROJECT


def test_who_asked_must_still_be_allowed_when_it_is_claimed(team, client, make_client):
  from backend.models import RoleGrant, BatchRequest
  from backend.database import db_session
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers)
  assert start(team['bob']).status_code == 200
  RoleGrant.query.filter(RoleGrant.subject_id == team['ids']['bob'], RoleGrant.subject_type == 'user').delete()
  db_session.commit()
  assert claim(client, headers) is None
  db_session.remove()
  request = BatchRequest.query.one()
  assert request.status == 'failed' and "bob can't start batches" in request.message


def test_requests_expire_and_silent_agents_fail_theirs(team, client, make_client, monkeypatch):
  from backend import agents
  from backend.models import BatchRequest
  from backend.database import db_session
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers)
  assert start(team['bob'], label='first').status_code == 200
  now = agents.utcnow()
  # the agent is away for long: the request expires, with what to do
  monkeypatch.setattr(agents, 'utcnow', lambda: now + datetime.timedelta(minutes=20))
  assert len(agents.expire_stale()) == 1
  expired = BatchRequest.query.one()
  assert expired.status == 'expired' and "qa agent run" in expired.message
  # it is back: asking doesn't revive it
  assert claim(client, headers) is None
  assert start(team['bob'], label='second').status_code == 200
  request = claim(client, headers)
  assert request["batch_label"] == 'second'
  # it says nothing for 5 minutes: failed, and its token revoked
  monkeypatch.setattr(agents, 'utcnow', lambda: now + datetime.timedelta(minutes=30))
  # (it isn't a batch that never started)
  assert agents.expire_stale() == []
  db_session.remove()
  assert BatchRequest.query.filter(BatchRequest.id == request["id"]).one().status == 'failed'
  assert ingest(client, headers=bearer(request["token"]), batch_label="second").status_code in (401, 403)
  late = client.post(f"/api/v1/agents/requests/{request['id']}/report", json={"claim_id": request["claim_id"], "status": "done"}, headers=headers)
  assert late.get_json() == {"status": "failed", "stop": True}


def statuses():
  from backend.models import BatchRequest
  from backend.database import db_session
  db_session.remove()
  return {r.request['batch_label']: r.status for r in BatchRequest.query.all()}


def test_a_batch_is_not_started_late_by_an_agent_that_comes_back(team, client, make_client, monkeypatch):
  """Nobody asked meanwhile, not even the jobs worker: the agent's own question expires what waited too long"""
  from backend import agents
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers)
  assert start(team['bob'], label='old').status_code == 200
  now = agents.utcnow()
  monkeypatch.setattr(agents, 'utcnow', lambda: now + datetime.timedelta(days=2))
  # even right after this process looked for others
  monkeypatch.setattr(agents, '_expired_at', now + datetime.timedelta(days=2))
  assert claim(client, headers) is None
  assert statuses() == {'old': 'expired'}


def test_behind_a_busy_agent_batches_wait_and_from_when_it_leaves(team, client, make_client, monkeypatch):
  from backend import agents
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers)
  assert start(team['bob'], label='queued').status_code == 200
  now = agents.utcnow()
  at = lambda **delta: monkeypatch.setattr(agents, 'utcnow', lambda: now + datetime.timedelta(**delta))
  # busy for hours, then gone: the project's 15 minutes start when it was last seen
  at(hours=3)
  monkeypatch.setattr(agents, '_expired_at', now + datetime.timedelta(hours=3))
  from backend.models import Token
  from backend.database import db_session
  token = next(t for t in Token.query.all() if agents.is_agent_token(t))
  agents.mark_seen(token, {"version": "1.0", "refs": ["main"], "busy": True})
  db_session.commit()
  assert agents.expire_stale() == []
  at(hours=3, minutes=10)
  assert agents.expire_stale() == [] and statuses() == {'queued': 'waiting'}
  at(hours=3, minutes=16)
  assert len(agents.expire_stale()) == 1 and statuses() == {'queued': 'expired'}


def test_owners_choose_how_long_batches_wait(team, client, make_client, monkeypatch):
  from backend import agents
  from backend.models import AuditEvent
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers)

  def wait(minutes, by='alice'):
    return team[by].post('/api/v1/project/settings/agents', json={"project": PROJECT, "wait_minutes": minutes})
  listed = lambda: team['bob'].get(f'/api/v1/agents?project={PROJECT}').get_json()["wait_minutes"]
  assert listed() == 15
  # above the server's, and below
  saved = wait(600).get_json()
  assert saved["agents"] == {"wait_minutes": 600, "server_wait_minutes": 15} and saved["agents_updated"]["by"] == 'alice'
  assert listed() == 600
  assert start(team['bob'], label='patient').status_code == 200
  now = agents.utcnow()
  monkeypatch.setattr(agents, 'utcnow', lambda: now + datetime.timedelta(hours=9))
  assert agents.expire_stale() == []
  # it applies to batches that wait already. 0: forever
  assert wait(0).status_code == 200
  monkeypatch.setattr(agents, 'utcnow', lambda: now + datetime.timedelta(days=300))
  assert agents.expire_stale() == []
  assert wait(120).status_code == 200
  assert len(agents.expire_stale()) == 1
  request = team['bob'].get(f'/api/v1/agents?project={PROJECT}').get_json()["requests"][0]
  assert request["status"] == 'expired' and "in 2 hours" in request["message"]
  # the server's again
  assert wait(None).get_json()["agents"]["wait_minutes"] is None and listed() == 15
  events = AuditEvent.query.filter(AuditEvent.action == 'project_settings.update').order_by(AuditEvent.id).all()
  assert events[0].changes == {"wait_minutes": {"from": None, "to": 600}} and events[0].meta["section"] == 'agents'
  expired = AuditEvent.query.filter(AuditEvent.action == 'batch.expire').one()
  assert expired.actor_kind == 'system' and expired.meta["waited_minutes"] == 120 and expired.project_id == PROJECT

  assert wait(30, by='bob').status_code == 403
  for bad in (-1, 1.5, "30", True, 10**9):
    assert wait(bad).status_code == 400, bad
  assert team['alice'].post('/api/v1/project/settings/agents', json={"project": PROJECT}).status_code == 400
  # the gate's settings are another section
  assert team['alice'].post('/api/v1/project/settings/gate', json={"project": PROJECT, "gate": {"rules": []}}).get_json()["agents"]["wait_minutes"] is None


@pytest.fixture
def mailbox(monkeypatch):
  from backend.notifications import batches
  sent = []
  monkeypatch.setenv('QABOARD_SMTP_HOST', 'smtp.example.com')
  monkeypatch.setenv('QABOARD_EMAIL_DOMAIN', 'example.com')
  monkeypatch.setattr(batches, 'send_email', lambda to, subject, html, text, headers=None, **kwargs: sent.append((to, subject, text, headers)))
  return sent


def test_the_jobs_worker_expires_batches_and_emails_who_started_them(team, client, make_client, monkeypatch, mailbox):
  """No agent is left to ask: only the worker looks"""
  from backend import agents
  from backend.jobs.worker import Worker
  from backend.models import BatchNotification
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers)
  assert start(team['bob'], label='tune').status_code == 200
  # e.g. `qa batch --commit`: scripts don't want emails
  assert start(team['bob'], label='script', notify=False).status_code == 200
  now = agents.utcnow()
  worker = Worker(echo=False)
  worker.housekeeping()
  assert statuses() == {'tune': 'waiting', 'script': 'waiting'} and mailbox == []
  monkeypatch.setattr(agents, 'utcnow', lambda: now + datetime.timedelta(minutes=20))
  worker.housekeeping()
  worker.housekeeping()
  assert statuses() == {'tune': 'expired', 'script': 'expired'}
  [(to, subject, text, headers)] = mailbox
  assert to.startswith('bob') and subject == f"tune: never started, no agent took it · {PROJECT}"
  assert f"No agent of {PROJECT} asked for work in 15 minutes" in text and "doesn't start by itself" in text
  assert "disk space (or" not in text and headers['X-QABoard-Status'] == 'no_agent'
  assert BatchNotification.query.one().status == 'sent'


def test_an_agent_that_claims_first_wins_over_the_expiry(team, client, make_client, monkeypatch):
  from backend import agents
  from backend.models import BatchRequest
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers)
  assert start(team['bob']).status_code == 200
  request = BatchRequest.query.one()
  assert claim(client, headers)["id"] == request.id
  # another process read it when it still waited
  assert agents._end_if(request, [BatchRequest.status == 'waiting'], 'expired', "late") is False
  assert statuses() == {'tune': 'claimed'}


def test_on_servers_that_start_batches_agents_run_what_asks_for_them(team, client, make_client, monkeypatch):
  """E.g. another site's cluster: the server runs batches here, an agent runs those people send there"""
  from backend.models import BatchRequest
  korea, _ = agent_for(team['alice'], PROJECT, make_client, name='korea')
  india, _ = agent_for(team['alice'], PROJECT, make_client, name='india')
  monkeypatch.setenv('QABOARD_TUNING_RUNNER', 'kubernetes')
  assert claim(client, korea) is None and claim(client, india) is None
  listed = team['bob'].get(f'/api/v1/agents?project={PROJECT}').get_json()
  assert listed["exclusive"] is False and sorted(a["name"] for a in listed["agents"]) == ['india', 'korea']
  # nothing changes for batches that don't ask: the server's runner checks them (here it has no artifacts for it)
  assert "agents" not in check(team['bob'])
  assert BatchRequest.query.count() == 0
  # asked of the agents: any of them, or one by name
  assert check(team['bob'], run_on='agent')["agents"] == ['india', 'korea']
  assert check(team['bob'], run_on='agent:korea')["agents"] == ['korea']
  assert "no agent named 'japan'" in check(team['bob'], run_on='agent:japan')["errors"][0]
  assert start(team['bob'], run_on='agent:korea').status_code == 200
  assert claim(client, india) is None
  request = claim(client, korea)
  assert request["batch_label"] == 'tune' and "agent" not in request
  assert start(team['bob'], label='anywhere', run_on='agent').status_code == 200
  assert claim(client, india)["batch_label"] == 'anywhere'
  # the form lists nothing for them either: the batches are the commit's, on the agent's side
  listing = team['bob'].post('/api/v1/tests/batches', query_string={"project": PROJECT}, json={"run_on": "agent"})
  assert listing.status_code == 200 and listing.get_json()["agents"] is True


def test_projects_without_an_agent_are_told_so(team, monkeypatch):
  monkeypatch.setenv('QABOARD_TUNING_RUNNER', 'kubernetes')
  assert "has no agent" in check(team['bob'], run_on='agent')["errors"][0]
  assert start(team['bob'], run_on='agent').status_code == 400


def test_the_web_apps_form_works_without_the_commits_files(team, client, make_client):
  """With an agent, the form doesn't need artifacts: people type batch names, tests are found when the batch runs"""
  def listing(who):
    tests = who.post('/api/v1/tests/group', query_string={"project": PROJECT, "name": "images", "commit": SHA}, json={"groups": ["extra-batches"]})
    batches = who.post('/api/v1/tests/batches', query_string={"project": PROJECT, "commit": SHA}, json={"groups": ["extra-batches"]})
    commit = who.get(f'/api/v1/commit/{SHA}', query_string={"project": PROJECT})
    return tests.get_json(), batches.get_json(), commit.get_json()["artifacts"]
  tests, batches, artifacts = listing(team['bob'])
  assert not tests.get("unlisted") and not batches.get("agents") and artifacts["not_needed"] is False
  agent_for(team['alice'], PROJECT, make_client)
  tests, batches, artifacts = listing(team['bob'])
  assert tests == {"tests": [], "unlisted": True, "files": [], "definitions": [], "warnings": []}
  assert batches == {"batches": [], "files": [], "warnings": [], "agents": True}
  assert artifacts["not_needed"] is True
  # who can't act in the project learns nothing
  assert team['dave'].post('/api/v1/tests/group', query_string={"project": PROJECT, "name": "images"}, json={"groups": []}).status_code in (401, 403)


def test_stopping_a_batch_reaches_its_agent_and_the_logs_page_reads_its_output(team, client, make_client):
  from backend.models import Batch
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers)
  assert start(team['bob'], label='long').status_code == 200
  def submission():
    commit = team['bob'].get(f'/api/v1/commit/{SHA}', query_string={"project": PROJECT, "batch": "long"}).get_json()
    return next(iter(commit["batches"]["long"]["data"]["submissions"].values()))
  # while it waits, the logs page says for what
  waiting = submission()
  assert waiting["status"] == "submitting" and "Waiting for an agent" in waiting["pending_note"]
  request = claim(client, headers)
  def report(**body):
    return client.post(f"/api/v1/agents/requests/{request['id']}/report", json={"claim_id": request["claim_id"], **body}, headers=headers).get_json()
  log_url = submission()["log_dir_url"] + '/log.txt'
  assert log_url == f"/api/v1/agents/requests/{request['id']}/log.txt"
  # no output yet: like a log file that isn't there
  assert team['bob'].get(log_url).status_code == 404
  assert report(status="running", log="Loading the inputs\n" + "x" * 1000 + "\nlast line\n") == {"status": "running", "stop": False}
  assert "pending_note" not in submission()
  whole = team['carol'].get(log_url)
  assert whole.status_code == 200 and whole.mimetype == 'text/plain' and whole.get_data(as_text=True).endswith("last line\n")
  # the logs page asks for its end
  end = team['carol'].get(log_url, headers={"Range": "bytes=-10"})
  assert end.status_code == 206 and end.get_data(as_text=True) == "last line\n"
  # who doesn't read the project reads no log, nor another request's
  assert team['dave'].get(log_url).status_code in (401, 403)
  assert team['bob'].get('/api/v1/agents/requests/unknown/log.txt').status_code == 404

  batch_id = Batch.query.filter(Batch.label == 'long').one().id
  stopped = team['bob'].post('/api/v1/batch/stop', json={"id": batch_id})
  assert stopped.status_code == 200, stopped.get_json()
  # the agent learns it at its next report, and stops what it runs; the batch's token doesn't work anymore
  assert report(status="running") == {"status": "stopped", "stop": True}
  assert report(status="stopped") == {"status": "stopped", "stop": True}
  saved = submission()
  assert (saved["status"], saved["agent_status"]) == ("stopped", "stopped") and "Stopped" in saved["error"]
  assert ingest(client, headers=bearer(request["token"]), batch_label="long").status_code in (401, 403)
  # a batch stopped before any agent took it is never given
  assert start(team['bob'], label='never').status_code == 200
  never = Batch.query.filter(Batch.label == 'never').one().id
  assert team['bob'].post('/api/v1/batch/stop', json={"id": never}).status_code == 200
  assert claim(client, headers) is None


# ==========================================
# Parameters for the tuning form (backend/params_agents.py)
# ==========================================
def ask_params(client, status=202, **query):
  response = client.post('/api/v1/tests/params', query_string={"project": PROJECT, "commit": SHA, "name": "images", **query}, json={"groups": [], "changes": {"A.__Version__": "2"}})
  assert response.status_code == status, response.get_json()
  return response.get_json()


def report_params(client, headers, request, **body):
  return client.post(f"/api/v1/agents/params/{request['id']}/report", json={"claim_id": request["claim_id"], **body}, headers=headers)


DESCRIBED = {"version": 1, "available": True, "warnings": [], "configurations": [
  {"configs": ["base"], "tests": 3, "params": [{"key": "A.gain", "type": "Real", "value": 1.0}]}]}


def test_an_agent_describes_parameters(team, client, make_client, fake_redis, monkeypatch):
  from backend.models import Token
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  # nobody to ask: none runs, or they're older than this
  assert ask_params(team['bob'], status=200)["agents"] is True
  assert claim(client, headers) is None
  assert ask_params(team['bob'], status=200)["agents"] is True
  assert claim(client, headers, params=True) is None

  assert ask_params(team['bob'])["pending"] == {"by": "agent", "status": "waiting", "agent": None}
  # before the batches that wait: someone looks at the form
  assert start(team['bob']).status_code == 200
  request = claim(client, headers, params=True)
  assert (request["kind"], request["project"], request["commit"], request["batches"], request["changes"], request["requested_by"]) == (
    "params", PROJECT, SHA, ["images"], {"A.__Version__": "2"}, "bob")
  # data only: no command
  assert set(request) == {"kind", "id", "claim_id", "project", "commit", "repository", "requested_by", "token", "batches", "changes"}
  assert ask_params(team['bob'])["pending"] == {"by": "agent", "status": "running", "agent": "runner"}
  assert claim(client, headers, params=True)["batch_label"] == "tune"

  # its token reads the project as bob, and sends nothing
  mine = bearer(request["token"])
  assert client.get(f'/api/v1/commit/{SHA}?project={PROJECT}', headers=mine).status_code == 200
  assert ingest(client, headers=mine, batch_label="tune").status_code == 403

  assert report_params(client, headers, request, status="running").get_json() == {"status": "running", "stop": False}
  assert report_params(client, headers, {**request, "claim_id": "guess"}, status="done", answer=DESCRIBED).get_json()["stop"] is True
  assert report_params(client, headers, request, status="paused").status_code == 400
  # Redis stops answering for a moment: the agent isn't told to stop
  from backend import hybrid_cache
  with monkeypatch.context() as patch:
    patch.setattr(hybrid_cache, 'redis_available', lambda: False)
    assert report_params(client, headers, request, status="done", answer=DESCRIBED).status_code == 503
  assert report_params(client, headers, request, status="done", answer=DESCRIBED).get_json() == {"status": "done", "stop": False}
  answer = ask_params(team['bob'], status=200)
  assert {k: answer[k] for k in DESCRIBED} == DESCRIBED and answer["cached"] is True
  # over: neither the claim nor the token are good for anything
  assert report_params(client, headers, request, status="done", answer=DESCRIBED).get_json()["stop"] is True
  assert client.get(f'/api/v1/commit/{SHA}?project={PROJECT}', headers=mine).status_code == 401
  assert Token.query.filter(Token.kind == 'batch', Token.revoked.is_(True)).count() == 1


def test_who_may_ask_agents_for_parameters(team, client, make_client, fake_redis):
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers, params=True)
  # it runs the project's code: like starting a batch
  ask_params(team['carol'], status=403)
  assert team['dave'].post('/api/v1/tests/params', query_string={"project": PROJECT, "commit": SHA, "name": "images"}, json={}).status_code in (401, 403)
  assert claim(client, headers, params=True) is None
  # people's tokens don't answer
  ask_params(team['bob'])
  request = claim(client, headers, params=True)
  other, _ = agent_for(team['alice'], PROJECT, make_client, name='other')
  assert report_params(client, bearer(new_token(team['bob'])["token"]), request, status="done", answer=DESCRIBED).status_code == 403
  assert report_params(client, other, request, status="done", answer=DESCRIBED).get_json()["stop"] is True
  assert ask_params(team['bob'])["pending"]["status"] == "running"
  # who asked must still be allowed when an agent takes it
  from backend.database import db_session
  from backend.models import RoleGrant
  ask_params(team['bob'], name="others")
  RoleGrant.query.filter(RoleGrant.subject_id == team['ids']['bob'], RoleGrant.subject_type == 'user').delete()
  db_session.commit()
  assert claim(client, headers, params=True) is None


def test_only_the_agents_asked_get_the_question(team, client, make_client, logged_in, fake_redis):
  from .conftest import make_projects
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  other, _ = agent_for(team['alice'], PROJECT, make_client, name='other')
  make_projects('other/repo')
  elsewhere, _ = agent_for(team['root'], 'other', make_client, name='elsewhere')
  for each in (headers, other, elsewhere):
    claim(client, each, params=True)
  ask_params(team['bob'], run_on='agent:other')
  assert claim(client, headers, params=True) is None
  assert claim(client, elsewhere, params=True) is None
  first = claim(client, other, params=True)
  # what an agent sees depends on who asks, and on where it runs
  ask_params(team['bob'])
  second = claim(client, headers, params=True)
  ask_params(team['alice'])
  third = claim(client, headers, params=True)
  assert len({r["id"] for r in (first, second, third)}) == 3
  assert [r["requested_by"] for r in (first, second, third)] == ['bob', 'bob', 'alice']


def test_questions_do_not_hold_batches(team, client, make_client, fake_redis):
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers, params=True)
  assert start(team['bob']).status_code == 200
  for name in ("a", "b", "c"):
    ask_params(team['bob'], name=name)
  assert [claim(client, headers, params=True).get("kind") for _ in range(2)] == ["params", None]  # (None: a batch)
  assert [claim(client, headers, params=True)["batches"] for _ in range(2)] == [["b"], ["c"]]


def test_agents_that_decline_or_fail_to_describe_parameters(team, client, make_client, fake_redis):
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  other, _ = agent_for(team['alice'], PROJECT, make_client, name='other')
  for each in (headers, other):
    claim(client, each, params=True)
  ask_params(team['bob'])
  request = claim(client, headers, params=True)
  assert report_params(client, headers, request, status="declined", message="Not my branch").get_json() == {"status": "declined", "stop": True}
  # another agent may: not the same one
  assert ask_params(team['bob'])["pending"]["status"] == "waiting"
  assert claim(client, headers, params=True) is None
  request = claim(client, other, params=True)
  report_params(client, other, request, status="declined", message="Nor mine")
  assert ask_params(team['bob'], status=500)["error"] == "Nor mine"
  # an answer that isn't one
  fake_redis.values.clear()
  ask_params(team['bob'])
  report_params(client, headers, claim(client, headers, params=True), status="done", answer={"rows": []})
  assert "sent something else" in ask_params(team['bob'], status=500)["error"]
  # no hook: the commit's other batches don't ask
  fake_redis.values.clear()
  ask_params(team['bob'])
  report_params(client, headers, claim(client, headers, params=True), status="done", answer={"version": 1, "available": False, "configurations": [], "warnings": []})
  assert ask_params(team['bob'], status=200)["available"] is False
  assert ask_params(team['bob'], status=200, name="others")["available"] is False
  assert claim(client, headers, params=True) is None


def test_questions_about_parameters_end_by_themselves(team, client, make_client, fake_redis):
  from backend import params_agents
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers, params=True)
  ask_params(team['bob'])
  [key] = [k for k in fake_redis.values if 'question' in k]
  assert fake_redis.ttl[key] == params_agents.ASKED_SECONDS
  # nobody looks at the form anymore
  fake_redis.delete(key)
  assert claim(client, headers, params=True) is None
  assert fake_redis.sorted[params_agents.WAITING] == {}
  # someone keeps asking for many
  for n in range(params_agents.MAX_WAITING):
    ask_params(team['bob'], name=f"batch-{n}")
  assert "already wait" in ask_params(team['bob'], status=429, name="one more")["error"]
  # those who asked already still hear about theirs
  ask_params(team['bob'], name="batch-0")


def test_tokens_that_described_parameters_are_cleaned_up(team, client, make_client, fake_redis):
  from backend import tokens
  from backend.database import db_session
  from backend.models import Token
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  claim(client, headers, params=True)
  ask_params(team['bob'])
  report_params(client, headers, claim(client, headers, params=True), status="done", answer=DESCRIBED)
  token = Token.query.filter(Token.kind == 'batch').one()
  assert tokens.clean_up()["params"] == 0
  token.created_at -= tokens.PARAMS_KEPT + datetime.timedelta(hours=3)
  if token.expires_at:
    token.expires_at -= tokens.PARAMS_KEPT + datetime.timedelta(hours=3)
  db_session.commit()
  assert tokens.clean_up()["params"] == 1
  assert Token.query.filter(Token.kind == 'batch').count() == 0
