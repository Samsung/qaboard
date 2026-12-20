"""
Exports into a folder of a team's machine (backend/export_agents.py): an agent started with export folders
(`qa agent run --export-to NAME=FOLDER`) claims them like batches, fetches the files with the claim's token, and
reports. The agent here is the test: it says whatever an agent would.
"""
import csv
import io
import json

import pytest

from .conftest import bearer
from .test_agents import agent_for
from .test_exports import body, setup  # noqa: F401 (fixture)
from .test_jobs import World, storage, admin  # noqa: F401 (fixtures)


@pytest.fixture
def world(storage):
  return World(storage)


@pytest.fixture(autouse=True)
def every_destination(monkeypatch):
  """These tests export everywhere: zips, buckets and team machines too, not only what the server offers by default (storage.export_destinations)"""
  monkeypatch.setenv('QABOARD_EXPORT_DESTINATIONS', 'folder,zip,bucket,agent')


@pytest.fixture
def agent(admin, make_client):
  """The project's agent, online, with an export folder named "results": (a client, its headers)"""
  headers, _ = agent_for(admin, 'proj', make_client, name='lab')
  client = make_client()
  assert ask(client, headers) is None
  return client, headers


def ask(client, headers, **info):
  """What an agent with export folders asks for: the next batch or export, or None"""
  response = client.post('/api/v1/agents/claim', json={"version": "1.0", "repositories": [], "batches": False, "export_roots": ["results"], **info}, headers=headers)
  assert response.status_code == 200, response.get_json()
  return response.get_json()["request"]


def to_agent(new, ref, **changes):
  return body(new, ref, **{"agent": {"name": "lab", "root": "results"}, **changes})


