"""
The API of facts about inputs, in sets (api/input_facts.py), the Inputs page's filters by facts (api/inputs.py) and
the rules (backend/inputs/facts.py), with the SQL mocked (backend/inputs/fact_catalog.py, backend/inputs/catalog.py):
permissions, validation, the answers. The SQL is tested in test_fact_catalog.py. Annotations of other apps
(api/annotations.py) are tested in test_annotations.py. See tests/TESTING.md.
"""
import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from .test_collections_api import Permissions, call

DATE = datetime.datetime(2026, 11, 26, 10, 30)
REGION = {'type': 'bbox', 'x': 10, 'y': 20, 'w': 30, 'h': 40, 'image_width': 640, 'image_height': 480}


def set_row(**kwargs):
  return {
    'id': 7, 'project_id': 'a', 'name': 'isp/cars', 'kind': 'project', 'shared': True, 'description': '',
    'created_at': DATE, 'updated_at': DATE, 'archived_at': None,
    'created_by_id': 1, 'created_by_user_name': 'alice', 'created_by_full_name': 'Alice A', **kwargs,
  }


def personal(**kwargs):
  return set_row(kind='personal', shared=False, **kwargs)


def fact_row(**kwargs):
  return {
    'id': 40, 'set_id': 7, 'input_id': 5, 'region': dict(REGION), 'key': 'car', 'value': None,
    'method': 'manual', 'output_id': None, 'created_at': DATE, 'updated_at': DATE, 'deleted_at': None, 'version': 3,
    'created_by_id': 1, 'created_by_user_name': 'alice', 'created_by_full_name': 'Alice A',
    'updated_by_id': 2, 'updated_by_user_name': 'bob', 'updated_by_full_name': 'Bob B', **kwargs,
  }


@pytest.fixture
def apis(monkeypatch):
  from backend.inputs import catalog, fact_catalog
  from backend.api import inputs, collections, input_facts
  permissions = Permissions()
  # bob reads a and its subprojects, develops in a
  permissions.grant('a', 'project.read', 'collections.write')
  permissions.grant('a/b', 'project.read')
  user = {'is_authenticated': True, 'user_id': 2, 'user_name': 'bob'}
  modules = (inputs, collections, input_facts)
  for module in modules:
    monkeypatch.setattr(module, 'require_project_access', permissions.require)
    monkeypatch.setattr(module, 'can', permissions.can)
    monkeypatch.setattr(module, 'get_current_user', lambda to_jsonify=True: user, raising=False)
  db_session = MagicMock()
  audited = []
  for module in modules:
    monkeypatch.setattr(module, 'db_session', db_session)
    monkeypatch.setattr(module, 'audit', lambda *args, **kwargs: audited.append((args, kwargs)))
  actor = SimpleNamespace(value=None)
  monkeypatch.setattr(input_facts, 'current_actor', lambda: actor.value)
  # like the real one: what the caller can't see answers like what doesn't exist
  for module in (collections, input_facts):
    monkeypatch.setattr(module, 'hidden_refusal', lambda project_id, not_found: None if permissions.can('project.read', project_id) else not_found)
  fake = SimpleNamespace()
  for name in ('scope_projects', 'inputs_outside', 'in_collections_of', 'input_by_id', 'group_ids_of', 'groups_of', 'project_exists',
               'list_inputs', 'list_input_ids', 'input_in_scope', 'image_size_of', 'record_image_size', 'facts_changed'):
    mock = MagicMock(name=name)
    monkeypatch.setattr(catalog, name, mock)
    setattr(fake, name, mock)
  facts = SimpleNamespace()
  for name in ('sets_of', 'set_by_id', 'set_name_taken', 'create_set', 'update_set', 'facts_of_input', 'counts_on_input',
               'fact_counts', 'count_live', 'fact_by_id', 'create_fact', 'change_fact', 'history', 'labels_of_set'):
    mock = MagicMock(name=name)
    monkeypatch.setattr(fact_catalog, name, mock)
    setattr(facts, name, mock)
  fake.scope_projects.side_effect = lambda project: [project, f"{project}/b", f"{project}/secret"]
  fake.inputs_outside.return_value = []
  # an input is seen from a project when no run of it used it... as inputs_outside says (api/inputs.py input_seen_from)
  fake.input_in_scope.side_effect = lambda input_id, scope: None if fake.inputs_outside([input_id], scope) else {'id': input_id, 'database': '/d', 'path': 'x.png', 'data': {}}
  fake.image_size_of.return_value = (None, None)
  fake.in_collections_of.return_value = False
  fake.input_by_id.return_value = {'id': 5, 'database': '/d', 'path': 'x.png', 'data': {}}
  fake.group_ids_of.return_value = []
  fake.groups_of.return_value = []
  fake.project_exists.return_value = True
  facts.sets_of.return_value = [set_row()]
  facts.set_by_id.return_value = set_row()
  facts.set_name_taken.return_value = None
  facts.fact_by_id.return_value = fact_row()
  facts.fact_counts.return_value = {}
  facts.counts_on_input.return_value = {}
  facts.count_live.return_value = 0
  probed = []
  monkeypatch.setattr(input_facts, 'probe_image_size', lambda row: probed.append(row['id']) or None)
  yield SimpleNamespace(api=input_facts, inputs=inputs, sql=fake, facts=facts, permissions=permissions, user=user,
                        db=db_session, audited=audited, actor=actor, probed=probed)


def actions(apis):
  return [args[0] for args, _ in apis.audited]


# ==========================================
# Rules
# ==========================================

