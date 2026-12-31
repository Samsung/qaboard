"""
Reading the audit log (api/audit_log.py): what actions mean, projects' history for their members, filters, exports,
and the JSON lines QABOARD_AUDIT_STDOUT prints.
"""
import csv
import io
import json
import datetime

from .test_access import team, ingest, PROJECT  # noqa: F401 (fixture)


def history(client, query=''):
  return client.get(f'/api/v1/project/audit?project={PROJECT}{"&" + query if query else ""}')


def test_actions_registry(team):
  answer = team['carol'].get('/api/v1/audit/actions').get_json()
  assert answer["actions"]["batch.delete"] == {"label": "Deleted a batch", "category": "runs", "project": True}
  assert answer["actions"]["auth.login"]["project"] is False
  assert answer["categories"]["runs"]["icon"]
  assert all(a["category"] in answer["categories"] for a in answer["actions"].values())


def test_project_history_for_developers(team):
  # alice made it private, root gave the roles: visibility.update and grant.create are about the project
  events = history(team['bob']).get_json()["events"]
  actions = [e["action"] for e in events]
  assert "visibility.update" in actions and actions.count("grant.create") == 3
  # without where requests come from
  assert all("ip" not in e and "user_agent" not in e for e in events)
  # admins see them in the admin panel
  assert all("ip" in e for e in team['root'].get(f'/api/v1/admin/audit?project={PROJECT}').get_json()["events"])


def test_project_history_needs_the_developer_role(team, client):
  assert history(team['carol']).status_code == 403
  assert history(team['dave']).status_code in (403, 404)
  assert history(client).status_code == 401
  assert history(team['alice']).status_code == 200
  assert history(team['root']).status_code == 200
  assert team['bob'].get('/api/v1/project/audit').status_code == 400


def test_project_history_has_only_project_actions_of_the_project_and_subprojects(team):
  from backend.audit import system_audit
  from backend.database import db_session
  system_audit('batch.delete', target_type='batch', target_id=1, target_label='sub', project_id=f'{PROJECT}/sub')
  system_audit('batch.delete', target_type='batch', target_id=2, target_label='other', project_id=f'{PROJECT}-other')
  # not a project action, even with a project
  system_audit('storage.delete', target_type='job', target_id=3, target_label='job', project_id=PROJECT)
  db_session.commit()
  events = history(team['bob'], 'action=batch').get_json()["events"]
  assert [e["target_label"] for e in events] == ["sub"]
  assert not [e for e in history(team['bob']).get_json()["events"] if e["action"] == "storage.delete"]


def test_project_history_hides_private_subprojects(team, client):
  """Subprojects can be more private than their parent: their events are only for those who may see them"""
  from backend.audit import system_audit
  from backend.database import db_session
  root = team['root']
  for sub in ('team/open', 'team/secret'):
    assert ingest(client, project=sub).status_code == 200
    system_audit('batch.delete', target_type='batch', target_id=1, target_label=sub, project_id=sub)
  db_session.commit()
  assert root.post('/api/v1/project/access/visibility', json={"project": 'team/secret', "visibility": "private"}).status_code == 200
  # dave is a developer of team, public, like every signed-in user (projects.signed_in_role), not of team/secret
  def labels(client):
    response = client.get('/api/v1/project/audit?project=team&action=batch.delete')
    assert response.status_code == 200, response.get_json()
    return {e["target_label"] for e in response.get_json()["events"]}
  assert labels(team['dave']) == {"team/open"}
  assert labels(root) == {"team/open", "team/secret"}


def test_csv_exports_dont_run_formulas(team):
  from backend.audit import system_audit
  from backend.database import db_session
  system_audit('batch.delete', target_type='batch', target_id=1, target_label='=HYPERLINK("https://example.com")', project_id=PROJECT)
  db_session.commit()
  rows = list(csv.DictReader(io.StringIO(team['root'].get('/api/v1/admin/audit?format=csv&action=batch.delete').get_data(as_text=True))))
  assert rows[0]["target_label"] == """'=HYPERLINK("https://example.com")"""


