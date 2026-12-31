"""
Annotations are shared like the inputs they're on (docs/design/annotations.md, "Permissions"): two people in unrelated
projects whose runs used the same file, through the API and the database. The rules alone: tests/test_annotations_api.py.
"""
import pytest

REGION = {"x": 1, "y": 2, "w": 3, "h": 4, "image_width": 100, "image_height": 80}


@pytest.fixture
def world(logged_in):
  """alice works in optics/denoise, bob in mobile/night; both ran on /data/x.png, only optics/denoise on /data/y.png. root is an admin"""
  from backend.database import db_session
  from backend.models import ProjectVisibility, RoleGrant, TestInput, User
  from sqlalchemy import text
  from .conftest import make_projects
  make_projects('optics/denoise', 'mobile/night')
  people = {name: logged_in(name, **({"is_admin": True} if name == 'root' else {})) for name in ('alice', 'bob', 'root')}
  for project, user_name in (('optics/denoise', 'alice'), ('mobile/night', 'bob')):
    db_session.add(ProjectVisibility(path=project, visibility='private'))
    db_session.add(RoleGrant(subject_type='user', subject_id=User.query.filter_by(user_name=user_name).one().id, resource_type='project', resource_id=project, role='viewer'))
  inputs = {name: TestInput(database='/data', path=name) for name in ('x.png', 'y.png')}
  for name, row in inputs.items():
    row.public_id = name[0] * 16
  db_session.add_all(inputs.values())
  db_session.flush()
  ids = {name: i.id for name, i in inputs.items()}
  for project, name in (('optics/denoise', 'x.png'), ('optics/denoise', 'y.png'), ('mobile/night', 'x.png')):
    db_session.execute(text("INSERT INTO input_projects (project_id, test_input_id, runs, first_run_at, last_run_at) VALUES (:p, :i, 1, now(), now())"), {"p": project, "i": ids[name]})
  db_session.commit()
  return {**people, **ids}


def seen(client, project, input_id):
  answer = client.get(f'/api/v1/inputs/{input_id}/annotations?project={project}').get_json()
  return [(s['name'], s['mine'], s['can_edit'], s['count']) for s in answer['sets']]


