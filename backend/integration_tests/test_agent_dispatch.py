"""
Batches run by a CI job (backend/agent_dispatch.py): when a batch waits and no agent of the project is online, the
server starts the workflow the project's owners set, whose job asks for the batch like any agent.
GitHub is faked: we check what we send it, and with which token.
"""
import datetime

import pytest

from .test_access import team, PROJECT, SHA  # noqa: F401 (fixtures)
from .test_agents import agent_for, claim, start, check, no_server_runner, accepts_uploads  # noqa: F401 (fixtures)
from .test_jobs import storage  # noqa: F401 (fixture)

WORKFLOW = {"repo": "acme/app", "workflow": "qaboard-agent.yml"}


class FakeGitHub:
  def __init__(self, monkeypatch):
    from backend.git_hosts.base import GitHost
    self.calls = []
    self.answers = {}
    github = self

    class Response:
      def __init__(self, status, body):
        self.status_code, self.ok, self.body = status, status < 300, body

      def json(self):
        return self.body

    def api(host, method, path, **kwargs):
      github.calls.append((method, f"{host.api_url}{path}", host.token, kwargs.get('json')))
      status, body = github.answers.get((method, path.rsplit('/', 1)[-1]), (200, {"default_branch": "main", "state": "active"}))
      return Response(status, body)
    monkeypatch.setattr(GitHost, 'api', api)

  def dispatches(self):
    return [c for c in self.calls if c[0] == 'POST']


@pytest.fixture
def github(monkeypatch):
  return FakeGitHub(monkeypatch)


def put(client, project=PROJECT, **body):
  return client.put('/api/v1/agents/dispatch', query_string={"project": project}, json={**WORKFLOW, **body})


def test_owners_set_the_workflow_and_its_token_stays_here(team, github):
  from backend.models import AgentDispatch, AuditEvent
  # developers and viewers don't
  assert put(team['bob'], token='ghp_secret').status_code == 403
  assert team['bob'].get(f'/api/v1/agents/dispatch?project={PROJECT}').status_code == 403
  for bad in ({"repo": "acme"}, {"workflow": "../../x.yml"}, {"ref": "a..b"}, {"repo": "acme/app/../other"}):
    assert put(team['alice'], token='ghp_secret', **bad).status_code == 400, bad
  # without a token of the project, the server would need one of its own for the host
  refused = put(team['alice'])
  assert refused.status_code == 400 and "Give a token" in refused.get_json()["error"]
  assert github.calls == []

  saved = put(team['alice'], token='ghp_secret')
  assert saved.status_code == 201, saved.get_json()
  described = saved.get_json()["dispatch"]
  assert (described["repo"], described["workflow"], described["ref"], described["token"], described["host"]) == ("acme/app", "qaboard-agent.yml", "main", "project", "https://github.com")
  # checked with GitHub, with the project's token, at GitHub's own address
  assert [(c[0], c[1], c[2]) for c in github.calls] == [
    ('GET', 'https://api.github.com/repos/acme/app', 'ghp_secret'),
    ('GET', 'https://api.github.com/repos/acme/app/actions/workflows/qaboard-agent.yml', 'ghp_secret'),
  ]
  row = AgentDispatch.query.one()
  assert 'ghp_secret' not in row.secret_encrypted and 'ghp_secret' not in str(saved.get_json())
  shown = team['alice'].get(f'/api/v1/agents/dispatch?project={PROJECT}').get_json()["dispatch"]
  assert shown["usable"] and 'ghp_secret' not in str(shown)
  # changing the branch keeps the token; another repository needs its own
  assert put(team['alice'], ref='release').status_code == 200
  assert put(team['alice'], repo='acme/other').status_code == 400
  # GitHub doesn't know the workflow: nothing is saved
  github.answers[('GET', 'missing.yml')] = (404, {"message": "Not Found"})
  missing = put(team['alice'], token='ghp_secret', workflow='missing.yml')
  assert missing.status_code == 400 and "missing.yml" in missing.get_json()["error"]
  assert AgentDispatch.query.one().workflow == 'qaboard-agent.yml'
  assert team['alice'].delete(f'/api/v1/agents/dispatch?project={PROJECT}').status_code == 200
  assert team['alice'].delete(f'/api/v1/agents/dispatch?project={PROJECT}').status_code == 404
  actions = [e.action for e in AuditEvent.query.filter(AuditEvent.action.like('agent_dispatch.%')).order_by(AuditEvent.id)]
  assert actions == ['agent_dispatch.set', 'agent_dispatch.set', 'agent_dispatch.delete']


