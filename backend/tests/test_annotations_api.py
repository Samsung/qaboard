"""
The API of annotations of inputs, in sets (api/input_annotations.py), the Inputs page's filters by annotations (api/inputs.py) and
the rules (backend/inputs/annotations.py), with the SQL mocked (backend/inputs/annotation_catalog.py, backend/inputs/catalog.py):
permissions, validation, the answers. The SQL is tested in test_annotation_catalog.py. Annotations of other apps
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
    'id': 7, 'project_id': 'a', 'scope': '', 'name': 'isp/cars', 'visibility': 'project', 'shared': True, 'editors': 'creator', 'description': '',
    'created_at': DATE, 'updated_at': DATE, 'archived_at': None,
    'created_by_id': 1, 'created_by_user_name': 'alice', 'created_by_full_name': 'Alice A', **kwargs,
  }


def everyones(**kwargs):
  return set_row(**{'visibility': 'everyone', 'project_id': None, **kwargs})


def personal(**kwargs):
  return set_row(**{'visibility': 'personal', 'shared': False, 'project_id': None, **kwargs})


def annotation_row(**kwargs):
  return {
    'id': 40, 'set_id': 7, 'input_id': 5, 'region': dict(REGION), 'labels': ['car'], 'description': '', 'color': None, 'attributes': None,
    'method': 'manual', 'output_id': None, 'created_at': DATE, 'updated_at': DATE, 'deleted_at': None, 'version': 3,
    'created_by_id': 1, 'created_by_user_name': 'alice', 'created_by_full_name': 'Alice A',
    'updated_by_id': 2, 'updated_by_user_name': 'bob', 'updated_by_full_name': 'Bob B', **kwargs,
  }


@pytest.fixture
def apis(monkeypatch):
  from backend.inputs import catalog, annotation_catalog
  from backend.api import inputs, collections, input_annotations
  permissions = Permissions()
  # bob reads a and its subprojects
  permissions.grant('a', 'project.read')
  permissions.grant('a/b', 'project.read')
  user = {'is_authenticated': True, 'user_id': 2, 'user_name': 'bob', 'is_admin': False}
  modules = (inputs, collections, input_annotations)
  for module in modules:
    monkeypatch.setattr(module, 'require_project_access', permissions.require)
    monkeypatch.setattr(module, 'can', permissions.can, raising=False)
    monkeypatch.setattr(module, 'get_current_user', lambda to_jsonify=True: user, raising=False)
  db_session = MagicMock()
  audited = []
  for module in modules:
    monkeypatch.setattr(module, 'db_session', db_session)
    monkeypatch.setattr(module, 'audit', lambda *args, **kwargs: audited.append((args, kwargs)))
  actor = SimpleNamespace(value=None)
  monkeypatch.setattr(input_annotations, 'current_actor', lambda: actor.value)
  # like the real one: what the caller can't see answers like what doesn't exist
  for module in (collections, input_annotations):
    monkeypatch.setattr(module, 'hidden_refusal', lambda project_id, not_found: None if permissions.can('project.read', project_id) else not_found)
  fake = SimpleNamespace()
  for name in ('scope_projects', 'inputs_outside', 'in_collections_of', 'input_by_id', 'group_ids_of', 'groups_of', 'project_exists',
               'list_inputs', 'list_input_ids', 'input_in_scope', 'image_size_of', 'record_image_size', 'annotations_changed'):
    mock = MagicMock(name=name)
    monkeypatch.setattr(catalog, name, mock)
    setattr(fake, name, mock)
  annotations = SimpleNamespace()
  for name in ('sets_of', 'set_by_id', 'set_named', 'set_with_case', 'create_set', 'update_set', 'annotations_of_input', 'sets_on_input', 'counts_of_sets', 'lock_set', 'imported_annotations', 'live_counts', 'add_imported', 'renumber_imported', 'names_of_before', 'is_used_by', 'change_imported', 'follow_source', 'annotators', 'annotated_inputs',
               'annotation_counts', 'inputs_named', 'inputs_seen', 'sets_on_inputs', 'find_annotations', 'names_ever', 'count_live', 'annotation_by_id', 'create_annotation', 'change_annotation', 'history', 'labels_of_set'):
    mock = MagicMock(name=name)
    monkeypatch.setattr(annotation_catalog, name, mock)
    setattr(annotations, name, mock)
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
  annotations.sets_of.return_value = [set_row()]
  # alice's: others edit it
  annotations.set_by_id.return_value = set_row(editors='everyone')
  annotations.set_named.return_value = annotations.set_with_case.return_value = None
  annotations.annotation_by_id.return_value = annotation_row()
  annotations.annotation_counts.return_value = {}
  annotations.sets_on_input.return_value = []
  annotations.inputs_named.return_value = []
  annotations.sets_on_inputs.return_value = []
  annotations.find_annotations.return_value = []
  annotations.count_live.return_value = 0
  probed = []
  monkeypatch.setattr(input_annotations, 'probe_image_size', lambda row: probed.append(row['id']) or None)
  yield SimpleNamespace(api=input_annotations, inputs=inputs, sql=fake, annotations=annotations, permissions=permissions, user=user,
                        db=db_session, audited=audited, actor=actor, probed=probed)


def actions(apis):
  return [args[0] for args, _ in apis.audited]


# ==========================================
# Rules
# ==========================================

def test_set_names():
  from backend.inputs.annotations import normalize_set_name, AnnotationError
  assert normalize_set_name(' review / flare ') == 'review/flare'
  for name in ('a:b', '', ' / ', None, 3, 'x' * 201):
    with pytest.raises(AnnotationError) as e:
      normalize_set_name(name)
    assert e.value.status == 400, name


def test_regions():
  from backend.inputs.annotations import clean_region, with_input_size, AnnotationError
  assert clean_region({'x': 0, 'y': 1, 'w': 2, 'h': 3.0}) == {'type': 'bbox', 'x': 0, 'y': 1, 'w': 2, 'h': 3}
  assert clean_region({'x': 0, 'y': 0, 'w': 640, 'h': 480, 'image_width': 640, 'image_height': 480})['image_width'] == 640
  for region in ({'x': 0, 'y': 0, 'w': 0, 'h': 1}, {'x': -1, 'y': 0, 'w': 1, 'h': 1}, {'x': 0, 'y': 0, 'w': 0.001, 'h': 1},
                 {'x': True, 'y': 0, 'w': 1, 'h': 1}, {'x': '1', 'y': 0, 'w': 1, 'h': 1}, {'y': 0, 'w': 1, 'h': 1},
                 {'x': 1, 'y': 0, 'w': 640, 'h': 1, 'image_width': 640, 'image_height': 480},
                 {'x': 0, 'y': 0, 'w': 1, 'h': 1, 'image_width': 640}, {'x': 0, 'y': 0, 'w': 1, 'h': 1, 'image_width': 0, 'image_height': 1},
                 {'x': 0, 'y': 0, 'w': 10**7, 'h': 1}, {'x': 0, 'y': 0, 'w': 1, 'h': 1, 'color': 'red'}, [0, 0, 1, 1], None):
    with pytest.raises(AnnotationError):
      clean_region(region)
  # edits: what's sent over the current region, inside the image it was drawn on, whose size stays
  current = dict(REGION)
  assert clean_region({'x': 600}, current) == {**REGION, 'x': 600}
  with pytest.raises(AnnotationError, match='out of the image'):
    clean_region({'x': 611}, current)
  assert clean_region({'w': 5, 'image_width': 10, 'image_height': 10}, current) == {**REGION, 'w': 5}
  assert clean_region({'x': 10**6 - 10}, {'x': 0, 'y': 0, 'w': 1, 'h': 1}) == {'type': 'bbox', 'x': 10**6 - 10, 'y': 0, 'w': 1, 'h': 1}
  # datasets' boxes aren't on whole pixels: kept to 1/100th, whole numbers always written the same way
  assert clean_region({'x': 1.005, 'y': 2.0, 'w': 3.14159, 'h': 0.5}) == {'type': 'bbox', 'x': 1.0, 'y': 2, 'w': 3.14, 'h': 0.5}
  assert all(isinstance(clean_region({'x': 2.0, 'y': 2, 'w': 3.0, 'h': 4})[key], int) for key in 'xywh')
  # to the edge of the image, once both numbers are rounded
  assert clean_region({'x': 630.335, 'y': 0, 'w': 9.665, 'h': 1, 'image_width': 640, 'image_height': 480})['w'] in (9.66, 9.67)
  # the input's size, as the server recorded it
  assert with_input_size({'x': 0, 'y': 0, 'w': 1, 'h': 1}, 640, 480) == {'x': 0, 'y': 0, 'w': 1, 'h': 1, 'image_width': 640, 'image_height': 480}
  assert with_input_size({'x': 0, 'y': 0, 'w': 1, 'h': 1}, None, None) == {'x': 0, 'y': 0, 'w': 1, 'h': 1}
  with pytest.raises(AnnotationError) as e:
    with_input_size(dict(REGION), 1024, 768)
  assert e.value.reason == 'image_size_mismatch'
  with pytest.raises(AnnotationError) as e:
    with_input_size({'x': 630, 'y': 0, 'w': 20, 'h': 1}, 640, 480)
  assert e.value.reason == 'invalid_region'


def test_regions_are_typed():
  """Every region says what it is, a box when clients don't say; those we don't have are refused by name"""
  from backend.inputs.annotations import clean_region, AnnotationError
  from backend.inputs.collections import clean_region as clean_member_region, CollectionError
  box = {'x': 0, 'y': 1, 'w': 2, 'h': 3}
  for sent in (box, {**box, 'type': 'bbox'}):
    assert clean_region(sent) == clean_member_region(sent) == {'type': 'bbox', **box}
  assert clean_region({'x': 5}, {'type': 'bbox', **box}) == {'type': 'bbox', **box, 'x': 5}
  for clean, error in ((clean_region, AnnotationError), (clean_member_region, CollectionError)):
    for kind in ('polygon', ['bbox'], 1):
      with pytest.raises(error) as e:
        clean({**box, 'type': kind})
      assert e.value.reason == 'unknown_region_type'


def test_intervals():
  """Some time of a sound or a video, in seconds, with a box or not: the same rules for annotations and collections' members"""
  from backend.inputs.annotations import clean_region, AnnotationError
  from backend.inputs.collections import clean_region as clean_member_region, region_key, CollectionError
  time = {'type': 'interval', 'start': 12.4, 'end': 15.0}
  box = {'x': 0, 'y': 1, 'w': 2, 'h': 3}
  size = {'image_width': 640, 'image_height': 480}
  for clean, error in ((clean_region, AnnotationError), (clean_member_region, CollectionError)):
    assert clean(time) == time
    # floats, to the microsecond
    cleaned = clean({'type': 'interval', 'start': 0, 'end': 1.23456789})
    assert cleaned == {'type': 'interval', 'start': 0.0, 'end': 1.234568} and isinstance(cleaned['start'], float)
    # all of the box or none of it. Without one, there's no size to say
    assert clean({**time, **box}) == {**time, **box}
    assert clean({**time, **box, **size}) == {**time, **box, **size}
    assert clean({**time, **dict.fromkeys('xywh')}) == clean({**time, **size}) == time
    for bad in ({'start': None}, {'end': None}, {'start': -0.1}, {'start': 15}, {'start': 16}, {'start': '12'}, {'start': True}, {'start': float('nan')},
                {'end': float('inf')}, {'end': 1e8}, {'end': 12.4000001}, {'x': 1}, {'x': 1, 'y': 1, 'w': 1}, {**box, 'w': 0}, {**box, 'w': 0.001}, {**box, 'x': '1.5'}, {**box, 'x': True}, {**box, 'x': float('nan')},
                {**box, 'image_width': 640}, {**box, 'x': 639, **size}, {'frames': 3}):
      with pytest.raises(error) as e:
        clean({**time, **bad})
      assert e.value.reason == 'invalid_region', bad
    # a box has no times
    with pytest.raises(error) as e:
      clean({**box, 'start': 1, 'end': 2})
    assert 'unknown keys: start, end' in str(e.value)
  with pytest.raises(AnnotationError) as e:
    clean_region({'type': 'interval', 'start': 1})
  assert '`region.end` is required' in str(e.value)
  # members: the same input at two times, or with two boxes, is two members
  assert len({region_key(r) for r in (None, box, {**box, 'type': 'bbox'}, time, {**time, 'end': 16.0}, {**time, **box}, dict(time))}) == 5