def test_filters_by_category_actor_and_dates(team):
  root = team['root']
  def actions(query):
    response = root.get(f'/api/v1/admin/audit?{query}')
    assert response.status_code == 200, response.get_json()
    return [e["action"] for e in response.get_json()["events"]]
  assert set(actions('category=access')) == {"grant.create", "visibility.update"}
  # part of the name, any case
  assert set(actions('actor=ALI')) == set(actions('actor=alice')) and "visibility.update" in actions('actor=ali')
  today = datetime.datetime.now(datetime.timezone.utc).date()
  assert actions(f'since={today}') == actions('')
  assert actions(f'until={today}') == actions('')
  assert actions(f'until={today - datetime.timedelta(days=1)}') == []
  assert actions(f'since={today + datetime.timedelta(days=1)}') == []
  assert actions(f'since={today}T00:00:00Z&until={today + datetime.timedelta(days=1)}T00:00:00%2B00:00') == actions('')
  assert root.get('/api/v1/admin/audit?since=yesterday').status_code == 400


def test_filters_find_actors_and_targets(team, monkeypatch):
  """Actors are looked for in the log's names, targets in every type of them: the same events as one by one"""
  from backend.api import audit_log
  from backend.audit import system_audit
  from backend.database import db_session
  root = team['root']
  for label, target_type in [('50%_done', 'batch'), ('50x_done', 'run'), ('Back\\slash', None), ('ÉLISE', 'run')]:
    system_audit('batch.delete', label=label, target_type=target_type, target_id=4242, target_label=label, project_id=PROJECT)
  db_session.commit()
  def labels(query, client=root, url='/api/v1/admin/audit'):
    response = client.get(url, query_string={"action": 'batch.delete', **query})
    assert response.status_code == 200, response.get_json()
    return [e["actor_label"] for e in response.get_json()["events"]]
  everyone = ['ÉLISE', 'Back\\slash', '50x_done', '50%_done']
  searches = {'DONE': ['50x_done', '50%_done'], '0%_': ['50%_done'], '%': ['50%_done'], 'k\\s': ['Back\\slash'], 'nobody': [], 'élise': ['ÉLISE']}
  for limit in (audit_log.MAX_ACTORS, 0):
    # over the limit, events' names are compared one by one
    monkeypatch.setattr(audit_log, 'MAX_ACTORS', limit)
    for search, found in searches.items():
      assert labels({"actor": search}) == found, search
      assert labels({"actor": search, "project": PROJECT}, team['bob'], '/api/v1/project/audit') == found
  # any type of target, or none
  assert labels({"target_id": '4242'}) == everyone
  assert labels({"target_id": '4242', "target_type": 'run'}) == ['ÉLISE', '50x_done']
  assert labels({"target_id": '4243'}) == []
  actions = root.get('/api/v1/admin/audit/actions').get_json()["actions"]
  assert actions == sorted(actions) and {'batch.delete', 'grant.create', 'visibility.update'} <= set(actions) and len(actions) == len(set(actions))


def test_project_history_filters_never_show_other_actions(team):
  """A filter narrows the project's actions, it can't ask for the others"""
  from backend.audit import system_audit
  from backend.database import db_session
  system_audit('storage.delete', target_type='job', target_id=3, target_label='job', project_id=PROJECT)
  system_audit('batch.delete', target_type='batch', target_id=1, target_label='a', project_id=PROJECT)
  db_session.commit()
  def actions(query):
    return {e["action"] for e in history(team['bob'], query).get_json()["events"]}
  assert actions('action=storage.delete') == actions('action=storage') == actions('action=auth') == set()
  assert 'storage.delete' not in actions('category=storage')
  assert actions('action=batch') == actions('action=batch.delete') == actions('action=batch&category=runs') == {'batch.delete'}
  assert actions('action=batch&category=access') == actions('action=bat') == actions('category=nope') == set()


def test_exports_have_every_event(team, monkeypatch):
  """They're read a few at a time: none twice, none missing, whatever the last batch has"""
  from backend.api import audit_log
  root = team['root']
  expected = [e["id"] for e in root.get('/api/v1/admin/audit?limit=500').get_json()["events"]]
  assert len(expected) > 6
  for size in (1, 2, len(expected) - 1, len(expected), len(expected) + 1):
    monkeypatch.setattr(audit_log, 'EXPORT_BATCH', size)
    lines = root.get('/api/v1/admin/audit?format=jsonl').get_data(as_text=True).splitlines()
    assert [json.loads(line)["id"] for line in lines] == expected
    rows = list(csv.DictReader(io.StringIO(root.get('/api/v1/admin/audit?format=csv').get_data(as_text=True))))
    assert [int(r["id"]) for r in rows] == expected
  assert root.get('/api/v1/admin/audit?format=csv&actor=nobody').get_data(as_text=True) == ','.join(audit_log.EXPORT_COLUMNS) + '\r\n'