def test_set_names():
  from backend.inputs.facts import normalize_set_name, FactError
  assert normalize_set_name(' review / flare ') == 'review/flare'
  for name in ('a:b', '', ' / ', None, 3, 'x' * 201):
    with pytest.raises(FactError) as e:
      normalize_set_name(name)
    assert e.value.status == 400, name


def test_regions():
  from backend.inputs.facts import clean_region, with_input_size, FactError
  assert clean_region({'x': 0, 'y': 1, 'w': 2, 'h': 3.0}) == {'type': 'bbox', 'x': 0, 'y': 1, 'w': 2, 'h': 3}
  assert clean_region({'x': 0, 'y': 0, 'w': 640, 'h': 480, 'image_width': 640, 'image_height': 480})['image_width'] == 640
  for region in ({'x': 0, 'y': 0, 'w': 0, 'h': 1}, {'x': -1, 'y': 0, 'w': 1, 'h': 1}, {'x': 0.5, 'y': 0, 'w': 1, 'h': 1},
                 {'x': True, 'y': 0, 'w': 1, 'h': 1}, {'x': '1', 'y': 0, 'w': 1, 'h': 1}, {'y': 0, 'w': 1, 'h': 1},
                 {'x': 1, 'y': 0, 'w': 640, 'h': 1, 'image_width': 640, 'image_height': 480},
                 {'x': 0, 'y': 0, 'w': 1, 'h': 1, 'image_width': 640}, {'x': 0, 'y': 0, 'w': 1, 'h': 1, 'image_width': 0, 'image_height': 1},
                 {'x': 0, 'y': 0, 'w': 10**7, 'h': 1}, {'x': 0, 'y': 0, 'w': 1, 'h': 1, 'color': 'red'}, [0, 0, 1, 1], None):
    with pytest.raises(FactError):
      clean_region(region)
  # edits: what's sent over the current region, inside the image it was drawn on, whose size stays
  current = dict(REGION)
  assert clean_region({'x': 600}, current) == {**REGION, 'x': 600}
  with pytest.raises(FactError, match='out of the image'):
    clean_region({'x': 611}, current)
  assert clean_region({'w': 5, 'image_width': 10, 'image_height': 10}, current) == {**REGION, 'w': 5}
  assert clean_region({'x': 10**6 - 10}, {'x': 0, 'y': 0, 'w': 1, 'h': 1}) == {'type': 'bbox', 'x': 10**6 - 10, 'y': 0, 'w': 1, 'h': 1}
  # the input's size, as the server recorded it
  assert with_input_size({'x': 0, 'y': 0, 'w': 1, 'h': 1}, 640, 480) == {'x': 0, 'y': 0, 'w': 1, 'h': 1, 'image_width': 640, 'image_height': 480}
  assert with_input_size({'x': 0, 'y': 0, 'w': 1, 'h': 1}, None, None) == {'x': 0, 'y': 0, 'w': 1, 'h': 1}
  with pytest.raises(FactError) as e:
    with_input_size(dict(REGION), 1024, 768)
  assert e.value.reason == 'image_size_mismatch'
  with pytest.raises(FactError) as e:
    with_input_size({'x': 630, 'y': 0, 'w': 20, 'h': 1}, 640, 480)
  assert e.value.reason == 'invalid_region'


def test_regions_are_typed():
  """Every region says what it is, a box when clients don't say; the others are refused by name until we have them"""
  from backend.inputs.facts import clean_region, FactError
  from backend.inputs.collections import clean_region as clean_member_region, CollectionError
  box = {'x': 0, 'y': 1, 'w': 2, 'h': 3}
  for sent in (box, {**box, 'type': 'bbox'}):
    assert clean_region(sent) == clean_member_region(sent) == {'type': 'bbox', **box}
  assert clean_region({'x': 5}, {'type': 'bbox', **box}) == {'type': 'bbox', **box, 'x': 5}
  with pytest.raises(FactError) as e:
    clean_region({'type': 'interval', 'start': 1, 'end': 2.5})
  assert e.value.reason == 'unknown_region_type'
  for clean, error in ((clean_region, FactError), (clean_member_region, CollectionError)):
    for kind in ('polygon', ['bbox'], 1):
      with pytest.raises(error) as e:
        clean({**box, 'type': kind})
      assert e.value.reason == 'unknown_region_type'


def test_attributes():
  """What tools and scripts say besides labels and a note: kept as sent"""
  from backend.inputs.facts import clean_key_value, FactError
  attributes = {'occluded': True, 'score': 0.9, 'track': {'id': 7}, 'note': 'été'}
  assert clean_key_value('car', {'attributes': attributes, 'note': 'n'}) == ('car', {'note': 'n', 'attributes': attributes})
  assert clean_key_value('car', {'attributes': {}}) == clean_key_value('car', {'attributes': None}) == ('car', None)
  for bad in ([1], 'x', {'': 1}, {'a' * 101: 1}, {'a': float('nan')}, {'a': '\x00'}, {'a': '\ud800'},
              {f'a{i}': i for i in range(51)}, {'a': 'x' * 10_001}):
    with pytest.raises(FactError):
      clean_key_value('car', {'attributes': bad})


