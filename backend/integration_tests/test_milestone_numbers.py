"""
Milestones' numbers in their project (backend/milestone_numbers.py): links and `#12` references name milestones by
them. Public ids and integer ids still find them. Migration: test_migrations.py.
"""
import threading

from .test_access import ingest, team, PROJECT, SHA  # noqa: F401 (fixture)

OTHER = 'group/other'


def save(client, project=PROJECT, **fields):
  answer = client.post('/api/v1/milestones', json={"project": project, "commit": SHA, "label": "v", "shared": True, **fields})
  assert answer.status_code == 201, answer.get_json()
  return answer.get_json()


def sql(statement, **params):
  from sqlalchemy import text
  from backend.database import engine
  with engine.begin() as connection:
    result = connection.execute(text(statement), params)
    return result.fetchall() if result.returns_rows else None


def test_numbers_count_in_each_project(team):
  bob, alice = team['bob'], team['alice']
  assert ingest(team['root'], project=OTHER).status_code == 200
  first, personal, third = save(bob), save(bob, shared=False), save(alice)
  # shared and personal milestones share the numbering
  assert [m["number"] for m in (first, personal, third)] == [1, 2, 3]
  assert save(team['root'], project=OTHER)["number"] == 1
  # never given twice, even the latest's once deleted: its links find nothing rather than another milestone
  assert alice.delete(f'/api/v1/milestones/{third["public_id"]}').get_json()["number"] == 3
  assert bob.delete(f'/api/v1/milestones/{first["public_id"]}').get_json()["number"] == 1
  assert save(alice)["number"] == 4
  assert bob.get(f'/api/v1/milestones/3?project={PROJECT}').status_code == 404
  assert sql("SELECT last_milestone_number FROM projects WHERE id = :id", id=PROJECT) == [(4,)]


def test_numbers_public_ids_and_integer_ids_find_milestones(team):
  bob, carol = team['bob'], team['carol']
  assert ingest(team['root'], project=OTHER).status_code == 200
  save(team['root'], project=OTHER)
  milestone = save(bob, label="best")
  number, public_id, id = milestone["number"], milestone["public_id"], milestone["id"]
  # links: /<project>/milestone/<number>-<slug>
  for path in (f'{number}?project={PROJECT}', public_id, f'{public_id}?project={PROJECT}', str(id), f'{id}?project={PROJECT}'):
    response = carol.get(f'/api/v1/milestones/{path}')
    assert response.status_code == 200 and response.get_json()["public_id"] == public_id, path
  # a number of another project isn't this one
  assert carol.get(f'/api/v1/milestones/{number}?project={OTHER}').get_json()["public_id"] != public_id
  # edits and favorites too
  assert bob.post(f'/api/v1/milestones/{number}?project={PROJECT}', json={"notes": "n"}).get_json()["notes"] == "n"
  assert bob.put(f'/api/v1/milestones/{number}/favorite?project={PROJECT}').get_json()["number"] == number
  # can't see the project: like a milestone that doesn't exist
  hidden = team['dave'].get(f'/api/v1/milestones/{number}?project={PROJECT}')
  missing = team['dave'].get(f'/api/v1/milestones/999?project={PROJECT}')
  assert hidden.status_code == missing.status_code == 404


def test_references_by_number(team):
  bob = team['bob']
  save(bob, label="first")
  personal = save(bob, label="mine", shared=False)
  for reference in (f'#{personal["number"]}', f'#{personal["public_id"]}', f'#{personal["id"]}'):
    answer = bob.get(f'/api/v1/commit/{SHA}/compare', query_string={"project": PROJECT, "reference": reference})
    assert answer.status_code == 200, answer.get_json()
    assert answer.get_json()["reference"]["type"] == "milestone", reference
    assert answer.get_json()["reference"]["milestone"] == "mine"


def test_milestones_saved_at_once_get_different_numbers(team, make_client):
  """Each waits for the others' transactions (they lock the project's counter): never the same number twice"""
  from .conftest import login
  clients = [login(make_client(), 'bob') for _ in range(8)]
  barrier, answers = threading.Barrier(len(clients)), []
  def create(client):
    from backend.database import db_session
    barrier.wait()
    try:
      answers.append(client.post('/api/v1/milestones', json={"project": PROJECT, "commit": SHA, "label": "same time", "shared": True}))
    finally:
      db_session.remove()
  threads = [threading.Thread(target=create, args=(c,)) for c in clients]
  for t in threads:
    t.start()
  for t in threads:
    t.join(timeout=60)
  assert [a.status_code for a in answers] == [201] * len(clients), [a.get_json() for a in answers]
  assert sorted(a.get_json()["number"] for a in answers) == list(range(1, len(clients) + 1))