def test_edited_intervals():
  """PATCH merges: what isn't sent stays"""
  from backend.inputs.annotations import clean_region, with_input_size, changes_since, AnnotationError
  time = {'type': 'interval', 'start': 12.4, 'end': 15.0}
  box = {'x': 0, 'y': 1, 'w': 20, 'h': 3}
  size = {'image_width': 640, 'image_height': 480}
  both = {**time, **box, **size}
  assert clean_region({'end': 16}, time) == {**time, 'end': 16.0}
  assert clean_region({'end': 16}, both) == {**both, 'end': 16.0}
  assert clean_region({'x': 5}, both) == {**both, 'x': 5}
  # a box is added whole, and taken off whole
  assert clean_region({**box, **size}, time) == both
  assert clean_region(dict.fromkeys('xywh'), both) == clean_region({**dict.fromkeys('xywh'), 'type': 'interval'}, time) == time
  assert clean_region({**dict.fromkeys('xywh'), 'start': 1}, both) == {**time, 'start': 1.0}
  for sent, current in (({'x': 5}, time), ({'x': None}, both), ({'x': None, 'y': 2}, both), ({'end': 12}, time), ({'start': 'x'}, time), ({'x': 630}, both),
                        ({'type': 'bbox', **box}, time), ({'type': 'interval', 'start': 1, 'end': 2}, {'type': 'bbox', **box}), ({'start': 1}, {'type': 'bbox', **box})):
    with pytest.raises(AnnotationError) as e:
      clean_region(sent, current)
    assert e.value.reason == 'invalid_region', sent
  # the input's size is about boxes
  assert with_input_size(dict(time), 640, 480) == time
  assert with_input_size({**time, **box}, 640, 480) == both
  # what collections say changed since
  annotation = lambda region: {'id': 1, 'region': region, 'labels': ['car'], 'version': 1, 'deleted_at': None}
  saved = lambda region: {**region, 'annotation': {'labels': ['car'], 'version': 1}}
  assert changes_since(saved(time), annotation(time)) == []
  assert changes_since(saved(time), annotation({**time, 'end': 16.0})) == changes_since(saved(time), annotation(both)) == changes_since(saved(both), annotation(time)) == ['moved']


def test_attributes():
  """What tools and scripts say besides labels and a description: kept as sent"""
  from backend.inputs.annotations import clean_said, AnnotationError
  attributes = {'occluded': True, 'score': 0.9, 'track': {'id': 7}, 'note': 'été'}
  assert clean_said({'attributes': attributes, 'description': 'n'}) == {'description': 'n', 'attributes': attributes}
  assert clean_said({'attributes': {}}) == clean_said({'attributes': None}) == {'attributes': None}
  for bad in ([1], 'x', {'': 1}, {'a' * 101: 1}, {'a': float('nan')}, {'a': '\x00'}, {'a': '\ud800'},
              {f'a{i}': i for i in range(51)}, {'a': 'x' * 10_001}):
    with pytest.raises(AnnotationError):
      clean_said({'attributes': bad})


def test_colors():
  from backend.inputs.annotations import clean_color, clean_said, AnnotationError
  assert [clean_color(color) for color in (' #E5484D ', '#abc', 'Tomato', '', None)] == ['#e5484d', '#abc', 'tomato', None, None]
  for color in ('#12', '#12345', '#ggg', 'blurple', 'url(http://x)', 'rgb(1,2,3)', 3, ['red']):
    with pytest.raises(AnnotationError):
      clean_color(color)
  assert clean_said({'color': 'RED', 'description': 'Look at\nthe roof'}) == {'description': 'Look at\nthe roof', 'color': 'red'}


def test_what_is_kept_of_a_box():
  """Its color, else its set's, so that a run shows it as people saw it"""
  from backend.inputs.annotations import said_of_box, annotations_of_run
  box = {'id': 1, 'labels': ['car', 'red'], 'description': 'why', 'color': 'tomato', 'attributes': {'score': 0.5}, 'version': 2}
  bare = {'id': 1, 'public_id': 'abcdefghijklmnop', 'labels': ['car'], 'description': '', 'color': None, 'attributes': None, 'version': 2}
  assert said_of_box(box, {'color': '#abc'}) == box
  assert said_of_box(bare, {'color': '#abc'}) == {'id': 'abcdefghijklmnop', 'labels': ['car'], 'color': '#abc', 'version': 2}
  assert said_of_box(bare, {}) == {'id': 'abcdefghijklmnop', 'labels': ['car'], 'version': 2}
  run = {'id': 'abcdefghijklmnop', 'labels': ['car'], 'description': 'why', 'color': 'tomato', 'attributes': {'score': 0.5}, 'version': 2}
  assert annotations_of_run([run]) == [run]
  assert annotations_of_run([{**run, 'description': 4, 'color': 'url(x)', 'attributes': {'a': 'x' * 2000}}]) == [{'id': 'abcdefghijklmnop', 'labels': ['car'], 'version': 2}]


def test_what_a_run_says_of_all_its_annotations():
  from backend.inputs.annotations import annotations_used_of_run
  used = {'version': 1, 'digest': '0123456789abcdef', 'count': 300}
  assert annotations_used_of_run({**used, 'more': 1}) == used
  # which sets they come from, and when the server gave them
  told = {**used, 'sets': ['uri77krxte74puod'], 'at': '2026-12-30T20:44:18.601954Z'}
  assert annotations_used_of_run(told) == told
  assert len(annotations_used_of_run({**used, 'sets': ['uri77krxte74puod'] * 30})['sets']) == 20
  for wrong in ({'sets': 'uri77krxte74puod'}, {'sets': []}, {'sets': [1]}, {'sets': ['<b>']}, {'at': 'yesterday'}, {'at': 5}, {'at': '2026-12-30T20:44:18Z<b>'}):
    assert annotations_used_of_run({**used, **wrong}) == used
  for wrong in (None, 'x', {}, {**used, 'digest': '<b>'}, {**used, 'count': -1}, {**used, 'count': True}, {**used, 'version': '1'}, {'digest': used['digest'], 'count': 300}):
    assert annotations_used_of_run(wrong) is None


def test_labels_descriptions_methods():
  from backend.inputs.annotations import clean_said, clean_method, AnnotationError
  # each once
  assert clean_said({'labels': [' car ', 'car', '', 'red  car', '\x00x'], 'description': ' Zoé '}) == {'labels': ['car', 'red car', 'x'], 'description': 'Zoé'}
  # only what's sent: an edit keeps the rest
  assert clean_said({}) == {} and clean_said({'labels': None, 'description': None, 'color': None}) == {'labels': [], 'description': '', 'color': None}
  assert len(clean_said({'labels': [f"l{i}" for i in range(50)]})['labels']) == 50
  for body in ({'labels': 'red'}, {'labels': [1]}, {'labels': ['x' * 101]}, {'labels': [f"l{i}" for i in range(51)]}, {'description': 3}):
    with pytest.raises(AnnotationError):
      clean_said(body)
  # what annotations had before
  for body in ({'key': 'car'}, {'value': {'labels': ['car']}}):
    with pytest.raises(AnnotationError) as e:
      clean_said(body)
    assert e.value.reason == 'unknown_field'
  with pytest.raises(AnnotationError) as e:
    clean_said({'description': 'x' * 10_001})
  assert e.value.status == 413
  assert [clean_method(m) for m in (None, 'manual', 'script', 'import', ' model: yolo-v8 ')] == ['manual', 'manual', 'script', 'import', 'model:yolo-v8']
  for method in ('model:', 'model:' + 'x' * 101, 'human', 3):
    with pytest.raises(AnnotationError):
      clean_method(method)


def test_who_sees_and_edits():
  from backend.inputs.annotations import can_edit, can_share, sees
  restricted, everyone, mine = set_row(), everyones(), personal()
  # from its project and those under it, or from every project
  assert sees(restricted, 'a', 2) and sees(restricted, 'a/b', None) and not sees(restricted, 'ab', 1)
  assert sees(everyone, 'anything', None) and sees(everyone, 'a', 2)
  assert sees(mine, 'anything', 1) and not sees(mine, 'a', 2) and not sees(mine, 'a', None)
  # personal, made from a project before sets were seen from everywhere: still from there
  assert sees(personal(project_id='a'), 'a/b', 1) and not sees(personal(project_id='a'), 'c', 1)
  # who created it, unless they let the others
  for annotation_set in (restricted, everyone):
    assert can_edit(annotation_set, 1) and not can_edit(annotation_set, 2) and not can_edit(annotation_set, None)
    open_to_all = {**annotation_set, 'editors': 'everyone'}
    assert can_edit(open_to_all, 2) and not can_edit(open_to_all, None)
    assert can_share(open_to_all, 1) and not can_share(open_to_all, 2)
  # server admins too, e.g. when its creator left
  assert can_edit(set_row(created_by_id=None), 3, is_admin=True) and can_share(everyone, 3, is_admin=True) and not can_edit(set_row(created_by_id=None), 3)


def test_own_set_names():
  from backend.inputs.annotations import own_set_name, normalize_set_name
  for user_name, expected in (('alice', 'alice/annotations'), ('alice.b@example.com', 'alice.b/annotations'), ('DOMAIN\\zoé m', 'DOMAIN-zo-m/annotations'),
                              ('..', 'user-7/annotations'), (None, 'user-7/annotations'), ('x' * 300, 'x' * 100 + '/annotations')):
    assert own_set_name(user_name, 7) == expected == normalize_set_name(expected)


# ==========================================
# Sets
# ==========================================

def test_list_sets(apis, dummy_app):
  apis.annotations.sets_of.return_value = [set_row(public_id='aaaaaaaaaaaaaaaa'), everyones(id=8, name='mine', created_by_id=2), everyones(id=9, editors='everyone')]
  data = call(dummy_app, apis.api.list_annotation_sets, url='/api/v1/annotation-sets?project=a/b').get_json()
  # the project and its ancestors, and the projects whose inputs bob sees from there
  assert apis.annotations.sets_of.call_args == ((['a/b', 'a'], ['a/b'], 2), {'archived': False})
  first, second, third = data['sets']
  assert first == {
    'id': 7, 'public_id': 'aaaaaaaaaaaaaaaa', 'project': 'a', 'name': 'isp/cars', 'visibility': 'project', 'editors': 'creator', 'mine': False,
    'description': '', 'color': None, 'color_index': 7, 'created_by': {'id': 1, 'public_id': None, 'user_name': 'alice', 'full_name': 'Alice A'},
    'created_at': '2026-11-26T10:30:00Z', 'updated_at': '2026-11-26T10:30:00Z', 'archived': False, 'archived_at': None,
    'can_edit': False, 'can_share': False, 'inherited': True,
  }
  assert (second['project'], second['mine'], second['can_edit'], second['can_share'], second['inherited'], 'count' in second) == (None, True, True, True, False, False)
  assert (third['mine'], third['can_edit'], third['can_share']) == (False, True, False)
  assert (data['can_create'], data['own_set_name']) == (True, 'bob/annotations')
  call(dummy_app, apis.api.list_annotation_sets, url='/api/v1/annotation-sets?project=a&archived=1')
  assert apis.annotations.sets_of.call_args[1]['archived'] is True
  assert call(dummy_app, apis.api.list_annotation_sets, url='/api/v1/annotation-sets?project=other').status_code == 403
  assert call(dummy_app, apis.api.list_annotation_sets, url='/api/v1/annotation-sets').status_code == 400
  apis.user['is_authenticated'] = False
  data = call(dummy_app, apis.api.list_annotation_sets, url='/api/v1/annotation-sets?project=a').get_json()
  assert (data['can_create'], data['own_set_name'], data['sets'][2]['can_edit']) == (False, None, False)


def create_set(dummy_app, apis, body):
  return call(dummy_app, apis.api.create_annotation_set, url='/api/v1/annotation-sets', method='POST', json=body)