def test_labels_notes_methods():
  from backend.inputs.facts import clean_key_value, clean_method, labels_of, FactError
  # the main label in key, the others and a note in value
  assert clean_key_value(' car ', {'labels': ['car', '', 'red  car', '\x00x'], 'note': ' Zoé '}) == ('car', {'labels': ['red car', 'x'], 'note': 'Zoé'})
  # a box without labels: key ''; value null without labels nor note
  assert clean_key_value(None, None) == ('', None) and clean_key_value('', {'labels': [], 'note': ''}) == ('', None)
  # labels without a key: the first becomes it
  assert clean_key_value('', {'labels': ['bus', 'red']}) == ('bus', {'labels': ['red']})
  assert clean_key_value('', {'note': 'n'}) == ('', {'note': 'n'})
  assert labels_of({'key': 'car', 'value': {'labels': ['red']}}) == ['car', 'red'] and labels_of({'key': '', 'value': None}) == []
  key, value = clean_key_value('l0', {'labels': [f"l{i}" for i in range(50)]})
  assert key == 'l0' and len(value['labels']) == 49
  for key, value in (('car', 'red'), ('car', {'labels': 'red'}), (3, None), ('car', {'labels': [1]}), ('x' * 101, None),
                     ('l', {'labels': [f"l{i}" for i in range(51)]}), ('car', {'fields': {}}), ('car', {'note': 3}), ('car', [1])):
    with pytest.raises(FactError):
      clean_key_value(key, value)
  with pytest.raises(FactError) as e:
    clean_key_value('car', {'note': 'x' * 10_001})
  assert e.value.status == 413
  assert [clean_method(m) for m in (None, 'manual', 'script', 'import', ' model: yolo-v8 ')] == ['manual', 'manual', 'script', 'import', 'model:yolo-v8']
  for method in ('model:', 'model:' + 'x' * 101, 'human', 3):
    with pytest.raises(FactError):
      clean_method(method)


def test_who_writes():
  """Collections' rules: personal sets are their creator's, shared ones the project's developers'"""
  from backend.inputs.facts import can_edit, is_visible_to
  shared, mine = set_row(), personal()
  assert can_edit(shared, 2, True) and not can_edit(shared, 2, False)
  # its creator without the developer role: no more than the others
  assert not can_edit(shared, 1, False)
  assert can_edit(mine, 1, False) and not can_edit(mine, 2, True)
  assert not can_edit(shared, None, True)
  assert is_visible_to(shared, None) and is_visible_to(mine, 1) and not is_visible_to(mine, 2)


# ==========================================
# Sets
# ==========================================

def test_list_sets(apis, dummy_app):
  apis.facts.sets_of.return_value = [set_row(public_id='aaaaaaaaaaaaaaaa'), set_row(id=8, project_id='a/b', name='mine', created_by_id=3)]
  data = call(dummy_app, apis.api.list_fact_sets, url='/api/v1/fact-sets?project=a/b').get_json()
  # without counts: they scanned every fact of every set for each list
  assert apis.facts.sets_of.call_args == ((['a/b', 'a'], 2), {'archived': False})
  first, second = data['sets']
  assert first == {
    'id': 7, 'public_id': 'aaaaaaaaaaaaaaaa', 'project': 'a', 'name': 'isp/cars', 'kind': 'project', 'shared': True, 'mine': False,
    'description': '', 'created_by': {'id': 1, 'public_id': None, 'user_name': 'alice', 'full_name': 'Alice A'},
    'created_at': '2026-11-26T10:30:00Z', 'updated_at': '2026-11-26T10:30:00Z', 'archived': False, 'archived_at': None,
    'can_edit': True, 'inherited': True,
  }
  # bob only reads a/b: he doesn't write in its shared sets
  assert (second['can_edit'], second['inherited'], 'count' in second) == (False, False, False)
  # personal sets only, there
  assert (data['can_create'], data['can_share']) == (True, False)
  assert call(dummy_app, apis.api.list_fact_sets, url='/api/v1/fact-sets?project=a').get_json()['can_share'] is True
  call(dummy_app, apis.api.list_fact_sets, url='/api/v1/fact-sets?project=a&archived=1')
  assert apis.facts.sets_of.call_args[1]['archived'] is True
  assert call(dummy_app, apis.api.list_fact_sets, url='/api/v1/fact-sets?project=other').status_code == 403
  assert call(dummy_app, apis.api.list_fact_sets, url='/api/v1/fact-sets').status_code == 400


def create_set(dummy_app, apis, body):
  return call(dummy_app, apis.api.create_fact_set, url='/api/v1/fact-sets', method='POST', json=body)


def test_create_sets(apis, dummy_app):
  apis.facts.create_set.return_value = 7
  # personal by default: anyone who reads the project
  apis.facts.set_by_id.return_value = personal(created_by_id=2)
  response = create_set(dummy_app, apis, {'project': 'a/b', 'name': ' review / flare ', 'description': 'Flares'})
  assert response.status_code == 201, response.get_json()
  assert apis.facts.create_set.call_args[0] == ('a/b', 'review/flare', 'Flares', False, 2)
  assert (response.get_json()['shared'], response.get_json()['kind'], response.get_json()['mine'], response.get_json()['can_edit']) == (False, 'personal', True, True)
  assert actions(apis) == ['fact_set.create'] and apis.audited[0][1]['project_id'] == 'a/b'
  apis.db.commit.assert_called_once()
  # shared with the project: collections.write
  assert create_set(dummy_app, apis, {'project': 'a/b', 'name': 'x', 'shared': True}).status_code == 403
  apis.facts.set_by_id.return_value = set_row()
  assert create_set(dummy_app, apis, {'project': 'a', 'name': 'x', 'shared': True}).status_code == 201
  assert apis.facts.create_set.call_args[0] == ('a', 'x', '', True, 2)
  assert create_set(dummy_app, apis, {'project': 'a', 'name': 'x', 'shared': 'yes'}).status_code == 400
  # teams are gone: a field it doesn't know is ignored
  assert create_set(dummy_app, apis, {'project': 'a', 'name': 'x', 'team': 5}).status_code == 201


