"""
The SQL of annotations of inputs (backend/inputs/annotation_catalog.py), the Inputs page's filters by annotations, the sizes of inputs and
the regions of collections' members (backend/inputs/catalog.py), on a real PostgreSQL: set QABOARD_TEST_DATABASE_URL.
Same temporary tables as test_input_catalog.py, in a transaction that is rolled back.
"""
import datetime
from types import SimpleNamespace

import pytest

from backend.inputs import catalog, annotation_catalog as annotations
from backend.inputs.catalog import InputFilters
from .test_input_catalog import db, inputs, people, one, add_input, add_run, NOW, paths


def box(x=10, y=20, w=30, h=40, labels=(), description='', image_width=None, image_height=None, **values):
  region = {'x': x, 'y': y, 'w': w, 'h': h, **({'image_width': image_width, 'image_height': image_height} if image_width else {})}
  return {'region': region, 'labels': list(labels), 'description': description, 'method': 'manual', **values}


def labelled(*labels, description=''):
  return box(labels=labels, description=description)


def make_set(name, visibility='everyone', project_id=None, user_id=1, editors='creator', description=''):
  return annotations.create_set(name, description, visibility, project_id, editors, user_id, NOW)


@pytest.fixture
def sets(db, inputs, people):
  """a's sets cars and night (alice's), a/b's own, bob's personal one, and ab's (not a's ancestor)"""
  return SimpleNamespace(
    cars=make_set('isp/cars', 'project', 'a', description='Cars'),
    night=make_set('night', 'project', 'a'),
    sub=make_set('b-only', 'project', 'a/b', user_id=2),
    bobs=make_set('sandbox', 'personal', user_id=2),
    ab=make_set('elsewhere', 'project', 'ab'),
  )


names = lambda rows: [r['name'] for r in rows]


def test_sets_listed_in_a_project(db, inputs, sets):
  # restricted to a project or its ancestors, and personal ones, their creator's only
  scope = ['a', 'a/b']
  assert names(annotations.sets_of(['a/b', 'a'], ['a/b'], user_id=1)) == ['b-only', 'isp/cars', 'night']
  assert names(annotations.sets_of(['a/b', 'a'], ['a/b'], user_id=2)) == ['b-only', 'isp/cars', 'night', 'sandbox']
  assert names(annotations.sets_of(['a'], scope)) == ['isp/cars', 'night']
  # seen from everywhere: one's own, and those with annotations on the project's inputs, not all the server's
  shared = make_set('noise/flat', user_id=2)
  assert 'noise/flat' in names(annotations.sets_of(['c'], ['c'], user_id=2))
  assert 'noise/flat' not in names(annotations.sets_of(['a'], scope, user_id=1))
  first = annotations.create_annotation(shared, inputs.street, box(), 2, NOW)
  assert 'noise/flat' in names(annotations.sets_of(['a'], scope, user_id=1)) and 'noise/flat' in names(annotations.sets_of(['a'], scope))
  assert names(annotations.sets_of(['c'], ['c'], user_id=1)) == []
  annotations.change_annotation(annotations.annotation_by_id(first), 'delete', {}, 2, NOW)
  assert 'noise/flat' not in names(annotations.sets_of(['a'], scope, user_id=1))
  bobs = annotations.set_by_id(sets.bobs, for_update=True)
  assert (bobs['visibility'], bobs['shared'], bobs['project_id'], bobs['editors']) == ('personal', False, None, 'creator')
  assert annotations.set_by_id(999) is None


def test_sets_whose_first_annotations_are_elsewhere(db, inputs, people, monkeypatch):
  """A few annotations at each end of a set say who uses it; when they don't, the others are looked at"""
  scope = ['a', 'a/b']
  uses = lambda **kwargs: annotations.used_sets([shared, empty, small], scope, **kwargs)
  before = [add_input(db.cursor, f'c/before{i}.png') for i in range(4)]
  mine = add_input(db.cursor, 'c/mine.png')
  after = [add_input(db.cursor, f'c/after{i}.png') for i in range(4)]
  for input_id in (*before, *after):
    add_run(db.cursor, 'c', input_id)
  add_run(db.cursor, 'a/b', mine)
  shared, empty, small = make_set('shared', user_id=2), make_set('empty', user_id=2), make_set('small', user_id=2)
  for input_id in (*before, *after):
    annotations.create_annotation(shared, input_id, box(), 2, NOW)
  annotations.create_annotation(small, before[0], box(), 2, NOW)
  for sample in (1, 2, 3, 100):
    monkeypatch.setattr(annotations, 'SET_SAMPLE', sample)
    assert uses() == uses(emptied=True) == set()
  there = annotations.create_annotation(shared, mine, box(), 2, NOW)
  for sample in (1, 2, 3, 100):
    monkeypatch.setattr(annotations, 'SET_SAMPLE', sample)
    assert uses() == uses(emptied=True) == {shared} and annotations.is_used_by(shared, scope)
    assert names(annotations.sets_of(['a'], scope, user_id=1)) == ['shared'] and names(annotations.sets_of(['ab'], ['ab'], user_id=1)) == []
  annotations.change_annotation(annotations.annotation_by_id(there), 'delete', {}, 2, NOW)
  for sample in (1, 2, 3, 100):
    monkeypatch.setattr(annotations, 'SET_SAMPLE', sample)
    assert uses() == set() and uses(emptied=True) == {shared}
  assert annotations.used_sets([], scope) == set()


def test_who_sees_a_set_in_sql_and_in_python(db, inputs, people):
  """annotation_catalog.VISIBLE and annotations.sees are the same rule"""
  from backend.access.policy import prefixes
  from backend.inputs.annotations import sees
  for visibility, project in (('everyone', None), ('project', 'a'), ('project', 'a/b'), ('project', 'ab'), ('personal', None)):
    set_id = make_set(f"{visibility}-{project}".replace('/', '-'), visibility, project, user_id=2)
    annotations.create_annotation(set_id, inputs.street, box(), 2, NOW)
  # made before sets were seen from everywhere: personal, from a project
  db.cursor.execute("UPDATE annotation_sets SET project_id = 'a' WHERE visibility = 'personal'")
  every = [annotations.set_by_id(row['id']) for row in catalog.rows_of("SELECT id FROM annotation_sets", {})]
  for project in ('a', 'a/b', 'ab', 'c'):
    for user_id in (None, 1, 2):
      found = annotations.sets_on_input(inputs.street, prefixes(project), user_id)
      assert {s['id'] for s in found} == {s['id'] for s in every if sees(s, project, user_id)}, (project, user_id)
  assert names(annotations.sets_on_input(inputs.street, ['c'], 1)) == ['everyone-None']