def test_an_agent_writes_an_export_into_its_folder(setup, agent, make_client, logged_in):
  from backend.models import AuditEvent, Export
  from backend.database import db_session
  alice, new, ref = setup
  client, headers = agent
  # people see where it goes, and that the agent is running
  preview = alice.post('/api/v1/exports/agent/preview?project=proj', json=to_agent(new, ref))
  assert preview.status_code == 200, preview.get_json()
  where = preview.get_json()["agent"]
  assert where["online"] and where["root"] == "results" and where["folder"].startswith("alice/proj/") and where["folder"].endswith("-night-review-0123abcd")
  assert where["state"] == "ready" and where["busy"] is False and preview.get_json()["refusal"] is None
  assert preview.get_json()["nb_files"] == 4 and preview.get_json()["delivery"] == "agent" and preview.get_json()["where"] == f"results/{where['folder']} on lab"
  # the project's agents say which folders they export to
  assert alice.get('/api/v1/agents?project=proj').get_json()["agents"][0]["export_roots"] == ["results"]

  response = alice.post('/api/v1/exports/agent?project=proj', json=to_agent(new, ref))
  assert response.status_code == 201, response.get_json()
  export = response.get_json()
  assert export["destination"] == "agent" and export["state"] == "queued" and export["where"] == f"results/{where['folder']} on lab"
  # what it waits for: its agent, by name, and whether it can take it
  assert export["agent"] == {"name": "lab", "root": "results", "folder": where["folder"], "online": True, "busy": False, "state": "ready"}
  assert export["destination_label"] == "A team machine"

  # agents without export folders never get it
  assert client.post('/api/v1/agents/claim', json={"version": "1.0"}, headers=headers).get_json()["request"] is None
  claim = ask(client, headers)
  assert claim["kind"] == "export" and claim["id"] == str(export["public_id"] or export["id"]) and claim["root"] == "results"
  assert claim["folder"] == where["folder"] and claim["requested_by"] == "alice"
  assert ask(client, headers) is None
  [event] = AuditEvent.query.filter(AuditEvent.action == 'storage.claim_export').all()
  assert event.project_id == 'proj' and event.meta["agent"] == "lab"

  # the claim's token: only this export's files
  token = bearer(claim["token"])
  refused = client.get('/api/v1/projects', headers=token)
  assert refused.status_code == 403 and refused.get_json()["reason"] == "export_token"
  plan = client.post(f"/api/v1/agents/exports/{claim['id']}/plan", headers=token)
  assert plan.status_code == 200, plan.get_json()
  plan = plan.get_json()
  assert sorted(f["to"] for f in plan["files"]) == sorted(f["to"] for f in preview.get_json()["files"])
  first = next(f for f in plan["files"] if f["to"] == 'scene-0__image__v1.0.png')
  file = client.get(f"/api/v1/agents/exports/{claim['id']}/file", query_string={"item": first["item"], "file": first["file"]}, headers=token)
  assert file.status_code == 200 and file.data == (ref[0].output_dir / 'image.png').read_bytes()
  # only the runs of the export, files in their folders
  assert client.get(f"/api/v1/agents/exports/{claim['id']}/file", query_string={"item": 99, "file": "image.png"}, headers=token).status_code == 404
  assert client.get(f"/api/v1/agents/exports/{claim['id']}/file", query_string={"item": 0, "file": "../../x"}, headers=token).status_code == 400
  # not the agent's token, nor people's
  assert client.post(f"/api/v1/agents/exports/{claim['id']}/plan", headers=headers).status_code == 403
  assert alice.post(f"/api/v1/agents/exports/{claim['id']}/plan").status_code == 403

  progress = client.post(f"/api/v1/agents/exports/{claim['id']}/report", json={"claim_id": claim["claim_id"], "status": "running", "done": 2}, headers=headers)
  assert progress.get_json() == {"state": "running", "stop": False}
  assert alice.get(f"/api/v1/exports/{export['id']}").get_json()["progress"] == {"files": 4, "done": 2, "failed": None}

  # one file failed on the agent's disk: the report's files say so
  failed = {"to": 'scene-1__image__new.png', "step": "copy", "code": "ENOSPC", "error": "No space left on device"}
  report = client.post(f"/api/v1/agents/exports/{claim['id']}/report-files", json={"digest": plan["digest"], "failed": [failed]}, headers=token)
  assert report.status_code == 200, report.get_json()
  files = report.get_json()["files"]
  assert sorted(files) == ['0.export-errors.txt', '0.export.csv', '0.export.json', '0.qa.html', '0.qa.url']
  assert 'scene-1__image__new.png' in files['0.export-errors.txt'] and "full" in files['0.export-errors.txt']
  rows = list(csv.DictReader(io.StringIO(files['0.export.csv'])))
  assert len(rows) == 3 and json.loads(files['0.export.json'])["nb_failed"] == 1

  done = client.post(f"/api/v1/agents/exports/{claim['id']}/report", headers=headers, json={
    "claim_id": claim["claim_id"], "status": "done", "done": 3, "failed": 1, "files": 8, "bytes": 1234, "path": f"/data/results/{where['folder']}"})
  assert done.get_json() == {"state": "done", "stop": False}
  record = alice.get(f"/api/v1/exports/{export['id']}").get_json()
  assert record["state"] == "done" and record["files"] == 8 and record["agent_path"].startswith("/data/results/alice/") and "1 of the 4 files" in record["message"]
  assert record["agent"] == {"name": "lab", "root": "results", "folder": where["folder"]}
  # it isn't on the server: no download, not counted in the server's storage
  not_a_zip = alice.get(f"/api/v1/exports/{export['id']}/download")
  assert "download_url" not in record and not_a_zip.status_code == 409 and not_a_zip.get_json()["reason"] == "not_a_zip"
  assert alice.get('/api/v1/storage/exports').get_json()["totals"]["bytes"] == 0
  # the claim's token ended with it
  assert client.post(f"/api/v1/agents/exports/{claim['id']}/plan", headers=token).status_code in (401, 403)

  # deleting it forgets it: its files stay on the agent's machine
  db_session.expire_all()
  row = db_session.get(Export, export["id"])
  assert row.path.startswith("agent:lab:results/") and row.bytes is None