def test_create_sets_checks(apis, dummy_app):
  # taken: by a set bob sees (its id), or someone's personal one
  apis.facts.set_name_taken.return_value = 7
  assert create_set(dummy_app, apis, {'project': 'a', 'name': 'isp/cars'}).get_json() == {'error': 'a already has a set named isp/cars.', 'reason': 'name_taken', 'id': 7, 'public_id': None}
  apis.facts.set_by_id.return_value = personal()
  assert 'id' not in create_set(dummy_app, apis, {'project': 'a', 'name': 'isp/cars'}).get_json()
  apis.facts.set_name_taken.return_value = None
  apis.sql.project_exists.return_value = False
  assert create_set(dummy_app, apis, {'project': 'a', 'name': 'x'}).status_code == 404
  # tokens need the act scope
  apis.actor.value = SimpleNamespace(token=object(), has_scope=lambda scope: scope == 'read')
  assert create_set(dummy_app, apis, {'project': 'a', 'name': 'x'}).get_json()['reason'] == 'missing_scope'
  apis.actor.value = None
  apis.user['is_authenticated'] = False
  assert create_set(dummy_app, apis, {'project': 'a', 'name': 'x'}).status_code == 401
  assert len(actions(apis)) == 0


def edit_set(dummy_app, apis, body, set_id=7):
  return call(dummy_app, apis.api.edit_fact_set, set_id, url=f'/api/v1/fact-sets/{set_id}', method='PATCH', json=body)


def test_edit_sets(apis, dummy_app):
  # a shared set of a: bob develops there
  response = edit_set(dummy_app, apis, {'name': 'isp/vehicles', 'description': 'All', 'archived': True})
  assert response.status_code == 200, response.get_json()
  assert apis.facts.update_set.call_args[0] == (7, {'name': 'isp/vehicles', 'description': 'All', 'archived': True})
  (action, *_), kwargs = apis.audited[-1]
  assert action == 'fact_set.update' and kwargs['changes']['name'] == {'from': 'isp/cars', 'to': 'isp/vehicles'}
  assert edit_set(dummy_app, apis, {'archived': 'yes'}).status_code == 400
  apis.facts.set_name_taken.return_value = 8
  assert edit_set(dummy_app, apis, {'name': 'taken'}).status_code == 409
  apis.facts.set_name_taken.return_value = None
  # alice's: only she shares it or makes it personal
  assert edit_set(dummy_app, apis, {'shared': False}).get_json()['reason'] == 'not_the_owner'
  # a/b's: bob only reads it
  apis.facts.set_by_id.return_value = set_row(project_id='a/b')
  assert edit_set(dummy_app, apis, {'description': 'x'}).get_json()['reason'] == 'not_allowed'


def test_personal_sets_are_their_creators(apis, dummy_app):
  apis.facts.set_by_id.return_value = personal()
  apis.permissions.grant('a', 'project.access')
  # as if they didn't exist, even for owners
  assert edit_set(dummy_app, apis, {'description': 'x'}).status_code == 404
  assert call(dummy_app, apis.api.fact_set_labels, 7, url='/api/v1/fact-sets/7/labels').status_code == 404
  # bob's: he shares it, which needs collections.write on its project
  apis.facts.set_by_id.return_value = personal(created_by_id=2)
  response = edit_set(dummy_app, apis, {'shared': True})
  assert response.status_code == 200
  assert apis.facts.update_set.call_args[0] == (7, {'shared': True})
  assert apis.audited[-1][1]['changes'] == {'shared': {'from': False, 'to': True}}
  apis.sql.facts_changed.assert_called_with('a')
  apis.facts.set_by_id.return_value = personal(created_by_id=2, project_id='a/b')
  assert edit_set(dummy_app, apis, {'shared': True}).status_code == 403
  # and makes it personal again
  apis.facts.set_by_id.return_value = set_row(created_by_id=2)
  assert edit_set(dummy_app, apis, {'shared': False}).status_code == 200
  assert apis.facts.update_set.call_args[0] == (7, {'shared': False})


def test_labels(apis, dummy_app):
  apis.facts.labels_of_set.return_value = [{'label': 'car', 'count': 3}]
  data = call(dummy_app, apis.api.fact_set_labels, 7, url='/api/v1/fact-sets/7/labels?q=%20ca%20&limit=500').get_json()
  assert data == {'labels': [{'label': 'car', 'count': 3}]}
  assert apis.facts.labels_of_set.call_args[0] == (7, 'ca', 200)
  # from a project bob doesn't see: like a set that doesn't exist (its name isn't said)
  assert call(dummy_app, apis.api.fact_set_labels, 7, url='/api/v1/fact-sets/7/labels?project=ab').status_code == 404
  apis.permissions.grant('ab', 'project.read')
  assert call(dummy_app, apis.api.fact_set_labels, 7, url='/api/v1/fact-sets/7/labels?project=ab').status_code == 404
  assert call(dummy_app, apis.api.fact_set_labels, 7, url='/api/v1/fact-sets/7/labels?project=a/b').status_code == 200


# ==========================================
# Facts
# ==========================================