def test_two_people_in_unrelated_projects(world):
  alice, bob, x, y = world['alice'], world['bob'], world['x.png'], world['y.png']
  # no set to make first: alice's box goes to her own, that everyone who opens the input sees
  box = alice.post(f'/api/v1/inputs/{x}/annotations', json={"project": "optics/denoise", "region": REGION, "labels": ["flat"]})
  assert box.status_code == 201, box.get_json()
  other = alice.post(f'/api/v1/inputs/{y}/annotations', json={"project": "optics/denoise", "region": REGION})
  set_id = box.get_json()['set_id']
  assert other.get_json()['set_id'] == set_id
  assert seen(bob, 'mobile/night', x) == [('alice/annotations', False, False, 1)]
  assert [s['name'] for s in bob.get('/api/v1/annotation-sets?project=mobile/night').get_json()['sets']] == ['alice/annotations']
  # only on the inputs his project has, and from projects he reads
  assert bob.get('/api/v1/inputs/annotated?project=mobile/night').get_json() == {"inputs": ["x" * 16]}
  assert bob.get(f'/api/v1/inputs/{y}/annotations?project=mobile/night').status_code == 404
  assert bob.get(f'/api/v1/annotations/{other.get_json()["id"]}/history?project=mobile/night').status_code == 404
  assert bob.get(f'/api/v1/inputs/{x}/annotations?project=optics/denoise').status_code in (403, 404)
  assert [s['count'] for s in bob.get('/api/v1/inputs?project=mobile/night&live=0').get_json()['annotation_sets']] == [1]

  # he can't edit it, until she lets others
  mine = {"set": set_id, "project": "mobile/night", "region": REGION, "labels": ["sign"]}
  edit = {"version": 1, "labels": ["dark"], "project": "mobile/night"}
  assert bob.post(f'/api/v1/inputs/{x}/annotations', json=mine).get_json()['reason'] == 'not_allowed'
  assert bob.patch(f'/api/v1/annotations/{box.get_json()["id"]}', json=edit).get_json()['reason'] == 'not_allowed'
  assert bob.patch(f'/api/v1/annotation-sets/{set_id}', json={"editors": "everyone", "project": "mobile/night"}).status_code == 403
  assert alice.patch(f'/api/v1/annotation-sets/{set_id}', json={"editors": "everyone", "project": "optics/denoise"}).status_code == 200
  assert bob.post(f'/api/v1/inputs/{x}/annotations', json=mine).status_code == 201
  assert bob.patch(f'/api/v1/annotations/{box.get_json()["id"]}', json=edit).status_code == 200
  # its boxes, not the set
  for fields in ({"visibility": "project"}, {"archived": True}, {"name": "bob/mine"}, {"color": "red"}):
    assert bob.patch(f'/api/v1/annotation-sets/{set_id}', json={**fields, "project": "mobile/night"}).get_json()['reason'] == 'not_the_owner', fields

  # a name everyone sees is taken for him too, and the answer says by whom
  taken = bob.post('/api/v1/annotation-sets', json={"project": "mobile/night", "name": "alice/annotations"})
  assert taken.status_code == 409 and taken.get_json()['set']['created_by']['user_name'] == 'alice'
  # whoever would see his
  assert bob.post('/api/v1/annotation-sets', json={"project": "mobile/night", "name": "alice/annotations", "visibility": "personal"}).status_code == 409

  # she restricts it to her project: bob's page changes, his box too. An admin still helps
  annotators = alice.get(f'/api/v1/annotation-sets/{set_id}?project=optics/denoise').get_json()['annotators']
  assert sorted((a['user']['user_name'], a['count']) for a in annotators) == [('alice', 2), ('bob', 1)]
  assert alice.patch(f'/api/v1/annotation-sets/{set_id}', json={"visibility": "project", "project": "optics/denoise"}).get_json()['project'] == 'optics/denoise'
  assert seen(bob, 'mobile/night', x) == [] and bob.get('/api/v1/inputs/annotated?project=mobile/night').get_json() == {"inputs": []}
  assert bob.get('/api/v1/inputs?project=mobile/night&live=0').get_json()['annotation_sets'] == []
  assert seen(alice, 'optics/denoise', x) == [('alice/annotations', True, True, 2)]
  assert world['root'].patch(f'/api/v1/annotation-sets/{set_id}', json={"visibility": "everyone", "project": "optics/denoise"}).status_code == 200
  assert seen(bob, 'mobile/night', x) == [('alice/annotations', False, True, 2)]


def test_intervals(world):
  """Some time of a video: added, moved, given a box and back, restored; collections made of them follow"""
  alice, x = world['alice'], world['x.png']
  time, project = {"type": "interval", "start": 1.5, "end": 4.0}, {"project": "optics/denoise"}
  annotation = alice.post(f'/api/v1/inputs/{x}/annotations', json={**project, "region": time, "labels": ["horn"]}).get_json()
  assert annotation['region'] == time
  members = [{"input": x, "region": {**annotation['region'], "annotation": {"id": annotation['public_id']}}}, {"input": x, "region": {**time, "end": 9}}]
  made = alice.post('/api/v1/collections', json={**project, "name": "horns", "inputs": members, "shared": False})
  assert made.status_code == 201, made.get_json()
  url = f"/api/v1/collections/{made.get_json()['public_id']}"

  def edit(version, region):
    response = alice.patch(f"/api/v1/annotations/{annotation['id']}", json={**project, "version": version, "region": region})
    return response.get_json().get('region') or response.get_json()['reason']
  assert edit(1, {"end": 5}) == {**time, "end": 5.0}
  assert edit(2, {"end": 1}) == edit(2, {"type": "bbox"}) == 'invalid_region'
  boxed = {**time, "end": 5.0, "x": 1, "y": 2, "w": 3, "h": 4}
  assert edit(2, {k: boxed[k] for k in 'xywh'}) == boxed
  assert edit(3, dict.fromkeys('xywh')) == {**time, "end": 5.0}
  history = alice.get(f"/api/v1/annotations/{annotation['id']}/history?project=optics/denoise").get_json()['changes']
  assert [change['action'] for change in history].count('update') == 3
  assert alice.delete(f"/api/v1/annotations/{annotation['id']}?version=4&project=optics/denoise").status_code == 200
  restored = alice.post(f"/api/v1/annotations/{annotation['id']}/restore", json={**project, "version": 5})
  assert restored.status_code == 200 and restored.get_json()['region'] == {**time, "end": 5.0}

  assert alice.get(f'{url}/changed-regions').get_json()['counts'] == {"moved": 1}
  assert alice.post(f'{url}/versions', json={"base_version": 1, "update_regions": True}).status_code == 201
  regions = lambda version: [(i['region']['start'], i['region']['end']) for i in alice.get(f'{url}/inputs?version={version}').get_json()['inputs']]
  assert (regions(1), regions(2)) == ([(1.5, 4.0), (1.5, 9.0)], [(1.5, 5.0), (1.5, 9.0)])
  version = alice.get(url).get_json()['versions'][0]
  assert [version[key] for key in ('size', 'regions', 'region_inputs', 'added', 'removed', 'changed')] == [2, 2, 1, 1, 1, 0]