def test_rename_restrict_archive_and_names(db, sets):
  # names are unique, whoever sees the set
  assert annotations.set_named('night', '')['id'] == sets.night and annotations.set_named('night', '', except_id=sets.night) is None
  assert annotations.set_named('sandbox', '')['id'] == sets.bobs and annotations.set_named('other', '') is None
  assert annotations.set_with_case('Night', '')['id'] == sets.night and annotations.set_with_case('night', '') is None and annotations.set_with_case('NIGHT', '', except_id=sets.night) is None
  # but where namespaces don't share their inputs: each has its names
  elsewhere = annotations.create_set('night', '', 'everyone', None, False, 1, NOW, scope='ns/z')
  assert annotations.set_named('night', 'ns/z')['id'] == elsewhere and annotations.set_named('night', '')['id'] == sets.night
  for again in (('night', 'project', 'a'), ('night',), ('sandbox', 'personal', None, 1), ('sandbox', 'project', 'ab')):
    db.cursor.execute("SAVEPOINT s")
    with pytest.raises(Exception, match='duplicate key'):
      make_set(*again)
    db.cursor.execute("ROLLBACK TO SAVEPOINT s")
  later = NOW + datetime.timedelta(hours=1)
  annotations.update_set(sets.night, {'name': 'night/street', 'description': 'Lights', 'archived': True}, later)
  row = annotations.set_by_id(sets.night)
  assert (row['name'], row['description'], row['archived_at'], row['updated_at']) == ('night/street', 'Lights', later, later)
  assert names(annotations.sets_of(['a'], ['a'])) == ['isp/cars']
  assert names(annotations.sets_of(['a'], ['a'], archived=True)) == ['isp/cars', 'night/street']
  # archiving again keeps the date
  annotations.update_set(sets.night, {'archived': True}, later + datetime.timedelta(hours=1))
  assert annotations.set_by_id(sets.night)['archived_at'] == later
  annotations.update_set(sets.night, {'archived': False}, NOW)
  assert annotations.set_by_id(sets.night)['archived_at'] is None
  # who sees it: `shared` and the project follow the visibility
  def shape(set_id):
    row = annotations.set_by_id(set_id)
    return row['visibility'], row['shared'], row['project_id'], row['editors']
  annotations.update_set(sets.bobs, {'visibility': 'project', 'project_id': 'a', 'editors': 'everyone'}, NOW)
  assert shape(sets.bobs) == ('project', True, 'a', 'everyone')
  annotations.update_set(sets.bobs, {'visibility': 'everyone', 'project_id': None}, NOW)
  assert shape(sets.bobs) == ('everyone', True, None, 'everyone')
  annotations.update_set(sets.bobs, {'visibility': 'personal', 'project_id': None, 'editors': 'creator'}, NOW)
  assert shape(sets.bobs) == ('personal', False, None, 'creator')
  annotations.update_set(sets.night, {'color': '#e5484d'})
  assert annotations.set_by_id(sets.night)['color'] == '#e5484d'
  annotations.update_set(sets.night, {'color': None})
  assert annotations.set_by_id(sets.night)['color'] is None
  annotations.update_set(sets.night, {})
  # a visibility that doesn't follow the others: refused
  for wrong in ("visibility = 'personal'", "visibility = 'everyone'", "project_id = NULL"):
    db.cursor.execute("SAVEPOINT s")
    with pytest.raises(Exception, match='ck_annotation_sets_visibility'):
      db.cursor.execute(f"UPDATE annotation_sets SET {wrong} WHERE id = %s", (sets.night,))
    db.cursor.execute("ROLLBACK TO SAVEPOINT s")


def test_annotated_inputs_and_annotators(db, inputs, sets):
  db.cursor.execute("UPDATE test_inputs SET public_id = 'input-' || id")
  everyone = make_set('noise/flat', user_id=2)
  annotations.create_annotation(everyone, inputs.street, box(), 1, NOW)
  annotations.create_annotation(everyone, inputs.street, box(), 2, NOW)
  annotations.create_annotation(everyone, inputs.rain1, box(), 2, NOW)
  annotations.create_annotation(sets.cars, inputs.rain2, box(), 1, NOW)
  annotations.create_annotation(sets.bobs, inputs.other, box(), 2, NOW)
  found = lambda projects, scope, user_id=1, limit=100: sorted(annotations.annotated_inputs(projects, scope, user_id, limit))
  ids = lambda *of: sorted(f'input-{i}' for i in of)
  assert found(['a'], ['a', 'a/b']) == ids(inputs.street, inputs.rain1, inputs.rain2)
  # not those of a's set from another project, nor inputs that the project doesn't use
  assert found(['c'], ['a']) == ids(inputs.street, inputs.rain1) and found(['c'], ['c']) == []
  assert len(found(['a'], ['a'], limit=1)) == 1
  assert [(row['created_by_user_name'], row['count']) for row in annotations.annotators(everyone)] == [('bob', 2), ('alice', 1)]