def test_who_can_export_there(setup, agent, admin, make_client):
  alice, new, ref = setup
  client, headers = agent
  refused = alice.post('/api/v1/exports/agent?project=proj', json=to_agent(new, ref, agent={"name": "lab", "root": "elsewhere"}))
  assert refused.status_code == 400 and refused.get_json()["reason"] == "no_export_agent" and "results" in refused.get_json()["error"]
  refused = alice.post('/api/v1/exports/agent?project=proj', json=to_agent(new, ref, agent={"name": "nope", "root": "results"}))
  assert refused.status_code == 400 and refused.get_json()["reason"] == "no_export_agent"
  assert alice.post('/api/v1/exports/agent?project=proj', json=body(new, ref)).status_code == 400
  # it runs no batches: people are told that no agent would run theirs
  from backend import agents as agents_lib
  assert agents_lib.refusal('proj', 'agent') is not None
  assert alice.post('/api/v1/exports/elsewhere?project=proj', json=body(new, ref)).status_code == 404
  # an agent that doesn't run takes nothing new
  from backend import agents, clock
  from backend.models import Token
  from backend.database import db_session
  lab = Token.query.filter(Token.name == 'lab').one()
  lab.data = {**lab.data, "agent": {**lab.data["agent"], "seen_at": (clock.utcnow() - agents.ONLINE * 2).isoformat()}}
  db_session.commit()
  refused = alice.post('/api/v1/exports/agent?project=proj', json=to_agent(new, ref))
  assert refused.status_code == 400 and "isn't running" in refused.get_json()["error"]
  # the preview says so, in words for who can't start it
  preview = alice.post('/api/v1/exports/agent/preview?project=proj', json=to_agent(new, ref)).get_json()
  assert preview["agent"]["state"] == "offline" and preview["refusal"]["reason"] == "no_export_agent"
  assert "Ask whoever runs it to start it again" in preview["refusal"]["message"]


def test_deleted_or_silent_exports_stop(setup, agent, admin):
  import datetime
  from backend import export_jobs
  from backend.database import db_session
  from backend.models import Export
  from .test_jobs import run_jobs
  alice, new, ref = setup
  client, headers = agent
  export = alice.post('/api/v1/exports/agent?project=proj', json=to_agent(new, ref)).get_json()
  claim = ask(client, headers)
  # deleted from Storage usage while the agent writes it: it stops at its next report
  deleted = alice.post('/api/v1/storage/exports/delete', json={"ids": [export["id"]]})
  assert deleted.status_code == 201, deleted.get_json()
  run_jobs()
  report = client.post(f"/api/v1/agents/exports/{claim['id']}/report", json={"claim_id": claim["claim_id"], "status": "running"}, headers=headers)
  assert report.get_json() == {"state": "deleted", "stop": True}
  assert client.post(f"/api/v1/agents/exports/{claim['id']}/plan", headers=bearer(claim["token"])).status_code in (401, 403)

  # an agent that goes silent: failed
  other = alice.post('/api/v1/exports/agent?project=proj', json=to_agent(new, ref, folder={"name": "again", "id": "4444dddd"})).get_json()
  assert ask(client, headers)["id"] == str(other["public_id"] or other["id"])
  assert export_jobs.expire_stale() == 0
  later = export_jobs.utcnow() + datetime.timedelta(minutes=6)
  assert export_jobs.expire_stale(later) == 1
  db_session.expire_all()
  row = db_session.get(Export, other["id"])
  assert row.state == 'failed' and "said nothing" in row.message
  # its agent learns it
  report = client.post(f"/api/v1/agents/exports/{other['public_id'] or other['id']}/report", json={"claim_id": "nope", "status": "running"}, headers=headers)
  assert report.status_code == 404

  # nobody took it: failed when its agent isn't seen anymore
  queued = alice.post('/api/v1/exports/agent?project=proj', json=to_agent(new, ref, folder={"name": "third", "id": "5555eeee"})).get_json()
  assert export_jobs.expire_stale(export_jobs.utcnow() + datetime.timedelta(minutes=16)) == 0
  # (it's still there, and runs)
  ask(client, headers, busy=True)
  assert export_jobs.expire_stale(export_jobs.utcnow() + datetime.timedelta(minutes=16)) == 0
  from backend import agents, clock
  from backend.models import Token
  lab = Token.query.filter(Token.name == 'lab').one()
  lab.data = {**lab.data, "agent": {**lab.data["agent"], "seen_at": (clock.utcnow() - agents.ONLINE * 2).isoformat()}}
  db_session.commit()
  assert export_jobs.expire_stale(export_jobs.utcnow() + datetime.timedelta(minutes=16)) == 1
  db_session.expire_all()
  row = db_session.get(Export, queued["id"])
  assert row.state == 'failed' and "it isn't running" in row.message
  # failed exports expire too
  assert row.expires_at is not None