def test_a_batch_starts_the_workflow_when_no_agent_is_online(team, client, make_client, github):
  from backend.models import AuditEvent, Batch
  headers, _ = agent_for(team['alice'], PROJECT, make_client)
  # a folder's workflow serves its projects
  assert put(team['root'], project='group', token='ghp_secret').status_code == 201
  github.calls.clear()
  checked = check(team['bob'])
  assert checked["errors"] == [] and "A CI job runs it" in checked["warnings"][0] and "qaboard-agent.yml of acme/app" in checked["warnings"][0]
  assert github.calls == []
  started = start(team['bob'])
  assert started.status_code == 200, started.get_json()
  # no input: nothing about the batch goes through the CI
  assert github.dispatches() == [('POST', 'https://api.github.com/repos/acme/app/actions/workflows/qaboard-agent.yml/dispatches', 'ghp_secret', {"ref": "main"})]
  command_id = started.get_json()["submission"]["id"]
  assert Batch.query.filter(Batch.label == 'tune').one().data["submissions"][command_id]["dispatched"] == "qaboard-agent.yml of acme/app"
  from backend.models.Batch import with_log_dir_url
  shown = with_log_dir_url(Batch.query.filter(Batch.label == 'tune').one().data["submissions"][command_id])
  assert "CI job" in shown["pending_note"] and "qaboard-agent.yml" in shown["pending_note"]
  event = AuditEvent.query.filter(AuditEvent.action == 'batch.dispatch').one()
  assert (event.meta["status"], event.meta["uses"], event.meta["command_id"]) == ("started", "project", command_id)
  listed = team['carol'].get(f'/api/v1/agents?project={PROJECT}').get_json()
  assert listed["dispatch"]["workflow"] == "qaboard-agent.yml" and 'ghp_' not in str(listed)

  # the job is an agent like any other: it gets the request, without our notes
  request = claim(client, headers)
  assert request["id"] == command_id and "dispatched" not in request
  # while an agent is free, it takes the batches: no job is started
  assert start(team['bob'], label='second').status_code == 200
  assert len(github.dispatches()) == 1
  # the job runs its batch and takes no other (--once): the next batch starts another job
  report = client.post(f"/api/v1/agents/requests/{request['id']}/report", json={"claim_id": request["claim_id"], "status": "running"}, headers=headers)
  assert report.status_code == 200
  assert start(team['bob'], label='third').status_code == 200
  assert len(github.dispatches()) == 2


def test_what_people_are_told_when_the_ci_does_not_run_it(team, client, make_client, github, monkeypatch):
  from backend import agents
  from backend.models import BatchRequest
  from backend.database import db_session
  agent_for(team['alice'], PROJECT, make_client)
  assert put(team['alice'], token='ghp_secret').status_code == 201
  # GitHub refuses: said at once, nothing waits
  github.answers[('POST', 'dispatches')] = (422, {"message": "Workflow does not have 'workflow_dispatch' trigger"})
  refused = start(team['bob'])
  assert refused.status_code == 502 and "workflow_dispatch" in refused.get_json()["error"]
  assert BatchRequest.query.one().status == 'failed'
  # the job never asks: the request expires, pointing at the CI
  del github.answers[('POST', 'dispatches')]
  assert start(team['bob'], label='later').status_code == 200
  now = agents.utcnow()
  monkeypatch.setattr(agents, 'utcnow', lambda: now + datetime.timedelta(minutes=20))
  assert len(agents.expire_stale()) == 1
  expired = BatchRequest.query.filter(BatchRequest.status == 'expired').one()
  assert "qaboard-agent.yml of acme/app" in expired.message and "your CI" in expired.message


def test_without_a_workflow_nothing_changes(team, client, make_client, github):
  agent_for(team['alice'], PROJECT, make_client)
  assert "No agent of group/secret is running" in check(team['bob'])["errors"][0]
  assert start(team['bob']).status_code == 400
  assert github.calls == []


def test_gitlab_pipelines_are_started_with_a_trigger_token(team, client, make_client, monkeypatch):
  from backend import agent_dispatch
  from backend.models import AgentDispatch, AuditEvent
  agent_for(team['alice'], PROJECT, make_client)
  sent = []

  class Answer:
    status_code, ok = 201, True

    def json(self):
      return {}

  def send_form(url, data):
    sent.append((url, data))
    return Answer()
  monkeypatch.setattr(agent_dispatch, 'send_form', send_form)
  gitlab = {"provider": "gitlab", "repo": "acme/camera/app", "ref": "main"}
  # a trigger token is required (the server's own token isn't one), and a branch
  assert "trigger token" in put(team['alice'], **{**gitlab, "workflow": ""}).get_json()["error"]
  assert put(team['alice'], **{**gitlab, "ref": "", "token": "glptt-secret"}).status_code == 400
  assert put(team['alice'], provider="jenkins", token="x").status_code == 400
  saved = put(team['alice'], **gitlab, token="glptt-secret")
  assert saved.status_code == 201, saved.get_json()
  assert saved.get_json()["dispatch"]["label"] == "a pipeline of acme/camera/app" and "glptt" not in str(saved.get_json())
  # nothing is asked of GitLab before a batch: a trigger token reads nothing
  assert sent == [] and 'glptt-secret' not in AgentDispatch.query.one().secret_encrypted
  assert "QA-Board starts a pipeline of acme/camera/app" in check(team['bob'])["warnings"][0]
  assert start(team['bob']).status_code == 200
  # the token goes in the form, to GitLab's own address, with the one variable the project's CI reads
  assert sent == [("https://gitlab.com/api/v4/projects/acme%2Fcamera%2Fapp/trigger/pipeline",
                   {"token": "glptt-secret", "ref": "main", "variables[QABOARD_AGENT]": "1"})]
  event = AuditEvent.query.filter(AuditEvent.action == 'batch.dispatch').one()
  assert (event.meta["provider"], event.meta["status"]) == ("gitlab", "started") and "glptt" not in str(event.meta)
  # GitLab refuses: who asked is told what to fix
  Answer.status_code, Answer.ok = 400, False
  refused = start(team['bob'], label='again')
  assert refused.status_code == 502 and "QABOARD_AGENT" in refused.get_json()["error"]
  # what GitLab 19.7 says of a branch that doesn't exist
  monkeypatch.setattr(Answer, 'json', lambda self: {"message": {"base": ["Reference not found"]}}, raising=False)
  assert "(Reference not found)" in start(team['bob'], label='and-again').get_json()["error"]