def test_annotations_and_their_history(db, inputs, sets):
  first = annotations.create_annotation(sets.cars, inputs.street, box(labels=['car', 'red'], description='Zoé', color='tomato', attributes={'score': 0.5}, image_width=640, image_height=480), 1, NOW)
  second = annotations.create_annotation(sets.cars, inputs.street, box(x=0, method='model:yolo'), 2, NOW)
  annotations.create_annotation(sets.night, inputs.street, box(), 1, NOW)
  annotations.create_annotation(sets.cars, inputs.rain1, box(), 1, NOW)

  found = annotations.annotations_of_input(inputs.street, [sets.cars])
  assert [f['id'] for f in found] == [first, second]
  f = found[0]
  assert (f['region'], f['labels'], f['description'], f['color'], f['attributes'], f['method'], f['version']) == (
    {'x': 10, 'y': 20, 'w': 30, 'h': 40, 'image_width': 640, 'image_height': 480}, ['car', 'red'], 'Zoé', 'tomato', {'score': 0.5}, 'manual', 1)
  assert (f['created_by_user_name'], f['updated_by_user_name'], f['created_at'], f['deleted_at']) == ('alice', 'alice', NOW, None)
  assert [found[1][key] for key in ('method', 'labels', 'description', 'color', 'attributes')] == ['model:yolo', [], '', None, None]
  assert annotations.annotations_of_input(inputs.street, []) == []
  assert {s['id']: s['count'] for s in annotations.sets_on_input(inputs.street, ['a/b', 'a'])} == {sets.cars: 2, sets.night: 1}
  assert annotations.count_live(sets.cars, inputs.street) == 2

  # bob moves it and relabels it
  later = NOW + datetime.timedelta(minutes=5)
  current = annotations.annotation_by_id(first, for_update=True)
  moved = {**current['region'], 'x': 12}
  assert annotations.change_annotation(current, 'update', {'region': moved, 'labels': ['car'], 'description': '', 'color': None, 'attributes': None}, 2, later) == 2
  f = annotations.annotation_by_id(first)
  assert (f['region']['x'], f['labels'], f['description'], f['color'], f['attributes'], f['version'], f['updated_by_user_name'], f['updated_at'], f['created_by_user_name']) == (12, ['car'], '', None, None, 2, 'bob', later, 'alice')
  # a change from a version read before: refused, nothing written
  with pytest.raises(LookupError):
    annotations.change_annotation(current, 'update', {'labels': ['bus']}, 2, later)
  assert annotations.annotation_by_id(first)['labels'] == ['car']

  # deleted: hidden, kept
  annotations.change_annotation(f, 'delete', {}, 1, later)
  assert [x['id'] for x in annotations.annotations_of_input(inputs.street, [sets.cars])] == [second]
  assert annotations.annotation_by_id(first)['deleted_at'] == later
  assert annotations.count_live(sets.cars, inputs.street) == 1
  annotations.change_annotation(annotations.annotation_by_id(first), 'restore', {}, 1, later)
  assert annotations.annotation_by_id(first)['deleted_at'] is None

  changes = annotations.history(first)
  assert [(c['version'], c['action'], c['changed_by_user_name']) for c in changes] == [(4, 'restore', 'alice'), (3, 'delete', 'alice'), (2, 'update', 'bob'), (1, 'create', 'alice')]
  update, create = changes[2], changes[3]
  assert create['before'] is None
  assert create['after'] == {'region': {'x': 10, 'y': 20, 'w': 30, 'h': 40, 'image_width': 640, 'image_height': 480}, 'labels': ['car', 'red'],
                             'description': 'Zoé', 'color': 'tomato', 'attributes': {'score': 0.5}, 'method': 'manual'}
  assert update['before'] == create['after']
  assert update['after'] == {**create['after'], 'region': moved, 'labels': ['car'], 'description': '', 'color': None, 'attributes': None}
  assert annotations.history(999) == []


def test_labels_for_autocomplete(db, inputs, sets):
  for labels in (('car', 'red car'), ('car',), ('truck', 'scar'), ('bus',)):
    annotations.create_annotation(sets.cars, inputs.street, labelled(*labels), 1, NOW)
  deleted = annotations.create_annotation(sets.cars, inputs.street, labelled('bus'), 1, NOW)
  annotations.change_annotation(annotations.annotation_by_id(deleted), 'delete', {}, 1, NOW)
  annotations.create_annotation(sets.night, inputs.street, labelled('car'), 1, NOW)
  # boxes without labels don't count
  annotations.create_annotation(sets.cars, inputs.street, labelled(description='?'), 1, NOW)
  assert annotations.labels_of_set(sets.cars) == [
    {'label': 'car', 'count': 2}, {'label': 'bus', 'count': 1}, {'label': 'red car', 'count': 1}, {'label': 'scar', 'count': 1}, {'label': 'truck', 'count': 1}]
  # those starting with it first, case-insensitively
  assert [label['label'] for label in annotations.labels_of_set(sets.cars, 'CAR')] == ['car', 'red car', 'scar']
  assert annotations.labels_of_set(sets.cars, 'c', limit=1) == [{'label': 'car', 'count': 2}]
  # LIKE's wildcards are searched literally
  assert annotations.labels_of_set(sets.cars, '%') == []
  assert annotations.labels_of_set(sets.sub) == []


def test_deleting_inputs_sets_and_users(db, inputs, sets):
  first = annotations.create_annotation(sets.cars, inputs.ab, box(), 2, NOW)
  annotations.change_annotation(annotations.annotation_by_id(first), 'update', {'labels': ['x']}, 2, NOW)
  db.cursor.execute("UPDATE annotation_sets SET created_by = NULL WHERE created_by = 2")
  db.cursor.execute("DELETE FROM users WHERE id = 2")
  f = annotations.annotation_by_id(first)
  assert (f['created_by_id'], f['updated_by_id']) == (None, None)
  assert annotations.history(first)[0]['changed_by_id'] is None
  # an input deleted: its annotations and their history go
  db.cursor.execute("DELETE FROM input_projects WHERE test_input_id = %s", (inputs.ab,))
  db.cursor.execute("DELETE FROM outputs WHERE test_input_id = %s", (inputs.ab,))
  db.cursor.execute("DELETE FROM test_inputs WHERE id = %s", (inputs.ab,))
  assert annotations.annotation_by_id(first) is None
  assert one(db.cursor, "SELECT count(*) AS n FROM annotation_changes")['n'] == 0
  # a set deleted with its project
  annotations.create_annotation(sets.sub, inputs.b_only, box(), 1, NOW)
  db.cursor.execute("DELETE FROM input_projects WHERE project_id = 'a/b'")
  db.cursor.execute("DELETE FROM ci_commits WHERE project_id = 'a/b'")
  db.cursor.execute("DELETE FROM projects WHERE id = 'a/b'")
  assert annotations.set_by_id(sets.sub) is None
  assert annotations.sets_on_input(inputs.b_only, ['a/b', 'a'], 2) == []


def test_sets_by_ids(db, sets):
  found = annotations.sets_by_ids([sets.cars, sets.bobs, 999])
  assert found == {id: annotations.set_by_id(id) for id in (sets.cars, sets.bobs)} and annotations.sets_by_ids([]) == {}


def test_annotations_by_ref(db, inputs, sets):
  first = annotations.create_annotation(sets.cars, inputs.street, box(), 1, NOW)
  public_id = annotations.annotation_by_id(first)['public_id']
  assert [f['id'] for f in annotations.annotations_by_ref([first])] == [first]
  assert [(f['id'], f['set_id'], f['input_id']) for f in annotations.annotations_by_ref([public_id])] == [(first, sets.cars, inputs.street)]
  # what a collection keeps of the box
  saved = annotations.annotation_by_id(first)
  assert [(f['labels'], f['description'], f['version']) for f in annotations.annotations_by_ref([first])] == [(saved['labels'], saved['description'], saved['version'])]
  assert annotations.annotations_by_ref([]) == [] and annotations.annotations_by_ref([999, 'abcdefghijklmnop']) == []


# The Inputs page