def test_exports_wait_for_a_busy_agent_not_for_one_without_their_folder(setup, agent, admin):
  """Its agent runs batches: the export waits. Its agent no longer has the folder: failed after agents.EXPIRE_AFTER"""
  import datetime
  from backend import export_jobs
  from backend.database import db_session
  from backend.models import Export
  alice, new, ref = setup
  client, headers = agent
  export = alice.post('/api/v1/exports/agent?project=proj', json=to_agent(new, ref)).get_json()
  # busy: it takes it once its batches end
  assert ask(client, headers, busy=True) is None
  waiting = alice.get(f"/api/v1/exports/{export['id']}").get_json()
  assert waiting["state"] == "queued" and waiting["agent"]["state"] == "busy"
  later = export_jobs.utcnow() + datetime.timedelta(minutes=16)
  assert export_jobs.expire_stale(later) == 0
  # restarted without that folder: it never takes it
  assert ask(client, headers, export_roots=["elsewhere"]) is None
  assert alice.get(f"/api/v1/exports/{export['id']}").get_json()["agent"]["state"] == "missing_folder"
  assert export_jobs.expire_stale(later) == 1
  db_session.expire_all()
  row = db_session.get(Export, export["id"])
  assert row.state == 'failed' and "doesn't export to results anymore" in row.message and "elsewhere" in row.message


def test_exports_asked_with_the_project_in_the_query_only(setup, agent):
  """The API's usual ?project=, without `project` in the body: the agent plans it like the others"""
  alice, new, ref = setup
  client, headers = agent
  request = to_agent(new, ref)
  request.pop("project", None)
  response = alice.post('/api/v1/exports/agent?project=proj', json=request)
  assert response.status_code == 201, response.get_json()
  claim = ask(client, headers)
  plan = client.post(f"/api/v1/agents/exports/{claim['id']}/plan", headers=bearer(claim["token"]))
  assert plan.status_code == 200 and plan.get_json()["nb_files"] == 4, plan.get_json()


def test_with_qa_agent(setup, agent, tmp_path, monkeypatch):
  """`qa agent run --export-to results=FOLDER` (qaboard/export_agent.py) and the server agree"""
  from qaboard import http_client
  from qaboard.agent import Api, Settings
  from qaboard.export_agent import handle_export
  alice, new, ref = setup
  client, headers = agent

  class Answer:
    def __init__(self, response):
      self.response, self.headers, self.status_code = response, response.headers, response.status_code
    def __enter__(self):
      return self
    def __exit__(self, *args):
      return False
    def json(self):
      return self.response.get_json()
    def iter_content(self, size):
      yield self.response.data

  def request(server, path, *, method='GET', params=None, json=None, token=None, **kwargs):
    response = client.open(f"/api/v1/{path}", method=method, query_string=params, json=json, headers=bearer(token))
    if path.endswith('/plan'):
      # a file of the runs is deleted while the agent writes the export: said in the report
      (new[1].output_dir / 'image.png').unlink()
    if response.status_code >= 400:
      body = response.get_json(silent=True) or {}
      raise http_client.ResultsError(body.get("error", "refused"), status=response.status_code, reason=body.get("reason"), body=body)
    return Answer(response)
  monkeypatch.setattr(http_client, 'request', request)

  root = tmp_path / 'exports'
  root.mkdir()
  token = headers["Authorization"].split(' ', 1)[1]
  settings = Settings(server="http://qaboard", token=token, workdir=tmp_path / 'work', repos=(), export_roots={"results": root})
  api = Api(settings)
  export = alice.post('/api/v1/exports/agent?project=proj', json=to_agent(new, ref)).get_json()
  claimed = api.claim()
  assert claimed["kind"] == "export"
  assert handle_export(claimed, settings, api) == 'done'

  folder = root / claimed["folder"]
  assert (folder / 'scene-0__image__v1.0.png').read_bytes() == (ref[0].output_dir / 'image.png').read_bytes()
  assert not (folder / 'scene-1__image__new.png').exists()
  assert "deleted while exporting" in (folder / '0.export-errors.txt').read_text()
  assert json.loads((folder / '0.export.json').read_text())["nb_failed"] == 1
  assert sorted(p.name for p in folder.iterdir()) == sorted(['scene-0__image__new.png', 'scene-0__image__v1.0.png', 'scene-1__image__v1.0.png',
                                                             '0.export-errors.txt', '0.export.csv', '0.export.json', '0.qa.html', '0.qa.url'])
  record = alice.get(f"/api/v1/exports/{export['id']}").get_json()
  assert record["state"] == "done" and record["files"] == 8 and record["agent_path"] == str(folder) and record["progress"]["failed"] == 1