def test_create_sets(apis, dummy_app):
  apis.annotations.create_set.return_value = 7
  # seen by everyone by default, edited by who created it: who reads the project makes them
  apis.annotations.set_by_id.return_value = everyones(created_by_id=2)
  response = create_set(dummy_app, apis, {'project': 'a/b', 'name': ' review / flare ', 'description': 'Flares'})
  assert response.status_code == 201, response.get_json()
  assert apis.annotations.create_set.call_args[0] == ('review/flare', 'Flares', 'everyone', None, 'creator', 2) and apis.annotations.create_set.call_args[1] == {'color': None, 'scope': ''}
  assert apis.annotations.set_named.call_args[0] == ('review/flare', '')
  answer = response.get_json()
  assert (answer['visibility'], answer['project'], answer['mine'], answer['can_edit']) == ('everyone', None, True, True)
  assert actions(apis) == ['annotation_set.create'] and apis.audited[0][1] == {'project_id': 'a/b', 'meta': {'visibility': 'everyone', 'editors': 'creator'}}
  apis.db.commit.assert_called_once()
  # restricted to a project, edited by who sees it
  assert create_set(dummy_app, apis, {'project': 'a/b', 'name': 'x', 'visibility': 'project', 'editors': 'everyone'}).status_code == 201
  assert apis.annotations.create_set.call_args[0] == ('x', '', 'project', 'a/b', 'everyone', 2)
  # personal: nobody else to edit it
  assert create_set(dummy_app, apis, {'project': 'a', 'name': 'x', 'visibility': 'personal', 'editors': 'everyone'}).status_code == 201
  assert apis.annotations.create_set.call_args[0] == ('x', '', 'personal', None, 'creator', 2)
  assert create_set(dummy_app, apis, {'project': 'a', 'name': 'x', 'color': '#E5484D'}).status_code == 201
  assert apis.annotations.create_set.call_args[1] == {'color': '#e5484d', 'scope': ''}
  for wrong in ({'color': 'blurple'}, {'visibility': 'base'}, {'visibility': True}, {'editors': 'yes'}, {'kind': 'personal'}, {'others_can_edit': True}):
    assert create_set(dummy_app, apis, {'project': 'a', 'name': 'x', **wrong}).status_code == 400
  assert create_set(dummy_app, apis, {'project': 'other', 'name': 'x'}).status_code == 403


def test_the_name_a_set_had(apis, dummy_app):
  """It still leads to the set: only who made it gives it to another one"""
  ask = lambda: create_set(dummy_app, apis, {'project': 'a', 'name': 'isp/old'})
  apis.annotations.set_named.return_value = everyones(name='isp/cars')
  assert (ask().status_code, ask().get_json()['error']) == (409, "isp/old was the name of isp/cars, a set of Alice A: batches that name it still use that one. Pick another name.")
  apis.annotations.set_named.return_value = everyones(name='isp/cars', created_by_id=2)
  apis.annotations.create_set.return_value = 7
  apis.annotations.set_by_id.return_value = everyones(name='isp/old', created_by_id=2)
  assert ask().status_code == 201


def test_what_people_learn_of_sets_seen_by_everyone(apis, dummy_app):
  """Without annotations on the project's inputs, nothing: neither its name nor its labels, by trying ids or names"""
  apis.annotations.is_used_by.return_value = False
  see = lambda: (call(dummy_app, apis.api.get_one_annotation_set, 7, url='/api/v1/annotation-sets/7?project=a').status_code,
                 call(dummy_app, apis.api.annotation_set_labels, 7, url='/api/v1/annotation-sets/7/labels?project=a').status_code,
                 'set' in create_set(dummy_app, apis, {'project': 'a', 'name': 'isp/cars'}).get_json())
  apis.annotations.annotators.return_value, apis.annotations.labels_of_set.return_value = [], []
  apis.annotations.set_by_id.return_value = apis.annotations.set_named.return_value = everyones()
  assert see() == (404, 404, False)
  # used on its inputs: what it says of them
  apis.annotations.is_used_by.return_value = True
  assert see() == (200, 200, True) and apis.annotations.labels_of_set.call_args[1] == {'scope': ['a', 'a/b']}
  # people are invited to write in it: all
  apis.annotations.is_used_by.return_value = False
  apis.annotations.set_by_id.return_value = apis.annotations.set_named.return_value = everyones(editors='everyone')
  assert see() == (200, 200, True) and apis.annotations.labels_of_set.call_args[1] == {'scope': None}


def test_a_name_taken_by_an_archived_set(apis, dummy_app):
  import datetime
  archived = {'archived_at': datetime.datetime(2026, 11, 1)}
  def error(**kwargs):
    apis.annotations.set_named.return_value = everyones(name='isp/x', **archived, **kwargs)
    response = create_set(dummy_app, apis, {'project': 'a', 'name': 'isp/x'})
    assert response.status_code == 409 and response.get_json()['set']['archived']
    return response.get_json()['error']
  # the app offers to bring theirs back
  assert error(created_by_id=2) == 'You already have a set named isp/x (archived).'
  # even one whose annotations others edit: only its creator archives it, and brings it back
  for editors in ('creator', 'everyone'):
    assert error(editors=editors) == 'Alice A already has a set named isp/x (archived): pick another name, or ask them to bring it back.'


def test_a_name_taken_by_a_set_they_dont_see(apis, dummy_app):
  # names are unique whoever sees the sets: the answer says neither whose it is, nor anything else of it
  for row in (personal(name='isp/x', description='secret'), set_row(name='isp/x', project_id='elsewhere')):
    apis.annotations.set_named.return_value = row
    answer = create_set(dummy_app, apis, {'project': 'a', 'name': 'isp/x'})
    assert (answer.status_code, answer.get_json()) == (409, {'error': "A set that you don't see is already named isp/x: pick another name.", 'reason': 'name_taken'})
  apis.annotations.create_set.assert_not_called()


def test_create_sets_checks(apis, dummy_app):
  # taken: the answer says who has it, and what to do
  apis.annotations.set_named.return_value = everyones()
  answer = create_set(dummy_app, apis, {'project': 'a', 'name': 'isp/cars'}).get_json()
  assert (answer['error'], answer['reason']) == ('Alice A already has a set named isp/cars: pick another name, or ask them to let others edit it.', 'name_taken')
  assert (answer['set']['id'], answer['set']['can_edit']) == (7, False)
  apis.annotations.set_named.return_value = everyones(editors='everyone')
  assert 'use it, or pick another name' in create_set(dummy_app, apis, {'project': 'a', 'name': 'isp/cars'}).get_json()['error']
  apis.annotations.set_named.return_value = everyones(created_by_id=2, archived_at=DATE)
  assert create_set(dummy_app, apis, {'project': 'a', 'name': 'isp/cars'}).get_json()['error'] == 'You already have a set named isp/cars (archived).'
  apis.annotations.set_named.return_value = None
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
  return call(dummy_app, apis.api.edit_annotation_set, set_id, url=f'/api/v1/annotation-sets/{set_id}', method='PATCH', json=body)


def test_edit_sets(apis, dummy_app):
  # alice's, that others edit: its boxes, not the set
  for body in ({'name': 'isp/vehicles'}, {'description': 'All'}, {'color': 'tomato'}, {'archived': True}, {'visibility': 'everyone'}, {'visibility': 'personal'}, {'editors': 'creator'}):
    response = edit_set(dummy_app, apis, body)
    assert (response.status_code, response.get_json()['reason']) == (403, 'not_the_owner'), body
  apis.annotations.update_set.assert_not_called()
  # bob's
  apis.annotations.set_by_id.return_value = set_row(created_by_id=2, editors='everyone')
  response = edit_set(dummy_app, apis, {'name': 'isp/vehicles', 'description': 'All', 'archived': True})
  assert response.status_code == 200, response.get_json()
  assert apis.annotations.update_set.call_args[0] == (7, {'name': 'isp/vehicles', 'description': 'All', 'archived': True})
  (action, *_), kwargs = apis.audited[-1]
  assert action == 'annotation_set.update' and kwargs['changes']['name'] == {'from': 'isp/cars', 'to': 'isp/vehicles'}
  assert edit_set(dummy_app, apis, {'archived': 'yes'}).status_code == 400
  assert edit_set(dummy_app, apis, {'color': 'Tomato'}).status_code == 200 and apis.annotations.update_set.call_args[0] == (7, {'color': 'tomato'})
  assert edit_set(dummy_app, apis, {'color': None}).status_code == 200 and apis.annotations.update_set.call_args[0] == (7, {'color': None})
  apis.annotations.set_named.return_value = everyones(id=8, name='taken')
  assert edit_set(dummy_app, apis, {'name': 'taken'}).get_json()['reason'] == 'name_taken'
  assert apis.annotations.set_named.call_args == (('taken', ''), {'except_id': 7})
  apis.annotations.set_named.return_value = None
  # alice's, that only she edits
  apis.annotations.set_by_id.return_value = set_row()
  answer = edit_set(dummy_app, apis, {'description': 'x'}).get_json()
  assert answer == {'error': 'Only Alice A edits isp/cars. Draw in a set of yours, or ask them to let others edit it.', 'reason': 'not_allowed'}
  # server admins do, but don't make it personal: nobody but alice would see it
  apis.user['is_admin'] = True
  assert edit_set(dummy_app, apis, {'visibility': 'everyone', 'editors': 'everyone'}).status_code == 200
  assert edit_set(dummy_app, apis, {'visibility': 'personal'}).get_json()['reason'] == 'not_the_owner'


def test_who_sees_a_set_is_its_creators_choice(apis, dummy_app):
  # someone else's personal set: as if it didn't exist
  apis.annotations.set_by_id.return_value = personal()
  assert edit_set(dummy_app, apis, {'description': 'x', 'project': 'a'}).status_code == 404
  assert call(dummy_app, apis.api.annotation_set_labels, 7, url='/api/v1/annotation-sets/7/labels?project=a').status_code == 404
  # bob's, seen from everywhere: restricted to the project he's in
  apis.annotations.set_by_id.return_value = everyones(created_by_id=2)
  response = edit_set(dummy_app, apis, {'visibility': 'project', 'project': 'a/b'})
  assert response.status_code == 200, response.get_json()
  assert apis.annotations.update_set.call_args[0] == (7, {'visibility': 'project', 'project_id': 'a/b'})
  assert apis.audited[-1][1] == {'project_id': 'a/b', 'changes': {'visibility': {'from': 'everyone', 'to': 'project'}, 'project_id': {'from': None, 'to': 'a/b'}}}
  apis.sql.annotations_changed.assert_called_once_with()
  # its name is its own whoever sees it: nothing to check
  apis.annotations.set_named.assert_not_called()
  # which project he's in must be said: its set has none
  response = edit_set(dummy_app, apis, {'visibility': 'project'})
  assert response.status_code == 404 and '`project`' in response.get_json()['error']
  # the same visibility again: nothing changes, from a subproject either
  apis.annotations.set_by_id.return_value = set_row(created_by_id=2)
  assert edit_set(dummy_app, apis, {'visibility': 'project', 'project': 'a/b'}).status_code == 200
  assert apis.annotations.update_set.call_args[0] == (7, {})
  # to everyone, and others edit it; then only his: others don't edit it anymore
  assert edit_set(dummy_app, apis, {'visibility': 'everyone', 'editors': 'everyone'}).status_code == 200
  assert apis.annotations.update_set.call_args[0] == (7, {'visibility': 'everyone', 'project_id': None, 'editors': 'everyone'})
  apis.annotations.set_by_id.return_value = set_row(created_by_id=2, editors='everyone')
  assert edit_set(dummy_app, apis, {'visibility': 'personal'}).status_code == 200
  assert apis.annotations.update_set.call_args[0] == (7, {'visibility': 'personal', 'project_id': None, 'editors': 'creator'})
  assert edit_set(dummy_app, apis, {'visibility': 'team'}).status_code == 400


def test_who_annotated_in_a_set(apis, dummy_app):
  apis.annotations.set_by_id.return_value = everyones(created_by_id=2)
  apis.annotations.annotators.return_value = [{'count': 3, 'created_by_id': 1, 'created_by_user_name': 'alice', 'created_by_full_name': 'Alice A'}, {'count': 1, 'created_by_id': None}]
  data = call(dummy_app, apis.api.get_one_annotation_set, 7, url='/api/v1/annotation-sets/7?project=a').get_json()
  assert data['name'] == 'isp/cars' and [(a['user'] and a['user']['user_name'], a['count']) for a in data['annotators']] == [('alice', 3), (None, 1)]
  assert call(dummy_app, apis.api.get_one_annotation_set, 7, url='/api/v1/annotation-sets/7').status_code == 404