def test_a_collections_regions_follow_their_annotations(world):
  """A set of regions says which were corrected since, and takes them as they are in a new version"""
  alice, x = world['alice'], world['x.png']
  boxes = [alice.post(f'/api/v1/inputs/{x}/annotations', json={"project": "optics/denoise", "region": {**REGION, "x": n}, "labels": ["truk"]}).get_json() for n in (1, 10, 20)]
  crop = lambda box: {"input": x, "region": {**{k: box['region'][k] for k in ('x', 'y', 'w', 'h', 'image_width', 'image_height')}, "annotation": {"id": box['public_id']}}}
  made = alice.post('/api/v1/collections', json={"project": "optics/denoise", "name": "cars", "inputs": [crop(box) for box in boxes], "shared": False})
  assert made.status_code == 201, made.get_json()
  url = f"/api/v1/collections/{made.get_json()['public_id']}"
  assert alice.get(f'{url}/changed-regions').get_json() == {"version": 1, "total": 0, "counts": {}, "regions": []}

  edit = lambda box, **fields: alice.patch(f"/api/v1/annotations/{box['id']}", json={"version": 1, "project": "optics/denoise", **fields})
  assert edit(boxes[0], labels=['car']).status_code == 200 and edit(boxes[1], region={"x": 12}, labels=['car']).status_code == 200
  assert alice.delete(f"/api/v1/annotations/{boxes[2]['id']}?version=1&project=optics/denoise").status_code == 200
  assert alice.get(f'{url}/changed-regions').get_json()['counts'] == {"relabeled": 2, "moved": 1, "deleted": 1}
  saved = alice.post(f'{url}/versions', json={"base_version": 1, "update_regions": True})
  assert saved.status_code == 201, saved.get_json()
  members = lambda version: [(i['region']['x'], i['region']['annotation']['labels']) for i in alice.get(f'{url}/inputs?version={version}').get_json()['inputs']]
  # the version before is as it was
  assert (members(1), members(2)) == ([(1, ['truk']), (10, ['truk']), (20, ['truk'])], [(1, ['car']), (12, ['car'])])
  assert alice.get(f'{url}/changed-regions').get_json()['total'] == 0 and alice.get(f'{url}/changed-regions?version=1').get_json()['total'] == 3
  versions = alice.get(url).get_json()['versions']
  assert versions[0]['notes'] == 'Regions updated as their annotations are now: 1 moved, 2 relabeled, 1 deleted'
  assert [versions[0][key] for key in ('size', 'regions', 'region_inputs', 'added', 'removed', 'changed')] == [2, 2, 1, 1, 2, 1]