@pytest.fixture
def annotated(db, inputs, sets):
  """street: 2 cars (car, red) + 1 night (car); rain1: 1 car (bus); rain2: 1 deleted car; b_only: 1 in a/b's set; other: bob's"""
  annotations.create_annotation(sets.cars, inputs.street, labelled('car', 'red'), 1, NOW)
  annotations.create_annotation(sets.cars, inputs.street, labelled('car'), 1, NOW)
  annotations.create_annotation(sets.night, inputs.street, labelled('car'), 1, NOW)
  annotations.create_annotation(sets.cars, inputs.rain1, labelled('bus'), 1, NOW)
  deleted = annotations.create_annotation(sets.cars, inputs.rain2, labelled('car'), 1, NOW)
  annotations.change_annotation(annotations.annotation_by_id(deleted), 'delete', {}, 1, NOW)
  annotations.create_annotation(sets.sub, inputs.b_only, labelled('car'), 2, NOW)
  annotations.create_annotation(sets.bobs, inputs.other, labelled('mine'), 2, NOW)
  return sets


def test_annotation_counts_of_a_page(db, inputs, annotated):
  shown = [annotated.cars, annotated.night]
  assert annotations.annotation_counts([inputs.street, inputs.rain1, inputs.rain2, inputs.other], shown) == {inputs.street: 3, inputs.rain1: 1}
  assert annotations.annotation_counts([inputs.street], [annotated.night]) == {inputs.street: 1}
  assert annotations.annotation_counts([], shown) == {} and annotations.annotation_counts([inputs.street], []) == {}


def test_find_annotations(db, inputs, annotated):
  sets = [annotated.cars, annotated.night, annotated.sub]
  # on an input that a doesn't see
  hidden = annotations.create_annotation(annotated.cars, inputs.ab, labelled('car'), 1, NOW)
  def found(sets=sets, scope=('a', 'a/b'), projects=('a',), **kwargs):
    rows = annotations.find_annotations(sets, scope, projects, **kwargs)
    return None if rows is None else [(r['input_id'], r['set_id'], r['labels'][0]) for r in rows]
  everything = [(inputs.b_only, annotated.sub, 'car'), (inputs.rain1, annotated.cars, 'bus'),
                (inputs.street, annotated.cars, 'car'), (inputs.street, annotated.cars, 'car'), (inputs.street, annotated.night, 'car')]
  assert found() == everything
  assert found(sets=[annotated.night]) == everything[-1:] and found(sets=[]) == []
  # any of the labels, the first or another
  assert found(labels=['red', 'bus']) == everything[1:3] and found(labels=['re']) == []
  assert found(scope=['a']) == everything[1:]
  assert found(input_ids=[inputs.rain1, inputs.rain2]) == everything[1:2] and found(input_ids=[]) == []
  row = annotations.find_annotations(sets, ['a'], ['a'], input_ids=[inputs.rain1])[0]
  assert (row['input_database'], row['input_path'], row['set_id']) == ('/data', 'night/rain/1.png', annotated.cars) and 'input_metadata' in row
  # page by page
  pages, after = [], None
  while page := annotations.find_annotations(sets, ['a', 'a/b'], ['a'], after=after, limit=2):
    pages, after = [*pages, *((r['input_id'], r['set_id'], r['labels'][0]) for r in page)], page[-1]['id']
  assert pages == everything
  # a page that ended on an annotation deleted since goes on
  second = annotations.find_annotations(sets, ['a', 'a/b'], ['a'], limit=2)[1]
  annotations.change_annotation(annotations.annotation_by_id(second['id']), 'delete', {}, 1, NOW)
  assert found(after=second['id']) == everything[2:]
  # not an annotation of this request: where its input is isn't said
  assert found(after=hidden) is None and found(after=0) is None
  # unless it's asked for: the API checked who asks
  assert found(input_ids=[inputs.ab]) == [(inputs.ab, annotated.cars, 'car')]


def test_find_annotations_page_by_page(db, inputs, sets):
  """In the order of the inputs' paths (as bytes), whatever the pages' size: the same as sorting them all"""
  paths_of = {}
  for path in ('B/1.png', 'a/1.png', 'a/10.png', 'a/2.png', 'a-1.png', 'é.png'):
    for database in ('/data', '/data/a'):
      input_id = add_input(db.cursor, path, database)
      add_run(db.cursor, 'a', input_id)
      paths_of[input_id] = f'{database}/{path}'
  made = []
  for n in range(3):
    for input_id in reversed(paths_of):
      set_id = [sets.night, sets.cars][n % 2]
      made.append((paths_of[input_id].encode(), input_id, annotations.create_annotation(set_id, input_id, labelled('even' if n % 2 else 'odd'), 1, NOW)))
  shown = [sets.night, sets.cars]
  for limit in (1, 2, 5, 7, 100):
    for labels, expected in ((None, sorted(made)), (['even'], sorted(m for m in made if annotations.annotation_by_id(m[2])['labels'] == ['even']))):
      found, after = [], None
      while page := annotations.find_annotations(shown, ['a', 'a/b'], ['a'], labels=labels, after=after, limit=limit):
        assert len(page) <= limit
        found, after = [*found, *(row['id'] for row in page)], page[-1]['id']
      assert found == [m[2] for m in expected], (limit, labels)


def test_inputs_named_and_seen(db, inputs, annotated):
  street = annotations.inputs_named([('/data', 'night/street.png'), ('/data', 'none.png'), ('/', 'data/night/street.png')], [''])
  assert street == [inputs.street]
  assert annotations.inputs_named([('/data', 'night/street.png')], ['ns/x']) == [] and annotations.inputs_named([], ['']) == []
  assert annotations.inputs_seen([inputs.street, inputs.ab, inputs.b_only], ['a'], ['a']) == [inputs.street]
  assert annotations.inputs_seen([], ['a'], ['a']) == []
  # in a collection that the user sees
  catalog.create_collection('a', 'mine', '', [inputs.ab], '', 1, shared=False)
  assert annotations.inputs_seen([inputs.ab], ['a'], ['a'], 1) == [inputs.ab] and annotations.inputs_seen([inputs.ab], ['a'], ['a'], 2) == []
  annotations.create_annotation(annotated.night, inputs.ab, labelled('car'), 1, NOW)
  assert [[r['input_id'] for r in annotations.find_annotations([annotated.night], ['a'], ['a'], user)] for user in (1, 2)] == [[inputs.ab, inputs.street], [inputs.street]]