def test_an_inputs_facts(apis, dummy_app):
  apis.facts.sets_of.return_value = [set_row(), set_row(id=8, name='old', archived_at=DATE), set_row(id=9, name='older', archived_at=DATE),
                                     set_row(id=10, name='b-only', project_id='a/b')]
  apis.facts.counts_on_input.return_value = {7: 1, 8: 1}
  apis.facts.facts_of_input.return_value = [fact_row(), fact_row(id=41, set_id=8)]
  data = call(dummy_app, apis.api.input_facts, 5, url='/api/v1/inputs/5/facts?project=a/b').get_json()
  assert apis.facts.sets_of.call_args == ((['a/b', 'a'], 2), {'archived': True})
  # archived sets only with facts on it
  assert [(s['id'], s['count'], s['can_edit']) for s in data['sets']] == [(7, 1, True), (8, 1, True), (10, 0, False)]
  assert apis.facts.facts_of_input.call_args[0] == (5, [7, 8, 10])
  assert data['facts'][0] == {
    'id': 40, 'public_id': None, 'set_id': 7, 'set_public_id': None, 'input_id': 5, 'input_public_id': None, 'region': REGION,
    'key': 'car', 'value': None, 'method': 'manual', 'output_id': None, 'output_public_id': None,
    'created_by': {'id': 1, 'public_id': None, 'user_name': 'alice', 'full_name': 'Alice A'}, 'created_at': '2026-11-26T10:30:00Z',
    'updated_by': {'id': 2, 'public_id': None, 'user_name': 'bob', 'full_name': 'Bob B'}, 'updated_at': '2026-11-26T10:30:00Z',
    'deleted_at': None, 'version': 3, 'can_edit': True,
  }
  # by their public ids, when they have one
  apis.facts.facts_of_input.return_value = [fact_row(public_id='bbbbbbbbbbbbbbbb', set_public_id='aaaaaaaaaaaaaaaa', input_public_id='cccccccccccccccc')]
  data = call(dummy_app, apis.api.input_facts, 5, url='/api/v1/inputs/5/facts?project=a/b').get_json()
  assert [(f['public_id'], f['set_public_id'], f['input_public_id']) for f in data['facts']] == [('bbbbbbbbbbbbbbbb', 'aaaaaaaaaaaaaaaa', 'cccccccccccccccc')]
  # what servers that hide integer ids answer: every id is the public one, the sets' too
  from backend.integer_ids import scrub
  hidden = scrub({**data, 'sets': [{'id': 7, 'public_id': 'aaaaaaaaaaaaaaaa'}]})
  assert (hidden['facts'][0]['set_id'], hidden['sets'][0]['id'], hidden['facts'][0]['input_id']) == ('aaaaaaaaaaaaaaaa', 'aaaaaaaaaaaaaaaa', 'cccccccccccccccc')
  # the input's size, when the server knows it
  assert (data['image_width'], data['image_height']) == (None, None)
  apis.sql.image_size_of.return_value = (4000, 3000)
  data = call(dummy_app, apis.api.input_facts, 5, url='/api/v1/inputs/5/facts?project=a/b').get_json()
  assert (data['image_width'], data['image_height']) == (4000, 3000)
  # some sets
  call(dummy_app, apis.api.input_facts, 5, url='/api/v1/inputs/5/facts?project=a&sets=8,99')
  assert apis.facts.facts_of_input.call_args[0] == (5, [8])
  assert call(dummy_app, apis.api.input_facts, 5, url='/api/v1/inputs/5/facts?project=a&sets=x').status_code == 400


def test_the_inputs_size_is_read_only_with_sets(apis, dummy_app):
  """Without a set, nothing to show nor draw in: the viewers' requests don't read the input's file (NFS, site formats)"""
  apis.facts.sets_of.return_value = []
  data = call(dummy_app, apis.api.input_facts, 5, url='/api/v1/inputs/5/facts?project=a').get_json()
  assert data == {'facts': [], 'sets': [], 'image_width': None, 'image_height': None}
  assert apis.probed == [] and not apis.facts.counts_on_input.called
  apis.facts.sets_of.return_value = [set_row()]
  call(dummy_app, apis.api.input_facts, 5, url='/api/v1/inputs/5/facts?project=a')
  assert apis.probed == [5]
  # known: not read
  apis.sql.image_size_of.return_value = (640, 480)
  call(dummy_app, apis.api.input_facts, 5, url='/api/v1/inputs/5/facts?project=a')
  assert apis.probed == [5]


def test_failed_probes_are_remembered(apis, dummy_app, tmp_path, monkeypatch):
  """A file whose header says no size (a format only a site decoder reads) isn't read again for it, until it changes"""
  from backend.api import inputs
  from backend import thumbnails
  (tmp_path / 'x.raw').write_bytes(b'raw')
  monkeypatch.setattr(inputs, 'readable_file', lambda url: (tmp_path / 'x.raw', None))
  monkeypatch.setattr(inputs, 'input_file', lambda database, path: f"{database}/{path}")
  monkeypatch.setattr(inputs, 'probes_failed', set())
  read = []
  monkeypatch.setattr(thumbnails, 'image_size', lambda path: read.append(path) or None)
  row = {'id': 5, 'database': '/d', 'path': 'x.raw'}
  assert inputs.probe_image_size(row) is None and inputs.probe_image_size(row) is None
  assert len(read) == 1
  import os
  os.utime(tmp_path / 'x.raw', ns=(1, 1))
  assert inputs.probe_image_size(row) is None and len(read) == 2


def test_facts_of_inputs_the_user_cant_see(apis, dummy_app):
  # no project bob reads used it, nor has it in a collection
  apis.sql.inputs_outside.return_value = [5]
  response = call(dummy_app, apis.api.input_facts, 5, url='/api/v1/inputs/5/facts?project=a')
  assert (response.status_code, response.get_json()['reason']) == (404, 'input_not_found')
  apis.facts.facts_of_input.assert_not_called()
  # a/secret isn't in bob's scope
  assert apis.sql.inputs_outside.call_args[0] == ([5], ['a', 'a/b'])
  apis.sql.in_collections_of.return_value = True
  assert call(dummy_app, apis.api.input_facts, 5, url='/api/v1/inputs/5/facts?project=a').status_code == 200
  assert apis.sql.in_collections_of.call_args[0] == (5, ['a'], 2)
  assert call(dummy_app, apis.api.input_facts, 5, url='/api/v1/inputs/5/facts?project=other').status_code == 403
  assert call(dummy_app, apis.api.input_facts, 5, url='/api/v1/inputs/5/facts').status_code == 400