def test_the_name_of_an_archived_set(world):
  """Archived, "Only me": a set seen by everyone doesn't take its name silently. It's offered back, to its owner only"""
  alice, bob = world['alice'], world['bob']
  sets = '/api/v1/annotation-sets'
  mine = alice.post(sets, json={"project": "optics/denoise", "name": "isp/private", "visibility": "personal"}).get_json()
  assert alice.patch(f"{sets}/{mine['public_id']}", json={"archived": True, "project": "optics/denoise"}).status_code == 200
  again = alice.post(sets, json={"project": "optics/denoise", "name": "isp/private"})
  assert (again.status_code, again.get_json()['reason']) == (409, 'name_taken')
  taken = again.get_json()['set']
  assert (taken['public_id'], taken['archived'], taken['can_share'], taken['visibility']) == (mine['public_id'], True, True, 'personal')
  # bob is only told that the name is taken
  refused = bob.post(sets, json={"project": "mobile/night", "name": "isp/private", "visibility": "project"})
  assert (refused.status_code, refused.get_json()['reason'], 'set' in refused.get_json(), 'lice' in refused.get_json()['error']) == (409, 'name_taken', False, False)
  # back, it's still only hers. Its name is its own: she can show it to anyone
  back = alice.patch(f"{sets}/{taken['public_id']}", json={"archived": False, "project": "optics/denoise"}).get_json()
  assert (back['archived'], back['visibility']) == (False, 'personal')
  for visibility in ('everyone', 'project', 'personal', 'project', 'everyone'):
    switched = alice.patch(f"{sets}/{taken['public_id']}", json={"visibility": visibility, "project": "optics/denoise"})
    assert (switched.status_code, switched.get_json().get('visibility')) == (200, visibility)


def test_import(world):
  """The labels of a file, again each time it changes, next to what people do in the same set"""
  alice, bob, x, y = world['alice'], world['bob'], world['x.png'], world['y.png']
  project, url = {"project": "optics/denoise"}, '/api/v1/annotations/import'
  car = lambda x, id=None, label='car': {"region": {"x": x, "y": 1, "w": 5, "h": 5}, "labels": [label], **({"id": id} if id else {})}

  def send(of_x, of_y=(), client=alice, **body):
    response = client.post(url, json={**project, "set": "labels/cars", "inputs": [{"input": x, "annotations": of_x}, {"input": y, "annotations": list(of_y)}], **body})
    answer = response.get_json()
    return answer if response.status_code != 200 else tuple(answer[k] for k in ('created', 'added', 'updated', 'deleted', 'unchanged', 'kept'))
  assert send([car(1, 1), car(2, 2), car(3)], [car(1, 1)], color='tomato') == (True, 4, 0, 0, 0, 0)
  assert send([car(1, 1), car(2, 2), car(3)], [car(1, 1)]) == (False, 0, 0, 0, 4, 0)
  shown = lambda: {a['external_id']: a for a in alice.get(f'/api/v1/inputs/{x}/annotations?project=optics/denoise').get_json()['annotations']}
  first = shown()['1']
  assert (first['method'], first['version'], first['created_by']['user_name']) == ('import', 1, 'alice')
  # she corrects a label, deletes another, draws one
  assert alice.patch(f"/api/v1/annotations/{first['id']}", json={**project, "version": 1, "labels": ["van"]}).status_code == 200
  assert alice.delete(f"/api/v1/annotations/{shown()['2']['id']}?version=1&project=optics/denoise").status_code == 200
  set_id = first['set_id']
  assert alice.post(f'/api/v1/inputs/{x}/annotations', json={**project, "set": set_id, "region": REGION}).status_code == 201
  # the file changes: the 1 and 2 are hers now, the one without an id moved, y's has another label
  assert send([car(10, 1), car(2, 2), car(4)], [car(1, 1, 'bus')]) == (False, 1, 1, 1, 0, 2)
  assert shown()['1']['labels'] == ['van'] and '2' not in shown() and None in shown()
  # emptied: hers stay
  assert send([]) == (False, 0, 0, 2, 0, 1)
  assert set(shown()) == {'1', None}
  history = alice.get(f"/api/v1/annotations/{first['id']}/history?project=optics/denoise").get_json()['changes']
  assert [c['action'] for c in history] == ['update', 'create']
  # who can't edit it, nor see the input
  assert bob.post(url, json={"project": "optics/denoise", "set": "x", "inputs": []}).status_code in (403, 404)
  assert send([], project='mobile/night', client=bob)['reason'] == 'input_not_found'
  mine = {"project": "mobile/night", "set": "labels/cars", "inputs": [{"input": x, "annotations": []}]}
  assert bob.post(url, json=mine).get_json()['reason'] == 'not_allowed'
  listed = alice.get('/api/v1/annotation-sets?project=optics/denoise&counts=1').get_json()['sets']
  assert [(s['name'], s['count'], s['inputs'], s['elsewhere']) for s in listed] == [('labels/cars', 2, 1, 0)] and listed[0]['changed_at']
  from backend.models import AuditEvent
  events = [e.meta for e in AuditEvent.query.filter_by(action='annotation_set.import').order_by(AuditEvent.id)]
  assert [(e['added'], e['updated'], e['deleted'], e['kept']) for e in events] == [(4, 0, 0, 0), (1, 1, 1, 2), (0, 0, 2, 1)]