def test_sets_on_inputs(db, inputs, annotated):
  found = lambda ids, projects, user_id=None: [r['id'] for r in annotations.sets_on_inputs(ids, projects, user_id)]
  assert found([inputs.street, inputs.rain1, inputs.rain2], ['a']) == [annotated.cars, annotated.night]
  # its only annotation was deleted; another project; someone's own
  assert found([inputs.rain2], ['a']) == [] and found([inputs.street], ['ab']) == []
  assert found([inputs.other], ['a'], 1) == [] and found([inputs.other], ['a'], 2) == [annotated.bobs]


def test_filter_inputs_by_annotations(db, inputs, annotated):
  shown = [annotated.cars, annotated.night, annotated.sub]
  def listed(**kwargs):
    return paths(catalog.list_inputs(['a', 'a/b'], InputFilters(annotation_sets=shown, **kwargs), sort='path'))
  assert listed(has_annotations=True) == [('/data', 'b-only.png'), ('/data', 'night/rain/1.png'), ('/data', 'night/street.png')]
  assert listed(annotation_set=annotated.night) == [('/data', 'night/street.png')]
  assert listed(label='car') == [('/data', 'b-only.png'), ('/data', 'night/street.png')]
  assert listed(label='bus', annotation_set=annotated.night) == []
  assert listed(label='red', has_annotations=True) == [('/data', 'night/street.png')]
  # bob's personal set isn't shown: its annotations don't count
  assert listed(label='mine') == []
  # nothing shown: no annotations
  assert paths(catalog.list_inputs(['a'], InputFilters(has_annotations=True))) == []
  # "Select all matching" has the same filters
  found = catalog.list_input_ids(['a', 'a/b'], InputFilters(annotation_sets=shown, label='car'), sort='path')
  assert found['ids'] == [inputs.b_only, inputs.street]


def test_regions_of_the_inputs_filtered(db, inputs, annotated):
  """What the Inputs page saves as a collection when a set or a label filters it: the regions, not the whole inputs"""
  shown = [annotated.cars, annotated.night, annotated.sub]
  def regions(cap=100, **kwargs):
    found = catalog.list_regions(['a', 'a/b'], InputFilters(annotation_sets=shown, **kwargs), sort='path', cap=cap)
    boxes = annotations.annotations_by_ref([r['region']['annotation']['id'] for r in found['regions']])
    by_id = {box['public_id']: box for box in boxes}
    assert all(r['region'] == {**by_id[r['region']['annotation']['id']]['region'], 'annotation': r['region']['annotation']} for r in found['regions'])
    return [(r['input'], by_id[r['region']['annotation']['id']]['labels'][0]) for r in found['regions']], found['too_many']
  assert regions(annotation_set=annotated.cars) == ([(inputs.rain1, 'bus'), (inputs.street, 'car'), (inputs.street, 'car')], False)
  assert regions(label='car') == ([(inputs.b_only, 'car')] + [(inputs.street, 'car')] * 3, False)
  assert regions(label='red', annotation_set=annotated.cars) == ([(inputs.street, 'car')], False)
  assert regions(label='car', folder='/data/night/rain') == ([], False)
  assert regions(label='car', cap=3) == ([], True)


def test_annotation_facets(db, inputs, annotated):
  shown = [annotated.cars, annotated.night, annotated.sub]
  found = catalog.list_inputs(['a', 'a/b'], InputFilters(annotation_sets=shown))
  assert found['total'] == 5
  assert sorted((g['id'], g['count']) for g in found['annotation_sets']) == sorted([(annotated.cars, 2), (annotated.night, 1), (annotated.sub, 1)])
  assert found['labels'] == [{'label': 'car', 'count': 2}, {'label': 'bus', 'count': 1}, {'label': 'red', 'count': 1}]

  # each facet ignores its own filter, not the others
  found = catalog.list_inputs(['a', 'a/b'], InputFilters(annotation_sets=shown, annotation_set=annotated.cars, label='car'))
  assert found['total'] == 1
  # the sets with car boxes
  assert sorted((g['id'], g['count']) for g in found['annotation_sets']) == sorted([(annotated.cars, 1), (annotated.night, 1), (annotated.sub, 1)])
  # the labels of cars' boxes
  assert found['labels'] == [{'label': 'bus', 'count': 1}, {'label': 'car', 'count': 1}, {'label': 'red', 'count': 1}]
  # the other facets follow the annotations' filters
  assert found['databases'] == [{'database': '/data', 'count': 1}]
  # one match: the folders start at its own folder
  assert (found['location'], found['here'], found['folders']) == ('/data/night', 1, [])
  # and the metadata's counts too
  assert found['metadata'] == [] or all(k['count'] <= 1 for k in found['metadata'])
  found = catalog.list_inputs(['a', 'a/b'], InputFilters(annotation_sets=shown, folder='/data/night/rain', has_annotations=True))
  assert (found['total'], found['labels']) == (1, [{'label': 'bus', 'count': 1}])

  # not counted after the first page, nor without sets
  found = catalog.list_inputs(['a', 'a/b'], InputFilters(annotation_sets=shown), offset=1)
  assert (found['annotation_sets'], found['labels']) == (None, None)
  found = catalog.list_inputs(['a'], InputFilters())
  assert (found['annotation_sets'], found['labels']) == ([], [])


# Public ids, image sizes, regions of collections' members

def test_public_ids(db, inputs, sets):
  annotation_set = annotations.set_by_id(sets.cars)
  assert len(annotation_set['public_id']) == 16
  annotation_id = annotations.create_annotation(sets.cars, inputs.street, box(), 1, NOW)
  row = annotations.annotation_by_id(annotation_id)
  assert len(row['public_id']) == 16 and row['set_public_id'] == annotation_set['public_id']
  assert row['input_public_id'] is None  # inputs added by the test have none: the API sends their integer id
  from backend.inputs.annotations import serialize_annotation, serialize_set
  answer = serialize_annotation(row)
  assert (answer['set_id'], answer['set_public_id'], answer['input_id'], answer['public_id']) == (sets.cars, annotation_set['public_id'], inputs.street, row['public_id'])
  # the sets' lists don't count annotations (a scan per request): only one input's do
  assert 'count' not in serialize_set(annotation_set) and serialize_set(annotation_set, count=3)['count'] == 3


def test_image_sizes(db, inputs):
  assert catalog.image_size_of(inputs.street) == (None, None)
  assert catalog.record_image_size(inputs.street, 4000, 3000) is True
  assert catalog.record_image_size(inputs.street, 4000, 3000) is False
  assert catalog.image_size_of(inputs.street) == (4000, 3000)
  assert catalog.image_sizes_of([inputs.street, inputs.rain1]) == [{'id': inputs.street, 'image_width': 4000, 'image_height': 3000}]
  assert catalog.image_sizes_of([]) == []
  # with the inputs of the Inputs page and of collections
  found = catalog.list_inputs(['a'], InputFilters(), sort='path')
  assert {(r['path'], r['image_width'], r['image_height']) for r in found['inputs'] if r['path'] == 'night/street.png'} == {('night/street.png', 4000, 3000), ('night/street.png', None, None)}
  assert catalog.input_by_id(inputs.street)['image_width'] == 4000