def add(dummy_app, apis, body, input_id=5):
  return call(dummy_app, apis.api.create_fact, input_id, url=f'/api/v1/inputs/{input_id}/facts', method='POST', json=body)


def test_add_boxes(apis, dummy_app):
  apis.facts.create_fact.return_value = 40
  body = {'set': 7, 'region': REGION, 'key': ' car ', 'value': {'labels': ['car', 'red'], 'note': 'n'}, 'method': 'model:yolo'}
  response = add(dummy_app, apis, body)
  assert response.status_code == 201, response.get_json()
  assert apis.facts.create_fact.call_args[0] == (7, 5, {'region': REGION, 'key': 'car', 'value': {'labels': ['red'], 'note': 'n'}, 'method': 'model:yolo'}, 2)
  assert response.get_json()['id'] == 40 and response.get_json()['can_edit'] is True
  (action, kind, target, label), kwargs = apis.audited[-1]
  assert (action, kind, target, label, kwargs['project_id'], kwargs['meta']['input_id'], kwargs['meta']['labels']) == ('fact.create', 'fact', 40, 'isp/cars', 'a', 5, ['car', 'red'])
  apis.db.commit.assert_called_once()
  apis.sql.facts_changed.assert_called_once_with('a')
  # the input must be seen from the set's project
  assert apis.sql.inputs_outside.call_args[0] == ([5], ['a', 'a/b'])


def test_add_boxes_checks(apis, dummy_app):
  body = {'set': 7, 'region': {'x': 10, 'y': 20, 'w': 30, 'h': 40}}
  for bad in ({'region': {'x': 0, 'y': 0, 'w': 0, 'h': 1}}, {'region': None}, {'set': None}, {'set': True}, {'value': 'car'}, {'method': 'human'},
              {'region': {'x': 700, 'y': 0, 'w': 1, 'h': 1, 'image_width': 640, 'image_height': 480}}, {'value': {'note': 'a\x00', 'fields': {}}}):
    assert add(dummy_app, apis, {**body, **bad}).status_code == 400, bad
  assert add(dummy_app, apis, {**body, 'value': {'note': 'x' * 10_001}}).status_code == 413
  apis.facts.count_live.return_value = 10_000
  assert add(dummy_app, apis, body).get_json()['reason'] == 'too_many_facts'
  apis.facts.count_live.return_value = 0
  apis.sql.inputs_outside.return_value = [5]
  assert add(dummy_app, apis, body).status_code == 404
  apis.sql.inputs_outside.return_value = []
  apis.facts.set_by_id.return_value = set_row(archived_at=DATE)
  assert add(dummy_app, apis, body).get_json()['reason'] == 'archived_set'
  # a shared set of a project bob only reads
  apis.facts.set_by_id.return_value = set_row(project_id='a/b')
  assert add(dummy_app, apis, body).get_json()['reason'] == 'not_allowed'
  # his personal set there: his
  apis.facts.set_by_id.return_value = personal(project_id='a/b', created_by_id=2)
  apis.facts.create_fact.return_value = 40
  assert add(dummy_app, apis, body).status_code == 201
  apis.facts.set_by_id.return_value = None
  assert add(dummy_app, apis, body).status_code == 404
  assert actions(apis) == ['fact.create']


def edit(dummy_app, apis, body, fact_id=40):
  return call(dummy_app, apis.api.edit_fact, fact_id, url=f'/api/v1/facts/{fact_id}', method='PATCH', json=body)


def test_edit_boxes(apis, dummy_app):
  response = edit(dummy_app, apis, {'version': 3, 'region': {'x': 12, 'y': 20}, 'value': {'labels': ['red']}})
  assert response.status_code == 200, response.get_json()
  current, action, values, user_id = apis.facts.change_fact.call_args[0]
  # only what changed
  assert (current['id'], action, values, user_id) == (40, 'update', {'region': {**REGION, 'x': 12}, 'value': {'labels': ['red']}}, 2)
  assert apis.facts.fact_by_id.call_args_list[0][1] == {'for_update': True}
  (name, *_), kwargs = apis.audited[-1]
  assert name == 'fact.update' and set(kwargs['changes']) == {'region', 'value'}
  apis.sql.facts_changed.assert_called_once_with('a')
  # the key alone keeps the value; the old key isn't in the labels
  apis.facts.fact_by_id.return_value = fact_row(value={'labels': ['red'], 'note': 'n'})
  assert edit(dummy_app, apis, {'version': 3, 'key': 'bus'}).status_code == 200
  assert apis.facts.change_fact.call_args[0][2] == {'key': 'bus'}
  # nothing changed: no new version
  apis.facts.change_fact.reset_mock()
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 10}}).status_code == 200
  apis.facts.change_fact.assert_not_called()
  assert len(apis.audited) == 2