def test_labels(apis, dummy_app):
  apis.annotations.labels_of_set.return_value = [{'label': 'car', 'count': 3}]
  data = call(dummy_app, apis.api.annotation_set_labels, 7, url='/api/v1/annotation-sets/7/labels?q=%20ca%20&limit=500').get_json()
  assert data == {'labels': [{'label': 'car', 'count': 3}]}
  assert apis.annotations.labels_of_set.call_args[0] == (7, 'ca', 200)
  # from a project bob doesn't see: like a set that doesn't exist (its name isn't said)
  assert call(dummy_app, apis.api.annotation_set_labels, 7, url='/api/v1/annotation-sets/7/labels?project=ab').status_code == 404
  apis.permissions.grant('ab', 'project.read')
  assert call(dummy_app, apis.api.annotation_set_labels, 7, url='/api/v1/annotation-sets/7/labels?project=ab').status_code == 404
  assert call(dummy_app, apis.api.annotation_set_labels, 7, url='/api/v1/annotation-sets/7/labels?project=a/b').status_code == 200


# ==========================================
# Annotations
# ==========================================

def test_an_inputs_annotations(apis, dummy_app):
  apis.annotations.sets_on_input.return_value = [set_row(count=1, editors='everyone'), everyones(id=8, name='old', archived_at=DATE, count=1)]
  apis.annotations.annotations_of_input.return_value = [annotation_row(), annotation_row(id=41, set_id=8)]
  data = call(dummy_app, apis.api.input_annotations, 5, url='/api/v1/inputs/5/annotations?project=a/b').get_json()
  assert apis.annotations.sets_on_input.call_args[0] == (5, ['a/b', 'a'], 2)
  assert [(s['id'], s['count'], s['can_edit']) for s in data['sets']] == [(7, 1, True), (8, 1, False)]
  assert apis.annotations.annotations_of_input.call_args[0] == (5, [7, 8]) and [f['can_edit'] for f in data['annotations']] == [True, False]
  assert data['annotations'][0] == {
    'id': 40, 'public_id': None, 'set_id': 7, 'set_public_id': None, 'input_id': 5, 'input_public_id': None, 'region': REGION,
    'labels': ['car'], 'description': '', 'color': None, 'attributes': None, 'method': 'manual', 'output_id': None, 'output_public_id': None,
    'created_by': {'id': 1, 'public_id': None, 'user_name': 'alice', 'full_name': 'Alice A'}, 'created_at': '2026-11-26T10:30:00Z',
    'updated_by': {'id': 2, 'public_id': None, 'user_name': 'bob', 'full_name': 'Bob B'}, 'updated_at': '2026-11-26T10:30:00Z',
    'deleted_at': None, 'version': 3, 'external_id': None, 'can_edit': True,
  }
  # by their public ids, when they have one
  apis.annotations.annotations_of_input.return_value = [annotation_row(public_id='bbbbbbbbbbbbbbbb', set_public_id='aaaaaaaaaaaaaaaa', input_public_id='cccccccccccccccc')]
  data = call(dummy_app, apis.api.input_annotations, 5, url='/api/v1/inputs/5/annotations?project=a/b').get_json()
  assert [(f['public_id'], f['set_public_id'], f['input_public_id']) for f in data['annotations']] == [('bbbbbbbbbbbbbbbb', 'aaaaaaaaaaaaaaaa', 'cccccccccccccccc')]
  # what servers that hide integer ids answer: every id is the public one, the sets' too
  from backend.integer_ids import scrub
  hidden = scrub({**data, 'sets': [{'id': 7, 'public_id': 'aaaaaaaaaaaaaaaa'}]})
  assert (hidden['annotations'][0]['set_id'], hidden['sets'][0]['id'], hidden['annotations'][0]['input_id']) == ('aaaaaaaaaaaaaaaa', 'aaaaaaaaaaaaaaaa', 'cccccccccccccccc')
  # the input's size, when the server knows it
  assert (data['image_width'], data['image_height']) == (None, None)
  apis.sql.image_size_of.return_value = (4000, 3000)
  data = call(dummy_app, apis.api.input_annotations, 5, url='/api/v1/inputs/5/annotations?project=a/b').get_json()
  assert (data['image_width'], data['image_height']) == (4000, 3000)
  # some sets
  call(dummy_app, apis.api.input_annotations, 5, url='/api/v1/inputs/5/annotations?project=a&sets=8,99')
  assert apis.annotations.annotations_of_input.call_args[0] == (5, [8])
  assert call(dummy_app, apis.api.input_annotations, 5, url='/api/v1/inputs/5/annotations?project=a&sets=x').status_code == 400


def found_row(**kwargs):
  return annotation_row(**{'public_id': None, 'input_public_id': None, 'input_database': '/d', 'input_path': 'x.png', 'input_metadata': {'iso': 800}, **kwargs})


def find(apis, dummy_app, **body):
  return call(dummy_app, apis.api.find_annotations, url='/api/v1/annotations/find', method='POST', json={'project': 'a', **body})


def test_find_annotations(apis, dummy_app):
  apis.annotations.sets_of.return_value = [set_row(editors='everyone'), everyones(id=8, name='noise/hum'), everyones(id=9, name='noise/click'), everyones(id=10, name='noise/old', archived_at=DATE)]
  apis.annotations.find_annotations.return_value = [found_row(), found_row(id=41, set_id=8), found_row(id=42, set_id=8, input_id=6, input_path='y.png')]
  data = find(apis, dummy_app, sets=['isp/cars', 'noise/*', 'typo', 'no*'], labels='car', limit=2).get_json()
  args, kwargs = apis.annotations.find_annotations.call_args
  assert args == ([7, 8, 9], ['a', 'a/b'], ['a'], 2) and kwargs == {'input_ids': None, 'labels': ['car'], 'after': None, 'limit': 3}
  assert [(f['id'], f['can_edit']) for f in data['annotations']] == [(40, True), (41, False)]
  # the sets and the inputs of the page only
  assert [s['name'] for s in data['sets']] == ['isp/cars', 'noise/hum']
  assert data['inputs'] == [{'id': 5, 'public_id': None, 'database': '/d', 'path': 'x.png', 'metadata': {'iso': 800}}]
  assert (data['missing'], data['next']) == (['typo'], 41)
  # the next page, the last
  apis.annotations.find_annotations.return_value = [found_row(id=42)]
  assert find(apis, dummy_app, after=41, limit=2).get_json()['next'] is None
  assert apis.annotations.find_annotations.call_args[1]['after'] == 41 and apis.annotations.find_annotations.call_args[0][0] == [7, 8, 9]
  apis.annotations.find_annotations.return_value = None
  assert find(apis, dummy_app, after=41).get_json()['reason'] == 'invalid_after'
  # no labels asked for is none, not all
  assert find(apis, dummy_app, labels=[]).get_json()['annotations'] == []


def test_find_annotations_when_the_server_lists_a_batch(apis, dummy_app):
  """In-process, for qaboard.annotations.find(): as the current user, from the project whose batches are listed"""
  from qaboard.input_collections import CollectionError
  apis.annotations.sets_of.return_value = [set_row(editors='everyone')]
  apis.annotations.find_annotations.return_value = [found_row()]
  with dummy_app.test_request_context('/'):
    ask = apis.api.in_process_finder('a')
    # whatever the batch's project says it is
    assert [f['id'] for f in ask({'project': 'a/secret'})['annotations']] == [40]
    assert apis.annotations.sets_of.call_args[0][0] == ['a'] or 'a/secret' not in str(apis.annotations.sets_of.call_args)
    with pytest.raises(CollectionError, match='limit'):
      ask({'limit': 0})
    with pytest.raises(CollectionError) as refused:
      apis.api.in_process_finder('other')({})
    assert refused.value.status in (403, 404)


def test_find_annotations_of_files(apis, dummy_app):
  """However a run split a file's path. Who could make the project see an input finds the annotations of those it never ran on"""
  apis.annotations.inputs_named.side_effect = lambda names, scopes: [5, 6] if ('/d', 'x.png') in names else [9]
  apis.annotations.inputs_seen.side_effect = lambda ids, *args: [i for i in ids if i == 5]
  asked = [{'database': '/', 'path': 'd/x.png'}, {'database': 'data', 'path': 'in/repo.png'}]
  apis.annotations.sets_on_inputs.return_value = [everyones(id=8, name='truth')]
  assert find(apis, dummy_app, inputs=asked).status_code == 200
  assert [c[0] for c in apis.annotations.inputs_named.call_args_list] == [([('data', 'in/repo.png')], ['']), ([('/', 'd/x.png'), ('/d', 'x.png')], [''])]
  assert apis.annotations.find_annotations.call_args[1]['input_ids'] == [5] and apis.annotations.find_annotations.call_args[0][0] == [8]
  # every set: those of the inputs are enough
  apis.annotations.sets_of.assert_not_called()
  # a set without annotations on these inputs isn't missing
  assert find(apis, dummy_app, inputs=asked, sets=['truth', 'isp/cars', 'x']).get_json()['missing'] == ['x']
  for permission in ('runs.ingest', 'collections.write'):
    apis.permissions.grant('a', permission)
    find(apis, dummy_app, inputs=asked)
    # 9, a file of a repository, may be another's
    assert apis.annotations.find_annotations.call_args[1]['input_ids'] == [5, 6]
    apis.permissions.allowed.discard(('a', permission))
  # no files: nothing, not everything
  find(apis, dummy_app, inputs=[])
  assert apis.annotations.find_annotations.call_args[1]['input_ids'] == []


def test_find_annotations_refusals(apis, dummy_app):
  for body, reason in [({'sets': [1]}, 'invalid_sets'), ({'sets': ['']}, 'invalid_sets'), ({'labels': {}}, 'invalid_labels'), ({'labels': ['a\0']}, 'invalid_labels'),
                       ({'inputs': ['/d/x.png']}, 'invalid_inputs'), ({'inputs': [{'database': '/d', 'path': ''}]}, 'invalid_inputs'), ({'inputs': [{'database': '/d', 'path': 'a\0'}]}, 'invalid_inputs')]:
    response = find(apis, dummy_app, **body)
    assert (response.status_code, response.get_json()['reason']) == (400, reason), body
  for body in ({'limit': 0}, {'limit': 5001}, {'limit': True}, {'after': 'no id'}):
    assert find(apis, dummy_app, **body).status_code == 400, body
  assert find(apis, dummy_app, inputs=[{'database': '/d', 'path': str(i)} for i in range(5001)]).status_code == 413
  assert find(apis, dummy_app, sets=['x'] * 201).status_code == 413
  assert find(apis, dummy_app, project='secret').status_code == 403
  apis.annotations.find_annotations.assert_not_called()


def test_choose_sets():
  from backend.inputs.annotations import choose_sets
  rows = [set_row(id=1, name='truth', public_id='uri77krxte74puod'), everyones(id=2, name='truth/2'), everyones(id=4, name='old', archived_at=DATE),
          everyones(id=5, name='a[1]'), everyones(id=6, name='noise/a/hum'), everyones(id=7, name='backgroundlabels')]
  chosen = lambda names: ([row['id'] for row in choose_sets(rows, names)[0]], choose_sets(rows, names)[1])
  assert chosen(None) == ([1, 2, 5, 6, 7], []) and chosen([]) == ([], [])
  assert chosen([' truth ']) == ([1], []) and chosen(['old']) == ([4], []) and chosen(['ol*']) == ([], ['ol*'])
  # a name with a pattern's characters is a name first
  assert chosen(['a[1]']) == ([5], []) and chosen(['noise/*', 'n*']) == ([6], []) and chosen(['Truth']) == ([], ['Truth'])
  # by its id, or the name it had. A name that looks like an id is a name
  assert chosen(['uri77krxte74puod', 'backgroundlabels']) == ([1, 7], [])
  assert [row['id'] for row in choose_sets(rows, ['before'], old_names={'before': 6})[0]] == [6] and choose_sets(rows, ['before'], old_names={'before': 99}) == ([], ['before'])
  # a namespace's own names before the server's
  assert [row['id'] for row in choose_sets([everyones(id=1, name='x', scope='ns/a'), everyones(id=2, name='x')], ['x'])[0]] == [1]