def test_regions_of_members(db, inputs, people):
  """A member is an input, or a region of it (a crop): the same input with two regions is two members"""
  left = {'x': 0, 'y': 0, 'w': 10, 'h': 10, 'image_width': 100, 'image_height': 80, 'annotation': 'abcdefghijklmnop'}
  right = {'x': 50, 'y': 5, 'w': 10, 'h': 10}
  collection_id = catalog.create_collection('a', 'crops', '', [(inputs.street, left), (inputs.street, right), inputs.rain1], '', 1, NOW)
  version = catalog.version_of(collection_id, 1)
  assert version['size'] == 3
  assert [(r['id'], r['region']) for r in catalog.member_refs(version['id'])] == [(inputs.street, left), (inputs.street, right), (inputs.rain1, None)]
  assert [r['region'] for r in catalog.member_refs(version['id'], with_metadata=True)] == [left, right, None]
  assert catalog.member_refs(version['id'], regions=True) == catalog.member_refs(version['id'])[:2]
  page = catalog.members(version['id'], ['a'])
  assert [(r['id'], r['position'], r['region']) for r in page['inputs']] == [(inputs.street, 0, left), (inputs.street, 1, right), (inputs.rain1, 2, None)]
  assert page['total'] == 3 and catalog.member_ids(version['id']) == {inputs.street, inputs.rain1}
  assert [(r['test_input_id'], r['region']) for r in catalog.member_regions(version['id'])] == [(inputs.street, left), (inputs.street, right)]
  # the next version keeps what it's given
  assert catalog.add_version(collection_id, 1, [(inputs.street, right)], '', 1, NOW) == 2
  assert [r['region'] for r in catalog.member_refs(catalog.version_of(collection_id, 2)['id'])] == [right]


def test_annotation_filters_count_with_the_other_facets(db, inputs, annotated):
  """The metadata facets, the database and the total follow the annotations' filters"""
  db.cursor.execute("UPDATE test_inputs SET data = '{\"metadata\": {\"iso\": 800}}' WHERE id = %s", (inputs.street,))
  db.cursor.execute("UPDATE test_inputs SET data = '{\"metadata\": {\"iso\": 100}}' WHERE id = %s", (inputs.rain1,))
  shown = [annotated.cars, annotated.night, annotated.sub]
  found = catalog.list_inputs(['a', 'a/b'], InputFilters(annotation_sets=shown, label='car'))
  iso = next(k for k in found['metadata'] if k['key'] == 'iso')
  assert (found['total'], iso['count']) == (2, 1)
  # a metadata filter narrows the annotations' facets
  found = catalog.list_inputs(['a', 'a/b'], InputFilters(annotation_sets=shown, metadata={'iso': {'min': 500, 'max': None}}))
  assert found['labels'] == [{'label': 'car', 'count': 1}, {'label': 'red', 'count': 1}]


def test_cached_facets_and_annotations(db, inputs, annotated, monkeypatch):
  """
  The annotations' facets are cached apart, with their own generation: a box drawn doesn't recount the metadata
  facets of every project, and the sets the user sees are in the metadata facets' key only when an annotations filter is on
  """
  shown = [annotated.cars, annotated.night, annotated.sub]
  # the sets seen (per user) don't change the other facets' key without an annotations filter
  assert InputFilters(annotation_sets=shown).key(annotations=False) == InputFilters(annotation_sets=[annotated.cars]).key(annotations=False) == InputFilters().key(annotations=False)
  assert InputFilters(annotation_sets=shown, label='car').key(annotations=False) != InputFilters(annotation_sets=shown).key(annotations=False)
  assert InputFilters.from_key(InputFilters(annotation_sets=shown, label='car').key()).label == 'car'
  # annotations are seen from every project: one generation
  monkeypatch.setattr(catalog, 'redis_available', lambda: False)
  before = catalog.annotations_generation()
  catalog.annotations_changed()
  assert catalog.annotations_generation() != before

  catalog.cached_facets.cache_clear()
  catalog.cached_annotation_facets.cache_clear()
  counted = []
  facets_of, annotation_facets_of = catalog.facets_of, catalog.annotation_facets_of
  monkeypatch.setattr(catalog, 'facets_of', lambda *args, **kwargs: counted.append('facets') or facets_of(*args, **kwargs))
  monkeypatch.setattr(catalog, 'annotation_facets_of', lambda *args, **kwargs: counted.append('annotations') or annotation_facets_of(*args, **kwargs))
  def listed(**kwargs):
    return catalog.list_inputs(['a', 'a/b'], InputFilters(annotation_sets=shown, **kwargs), cached=True)
  assert listed()['labels'] == [{'label': 'car', 'count': 2}, {'label': 'bus', 'count': 1}, {'label': 'red', 'count': 1}]
  assert counted == ['facets', 'annotations']
  # another user, other sets: the metadata facets are the same
  catalog.list_inputs(['a', 'a/b'], InputFilters(annotation_sets=[annotated.cars]), cached=True)
  assert counted == ['facets', 'annotations', 'annotations']
  # a box drawn: only the annotations' facets are counted again
  annotations.create_annotation(annotated.cars, inputs.rain1, labelled('truck'), 1, NOW)
  catalog.annotations_changed()
  found = listed()
  assert counted == ['facets', 'annotations', 'annotations', 'annotations']
  assert {'label': 'truck', 'count': 1} in found['labels']
  catalog.cached_facets.cache_clear()
  catalog.cached_annotation_facets.cache_clear()