def test_an_import_after_the_tool_numbered_its_boxes_again(world):
  """Through the database: the correction, the public ids and what isn't in the file stay with their boxes"""
  alice, x, project = world['alice'], world['x.png'], {"project": "optics/denoise"}
  box = lambda id, label, x: {"id": id, "labels": [label], "region": {"x": x, "y": 1, "w": 5, "h": 5}}
  send = lambda *boxes: alice.post('/api/v1/annotations/import', json={**project, "set": "labels/cars", "inputs": [{"input": x, "annotations": list(boxes)}]}).get_json()
  shown = lambda: {a['region']['x']: a for a in alice.get(f'/api/v1/inputs/{x}/annotations?project=optics/denoise').get_json()['annotations']}
  assert send(box(2, 'car', 1), box(3, 'van', 20), box(4, 'bus', 40))['added'] == 3
  before = shown()
  assert alice.patch(f"/api/v1/annotations/{before[20]['id']}", json={**project, "version": 1, "labels": ["truck"]}).status_code == 200
  answer = send(box(3, 'car', 1), box(4, 'van', 20), box(5, 'bus', 40))
  assert [answer[k] for k in ('added', 'updated', 'deleted', 'unchanged', 'kept')] == [0, 0, 0, 2, 1]
  assert [(a['id'], a['annotation']) for a in answer['kept_annotations']] == [('3', before[20]['public_id'])]
  after = shown()
  assert {at: (a['public_id'], a['labels'], a['external_id']) for at, a in after.items()} == {
    1: (before[1]['public_id'], ['car'], '3'), 20: (before[20]['public_id'], ['truck'], '4'), 40: (before[40]['public_id'], ['bus'], '5')}
  # the file follows: hers is what it says
  assert send(box(3, 'car', 1), box(4, 'truck', 20), box(5, 'bus', 40))['kept'] == 0