def test_batches_personal_sets_only_by_their_name():
  from backend.inputs.annotations import choose_sets
  rows = [everyones(id=1, name='labels/cars'), personal(id=2, name='labels/mine')]
  chosen = lambda names: [row['id'] for row in choose_sets(rows, names, 'named')[0]]
  # not with a pattern
  assert chosen(['labels/*']) == [1]
  assert chosen(['labels/cars', ' labels/mine ']) == [1, 2]
  assert choose_sets(rows, ['labels/*'])[0] == rows


def test_names_of_file():
  from backend.inputs.annotations import names_of_file
  assert names_of_file('/data', 'a/b.raw') == [('/data', 'a/b.raw'), ('/', 'data/a/b.raw'), ('/data/a', 'b.raw')]
  assert names_of_file('/', 'b.raw') == [('/', 'b.raw')]
  # as it was sent too: rows keep it
  assert names_of_file('/data/', 'b.raw')[0] == ('/data/', 'b.raw') and ('/data', 'b.raw') in names_of_file('/data/', 'b.raw')
  for name in (('data', 'a.raw'), ('.', 'a.raw'), ('s3://bucket/data', 'a.raw'), ('/data', 'x/' * 50 + 'a.raw')):
    assert names_of_file(*name) == [name]


def test_the_inputs_size_is_read_only_when_its_needed(apis, dummy_app):
  """Signed out, without annotations: nothing to show, nor anyone to draw. The input's file isn't read (NFS, site formats)"""
  apis.user['is_authenticated'] = False
  data = call(dummy_app, apis.api.input_annotations, 5, url='/api/v1/inputs/5/annotations?project=a').get_json()
  assert data == {'annotations': [], 'sets': [], 'image_width': None, 'image_height': None}
  assert apis.probed == []
  apis.user['is_authenticated'] = True
  call(dummy_app, apis.api.input_annotations, 5, url='/api/v1/inputs/5/annotations?project=a')
  assert apis.probed == [5]
  # known: not read
  apis.sql.image_size_of.return_value = (640, 480)
  call(dummy_app, apis.api.input_annotations, 5, url='/api/v1/inputs/5/annotations?project=a')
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


def test_annotations_of_inputs_the_user_cant_see(apis, dummy_app):
  # no project bob reads used it, nor has it in a collection
  apis.sql.inputs_outside.return_value = [5]
  response = call(dummy_app, apis.api.input_annotations, 5, url='/api/v1/inputs/5/annotations?project=a')
  assert (response.status_code, response.get_json()['reason']) == (404, 'input_not_found')
  apis.annotations.annotations_of_input.assert_not_called()
  # a/secret isn't in bob's scope
  assert apis.sql.inputs_outside.call_args[0] == ([5], ['a', 'a/b'])
  apis.sql.in_collections_of.return_value = True
  assert call(dummy_app, apis.api.input_annotations, 5, url='/api/v1/inputs/5/annotations?project=a').status_code == 200
  assert apis.sql.in_collections_of.call_args[0] == (5, ['a'], 2)
  assert call(dummy_app, apis.api.input_annotations, 5, url='/api/v1/inputs/5/annotations?project=other').status_code == 403
  assert call(dummy_app, apis.api.input_annotations, 5, url='/api/v1/inputs/5/annotations').status_code == 400


def add(dummy_app, apis, body, input_id=5):
  return call(dummy_app, apis.api.create_annotation, input_id, url=f'/api/v1/inputs/{input_id}/annotations', method='POST', json=body)


def test_add_boxes(apis, dummy_app):
  apis.annotations.create_annotation.return_value = 40
  body = {'set': 7, 'region': REGION, 'labels': [' car ', 'car', 'red'], 'description': 'n', 'method': 'model:yolo'}
  response = add(dummy_app, apis, body)
  assert response.status_code == 201, response.get_json()
  assert apis.annotations.create_annotation.call_args[0] == (7, 5, {'region': REGION, 'labels': ['car', 'red'], 'description': 'n', 'method': 'model:yolo'}, 2)
  assert response.get_json()['id'] == 40 and response.get_json()['can_edit'] is True
  (action, kind, target, label), kwargs = apis.audited[-1]
  assert (action, kind, target, label, kwargs['project_id'], kwargs['meta']['input_id'], kwargs['meta']['labels']) == ('annotation.create', 'annotation', 40, 'isp/cars', 'a', 5, ['car', 'red'])
  apis.db.commit.assert_called_once()
  apis.sql.annotations_changed.assert_called_once_with()
  # the input must be seen from the set's project
  assert apis.sql.inputs_outside.call_args[0] == ([5], ['a', 'a/b'])


def test_add_boxes_checks(apis, dummy_app):
  body = {'set': 7, 'region': {'x': 10, 'y': 20, 'w': 30, 'h': 40}}
  for bad in ({'region': {'x': 0, 'y': 0, 'w': 0, 'h': 1}}, {'region': None}, {'set': None}, {'set': True}, {'labels': 'car'}, {'key': 'car'}, {'value': None}, {'method': 'human'},
              {'region': {'x': 700, 'y': 0, 'w': 1, 'h': 1, 'image_width': 640, 'image_height': 480}}, {'description': 3}):
    assert add(dummy_app, apis, {**body, **bad}).status_code == 400, bad
  assert add(dummy_app, apis, {**body, 'description': 'x' * 10_001}).status_code == 413
  apis.annotations.count_live.return_value = 10_000
  assert add(dummy_app, apis, body).get_json()['reason'] == 'too_many_annotations'
  apis.annotations.count_live.return_value = 0
  apis.sql.inputs_outside.return_value = [5]
  assert add(dummy_app, apis, body).status_code == 404
  apis.sql.inputs_outside.return_value = []
  apis.annotations.set_by_id.return_value = set_row(created_by_id=2, archived_at=DATE)
  assert add(dummy_app, apis, body).get_json()['reason'] == 'archived_set'
  # alice's
  apis.annotations.set_by_id.return_value = set_row()
  assert add(dummy_app, apis, body).get_json()['reason'] == 'not_allowed'
  # by its name
  apis.annotations.set_named.side_effect = lambda name, scope: {'isp/cars': set_row()}.get(name)
  assert add(dummy_app, apis, {**body, 'set': 'isp/cars', 'project': 'a'}).get_json()['reason'] == 'not_allowed'
  refused = add(dummy_app, apis, {**body, 'set': 'isp/bikes', 'project': 'a'})
  assert (refused.status_code, refused.get_json()['reason']) == (404, 'annotation_set_not_found')
  # his
  apis.annotations.set_by_id.return_value = set_row(created_by_id=2)
  apis.annotations.create_annotation.return_value = 40
  assert add(dummy_app, apis, body).status_code == 201
  apis.annotations.set_by_id.return_value = None
  assert add(dummy_app, apis, body).status_code == 404
  assert actions(apis) == ['annotation.create']


def test_the_first_box_needs_no_set(apis, dummy_app):
  """Without a set, it goes to one's own, made the first time and seen by everyone"""
  own = lambda **kwargs: everyones(id=9, name='bob/annotations', created_by_id=2, **kwargs)
  body = {'project': 'a/b', 'region': {'x': 1, 'y': 2, 'w': 3, 'h': 4}}
  apis.annotations.create_set.return_value = 9
  apis.annotations.create_annotation.return_value = 40
  apis.annotations.set_by_id.return_value = own()
  assert add(dummy_app, apis, body).status_code == 201
  assert apis.annotations.create_set.call_args[0] == ('bob/annotations', '', 'everyone', None, 'creator', 2) and apis.annotations.create_annotation.call_args[0][0] == 9
  assert actions(apis) == ['annotation_set.create', 'annotation.create'] and [kwargs['project_id'] for _, kwargs in apis.audited] == ['a/b', 'a/b']
  # then it's there, as he left it: e.g. personal
  apis.annotations.set_named.return_value = personal(id=9, created_by_id=2)
  assert add(dummy_app, apis, body).status_code == 201 and apis.annotations.create_set.call_count == 1
  # someone else's name, or one he archived or restricted to another project: the next one
  taken = {'bob/annotations': everyones(id=8), 'bob/annotations-2': own(archived_at=DATE), 'bob/annotations-3': set_row(created_by_id=2, project_id='z')}
  apis.annotations.set_named.side_effect = lambda name, scope: taken.get(name)
  assert add(dummy_app, apis, body).status_code == 201
  assert apis.annotations.create_set.call_args[0][0] == 'bob/annotations-4'
  # nothing is made for a box that's refused
  apis.annotations.create_set.reset_mock()
  assert add(dummy_app, apis, {**body, 'region': {'x': 1}}).status_code == 400
  assert add(dummy_app, apis, {'region': body['region']}).get_json()['reason'] == 'set_required'
  assert add(dummy_app, apis, {**body, 'project': 'other'}).status_code == 403
  apis.sql.inputs_outside.return_value = [5]
  assert add(dummy_app, apis, body).status_code == 404
  apis.annotations.create_set.assert_not_called()


# ==========================================
# Imports
# ==========================================

def imported_row(external_id, version=1, imported_version=1, **kwargs):
  row = annotation_row(external_id=external_id, version=version, imported_version=imported_version, **kwargs)
  return {k: row[k] for k in ('id', 'input_id', 'external_id', 'version', 'imported_version', 'deleted_at', 'region', 'labels', 'description', 'color', 'attributes', 'method')}


def said(label='car', x=10, **kwargs):
  return {'region': {'x': x, 'y': 20, 'w': 30, 'h': 40}, 'labels': [label], **kwargs}


def planned(annotations, imported=(), refused=()):
  from backend.inputs.annotation_imports import clean_import, plan_import
  (of_input,), _ = clean_import({'inputs': [{'input': 5, 'annotations': annotations}]})
  for external_id in refused:
    of_input.refuse_annotation(external_id, 'no')
  return plan_import({5: of_input}, list(imported))


def test_an_import_follows_its_source():
  plan = planned([said(id=1), said(id='2', x=11), said(id=3, x=50)], [imported_row('1'), imported_row('2', id=41, region={**REGION, 'x': 12}), imported_row('9', id=42, region={**REGION, 'x': 70})])
  assert [new['external_id'] for new in plan.add] == ['3'] and plan.add[0]['input_id'] == 5
  assert [(a['id'], v['region']['x']) for a, v in plan.update] == [(41, 11)]
  assert [a['id'] for a in plan.delete] == [42] and plan.unchanged == 1 and not plan.kept and not plan.new_ids
  # the size of the input isn't what the source says: learning it changes nothing
  assert planned([said(id=1)], [imported_row('1', region={'type': 'bbox', 'x': 10, 'y': 20, 'w': 30, 'h': 40})]).unchanged == 1
  # every other thing it says is
  for values in ({'labels': ['bus']}, {'description': 'x'}, {'color': 'red'}, {'attributes': {'score': 1}}):
    assert len(planned([{**said(id=1), **values}], [imported_row('1')]).update) == 1, values
  # what an import deleted comes back with the source
  plan = planned([said(id=1)], [imported_row('1', deleted_at=DATE)])
  assert [a['id'] for a, _ in plan.restore] == [40] and not plan.add and plan.grows() == {5: 1}
  assert planned([], [imported_row('1', deleted_at=DATE)]).grows() == {}
  assert planned([said(id=2, x=11)], [imported_row('1')]).grows() == {5: 0}


def test_an_import_leaves_what_people_changed():
  moved = imported_row('1', version=2, region={**REGION, 'x': 99})
  for source in ([said(id=1)], [said(id=1, label='bus')], []):
    plan = planned(source, [moved])
    assert len(plan.kept) == 1 and not (plan.add or plan.update or plan.delete), source
  # deleted by someone: it doesn't come back
  gone = imported_row('1', version=2, deleted_at=DATE)
  plan = planned([said(id=1)], [gone])
  assert len(plan.kept) == 1 and not (plan.add or plan.restore)
  assert not planned([], [gone]).kept
  # the source now says what they said: it's followed again
  plan = planned([said(id=1)], [imported_row('1', version=3)])
  assert [a['id'] for a in plan.follow] == [40] and (plan.unchanged, plan.kept) == (1, [])


def edited(external_id, was, **now):
  """Someone changed what an import made: `was` is what it said"""
  row = imported_row(external_id, version=2, **now)
  return {**row, 'as_imported': {**{k: row[k] for k in ('region', 'labels', 'description', 'color', 'attributes')}, **was}}