def test_import_in_bulk(db, inputs, sets, people):
  """Added, updated, deleted and restored at once, each with its history, like one by one"""
  def new(external_id, input_id, **values):
    return {'input_id': input_id, 'external_id': external_id, 'region': box()['region'], 'labels': ['car', 'red'], 'description': 'é', 'color': None, 'attributes': None, **values}
  drawn = annotations.create_annotation(sets.cars, inputs.street, box(), 1, NOW)
  annotations.add_imported(sets.cars, [new('1', inputs.street, attributes={'score': 0.5}), new('2', inputs.street), new('1', inputs.rain1, labels=[], color='red')], 'model:x', 1, NOW)
  imported = lambda: {(a['input_id'], a['external_id']): a for a in annotations.imported_annotations(sets.cars, [inputs.street, inputs.rain1])}
  made = imported()
  assert len(made) == 3 and drawn not in {a['id'] for a in made.values()}
  one_of_them = made[inputs.street, '1']
  assert (one_of_them['labels'], one_of_them['description'], one_of_them['color'], one_of_them['attributes'], one_of_them['method']) == (['car', 'red'], 'é', None, {'score': 0.5}, 'model:x')
  assert one_of_them['version'] == one_of_them['imported_version'] == 1 and made[inputs.rain1, '1']['labels'] == [] and made[inputs.rain1, '1']['color'] == 'red'
  assert annotations.annotation_by_id(one_of_them['id'])['public_id'] and annotations.live_counts(sets.cars, [inputs.street, inputs.rain1]) == {inputs.street: 3, inputs.rain1: 1}

  annotations.change_imported('update', [(one_of_them, {**one_of_them, 'labels': ['bus'], 'attributes': None})], 'import', 2, NOW)
  annotations.change_imported('delete', [(made[inputs.street, '2'], {})], 'import', 2, NOW)
  changed, gone = imported()[inputs.street, '1'], imported()[inputs.street, '2']
  assert (changed['labels'], changed['attributes'], changed['version'], changed['imported_version']) == (['bus'], None, 2, 2)
  assert gone['deleted_at'] == NOW and gone['labels'] == ['car', 'red'] and gone['version'] == gone['imported_version'] == 2
  annotations.change_imported('restore', [(gone, {**gone, 'labels': ['van']})], 'import', 2, NOW)
  history = annotations.history(gone['id'])
  assert [(c['action'], c['version'], c['before'] and c['before']['labels'], c['after']['labels']) for c in history] == [
    ('restore', 3, ['car', 'red'], ['van']), ('delete', 2, ['car', 'red'], ['car', 'red']), ('create', 1, None, ['car', 'red'])]
  # like those of an annotation someone draws
  assert history[-1]['after'].keys() == annotations.history(drawn)[-1]['after'].keys()
  assert history[-1]['after'] == {'region': box()['region'], 'labels': ['car', 'red'], 'description': 'é', 'color': None, 'attributes': None, 'method': 'model:x'}
  # someone changes one: the import knows, until it follows its source again
  annotations.change_annotation(annotations.annotation_by_id(changed['id']), 'update', {'labels': ['tram']}, 2, NOW)
  after = imported()[inputs.street, '1']
  assert (after['version'], after['imported_version']) == (3, 2)
  # what the import said, to recognize it whatever its id; those that nobody changed are as they are
  assert (after['labels'], after['as_imported']['labels'], after['as_imported']['method']) == (['tram'], ['bus'], 'import') and imported()[inputs.rain1, '1']['as_imported'] is None
  # the source numbered them again
  annotations.renumber_imported([(changed['id'], '2'), (gone['id'], '1')])
  assert (imported()[inputs.street, '2']['id'], imported()[inputs.street, '1']['id'], imported()[inputs.street, '2']['version']) == (changed['id'], gone['id'], 3)
  annotations.renumber_imported([(changed['id'], '1'), (gone['id'], '2')])
  annotations.lock_set(sets.cars)
  annotations.follow_source([changed['id']])
  assert imported()[inputs.street, '1']['imported_version'] == 3


def test_counts_of_sets(db, inputs, sets, people):
  later = NOW + datetime.timedelta(hours=1)
  for input_id in (inputs.street, inputs.street, inputs.rain1):
    annotations.create_annotation(sets.cars, input_id, box(), 1, NOW)
  gone = annotations.create_annotation(sets.night, inputs.street, box(), 1, NOW)
  annotations.change_annotation(annotations.annotation_by_id(gone), 'delete', {}, 1, later)
  outside = add_input(db.cursor, 'nobody-ran-it.png')
  annotations.create_annotation(sets.cars, outside, box(), 1, later)
  counts = annotations.counts_of_sets([sets.cars, sets.night, sets.sub], ['a', 'a/b'])
  assert counts == {sets.cars: {'count': 3, 'inputs': 2, 'elsewhere': 1, 'changed_at': later}, sets.night: {'count': 0, 'inputs': 0, 'elsewhere': 0, 'changed_at': later}}
  assert annotations.counts_of_sets([], ['a']) == {}


def test_names_lead_to_their_set(db, inputs, sets):
  """A renamed set still has its name of before, until who made it gives it to another"""
  named = lambda name, scope='': (annotations.set_named(name, scope) or {}).get('id')
  annotations.update_set(sets.cars, {'name': 'labels/cars'}, NOW)
  annotations.update_set(sets.cars, {'name': 'labels/vehicles'}, NOW)
  assert named('isp/cars') == named('labels/cars') == named('labels/vehicles') == sets.cars
  assert annotations.names_of_before(['isp/cars', 'labels/vehicles', 'night', 'nope'], '') == {'isp/cars': sets.cars}
  # back to one it had
  annotations.update_set(sets.cars, {'name': 'isp/cars'}, NOW)
  assert named('labels/vehicles') == sets.cars and annotations.names_of_before(['isp/cars', 'labels/vehicles'], '') == {'labels/vehicles': sets.cars}
  # nobody takes the name a set has
  db.cursor.execute("SAVEPOINT s")
  with pytest.raises(Exception, match='annotation_set'):
    make_set('isp/cars', user_id=2)
  db.cursor.execute("ROLLBACK TO SAVEPOINT s")
  other = make_set('labels/cars')
  assert named('labels/cars') == other
  db.cursor.execute("SELECT until IS NULL AS current FROM annotation_set_names WHERE name = 'labels/cars' ORDER BY id")
  assert [row['current'] for row in db.cursor.fetchall()] == [False, True]
  # a namespace's own names come first, then the server's
  ours = annotations.create_set('night', '', 'everyone', None, 'creator', 1, NOW, scope='ns/a')
  assert (named('night', 'ns/a'), named('night', 'ns/b'), named('isp/cars', 'ns/a')) == (ours, sets.night, sets.cars)


def test_what_a_project_learns_of_a_set(db, inputs, sets):
  """Counted on its inputs only"""
  shared = make_set('noise/flat', user_id=2)
  assert not annotations.is_used_by(shared, ['a'])
  outside = add_input(db.cursor, 'nobody-ran-it.png')
  annotations.create_annotation(shared, outside, labelled('secret'), 2, NOW)
  assert not annotations.is_used_by(shared, ['a']) and annotations.labels_of_set(shared, scope=['a']) == [] and annotations.annotators(shared, ['a']) == []
  annotations.create_annotation(shared, inputs.street, labelled('flat'), 1, NOW)
  assert annotations.is_used_by(shared, ['a'])
  assert [row['label'] for row in annotations.labels_of_set(shared, scope=['a'])] == ['flat'] and len(annotations.labels_of_set(shared)) == 2
  assert [row['created_by_id'] for row in annotations.annotators(shared, ['a'])] == [1] and len(annotations.annotators(shared)) == 2