def test_a_renamed_set(world):
  """Batches and imports that name it as before still use it, and nobody takes its name"""
  alice, bob, x, project = world['alice'], world['bob'], world['x.png'], {"project": "optics/denoise"}
  send = lambda client, project, name, label: client.post('/api/v1/annotations/import', json={"project": project, "set": name, "inputs": [{"input": x, "annotations": [{"region": REGION, "labels": [label]}]}]})
  made = send(alice, 'optics/denoise', 'labels/cars', 'car').get_json()['set']
  assert alice.patch(f"/api/v1/annotation-sets/{made['id']}", json={**project, "name": "labels/vehicles"}).get_json()['name'] == 'labels/vehicles'
  find = lambda *sets: (lambda a: ([s['name'] for s in a['sets']], a['missing']))(alice.post('/api/v1/annotations/find', json={**project, "sets": list(sets)}).get_json())
  assert find('labels/cars') == find('labels/vehicles') == find(made['public_id']) == (['labels/vehicles'], [])
  answer = alice.post('/api/v1/annotations/find', json={**project, "sets": ['labels/cars', 'labels/vehicles']}).get_json()
  assert answer['renamed'] == {'labels/cars': 'labels/vehicles'} and answer['at'].endswith('Z')
  assert send(alice, 'optics/denoise', 'labels/cars', 'car').get_json()['unchanged'] == 1
  assert send(alice, 'optics/denoise', made['public_id'], 'car').get_json()['unchanged'] == 1
  refused = send(bob, 'mobile/night', 'labels/cars', 'other')
  assert (refused.status_code, refused.get_json()['reason']) == (403, 'not_allowed')
  assert bob.post('/api/v1/annotation-sets', json={"project": "mobile/night", "name": "labels/cars"}).status_code == 409
  # she gives it to another set
  assert alice.post('/api/v1/annotation-sets', json={**project, "name": "labels/cars"}).status_code == 201
  assert find('labels/cars') == ([], [])


def test_names_in_other_capitals(world):
  """Labels/Cars next to labels/cars: people would take one for the other"""
  alice, x, project = world['alice'], world['x.png'], {"project": "optics/denoise"}
  made = alice.post('/api/v1/annotation-sets', json={**project, "name": "labels/cars"}).get_json()
  other = alice.post('/api/v1/annotation-sets', json={**project, "name": "labels/vans"}).get_json()
  imported = lambda: alice.post('/api/v1/annotations/import', json={**project, "set": "Labels/Cars", "inputs": [{"input": x, "annotations": [{"region": REGION}]}]})
  for refused in (alice.post('/api/v1/annotation-sets', json={**project, "name": "Labels/Cars"}), alice.patch(f"/api/v1/annotation-sets/{other['id']}", json={**project, "name": "Labels/Cars"}), imported()):
    assert (refused.status_code, refused.get_json()['reason'], refused.get_json()['set']['id']) == (409, 'name_taken', made['id'])
    assert 'already a set named labels/cars' in refused.get_json()['error']
  # the set itself changes its capitals
  assert alice.patch(f"/api/v1/annotation-sets/{made['id']}", json={**project, "name": "Labels/Cars"}).get_json()['name'] == 'Labels/Cars'
  assert imported().status_code == 200


def test_annotations_as_they_were(world):
  """`labels/cars@<time>`, through the API: after an import that changes and deletes, a new name, and the set archived"""
  alice, bob, x, y, project = world['alice'], world['bob'], world['x.png'], world['y.png'], {"project": "optics/denoise"}
  box = lambda id, label: {"id": id, "region": {**REGION, "x": id}, "labels": [label]}
  def send(*inputs):
    answer = alice.post('/api/v1/annotations/import', json={**project, "set": "labels/cars", "inputs": [{"input": input_id, "annotations": boxes} for input_id, boxes in inputs]})
    assert answer.status_code == 200, answer.get_json()
    return answer.get_json()['set']
  def find(client, *sets, **body):
    return client.post('/api/v1/annotations/find', json={**project, "sets": list(sets), **body}).get_json()
  said = lambda answer: sorted((a['region']['x'], a['labels'][0], a['version']) for a in answer['annotations'])
  made = send((x, [box(1, 'car'), box(2, 'bus')]), (y, [box(3, 'van')]))
  then = find(alice, 'labels/cars')['at']
  before = said(find(alice, 'labels/cars'))
  send((x, [box(1, 'truck')]), (y, []))
  assert alice.patch(f"/api/v1/annotation-sets/{made['id']}", json={**project, "name": "labels/vehicles", "archived": True}).status_code == 200
  assert said(find(alice, 'labels/vehicles')) == [(1, 'truck', 2)]
  for name in ('labels/cars', 'labels/vehicles', made['public_id'], 'labels/*'):
    answer = find(alice, f'{name}@{then}')
    assert (said(answer), answer['missing']) == (before, []), name
  assert said(find(alice, f'labels/cars@{then}', labels=['bus'])) == [(2, 'bus', 1)]
  # on an input where all were deleted since
  assert said(find(alice, f'labels/cars@{then}', inputs=[{"database": "/data", "path": "y.png"}])) == [(3, 'van', 1)]
  # page by page
  pages, after = [], None
  while True:
    page = find(alice, f'labels/cars@{then}', limit=1, **({"after": after} if after else {}))
    pages, after = [*pages, *said(page)], page['next']
    if after is None:
      break
  assert sorted(pages) == before
  # from a project that has none of its inputs, it's like a set that doesn't exist
  assert 'labels/cars' not in str(bob.post('/api/v1/annotations/find', json={"project": "mobile/night", "sets": [f'labels/*@{then}']}).get_json()['sets'])