def at(x):
  return {**REGION, 'x': x}


def test_imports_from_tools_that_number_again():
  """CVAT's COCO files number their boxes from 1 at each export: one more in the first image shifts all the others"""
  imported = [imported_row('2', id=2, labels=['car'], region=at(1)), edited('3', {'labels': ['van']}, id=3, labels=['truck'], region=at(2)), imported_row('4', id=4, labels=['bus'], region=at(3))]
  same = [said('car', x=1, id=3), said('van', x=2, id=4), said('bus', x=3, id=5)]
  plan = planned(same, imported)
  # nothing changes, the correction stays, and the next import knows them by their new ids
  assert (plan.unchanged, [a['id'] for a in plan.kept], sorted(plan.new_ids)) == (2, [3], [(2, '3'), (3, '4'), (4, '5')]) and not (plan.add or plan.update or plan.delete or plan.restore)
  # with a new one, and one that has another label: at the same place, it's the same one
  plan = planned([*same[:2], said('tram', x=3, id=5), said('car', x=9, id=6)], imported)
  assert [(a['id'], v['labels']) for a, v in plan.update] == [(4, ['tram'])] and [new['external_id'] for new in plan.add] == ['6'] and not plan.delete
  # the corrected one isn't in the file anymore, and another one took its id: both are there
  plan = planned([said('car', x=1, id=2), said('bus', x=3, id=3)], imported)
  assert [a['id'] for a in plan.kept] == [3] and plan.unchanged == 2 and not plan.add and sorted(plan.new_ids) == [(3, 'was:3'), (4, '3')]
  # what someone deleted doesn't come back with another id
  plan = planned([said(id=7)], [imported_row('1', version=2, deleted_at=DATE)])
  assert len(plan.kept) == 1 and not plan.add and plan.new_ids == [(40, '7')]
  # ids that stay: one that moved is the same one, corrected or not
  assert [a['id'] for a, _ in planned([said('car', x=50, id=2), said('van', x=2, id=3), said('bus', x=3, id=4)], imported).update] == [2]
  plan = planned([said('car', x=1, id=2), said('van', x=60, id=3), said('bus', x=3, id=4)], imported)
  assert [a['id'] for a in plan.kept] == [3] and not (plan.add or plan.delete)


def test_an_import_with_the_correction_people_made():
  """Someone fixed a label in QA-Board and in the file, that has no ids: it's one box, not two"""
  first = planned([said('car'), said('car', x=50)]).add
  rows = [edited(first[0]['external_id'], {'labels': ['car']}, id=1, labels=['person'], region=first[0]['region']), imported_row(first[1]['external_id'], id=2, region=first[1]['region'])]
  plan = planned([said('person'), said('car', x=50)], rows)
  assert [a['id'] for a in plan.follow] == [1] and plan.unchanged == 2 and not (plan.add or plan.delete or plan.kept)
  # another label than theirs: theirs stays
  plan = planned([said('bus'), said('car', x=50)], rows)
  assert [a['id'] for a in plan.kept] == [1] and not (plan.add or plan.delete)


def test_what_is_a_change_in_an_import():
  assert planned([{**said(id=1), 'attributes': {'a': 1}}], [imported_row('1', attributes={'a': True})]).update
  assert not planned([{**said(id=1), 'attributes': {'a': 1.0}}], [imported_row('1', attributes={'a': 1})]).update
  assert not planned([{**said(id=1), 'labels': ['red', 'car']}], [imported_row('1', labels=['car', 'red'])]).update


def test_many_identical_boxes_without_ids():
  import time
  start = time.monotonic()
  first = planned([said()] * 10_000).add
  assert len({new['external_id'] for new in first}) == 10_000
  assert planned([said()] * 10_000, [imported_row(new['external_id'], id=i, region=new['region']) for i, new in enumerate(first)]).unchanged == 10_000
  # it took 15 s, in proportion to their square
  assert time.monotonic() - start < 10


def test_imports_without_ids():
  first = planned([said(), said(), said('bus')])
  ids = [new['external_id'] for new in first.add]
  assert len(set(ids)) == 3 and all(i.startswith('auto:') for i in ids) and ids[1] == f"{ids[0]}-2"
  # the same file again changes nothing, whatever the order
  imported = [imported_row(new['external_id'], id=i, region=new['region'], labels=new['labels']) for i, new in enumerate(first.add)]
  again = planned([said('bus'), said(), said()], imported)
  assert again.unchanged == 3 and not (again.add or again.delete)
  # one that moved is another one
  moved = planned([said('bus', x=11), said(), said()], imported)
  assert (len(moved.add), len(moved.delete), moved.unchanged) == (1, 1, 2)


def test_imports_that_are_refused():
  from backend.inputs.annotation_imports import clean_import, MAX_IMPORTED
  from backend.inputs.annotations import AnnotationError
  read = lambda annotations: clean_import({'inputs': [{'input': 5, 'annotations': annotations}]})[0][0]
  # one that's wrong doesn't refuse the others
  of_input = read([said(id=1), said(id=2, x=-3), {'id': 3, 'label': 'car', 'region': REGION}, 'x', said(), said(id=True)])
  assert [(r['input'], r['id'], r['index']) for r in of_input.refused] == [(5, '2', 1), (5, '3', 2), (5, None, 3), (5, None, 5)]
  assert 'Unknown keys: label' in of_input.refused[1]['error'] and len(of_input.annotations) == 2
  # nor deletes what's there of it
  assert not planned([said(id=1)], [imported_row('1')], refused=['1']).delete
  for body in ({}, {'inputs': [5]}, {'inputs': [{'input': 5}]}, {'inputs': [{'input': 'x', 'annotations': []}]}, {'inputs': [{'input': 5, 'annotations': []}] * 2},
               {'inputs': [{'input': 5, 'annotations': [said(id=1), said(id='1')]}]}, {'inputs': [], 'method': 'magic'}):
    with pytest.raises(AnnotationError):
      clean_import(body)
  with pytest.raises(AnnotationError, match='At most') as error:
    read([{}] * (MAX_IMPORTED + 1))
  assert error.value.status == 413


def do_import(dummy_app, apis, **body):
  body = {'project': 'a', 'set': 'isp/cars', 'inputs': [{'input': 5, 'annotations': [said(id=1)]}], **body}
  return call(dummy_app, apis.api.import_annotations, url='/api/v1/annotations/import', method='POST', json=body)


@pytest.fixture
def importing(apis, monkeypatch):
  apis.sizes = {}
  monkeypatch.setattr(apis.api.catalog, 'image_sizes_of', lambda ids: [{'id': i, 'image_width': w, 'image_height': h} for i, (w, h) in apis.sizes.items()])
  apis.annotations.inputs_seen.side_effect = lambda ids, *args: list(ids)
  apis.annotations.imported_annotations.return_value = []
  apis.annotations.live_counts.return_value = {}
  apis.annotations.set_named.return_value = apis.annotations.set_by_id.return_value = everyones(editors='everyone')
  return apis


def test_import(importing, dummy_app):
  apis = importing
  apis.sizes[5] = (640, 480)
  response = do_import(dummy_app, apis, inputs=[{'input': 5, 'annotations': [said(id=1), said(id=2, x=630)]}])
  answer = response.get_json()
  assert response.status_code == 200, answer
  assert {k: answer[k] for k in ('created', 'added', 'updated', 'deleted', 'unchanged', 'kept')} == {'created': False, 'added': 1, 'updated': 0, 'deleted': 0, 'unchanged': 0, 'kept': 0}
  assert answer['set']['name'] == 'isp/cars' and [(r['input'], r['id'], r['index']) for r in answer['refused']] == [(5, '2', 1)] and 'goes out' in answer['refused'][0]['error']
  set_id, new, method, user_id = apis.annotations.add_imported.call_args[0]
  assert (set_id, method, user_id) == (7, 'import', 2) and new[0]['region']['image_width'] == 640
  assert actions(apis) == ['annotation_set.import'] and apis.audited[0][1]['meta'] == {'added': 1, 'updated': 0, 'deleted': 0, 'kept': 0, 'inputs': 1, 'method': 'import'}
  apis.sql.annotations_changed.assert_called_once()
  # nothing changed: nothing to record
  apis.annotations.imported_annotations.return_value = [imported_row('1')]
  assert do_import(dummy_app, apis).get_json()['unchanged'] == 1
  assert len(apis.audited) == 1 and apis.sql.annotations_changed.call_count == 1
  # too many for an input
  apis.annotations.live_counts.return_value = {5: 10_000}
  answer = do_import(dummy_app, apis, inputs=[{'input': 5, 'annotations': [said(id=1), said(id=2)]}])
  assert (answer.status_code, answer.get_json()['reason']) == (413, 'too_many_annotations')
  assert len(apis.audited) == 1


def test_imports_make_their_set(importing, dummy_app):
  apis = importing
  apis.annotations.set_named.return_value = None
  apis.annotations.create_set.return_value = 9
  apis.annotations.set_by_id.return_value = personal(id=9, created_by_id=2)
  answer = do_import(dummy_app, apis, set=' labels / cars ', visibility='personal', color='Tomato', description='d', editors='everyone').get_json()
  assert answer['created'] and apis.annotations.create_set.call_args == (('labels/cars', 'd', 'personal', None, 'creator', 2), {'color': 'tomato', 'scope': ''})
  assert actions(apis) == ['annotation_set.create', 'annotation_set.import']


def test_a_file_thats_all_wrong_makes_no_set(importing, dummy_app):
  importing.annotations.set_named.return_value = None
  answer = do_import(dummy_app, importing, inputs=[{'input': 5, 'annotations': [said(id=1, label='\ud800')]}]).get_json()
  assert (answer['set'], answer['created'], answer['refused'][0]['error']) == (None, False, 'Labels are strings, of valid characters')
  importing.annotations.create_set.assert_not_called()


def test_who_imports(importing, dummy_app):
  apis = importing
  refusal = lambda **body: (lambda r: (r.status_code, r.get_json()['reason']))(do_import(dummy_app, apis, **body))
  for row, expected in ((everyones(), (403, 'not_allowed')), (personal(), (409, 'name_taken')), (everyones(editors='everyone', archived_at=DATE), (409, 'archived_set'))):
    apis.annotations.set_named.return_value = apis.annotations.set_by_id.return_value = row
    assert refusal() == expected
  assert do_import(dummy_app, apis, project='other').status_code == 403
  # someone archived it while this import waited for another one
  apis.annotations.set_named.return_value = everyones(editors='everyone')
  assert refusal() == (409, 'archived_set')
  apis.annotations.inputs_seen.side_effect = lambda ids, *args: []
  assert refusal() == (404, 'input_not_found')
  apis.actor.value = SimpleNamespace(token=object(), has_scope=lambda scope: scope == 'read')
  assert refusal() == (403, 'missing_scope')
  apis.annotations.add_imported.assert_not_called()


def test_sets_with_their_counts(apis, dummy_app):
  apis.annotations.counts_of_sets.return_value = {7: {'count': 3, 'inputs': 2, 'elsewhere': 1, 'changed_at': DATE}}
  apis.annotations.sets_of.return_value = [set_row(), set_row(id=8)]
  ask = lambda query: call(dummy_app, apis.api.list_annotation_sets, url=f'/api/v1/annotation-sets?project=a{query}').get_json()['sets']
  first, second = ask('&counts=1')
  assert (first['count'], first['inputs'], first['elsewhere'], first['changed_at'][:10]) == (3, 2, 1, '2026-11-26') and (second['count'], second['changed_at']) == (0, None)
  assert apis.annotations.counts_of_sets.call_args[0][0] == [7, 8]
  assert 'count' not in ask('')[0] and apis.annotations.counts_of_sets.call_count == 1


def test_the_inputs_with_annotations(apis, dummy_app, monkeypatch):
  apis.annotations.annotated_inputs.return_value = ['aaaaaaaaaaaaaaaa', 'bbbbbbbbbbbbbbbb']
  ask = lambda project='a': call(dummy_app, apis.api.inputs_with_annotations, url=f'/api/v1/inputs/annotated?project={project}')
  assert ask().get_json() == {'inputs': ['aaaaaaaaaaaaaaaa', 'bbbbbbbbbbbbbbbb']}
  assert apis.annotations.annotated_inputs.call_args[0] == (['a'], ['a', 'a/b'], 2)
  monkeypatch.setattr(apis.api, 'MAX_ANNOTATED_INPUTS', 1)
  assert ask().get_json() == {'inputs': None}
  assert ask('other').status_code == 403