def test_milestones_an_older_server_saved_get_a_number(team):
  """During a rolling deploy, an older server saves milestones without a number: the next one saved numbers them"""
  bob = team['bob']
  first, second = save(bob), save(bob)
  # as if an older server had saved the second: no number, and it doesn't know the counter
  sql("UPDATE milestones SET number = NULL WHERE id = :id", id=second["id"])
  sql("UPDATE projects SET last_milestone_number = :n WHERE id = :id", n=first["number"], id=PROJECT)
  assert bob.get(f'/api/v1/milestones/{second["public_id"]}').get_json()["number"] is None
  later = save(bob)
  numbered = bob.get(f'/api/v1/milestones/{second["public_id"]}').get_json()["number"]
  # its id, like the migration gives older milestones: the older server's links used it
  assert second["id"] > first["number"]
  assert (numbered, later["number"]) == (second["id"], second["id"] + 1)


def test_older_milestones_never_get_a_number_given_before(team):
  """An id the counter already passed may be the number of a deleted milestone: the next number instead"""
  bob = team['bob']
  first = save(bob)
  sql("UPDATE projects SET last_milestone_number = :n WHERE id = :id", n=first["id"] + 100, id=PROJECT)
  sql("UPDATE milestones SET number = NULL WHERE id = :id", id=first["id"])
  later = save(bob)
  numbered = bob.get(f'/api/v1/milestones/{first["public_id"]}').get_json()["number"]
  assert (numbered, later["number"]) == (first["id"] + 101, first["id"] + 102)


def test_imported_milestones_get_numbers_after_the_others(team):
  bob = team['bob']
  first = save(bob)
  bob.delete(f'/api/v1/milestones/{first["public_id"]}')
  legacy = {f"{SHA}-a": {"commit": SHA, "label": "a"}, f"{SHA}-b": {"commit": SHA, "label": "b", "batch": "other"}}
  answer = bob.post('/api/v1/milestones/import', json={"milestones": {PROJECT: legacy}})
  assert answer.status_code == 200 and answer.get_json()["imported"] == 2, answer.get_json()
  listed = bob.get(f'/api/v1/milestones?project={PROJECT}').get_json()["milestones"]
  assert sorted(m["number"] for m in listed) == [2, 3]


def test_numbers_stay_when_integer_ids_are_hidden(team, monkeypatch):
  """api.hide_integer_ids replaces integer ids (backend/integer_ids.py), not numbers: links use them"""
  monkeypatch.setenv('QABOARD_HIDE_INTEGER_IDS', '1')
  milestone = save(team['bob'])
  assert milestone["id"] == milestone["public_id"] and milestone["number"] == 1
  listed = team['carol'].get(f'/api/v1/milestones?project={PROJECT}').get_json()["milestones"]
  assert [(m["id"], m["number"]) for m in listed] == [(milestone["public_id"], 1)]
  assert team['carol'].get(f'/api/v1/milestones/1?project={PROJECT}').get_json()["public_id"] == milestone["public_id"]


def test_the_list_is_each_milestone_as_its_page_says(team):
  """The list reads columns, a milestone's page the ORM's object: the same answers, in as many queries for 2 milestones as for 12"""
  from sqlalchemy import event
  from backend.database import engine
  bob, alice, carol = team['bob'], team['alice'], team['carol']
  def listed(client):
    queries = []
    count = lambda *args: queries.append(args[2])  # noqa: E731
    event.listen(engine, "after_cursor_execute", count)
    try:
      milestones = client.get('/api/v1/milestones', query_string={"project": PROJECT}).get_json()["milestones"]
    finally:
      event.remove(engine, "after_cursor_execute", count)
    for milestone in milestones:
      assert milestone == client.get(f'/api/v1/milestones/{milestone["public_id"]}').get_json()
    return [m["label"] for m in milestones], len(queries)
  save(bob, label="Bob's: 1.0 — best!", group="tuning/denoiser", notes="n", message="Faster", branch="main")
  save(bob, label="personal", shared=False)
  hers = save(alice, label="alice's own", shared=False)
  assert listed(bob)[0] == ["personal", "Bob's: 1.0 — best!"] and listed(carol)[0] == ["Bob's: 1.0 — best!"]
  # someone else's personal one, a favorite from its link: after the others
  assert bob.put(f'/api/v1/milestones/{hers["public_id"]}/favorite').status_code == 200
  labels, queries = listed(bob)
  assert labels == ["personal", "Bob's: 1.0 — best!", "alice's own"]
  for i in range(10):
    save(alice, label=f"v{i}")
  assert listed(bob) == ([*(f"v{i}" for i in reversed(range(10))), *labels], queries)
  # saved by an older server: what its runs used is found when it's listed, and it stays where it was
  sql("UPDATE milestones SET data = data - 'runs' WHERE label IN ('v3', 'personal')")
  labels = listed(bob)[0]
  assert labels[6] == "v3" and labels[10] == "personal"
  assert sql("SELECT count(*) FROM milestones WHERE NOT data ? 'runs'") == [(0,)]
  # without its owner
  sql("UPDATE milestones SET user_id = NULL WHERE label = 'v3'")
  assert "v3" in listed(bob)[0]