def test_sets_of_private_projects(world):
  """Bob doesn't learn of a set that everyone sees, but by its annotations on inputs he sees"""
  alice, bob, y = world['alice'], world['bob'], world['y.png']
  made = alice.post('/api/v1/annotations/import', json={"project": "optics/denoise", "set": "secret/name", "inputs": [{"input": y, "annotations": [{"region": REGION, "labels": ["secret"]}]}]}).get_json()['set']
  for url in (f"/api/v1/annotation-sets/{made['id']}", f"/api/v1/annotation-sets/{made['public_id']}/labels"):
    assert alice.get(f'{url}?project=optics/denoise').status_code == 200
    assert bob.get(f'{url}?project=mobile/night').status_code == 404
  for refused in (bob.post('/api/v1/annotation-sets', json={"project": "mobile/night", "name": "secret/name"}),
                  bob.post('/api/v1/annotations/import', json={"project": "mobile/night", "set": "secret/name", "inputs": []})):
    assert (refused.status_code, refused.get_json()['reason'], 'lice' in refused.get_data(as_text=True)) == (409, 'name_taken', False)


def test_two_imports_at_once(world):
  """In a set, one after the other: the second finds what the first made"""
  from concurrent.futures import ThreadPoolExecutor
  alice, x = world['alice'], world['x.png']
  body = {"project": "optics/denoise", "set": "labels/cars", "inputs": [{"input": x, "annotations": [{"id": n, "region": {"x": n, "y": 1, "w": 5, "h": 5}} for n in range(50)]}]}
  assert alice.post('/api/v1/annotations/import', json={**body, "inputs": []}).status_code == 200
  with ThreadPoolExecutor(4) as pool:
    answers = [response.get_json() for response in pool.map(lambda _: alice.post('/api/v1/annotations/import', json=body), range(4))]
  assert sorted((a['added'], a['unchanged']) for a in answers) == [(0, 50), (0, 50), (0, 50), (50, 0)], answers


def test_names_where_namespaces_dont_share(world, monkeypatch):
  """inputs.shared_by: namespace: another organization's names neither collide nor show"""
  monkeypatch.setenv('QABOARD_INPUTS_SHARED_BY', 'namespace')
  from backend import settings
  settings.invalidate_cache()
  alice, bob = world['alice'], world['bob']
  make = lambda client, project: client.post('/api/v1/annotation-sets', json={"project": project, "name": "labels/cars"})
  hers, his = make(alice, 'optics/denoise'), make(bob, 'mobile/night')
  assert (hers.status_code, his.status_code) == (201, 201)
  assert bob.get(f"/api/v1/annotation-sets/{hers.get_json()['id']}?project=mobile/night").status_code == 404