def edit(dummy_app, apis, body, annotation_id=40):
  return call(dummy_app, apis.api.edit_annotation, annotation_id, url=f'/api/v1/annotations/{annotation_id}', method='PATCH', json=body)


def test_edit_boxes(apis, dummy_app):
  response = edit(dummy_app, apis, {'version': 3, 'region': {'x': 12, 'y': 20}, 'labels': ['red']})
  assert response.status_code == 200, response.get_json()
  current, action, values, user_id = apis.annotations.change_annotation.call_args[0]
  # only what changed
  assert (current['id'], action, values, user_id) == (40, 'update', {'region': {**REGION, 'x': 12}, 'labels': ['red']}, 2)
  assert apis.annotations.annotation_by_id.call_args_list[0][1] == {'for_update': True}
  (name, *_), kwargs = apis.audited[-1]
  assert name == 'annotation.update' and set(kwargs['changes']) == {'region', 'labels'}
  apis.sql.annotations_changed.assert_called_once_with()
  # what isn't sent stays as it is
  apis.annotations.annotation_by_id.return_value = annotation_row(labels=['car', 'red'], description='n')
  assert edit(dummy_app, apis, {'version': 3, 'labels': ['bus']}).status_code == 200
  assert apis.annotations.change_annotation.call_args[0][2] == {'labels': ['bus']}
  # nothing changed: no new version
  apis.annotations.change_annotation.reset_mock()
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 10}}).status_code == 200
  apis.annotations.change_annotation.assert_not_called()
  assert len(apis.audited) == 2


def test_moved_boxes_are_checked_against_the_inputs_size(apis, dummy_app):
  """Like when it was drawn: an edit that moves it out of the input's recorded size is refused"""
  apis.sql.image_size_of.return_value = (640, 480)
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 600}}).status_code == 200
  response = edit(dummy_app, apis, {'version': 3, 'region': {'x': 611}})
  assert (response.status_code, response.get_json()['reason']) == (400, 'invalid_region')
  # drawn without a size: it gets the input's, and stays inside it
  apis.annotations.annotation_by_id.return_value = annotation_row(region={'x': 10, 'y': 20, 'w': 30, 'h': 40})
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}}).status_code == 200
  assert apis.annotations.change_annotation.call_args[0][2]['region'] == {'type': 'bbox', 'x': 12, 'y': 20, 'w': 30, 'h': 40, 'image_width': 640, 'image_height': 480}
  response = edit(dummy_app, apis, {'version': 3, 'region': {'x': 620}})
  assert (response.status_code, response.get_json()['reason']) == (400, 'invalid_region')
  # drawn on another size than the input's now
  apis.annotations.annotation_by_id.return_value = annotation_row(region={**REGION, 'image_width': 1024, 'image_height': 768})
  response = edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}})
  assert (response.status_code, response.get_json()['reason']) == (400, 'image_size_mismatch')
  # annotations about the whole input have no box to move
  apis.annotations.annotation_by_id.return_value = annotation_row(region=None)
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}}).get_json()['reason'] == 'invalid_region'


def test_edit_intervals(apis, dummy_app):
  time = {'type': 'interval', 'start': 1.5, 'end': 4.0}
  apis.annotations.create_annotation.return_value = 41
  apis.sql.image_size_of.return_value = (640, 480)
  assert add(dummy_app, apis, {'set': 7, 'region': time}).status_code == 201
  assert apis.annotations.create_annotation.call_args[0][2]['region'] == time
  apis.annotations.annotation_by_id.return_value = annotation_row(region=time)
  def moved(region):
    response = edit(dummy_app, apis, {'version': 3, 'region': region})
    return apis.annotations.change_annotation.call_args[0][2]['region'] if response.status_code == 200 else response.get_json()['reason']
  assert moved({'end': 5}) == {**time, 'end': 5.0}
  assert moved({'end': 1}) == 'invalid_region'
  boxed = moved({'x': 10, 'y': 20, 'w': 30, 'h': 40})
  assert boxed == {**time, **REGION, 'type': 'interval'}
  apis.annotations.annotation_by_id.return_value = annotation_row(region=boxed)
  assert moved({'x': None, 'y': None, 'w': None, 'h': None}) == time


def test_the_size_of_videos_recorded_sideways(apis, dummy_app, monkeypatch):
  """Bug: servers recorded the size of phones' videos before they're turned. Boxes drawn on them were refused: it's read again"""
  apis.annotations.create_annotation.return_value = 41
  apis.sql.image_size_of.return_value = (640, 480)
  read, recorded = [], []
  monkeypatch.setattr(apis.inputs, 'probe_image_size', lambda row: read.append(row['path']) or (480, 640))
  monkeypatch.setattr(apis.inputs, 'record_image_size', lambda input_id, size: recorded.append((input_id, size)))
  upright = {'type': 'interval', 'start': 1.0, 'end': 2.0, 'x': 10, 'y': 500, 'w': 30, 'h': 40, 'image_width': 480, 'image_height': 640}
  apis.sql.input_by_id.return_value = {'id': 5, 'database': '/d', 'path': 'phone.mp4'}
  assert add(dummy_app, apis, {'set': 7, 'region': upright}).status_code == 201
  assert (read, recorded) == (['phone.mp4'], [(5, (480, 640))])
  assert apis.annotations.create_annotation.call_args[0][2]['region'] == upright
  # a box that doesn't say its size, and goes out of the one recorded
  box = {key: upright[key] for key in ('x', 'y', 'w', 'h')}
  assert add(dummy_app, apis, {'set': 7, 'region': box}).status_code == 201
  assert apis.annotations.create_annotation.call_args[0][2]['region'] == {**box, 'type': 'bbox', 'image_width': 480, 'image_height': 640}
  assert add(dummy_app, apis, {'set': 7, 'region': {**box, 'y': 620}}).get_json()['reason'] == 'invalid_region'
  del read[1:]
  # another size still isn't the input's
  assert add(dummy_app, apis, {'set': 7, 'region': {**upright, 'image_width': 960, 'image_height': 1280}}).get_json()['reason'] == 'image_size_mismatch'
  # images' are right
  apis.sql.input_by_id.return_value = {'id': 5, 'database': '/d', 'path': 'a.png'}
  assert add(dummy_app, apis, {'set': 7, 'region': upright}).get_json()['reason'] == 'image_size_mismatch'
  assert len(read) == 2


@pytest.mark.parametrize('recorded', [(640, 480), (480, 640)])
def test_boxes_saved_on_a_video_recorded_sideways_can_be_moved(apis, dummy_app, monkeypatch, recorded):
  """Bug: once the video's size was right, moving a box saved with the wrong one was refused"""
  apis.sql.image_size_of.return_value = recorded
  apis.sql.input_by_id.return_value = {'id': 5, 'database': '/d', 'path': 'phone.mp4'}
  monkeypatch.setattr(apis.inputs, 'probe_image_size', lambda row: (480, 640))
  saved = {'type': 'interval', 'start': 1.0, 'end': 2.0, 'x': 10, 'y': 20, 'w': 30, 'h': 40, 'image_width': 640, 'image_height': 480}
  apis.annotations.annotation_by_id.return_value = annotation_row(region=saved)
  def moved(region):
    response = edit(dummy_app, apis, {'version': 3, 'region': region})
    return apis.annotations.change_annotation.call_args[0][2]['region'] if response.status_code == 200 else response.get_json()['reason']
  size = {'image_width': 480, 'image_height': 640}
  assert moved({'y': 500, **size}) == {**saved, 'y': 500, **size}
  assert moved({'y': 620, **size}) == 'invalid_region'
  # its times alone: the box stays as it was saved
  assert moved({'end': 3}) == {**saved, 'end': 3.0}
  # a size that isn't the input's is ignored, like before
  assert moved({'x': 11, 'image_width': 960, 'image_height': 1280}) == ('image_size_mismatch' if recorded == (480, 640) else {**saved, 'x': 11})


def test_stale_and_deleted_boxes(apis, dummy_app):
  response = edit(dummy_app, apis, {'version': 2, 'region': {'x': 12}})
  assert (response.status_code, response.get_json()['reason'], response.get_json()['version']) == (409, 'stale_version', 3)
  assert response.get_json()['annotation']['region']['x'] == 10
  assert edit(dummy_app, apis, {'region': {'x': 12}}).get_json()['reason'] == 'version_required'
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 700}}).status_code == 400
  apis.annotations.annotation_by_id.return_value = annotation_row(deleted_at=DATE)
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}}).get_json()['reason'] == 'deleted'
  apis.annotations.change_annotation.assert_not_called()
  # someone else's personal set
  apis.annotations.annotation_by_id.return_value = annotation_row()
  apis.annotations.set_by_id.return_value = personal()
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}}).status_code == 404
  # the input isn't seen from the set's project anymore (its subproject is private)
  apis.annotations.set_by_id.return_value = set_row()
  apis.sql.inputs_outside.return_value = [5]
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}}).status_code == 404


def test_delete_and_restore(apis, dummy_app):
  delete = lambda url: call(dummy_app, apis.api.delete_annotation, 40, url=url, method='DELETE')
  assert delete('/api/v1/annotations/40').get_json()['reason'] == 'version_required'
  assert delete('/api/v1/annotations/40?version=2').get_json()['reason'] == 'stale_version'
  assert delete('/api/v1/annotations/40?version=3').status_code == 200
  assert apis.annotations.change_annotation.call_args[0][1:] == ('delete', {}, 2)
  apis.annotations.annotation_by_id.return_value = annotation_row(deleted_at=DATE, version=4)
  assert delete('/api/v1/annotations/40?version=4').get_json()['reason'] == 'already_deleted'
  restore = lambda body: call(dummy_app, apis.api.restore_annotation, 40, url='/api/v1/annotations/40/restore', method='POST', json=body)
  assert restore({'version': 3}).get_json()['reason'] == 'stale_version'
  assert restore(None).status_code == 200
  assert apis.annotations.change_annotation.call_args[0][1:] == ('restore', {}, 2)
  assert actions(apis) == ['annotation.delete', 'annotation.restore']
  apis.annotations.annotation_by_id.return_value = annotation_row()
  assert restore({}).get_json()['reason'] == 'not_deleted'
  # viewers don't
  apis.annotations.set_by_id.return_value = set_row(project_id='a/b')
  assert delete('/api/v1/annotations/40?version=3').status_code == 403


def test_history(apis, dummy_app):
  apis.annotations.history.return_value = [
    {'version': 2, 'action': 'update', 'changed_at': DATE, 'before': {'labels': ['car']}, 'after': {'labels': ['bus']},
     'changed_by_id': 2, 'changed_by_user_name': 'bob', 'changed_by_full_name': 'Bob B'},
    {'version': 1, 'action': 'create', 'changed_at': DATE, 'before': None, 'after': {'labels': ['car']},
     'changed_by_id': None, 'changed_by_user_name': None, 'changed_by_full_name': None},
  ]
  data = call(dummy_app, apis.api.annotation_history, 40, url='/api/v1/annotations/40/history').get_json()
  assert data['changes'] == [
    {'version': 2, 'action': 'update', 'changed_by': {'id': 2, 'public_id': None, 'user_name': 'bob', 'full_name': 'Bob B'}, 'changed_at': '2026-11-26T10:30:00Z', 'before': {'labels': ['car']}, 'after': {'labels': ['bus']}},
    {'version': 1, 'action': 'create', 'changed_by': None, 'changed_at': '2026-11-26T10:30:00Z', 'before': None, 'after': {'labels': ['car']}},
  ]
  apis.annotations.annotation_by_id.return_value = None
  assert call(dummy_app, apis.api.annotation_history, 40, url='/api/v1/annotations/40/history').status_code == 404
  apis.annotations.annotation_by_id.return_value = annotation_row()
  # a project bob doesn't read: as if it didn't exist
  apis.annotations.set_by_id.return_value = set_row(project_id='other')
  assert call(dummy_app, apis.api.annotation_history, 40, url='/api/v1/annotations/40/history').status_code == 404