def test_moved_boxes_are_checked_against_the_inputs_size(apis, dummy_app):
  """Like when it was drawn: an edit that moves it out of the input's recorded size is refused"""
  apis.sql.image_size_of.return_value = (640, 480)
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 600}}).status_code == 200
  response = edit(dummy_app, apis, {'version': 3, 'region': {'x': 611}})
  assert (response.status_code, response.get_json()['reason']) == (400, 'invalid_region')
  # drawn without a size: it gets the input's, and stays inside it
  apis.facts.fact_by_id.return_value = fact_row(region={'x': 10, 'y': 20, 'w': 30, 'h': 40})
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}}).status_code == 200
  assert apis.facts.change_fact.call_args[0][2]['region'] == {'type': 'bbox', 'x': 12, 'y': 20, 'w': 30, 'h': 40, 'image_width': 640, 'image_height': 480}
  response = edit(dummy_app, apis, {'version': 3, 'region': {'x': 620}})
  assert (response.status_code, response.get_json()['reason']) == (400, 'invalid_region')
  # drawn on another size than the input's now
  apis.facts.fact_by_id.return_value = fact_row(region={**REGION, 'image_width': 1024, 'image_height': 768})
  response = edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}})
  assert (response.status_code, response.get_json()['reason']) == (400, 'image_size_mismatch')
  # facts about the whole input have no box to move
  apis.facts.fact_by_id.return_value = fact_row(region=None)
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}}).get_json()['reason'] == 'invalid_region'


def test_stale_and_deleted_boxes(apis, dummy_app):
  response = edit(dummy_app, apis, {'version': 2, 'region': {'x': 12}})
  assert (response.status_code, response.get_json()['reason'], response.get_json()['version']) == (409, 'stale_version', 3)
  assert response.get_json()['fact']['region']['x'] == 10
  assert edit(dummy_app, apis, {'region': {'x': 12}}).get_json()['reason'] == 'version_required'
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 700}}).status_code == 400
  apis.facts.fact_by_id.return_value = fact_row(deleted_at=DATE)
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}}).get_json()['reason'] == 'deleted'
  apis.facts.change_fact.assert_not_called()
  # someone else's personal set
  apis.facts.fact_by_id.return_value = fact_row()
  apis.facts.set_by_id.return_value = personal()
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}}).status_code == 404
  # the input isn't seen from the set's project anymore (its subproject is private)
  apis.facts.set_by_id.return_value = set_row()
  apis.sql.inputs_outside.return_value = [5]
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}}).status_code == 404


def test_delete_and_restore(apis, dummy_app):
  delete = lambda url: call(dummy_app, apis.api.delete_fact, 40, url=url, method='DELETE')
  assert delete('/api/v1/facts/40').get_json()['reason'] == 'version_required'
  assert delete('/api/v1/facts/40?version=2').get_json()['reason'] == 'stale_version'
  assert delete('/api/v1/facts/40?version=3').status_code == 200
  assert apis.facts.change_fact.call_args[0][1:] == ('delete', {}, 2)
  apis.facts.fact_by_id.return_value = fact_row(deleted_at=DATE, version=4)
  assert delete('/api/v1/facts/40?version=4').get_json()['reason'] == 'already_deleted'
  restore = lambda body: call(dummy_app, apis.api.restore_fact, 40, url='/api/v1/facts/40/restore', method='POST', json=body)
  assert restore({'version': 3}).get_json()['reason'] == 'stale_version'
  assert restore(None).status_code == 200
  assert apis.facts.change_fact.call_args[0][1:] == ('restore', {}, 2)
  assert actions(apis) == ['fact.delete', 'fact.restore']
  apis.facts.fact_by_id.return_value = fact_row()
  assert restore({}).get_json()['reason'] == 'not_deleted'
  # viewers don't
  apis.facts.set_by_id.return_value = set_row(project_id='a/b')
  assert delete('/api/v1/facts/40?version=3').status_code == 403


def test_history(apis, dummy_app):
  apis.facts.history.return_value = [
    {'version': 2, 'action': 'update', 'changed_at': DATE, 'before': {'key': 'car'}, 'after': {'key': 'bus'},
     'changed_by_id': 2, 'changed_by_user_name': 'bob', 'changed_by_full_name': 'Bob B'},
    {'version': 1, 'action': 'create', 'changed_at': DATE, 'before': None, 'after': {'key': 'car'},
     'changed_by_id': None, 'changed_by_user_name': None, 'changed_by_full_name': None},
  ]
  data = call(dummy_app, apis.api.fact_history, 40, url='/api/v1/facts/40/history').get_json()
  assert data['changes'] == [
    {'version': 2, 'action': 'update', 'changed_by': {'id': 2, 'public_id': None, 'user_name': 'bob', 'full_name': 'Bob B'}, 'changed_at': '2026-11-26T10:30:00Z', 'before': {'key': 'car'}, 'after': {'key': 'bus'}},
    {'version': 1, 'action': 'create', 'changed_by': None, 'changed_at': '2026-11-26T10:30:00Z', 'before': None, 'after': {'key': 'car'}},
  ]
  apis.facts.fact_by_id.return_value = None
  assert call(dummy_app, apis.api.fact_history, 40, url='/api/v1/facts/40/history').status_code == 404
  apis.facts.fact_by_id.return_value = fact_row()
  # a project bob doesn't read: as if it didn't exist
  apis.facts.set_by_id.return_value = set_row(project_id='other')
  assert call(dummy_app, apis.api.fact_history, 40, url='/api/v1/facts/40/history').status_code == 404