def test_find_the_annotations_of_files(world):
  """
  POST /annotations/find, through the API and the database. Private projects: what bob finds is what he sees on each input, and a file his
  project never ran on says nothing to a viewer
  """
  alice, bob, x, y = world['alice'], world['bob'], world['x.png'], world['y.png']
  for input_id, key in ((y, 'dark'), (x, 'flat'), (x, 'dark')):
    assert alice.post(f'/api/v1/inputs/{input_id}/annotations', json={"project": "optics/denoise", "region": REGION, "labels": [key]}).status_code == 201

  def found(client, project, **body):
    answer = client.post('/api/v1/annotations/find', json={"project": project, **body})
    assert answer.status_code == 200, answer.get_json()
    data = answer.get_json()
    paths = {i['id']: i['path'] for i in data['inputs']}
    return [(paths[f['input_id']], f['labels'][0]) for f in data['annotations']], data['missing'], data['next']
  mine = [('x.png', 'flat'), ('x.png', 'dark'), ('y.png', 'dark')]
  assert found(alice, 'optics/denoise') == (mine, [], None)
  first, _, after = found(alice, 'optics/denoise', limit=2)
  assert (first, found(alice, 'optics/denoise', limit=2, after=after)) == (mine[:2], (mine[2:], [], None))
  assert found(alice, 'optics/denoise', sets=['alice/*', 'nope'], labels=['dark']) == (mine[1:], ['nope'], None)
  assert found(bob, 'mobile/night') == (mine[:2], [], None)
  # y.png isn't his project's, however it's named; x.png is
  files = [{"database": "/", "path": "data/y.png"}, {"database": "/data", "path": "y.png"}, {"database": "/", "path": "data/x.png"}]
  assert found(bob, 'mobile/night', inputs=files) == (mine[:2], [], None)
  assert found(alice, 'optics/denoise', inputs=files[:1]) == (mine[2:], [], None)
  # nor where it is, from the id of one of its annotations
  hidden = alice.get(f'/api/v1/inputs/{y}/annotations?project=optics/denoise').get_json()['annotations'][0]['public_id']
  assert bob.post('/api/v1/annotations/find', json={"project": "mobile/night", "after": hidden}).get_json()['reason'] == 'invalid_after'
  assert bob.post('/api/v1/annotations/find', json={"project": "optics/denoise"}).status_code in (403, 404)

  # her set for her project only: not even its name
  set_id = alice.get('/api/v1/annotation-sets?project=optics/denoise').get_json()['sets'][0]['id']
  assert alice.patch(f'/api/v1/annotation-sets/{set_id}', json={"visibility": "project", "project": "optics/denoise"}).status_code == 200
  assert found(bob, 'mobile/night', sets=['alice/annotations'], inputs=files) == ([], ['alice/annotations'], None)


def test_the_tokens_of_batches_read_annotations(world, make_client):
  """What runs compare their results with: qaboard.annotations.find() in a batch QA-Board started. They don't write any"""
  import datetime
  from backend import tokens
  from backend.database import db_session
  from backend.models import RoleGrant, User
  alice, x, y = world['alice'], world['x.png'], world['y.png']
  assert alice.post(f'/api/v1/inputs/{y}/annotations', json={"project": "optics/denoise", "region": REGION, "labels": ["dark"]}).status_code == 201
  bob = User.query.filter_by(user_name='bob').one()
  RoleGrant.query.filter_by(subject_type='user', subject_id=bob.id).update({"role": "developer"})
  _, secret = tokens.mint(bob, name="Batch", scopes=['read', 'ingest'], kind='batch', projects=['mobile/night'],
                          expires_at=tokens.utcnow() + datetime.timedelta(days=1), data={"project": "mobile/night"})
  db_session.commit()
  client, headers = make_client(), {"Authorization": f"Bearer {secret}"}
  assert client.get('/api/v1/annotation-sets?project=mobile/night', headers=headers).status_code == 200
  assert client.get(f'/api/v1/inputs/{x}/annotations?project=mobile/night', headers=headers).status_code == 200
  # the first run on a file: its annotations are there before the project has a result on it, as the batch will send one
  answer = client.post('/api/v1/annotations/find', headers=headers, json={"project": "mobile/night", "inputs": [{"database": "/data", "path": "y.png"}]})
  assert answer.status_code == 200 and [f['labels'][0] for f in answer.get_json()['annotations']] == ['dark']
  assert client.post('/api/v1/annotations/find', headers=headers, json={"project": "optics/denoise"}).status_code == 403
  assert client.post(f'/api/v1/inputs/{x}/annotations', headers=headers, json={"project": "mobile/night", "region": REGION}).get_json()['reason'] == 'batch_token_limited'