def test_a_set_of_the_parent_project_is_written_from_a_subproject(apis, dummy_app):
  """
  Carol reads a/b but not a: a set restricted to a is seen from a/b, and written from there when others can edit it (the web app
  sends `project`).
  """
  apis.permissions.allowed = {('a/b', 'project.read')}
  apis.annotations.labels_of_set.return_value = []
  assert call(dummy_app, apis.api.annotation_set_labels, 7, url='/api/v1/annotation-sets/7/labels?project=a/b').status_code == 200
  assert call(dummy_app, apis.api.annotation_set_labels, 7, url='/api/v1/annotation-sets/7/labels').status_code == 404
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}, 'project': 'a/b'}).status_code == 200
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}}).status_code == 404
  assert call(dummy_app, apis.api.annotation_history, 40, url='/api/v1/annotations/40/history?project=a/b').status_code == 200
  response = call(dummy_app, apis.api.delete_annotation, 40, url='/api/v1/annotations/40?version=3&project=a/b', method='DELETE')
  assert response.status_code == 200
  apis.annotations.annotation_by_id.return_value = annotation_row(deleted_at=DATE, version=4)
  response = call(dummy_app, apis.api.restore_annotation, 40, url='/api/v1/annotations/40/restore', method='POST', json={'project': 'a/b'})
  assert response.status_code == 200
  apis.annotations.create_annotation.return_value = 41
  response = add(dummy_app, apis, {'set': 7, 'region': {'x': 1, 'y': 2, 'w': 3, 'h': 4}, 'project': 'a/b'})
  assert response.status_code == 201
  # the input must be seen from the project looked from (its runs, its collections)
  assert apis.sql.inputs_outside.call_args[0][1] == ['a/b']
  # nor from a project under which the set isn't
  apis.permissions.allowed.add(('ab', 'project.read'))
  apis.annotations.annotation_by_id.return_value = annotation_row()
  assert edit(dummy_app, apis, {'version': 3, 'region': {'x': 12}, 'project': 'ab'}).status_code == 404


def test_boxes_are_in_the_inputs_pixels(apis, dummy_app):
  """Bug: boxes drawn on a raw's 1024 px preview were saved in the preview's pixels"""
  apis.annotations.create_annotation.return_value = 41
  apis.sql.image_size_of.return_value = (4000, 3000)
  box = {'x': 10, 'y': 20, 'w': 30, 'h': 40}
  # sent in a preview's pixels: refused
  response = add(dummy_app, apis, {'set': 7, 'region': {**box, 'image_width': 1024, 'image_height': 768}})
  assert (response.status_code, response.get_json()['reason']) == (400, 'image_size_mismatch')
  # sent without a size: the input's
  assert add(dummy_app, apis, {'set': 7, 'region': box}).status_code == 201
  region = apis.annotations.create_annotation.call_args[0][2]['region']
  assert (region['image_width'], region['image_height']) == (4000, 3000)
  # outside the input
  response = add(dummy_app, apis, {'set': 7, 'region': {**box, 'x': 3990}})
  assert (response.status_code, response.get_json()['reason']) == (400, 'invalid_region')
  assert add(dummy_app, apis, {'set': 7, 'region': {**box, 'image_width': 4000, 'image_height': 3000}}).status_code == 201


# ==========================================
# The Inputs page
# ==========================================

def test_inputs_filtered_and_counted_by_annotations(apis, dummy_app):
  apis.annotations.sets_of.return_value = [set_row(), set_row(id=8, name='a-first')]
  apis.sql.list_inputs.return_value = {
    "inputs": [{'id': 5, 'database': '/d', 'path': 'x.png', 'data': {}}, {'id': 6, 'database': '/d', 'path': 'y.png', 'data': {}}],
    "total": 2, "databases": [], "folders": [], "annotation_sets": [{"id": 7, "count": 2}, {"id": 8, "count": 1}], "labels": [{"label": "car", "count": 2}],
  }
  apis.annotations.annotation_counts.return_value = {5: 3}
  data = call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&label=%20car%20&has_annotations=1').get_json()
  filters = apis.sql.list_inputs.call_args[0][1]
  assert (filters.annotation_sets, filters.annotation_set, filters.label, filters.has_annotations) == ([7, 8], None, 'car', True)
  assert apis.annotations.sets_of.call_args[0] == (['a'], ['a', 'a/b'], 2)
  assert [i['annotations'] for i in data['inputs']] == [3, 0]
  assert apis.annotations.annotation_counts.call_args[0] == ([5, 6], [7, 8])
  # by name
  assert data['annotation_sets'] == [{'id': 8, 'public_id': None, 'name': 'a-first', 'count': 1}, {'id': 7, 'public_id': None, 'name': 'isp/cars', 'count': 2}]
  assert data['labels'] == [{'label': 'car', 'count': 2}]

  # one set: its annotations are counted
  call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&annotation_set=8')
  assert apis.sql.list_inputs.call_args[0][1].annotation_set == 8
  assert apis.annotations.annotation_counts.call_args[0] == ([5, 6], [8])
  # an archived one, seen from the project: counted too
  apis.annotations.set_by_id.return_value = set_row(id=9, archived_at=DATE)
  call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&annotation_set=9&fields=id')
  assert apis.sql.list_input_ids.call_args[0][1].annotation_sets == [7, 8, 9]
  # not seen from the project
  apis.annotations.set_by_id.return_value = set_row(id=9, project_id='a/b')
  response = call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&annotation_set=9')
  assert (response.status_code, response.get_json()['reason']) == (404, 'annotation_set_not_found')
  apis.annotations.set_by_id.return_value = personal(id=9)
  assert call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&annotation_set=9').status_code == 404
  assert call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&annotation_set=x').status_code == 400


def test_runs_say_which_input_they_used():
  """
  The run viewers ask for the annotations of a run's input by its public id (GET /inputs/<test_input_public_id>/annotations):
  not its integer id, which servers hiding them would look up for each run (the history page has 25k)
  """
  import pathlib
  source = (pathlib.Path(__file__).resolve().parent.parent / 'backend' / 'models' / 'Output.py').read_text()
  serializer = source[source.index('def serialize_output('):source.index('def outputs_of_batches(')]
  assert "'test_input_public_id': columns.get('test_input_public_id')" in serializer and "'test_input_id'" not in serializer
  assert "columns['test_input_public_id'] = public_ids.get(columns['test_input_id'])" in source


def test_the_dates_of_sets():
  from backend.inputs.annotations import name_and_date, AnnotationError
  now = datetime.datetime(2027, 9, 14, 12, 30)
  dated = lambda text: name_and_date(text, now)
  assert dated(' labels / cars ') == ('labels/cars', None)
  # all of that day. In UTC, or with a time zone
  assert dated('labels/cars@2027-09-13') == ('labels/cars', datetime.datetime(2027, 9, 13, 23, 59, 59, 999999))
  for text in ('2027-09-13T14:05Z', '2027-09-13 14:05', '2027-09-13T17:05:00+03:00', '2027-09-13T14:05:00.000000Z'):
    assert dated(f'noise/*@{text}') == ('noise/*', datetime.datetime(2027, 9, 13, 14, 5)), text
  assert dated('x@2027-09-14T12:30')[1] == now
  for wrong in ('x@', 'x@3', 'x@latest', 'x@2027-9-1', 'x@2027-02-30', 'x@2027-09-13T25:00', 'x@20270913', 'x@2027-W37-1', 'x@2027-09-13@2027-09-13', 'x@0001-01-01T00:00+10:00'):
    with pytest.raises(AnnotationError, match='write a date') as e:
      dated(wrong)
    assert e.value.reason == 'invalid_date'
  # what can still change isn't a date to keep: it says what to write
  with pytest.raises(AnnotationError, match=r"isn't over yet.*x@2027-09-14T12:30Z"):
    dated('x@2027-09-14')
  for future in ('x@2027-09-15', 'x@2027-09-14T12:31', 'x@9999-12-31'):
    with pytest.raises(AnnotationError, match='in the future'):
      dated(future)


def test_choose_sets_as_they_were():
  from backend.inputs.annotations import choose_sets, AnnotationError
  day = lambda n: datetime.datetime(2027, 9, n)
  now = day(28)
  rows = [everyones(id=1, name='labels/cars', created_at=day(1)), everyones(id=2, name='noise/old', created_at=day(1), archived_at=day(10)), everyones(id=3, name='noise/new', created_at=day(10)),
          everyones(id=4, name='moved', created_at=day(1), public_id='uri77krxte74puod'), set_row(id=5, name='noise/mine', created_at=day(1), visibility='personal')]
  had = lambda id, set_id, name, since, until=None: {'id': id, 'set_id': set_id, 'scope': '', 'name': name, 'since': since, 'until': until}
  names = [had(1, 1, 'labels/cars', day(1)), had(2, 2, 'noise/old', day(1)), had(3, 3, 'noise/new', day(10)), had(4, 4, 'noise/moved', day(1), day(20)), had(5, 4, 'moved', day(8)),
           had(6, 5, 'noise/mine', day(1)), had(7, 3, 'noise/moved', day(20)), had(8, 99, 'secret', day(1), day(15)), had(9, 1, 'secret', day(15))]
  def chosen(*asked, personal_sets='named'):
    found, missing = choose_sets(rows, list(asked), personal_sets, {'noise/moved': 3, 'secret': 1}, names, now)
    return {row['id']: row['at'].day if row.get('at') else None for row in found}, missing
  assert chosen('labels/cars@2027-09-05') == ({1: 5}, []) and chosen('labels/cars') == ({1: None}, [])
  # a pattern: not those made since, but those archived or renamed since
  assert chosen('noise/*@2027-09-05')[0] == {2: 5, 4: 5} and chosen('noise/*@2027-09-12')[0] == {3: 12} and chosen('noise/*')[0] == {3: None}
  assert chosen('noise/*@2027-09-05', personal_sets='all')[0] == {2: 5, 4: 5, 5: 5}
  # a name leads to who had it, even when it's a set one doesn't see
  assert chosen('noise/moved@2027-09-05')[0] == {4: 5} and chosen('noise/moved@2027-09-25')[0] == {3: 25} and chosen('noise/moved')[0] == {3: None}
  assert chosen('secret@2027-09-05') == ({}, ['secret@2027-09-05']) and chosen('secret@2027-09-16')[0] == {1: 16}
  # a name it took since
  assert chosen('moved@2027-09-05')[0] == {4: 5} and chosen('uri77krxte74puod@2027-09-05')[0] == {4: 5}
  # what's said of one set wins over patterns
  assert chosen('*@2027-09-05', 'labels/cars')[0] == {1: None, 2: 5, 4: 5} and chosen('labels/cars@2027-09-05', 'labels/*')[0] == {1: 5}
  for asked in (['labels/cars@2027-09-05', 'labels/cars'], ['labels/*@2027-09-05', 'labels/*@2027-09-06']):
    with pytest.raises(AnnotationError, match='two dates'):
      chosen(*asked)
  # not made yet: a wrong year isn't an empty set
  with pytest.raises(AnnotationError, match="didn't exist yet, it was made on 2027-09-10") as e:
    chosen('noise/new@2026-09-12')
  assert e.value.reason == 'invalid_date'
  assert chosen('labels/*@2026-09-12') == ({}, ['labels/*@2026-09-12'])


def test_find_annotations_as_they_were(apis, dummy_app):
  apis.annotations.sets_of.return_value = [set_row(created_at=DATE), everyones(id=8, name='noise/hum')]
  apis.annotations.find_annotations.return_value = [found_row()]
  assert find(apis, dummy_app, sets=['isp/cars@2026-12-01', 'noise/hum']).status_code == 200
  assert apis.annotations.find_annotations.call_args[1]['at'] == {7: datetime.datetime(2026, 12, 1, 23, 59, 59, 999999)}
  # sets that were emptied since are looked for only then
  assert apis.annotations.sets_of.call_args[1]['emptied'] is True
  find(apis, dummy_app, sets=['isp/cars'])
  assert apis.annotations.sets_of.call_args[1]['emptied'] is False and 'at' not in apis.annotations.find_annotations.call_args[1]
  for wrong in ('isp/cars@3', 'isp/cars@2999-01-01', 'isp/cars@2001-01-01'):
    refused = find(apis, dummy_app, sets=[wrong])
    assert (refused.status_code, refused.get_json()['reason']) == (400, 'invalid_date'), wrong