def test_exports(team):
  root = team['root']
  response = root.get('/api/v1/admin/audit?format=csv&category=access')
  assert response.status_code == 200 and response.mimetype == 'text/csv'
  assert 'attachment' in response.headers['Content-Disposition']
  rows = list(csv.DictReader(io.StringIO(response.get_data(as_text=True))))
  assert {r["action"] for r in rows} == {"grant.create", "visibility.update"}
  assert json.loads(rows[0]["meta"]) is not None and "ip" in rows[0]

  response = history(team['bob'], 'format=jsonl')
  assert response.status_code == 200
  lines = [json.loads(line) for line in response.get_data(as_text=True).splitlines()]
  assert {"visibility.update", "grant.create"} <= {line["action"] for line in lines}
  assert all("ip" not in line for line in lines)
  assert root.get('/api/v1/admin/audit?format=xml').status_code == 400


def test_unknown_actions_fail_in_tests(team):
  import pytest
  from backend.audit import system_audit
  with pytest.raises(ValueError, match="audit_actions.py"):
    system_audit('nothing.happened')


def test_committed_events_on_stdout(team, monkeypatch, capsys):
  from backend import audit as audit_lib
  from backend.database import db_session
  monkeypatch.setattr(audit_lib, 'to_stdout', True)
  # installed by backend/database.py
  capsys.readouterr()
  audit_lib.system_audit('batch.delete', target_type='batch', target_id=7, target_label='rolled back', project_id=PROJECT)
  db_session.flush()
  db_session.rollback()
  audit_lib.system_audit('batch.delete', target_type='batch', target_id=8, target_label='kept', project_id=PROJECT)
  db_session.commit()
  lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith('qaboard-audit ')]
  assert len(lines) == 1
  printed = json.loads(lines[0][len('qaboard-audit '):])
  assert printed["target_label"] == "kept" and printed["action"] == "batch.delete" and printed["id"] and printed["created_at"]
  # completed later: printed again, with the same id
  from backend.models import AuditEvent
  audit_lib.update_meta(AuditEvent.query.filter(AuditEvent.id == printed["id"]).one(), status="done")
  db_session.commit()
  [again] = [json.loads(line[len('qaboard-audit '):]) for line in capsys.readouterr().out.splitlines() if line.startswith('qaboard-audit ')]
  assert again["id"] == printed["id"] and again["meta"]["status"] == "done"

  # a savepoint that rolls back forgets its own events, not those of the transaction around it
  audit_lib.system_audit('batch.delete', target_type='batch', target_id=9, target_label='before', project_id=PROJECT)
  try:
    with db_session.begin_nested():
      audit_lib.system_audit('batch.delete', target_type='batch', target_id=10, target_label='in the savepoint', project_id=PROJECT)
      raise RuntimeError
  except RuntimeError:
    pass
  db_session.commit()
  labels = [json.loads(line[len('qaboard-audit '):])["target_label"] for line in capsys.readouterr().out.splitlines() if line.startswith('qaboard-audit ')]
  assert labels == ["before"]


def test_committed_events_send_notifications(team, monkeypatch):
  """Created events are notified once committed (backend/notifications/events.py): not rolled back ones, not again when completed"""
  from backend import audit as audit_lib
  from backend.database import db_session
  from backend.notifications import events
  dispatched = []
  monkeypatch.setattr(events, 'dispatch', lambda committed: dispatched.append([e["target_label"] for e in committed]))
  audit_lib.system_audit('batch.delete', target_type='batch', target_id=7, target_label='rolled back', project_id=PROJECT)
  db_session.flush()
  db_session.rollback()
  assert dispatched == []
  event = audit_lib.system_audit('batch.delete', target_type='batch', target_id=8, target_label='kept', project_id=PROJECT)
  db_session.commit()
  assert dispatched == [['kept']]
  audit_lib.update_meta(event, status="done")
  db_session.commit()
  assert dispatched == [['kept']]