def test_a_set_of_the_parent_project_is_written_from_a_subproject(apis, dummy_app):
  """
  Carol develops in a/b and doesn't read a: her personal set of `a`... can't exist; but a set of a/b's parent is seen
  from a/b, and written from there by who has collections.write on its project (the web app sends `project`).
  """
  apis.permissions.allowed = {('a/b', 'project.read'), ('a', 'collections.write')}
  apis.facts.labels_of_set.return_value = []
  assert call(dummy_app, apis.api.fact_set_labels, 7, url='/api/v1/fact-sets/7/labels?project=a/b').status_code == 200
  assert call(dummy_app, apis.api.fact_set_labels, 7, url='/api/v1/fact-sets/7/labels').status_code == 404
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}, 'project': 'a/b'}).status_code == 200
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}}).status_code == 404
  assert call(dummy_app, apis.api.fact_history, 40, url='/api/v1/facts/40/history?project=a/b').status_code == 200
  response = call(dummy_app, apis.api.delete_fact, 40, url='/api/v1/facts/40?version=3&project=a/b', method='DELETE')
  assert response.status_code == 200
  apis.facts.fact_by_id.return_value = fact_row(deleted_at=DATE, version=4)
  response = call(dummy_app, apis.api.restore_fact, 40, url='/api/v1/facts/40/restore', method='POST', json={'project': 'a/b'})
  assert response.status_code == 200
  apis.facts.create_fact.return_value = 41
  response = add(dummy_app, apis, {'set': 7, 'region': {'x': 1, 'y': 2, 'w': 3, 'h': 4}, 'project': 'a/b'})
  assert response.status_code == 201
  # the input must be seen from the project looked from (its runs, its collections)
  assert apis.sql.inputs_outside.call_args[0][1] == ['a/b']
  # nor from a project under which the set isn't
  apis.permissions.allowed.add(('ab', 'project.read'))
  apis.facts.fact_by_id.return_value = fact_row()
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}, 'project': 'ab'}).status_code == 404


def test_boxes_are_in_the_inputs_pixels(apis, dummy_app):
  """Bug: boxes drawn on a raw's 1024 px preview were saved in the preview's pixels"""
  apis.facts.create_fact.return_value = 41
  apis.sql.image_size_of.return_value = (4000, 3000)
  box = {'x': 10, 'y': 20, 'w': 30, 'h': 40}
  # sent in a preview's pixels: refused
  response = add(dummy_app, apis, {'set': 7, 'region': {**box, 'image_width': 1024, 'image_height': 768}})
  assert (response.status_code, response.get_json()['reason']) == (400, 'image_size_mismatch')
  # sent without a size: the input's
  assert add(dummy_app, apis, {'set': 7, 'region': box}).status_code == 201
  region = apis.facts.create_fact.call_args[0][2]['region']
  assert (region['image_width'], region['image_height']) == (4000, 3000)
  # outside the input
  response = add(dummy_app, apis, {'set': 7, 'region': {**box, 'x': 3990}})
  assert (response.status_code, response.get_json()['reason']) == (400, 'invalid_region')
  assert add(dummy_app, apis, {'set': 7, 'region': {**box, 'image_width': 4000, 'image_height': 3000}}).status_code == 201


# ==========================================
# The Inputs page
# ==========================================

def test_inputs_filtered_and_counted_by_facts(apis, dummy_app):
  apis.facts.sets_of.return_value = [set_row(), set_row(id=8, name='a-first')]
  apis.sql.list_inputs.return_value = {
    "inputs": [{'id': 5, 'database': '/d', 'path': 'x.png', 'data': {}}, {'id': 6, 'database': '/d', 'path': 'y.png', 'data': {}}],
    "total": 2, "databases": [], "folders": [], "fact_sets": [{"id": 7, "count": 2}, {"id": 8, "count": 1}], "labels": [{"label": "car", "count": 2}],
  }
  apis.facts.fact_counts.return_value = {5: 3}
  data = call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&label=%20car%20&has_facts=1').get_json()
  filters = apis.sql.list_inputs.call_args[0][1]
  assert (filters.fact_sets, filters.fact_set, filters.label, filters.has_facts) == ([7, 8], None, 'car', True)
  assert apis.facts.sets_of.call_args[0] == (['a'], 2)
  assert [i['facts'] for i in data['inputs']] == [3, 0]
  assert apis.facts.fact_counts.call_args[0] == ([5, 6], [7, 8])
  # by name
  assert data['fact_sets'] == [{'id': 8, 'public_id': None, 'name': 'a-first', 'count': 1}, {'id': 7, 'public_id': None, 'name': 'isp/cars', 'count': 2}]
  assert data['labels'] == [{'label': 'car', 'count': 2}]

  # one set: its facts are counted
  call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&fact_set=8')
  assert apis.sql.list_inputs.call_args[0][1].fact_set == 8
  assert apis.facts.fact_counts.call_args[0] == ([5, 6], [8])
  # an archived one, seen from the project: counted too
  apis.facts.set_by_id.return_value = set_row(id=9, archived_at=DATE)
  call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&fact_set=9&fields=id')
  assert apis.sql.list_input_ids.call_args[0][1].fact_sets == [7, 8, 9]
  # not seen from the project
  apis.facts.set_by_id.return_value = set_row(id=9, project_id='a/b')
  response = call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&fact_set=9')
  assert (response.status_code, response.get_json()['reason']) == (404, 'fact_set_not_found')
  apis.facts.set_by_id.return_value = personal(id=9)
  assert call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&fact_set=9').status_code == 404
  assert call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&fact_set=x').status_code == 400


def test_runs_say_which_input_they_used():
  """
  The run viewers ask for the facts of a run's input by its public id (GET /inputs/<test_input_public_id>/facts):
  not its integer id, which servers hiding them would look up for each run (the history page has 25k)
  """
  import pathlib
  source = (pathlib.Path(__file__).resolve().parent.parent / 'backend' / 'models' / 'Output.py').read_text()
  serializer = source[source.index('def serialize_output('):source.index('def outputs_of_batches(')]
  assert "'test_input_public_id': columns.get('test_input_public_id')" in serializer and "'test_input_id'" not in serializer
  assert "columns['test_input_public_id'] = public_ids.get(columns['test_input_id'])" in source