def test_annotations_as_they_were(db, inputs, sets):
  """find_annotations(at=...): what the history says each annotation was"""
  day = lambda n: NOW + datetime.timedelta(days=n)
  moved, relabelled, deleted, untouched = [annotations.create_annotation(sets.cars, inputs.street, labelled(label), 1, day(0)) for label in ('car', 'bus', 'van', 'car')]
  late = annotations.create_annotation(sets.cars, inputs.rain1, labelled('car'), 1, day(3))
  other = annotations.create_annotation(sets.night, inputs.street, labelled('car'), 1, day(0))
  change = lambda id, action, values, n: annotations.change_annotation(annotations.annotation_by_id(id), action, values, 2, day(n))
  change(moved, 'update', {'region': {'x': 1, 'y': 1, 'w': 5, 'h': 5}}, 1)
  change(moved, 'update', {'region': {'x': 2, 'y': 2, 'w': 5, 'h': 5}, 'description': 'here'}, 2)
  change(relabelled, 'update', {'labels': ['truck', 'red'], 'attributes': {'score': 1}}, 2)
  change(deleted, 'delete', {}, 1)
  change(deleted, 'restore', {}, 3)
  change(other, 'update', {'labels': ['bus']}, 2)
  def then(n, sets_=(sets.cars,), **kwargs):
    rows = annotations.find_annotations(sets_, ['a'], ['a'], at={sets.cars: day(n)}, **kwargs)
    return {r['id']: (r['region']['x'], r['labels'], r['version']) for r in rows}
  assert then(-1) == {}
  assert then(0) == {moved: (10, ['car'], 1), relabelled: (10, ['bus'], 1), deleted: (10, ['van'], 1), untouched: (10, ['car'], 1)}
  # one that was deleted then; at the time of a change, it's done
  assert then(1.5) == then(1) == {moved: (1, ['car'], 2), relabelled: (10, ['bus'], 1), untouched: (10, ['car'], 1)}
  # as they are now
  assert then(9) == then(3) == {r['id']: (r['region']['x'], r['labels'], r['version']) for r in annotations.find_annotations([sets.cars], ['a'], ['a'])}
  assert set(then(3)) == {moved, relabelled, deleted, untouched, late}
  # the labels of then
  assert set(then(1, labels=['bus'])) == {relabelled} and then(2, labels=['bus']) == {} and set(then(2, labels=['red', 'van'])) == {relabelled}
  # next to a set as it is, and on some inputs
  assert then(0, [sets.cars, sets.night])[other] == (10, ['bus'], 2) and then(0, [sets.night])[other] == (10, ['bus'], 2)
  assert set(then(3, input_ids=[inputs.rain1])) == {late} and then(0, input_ids=[inputs.rain1]) == {}
  # all that it said, and who said it
  was, = [r for r in annotations.find_annotations([sets.cars], ['a'], ['a'], at={sets.cars: day(1)}) if r['id'] == moved]
  assert (was['description'], was['updated_at'], was['updated_by_id'], was['deleted_at'], was['created_by_id'], was['input_path']) == ('', day(1), 2, None, 1, 'night/street.png')
  was, = [r for r in annotations.find_annotations([sets.cars], ['a'], ['a'], at={sets.cars: day(0)}) if r['id'] == relabelled]
  assert (was['attributes'], was['method'], was['color']) == (None, 'manual', None)
  # page by page, also those deleted since
  pages, after = [], None
  while page := annotations.find_annotations([sets.cars, sets.night], ['a'], ['a'], after=after, limit=2, at={sets.cars: day(0)}):
    pages, after = [*pages, *(r['id'] for r in page)], page[-1]['id']
  assert pages == [moved, relabelled, deleted, untouched, other]


def test_imports_as_they_were(db, inputs, sets):
  day = lambda n: NOW + datetime.timedelta(days=n)
  item = lambda id, x: {'input_id': inputs.street, 'external_id': id, 'region': {'x': x, 'y': 0, 'w': 5, 'h': 5}, 'labels': ['car'], 'description': '', 'color': None, 'attributes': None}
  annotations.add_imported(sets.cars, [item('1', 1), item('2', 2)], 'import', 1, day(0))
  first, second = sorted(annotations.imported_annotations(sets.cars, [inputs.street]), key=lambda r: r['external_id'])
  annotations.change_imported('update', [(first, {**item('1', 9)})], 'import', 1, day(1))
  annotations.change_imported('delete', [(second, {})], 'import', 1, day(1))
  then = lambda n: [r['region']['x'] for r in annotations.find_annotations([sets.cars], ['a'], ['a'], at={sets.cars: day(n)})]
  assert (then(0), then(1)) == ([1, 2], [9])


def test_sets_whose_annotations_were_deleted(db, inputs, annotated):
  found = lambda **kwargs: [r['id'] for r in annotations.sets_on_inputs([inputs.rain2], ['a'], **kwargs)]
  assert found() == [] and found(emptied=True) != []
  annotations.create_annotation(annotated.cars, inputs.rain1, labelled('car'), 1, NOW)
  assert set(names(annotations.sets_of(['a'], ['a']))) <= set(names(annotations.sets_of(['a'], ['a'], emptied=True)))


def test_names_ever(db, inputs, sets):
  """Each name a set takes, also one it takes back, says since when"""
  from backend.inputs.annotations import name_then
  day = lambda n: NOW + datetime.timedelta(days=n)
  for n, name in ((1, 'cars'), (2, 'isp/cars')):
    annotations.update_set(sets.cars, {'name': name}, day(n))
  rows = annotations.names_ever([sets.cars], [], '')
  row = annotations.set_by_id(sets.cars)
  assert [name_then(row, day(n), rows) for n in (0, 0.5, 1, 1.5, 2, 3)] == ['isp/cars', 'isp/cars', 'cars', 'cars', 'isp/cars', 'isp/cars']
  # both still lead to it
  assert [annotations.set_named(name, '')['id'] for name in ('cars', 'isp/cars')] == [sets.cars] * 2
  # who had a name, whoever sees them
  assert {r['set_id'] for r in annotations.names_ever([], ['cars', 'sandbox'], '')} == {sets.cars, sets.bobs}
