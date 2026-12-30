"""
The SQL of facts about inputs (backend/inputs/fact_catalog.py), the Inputs page's filters by facts, the sizes of inputs and
the regions of collections' members (backend/inputs/catalog.py), on a real PostgreSQL: set QABOARD_TEST_DATABASE_URL.
Same temporary tables as test_input_catalog.py, in a transaction that is rolled back.
"""
import datetime
from types import SimpleNamespace

import pytest

from backend.inputs import catalog, fact_catalog as facts
from backend.inputs.catalog import InputFilters
from .test_input_catalog import db, inputs, people, one, add_input, add_run, NOW, paths


def box(x=10, y=20, w=30, h=40, key='', value=None, image_width=None, image_height=None, **values):
  region = {'x': x, 'y': y, 'w': w, 'h': h, **({'image_width': image_width, 'image_height': image_height} if image_width else {})}
  return {'region': region, 'key': key, 'value': value, 'method': 'manual', **values}


def labelled(*labels, description=None):
  """A box's key and value from its labels: the first in key, the others in value"""
  value = {**({'labels': list(labels[1:])} if labels[1:] else {}), **({'description': description} if description else {})}
  return box(key=labels[0] if labels else '', value=value or None)


def make_set(name, kind='everyone', project_id=None, user_id=1, others_can_edit=False, description=''):
  return facts.create_set(name, description, kind, project_id, others_can_edit, user_id, NOW)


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
  assert names(facts.sets_of(['a/b', 'a'], ['a/b'], user_id=1)) == ['b-only', 'isp/cars', 'night']
  assert names(facts.sets_of(['a/b', 'a'], ['a/b'], user_id=2)) == ['b-only', 'isp/cars', 'night', 'sandbox']
  assert names(facts.sets_of(['a'], scope)) == ['isp/cars', 'night']
  # seen from everywhere: one's own, and those with annotations on the project's inputs, not all the server's
  shared = make_set('noise/flat', user_id=2)
  assert 'noise/flat' in names(facts.sets_of(['c'], ['c'], user_id=2))
  assert 'noise/flat' not in names(facts.sets_of(['a'], scope, user_id=1))
  first = facts.create_fact(shared, inputs.street, box(), 2, NOW)
  assert 'noise/flat' in names(facts.sets_of(['a'], scope, user_id=1)) and 'noise/flat' in names(facts.sets_of(['a'], scope))
  assert names(facts.sets_of(['c'], ['c'], user_id=1)) == []
  facts.change_fact(facts.fact_by_id(first), 'delete', {}, 2, NOW)
  assert 'noise/flat' not in names(facts.sets_of(['a'], scope, user_id=1))
  bobs = facts.set_by_id(sets.bobs, for_update=True)
  assert (bobs['kind'], bobs['shared'], bobs['project_id'], bobs['others_can_edit']) == ('personal', False, None, False)
  assert facts.set_by_id(999) is None


def test_who_sees_a_set_in_sql_and_in_python(db, inputs, people):
  """fact_catalog.VISIBLE and facts.sees are the same rule"""
  from backend.access.policy import prefixes
  from backend.inputs.facts import sees
  for kind, project in (('everyone', None), ('project', 'a'), ('project', 'a/b'), ('project', 'ab'), ('personal', None)):
    set_id = make_set(f"{kind}-{project}".replace('/', '-'), kind, project, user_id=2)
    facts.create_fact(set_id, inputs.street, box(), 2, NOW)
  # made before sets were seen from everywhere: personal, from a project
  db.cursor.execute("UPDATE fact_sets SET project_id = 'a' WHERE kind = 'personal'")
  every = [facts.set_by_id(row['id']) for row in catalog.rows_of("SELECT id FROM fact_sets", {})]
  for project in ('a', 'a/b', 'ab', 'c'):
    for user_id in (None, 1, 2):
      found = facts.sets_on_input(inputs.street, prefixes(project), user_id)
      assert {s['id'] for s in found} == {s['id'] for s in every if sees(s, project, user_id)}, (project, user_id)
  assert names(facts.sets_on_input(inputs.street, ['c'], 1)) == ['everyone-None']


def test_rename_restrict_archive_and_names(db, sets):
  taken = facts.set_name_taken
  assert taken('night', 'project', 'a', 1) == sets.night and taken('night', 'project', 'a', 1, except_id=sets.night) is None
  # names are unique among the sets the same people see
  assert taken('night', 'project', 'a/b', 1) is None and taken('night', 'everyone', None, 1) is None
  assert taken('sandbox', 'personal', None, 2) == sets.bobs and taken('sandbox', 'personal', None, 1) is None and taken('sandbox', 'everyone', None, 2) is None
  everyone = make_set('night')
  assert taken('night', 'everyone', 'c', 2) == everyone
  assert [r['id'] for r in facts.sets_named('night', 1)] == [sets.night, everyone] and [r['id'] for r in facts.sets_named('night', 2)] == [everyone]
  for again in (('night', 'project', 'a'), ('night',), ('sandbox', 'personal', None, 2)):
    db.cursor.execute("SAVEPOINT s")
    with pytest.raises(Exception, match='duplicate key'):
      make_set(*again)
    db.cursor.execute("ROLLBACK TO SAVEPOINT s")
  make_set('sandbox', 'personal', user_id=1)
  later = NOW + datetime.timedelta(hours=1)
  facts.update_set(sets.night, {'name': 'night/street', 'description': 'Lights', 'archived': True}, later)
  row = facts.set_by_id(sets.night)
  assert (row['name'], row['description'], row['archived_at'], row['updated_at']) == ('night/street', 'Lights', later, later)
  assert names(facts.sets_of(['a'], ['a'])) == ['isp/cars']
  assert names(facts.sets_of(['a'], ['a'], archived=True)) == ['isp/cars', 'night/street']
  # archiving again keeps the date
  facts.update_set(sets.night, {'archived': True}, later + datetime.timedelta(hours=1))
  assert facts.set_by_id(sets.night)['archived_at'] == later
  facts.update_set(sets.night, {'archived': False}, NOW)
  assert facts.set_by_id(sets.night)['archived_at'] is None
  # who sees it: `shared` and the project follow the kind
  def shape(set_id):
    row = facts.set_by_id(set_id)
    return row['kind'], row['shared'], row['project_id'], row['others_can_edit']
  facts.update_set(sets.bobs, {'kind': 'project', 'project_id': 'a', 'others_can_edit': True}, NOW)
  assert shape(sets.bobs) == ('project', True, 'a', True)
  facts.update_set(sets.bobs, {'kind': 'everyone', 'project_id': None}, NOW)
  assert shape(sets.bobs) == ('everyone', True, None, True)
  facts.update_set(sets.bobs, {'kind': 'personal', 'project_id': None, 'others_can_edit': False}, NOW)
  assert shape(sets.bobs) == ('personal', False, None, False)
  facts.update_set(sets.night, {'color': '#e5484d'})
  assert facts.set_by_id(sets.night)['color'] == '#e5484d'
  facts.update_set(sets.night, {'color': None})
  assert facts.set_by_id(sets.night)['color'] is None
  facts.update_set(sets.night, {})
  # a kind that doesn't follow the others: refused
  for wrong in ("kind = 'personal'", "kind = 'everyone'", "project_id = NULL"):
    db.cursor.execute("SAVEPOINT s")
    with pytest.raises(Exception, match='ck_fact_sets_kind'):
      db.cursor.execute(f"UPDATE fact_sets SET {wrong} WHERE id = %s", (sets.night,))
    db.cursor.execute("ROLLBACK TO SAVEPOINT s")


def test_annotated_inputs_and_annotators(db, inputs, sets):
  db.cursor.execute("UPDATE test_inputs SET public_id = 'input-' || id")
  everyone = make_set('noise/flat', user_id=2)
  facts.create_fact(everyone, inputs.street, box(), 1, NOW)
  facts.create_fact(everyone, inputs.street, box(), 2, NOW)
  facts.create_fact(everyone, inputs.rain1, box(), 2, NOW)
  facts.create_fact(sets.cars, inputs.rain2, box(), 1, NOW)
  facts.create_fact(sets.bobs, inputs.other, box(), 2, NOW)
  found = lambda projects, scope, user_id=1, limit=100: sorted(facts.annotated_inputs(projects, scope, user_id, limit))
  ids = lambda *of: sorted(f'input-{i}' for i in of)
  assert found(['a'], ['a', 'a/b']) == ids(inputs.street, inputs.rain1, inputs.rain2)
  # not those of a's set from another project, nor inputs that the project doesn't use
  assert found(['c'], ['a']) == ids(inputs.street, inputs.rain1) and found(['c'], ['c']) == []
  assert len(found(['a'], ['a'], limit=1)) == 1
  assert [(row['created_by_user_name'], row['count']) for row in facts.annotators(everyone)] == [('bob', 2), ('alice', 1)]


def test_facts_and_their_history(db, inputs, sets):
  first = facts.create_fact(sets.cars, inputs.street, box(key='car', value={'labels': ['red'], 'description': 'Zoé'}, image_width=640, image_height=480), 1, NOW)
  second = facts.create_fact(sets.cars, inputs.street, box(x=0, method='model:yolo'), 2, NOW)
  facts.create_fact(sets.night, inputs.street, box(), 1, NOW)
  facts.create_fact(sets.cars, inputs.rain1, box(), 1, NOW)

  found = facts.facts_of_input(inputs.street, [sets.cars])
  assert [f['id'] for f in found] == [first, second]
  f = found[0]
  assert (f['region'], f['key'], f['value'], f['method'], f['version']) == (
    {'x': 10, 'y': 20, 'w': 30, 'h': 40, 'image_width': 640, 'image_height': 480}, 'car', {'labels': ['red'], 'description': 'Zoé'}, 'manual', 1)
  assert (f['created_by_user_name'], f['updated_by_user_name'], f['created_at'], f['deleted_at']) == ('alice', 'alice', NOW, None)
  assert (found[1]['method'], found[1]['key'], found[1]['value']) == ('model:yolo', '', None)
  assert facts.facts_of_input(inputs.street, []) == []
  assert {s['id']: s['count'] for s in facts.sets_on_input(inputs.street, ['a/b', 'a'])} == {sets.cars: 2, sets.night: 1}
  assert facts.count_live(sets.cars, inputs.street) == 2

  # bob moves it and relabels it
  later = NOW + datetime.timedelta(minutes=5)
  current = facts.fact_by_id(first, for_update=True)
  moved = {**current['region'], 'x': 12}
  assert facts.change_fact(current, 'update', {'region': moved, 'value': None}, 2, later) == 2
  f = facts.fact_by_id(first)
  assert (f['region']['x'], f['key'], f['value'], f['version'], f['updated_by_user_name'], f['updated_at'], f['created_by_user_name']) == (12, 'car', None, 2, 'bob', later, 'alice')
  # a change from a version read before: refused, nothing written
  with pytest.raises(LookupError):
    facts.change_fact(current, 'update', {'key': 'bus'}, 2, later)
  assert facts.fact_by_id(first)['key'] == 'car'

  # deleted: hidden, kept
  facts.change_fact(f, 'delete', {}, 1, later)
  assert [x['id'] for x in facts.facts_of_input(inputs.street, [sets.cars])] == [second]
  assert facts.fact_by_id(first)['deleted_at'] == later
  assert facts.count_live(sets.cars, inputs.street) == 1
  facts.change_fact(facts.fact_by_id(first), 'restore', {}, 1, later)
  assert facts.fact_by_id(first)['deleted_at'] is None

  changes = facts.history(first)
  assert [(c['version'], c['action'], c['changed_by_user_name']) for c in changes] == [(4, 'restore', 'alice'), (3, 'delete', 'alice'), (2, 'update', 'bob'), (1, 'create', 'alice')]
  update, create = changes[2], changes[3]
  assert create['before'] is None
  assert create['after'] == {'region': {'x': 10, 'y': 20, 'w': 30, 'h': 40, 'image_width': 640, 'image_height': 480}, 'key': 'car',
                             'value': {'labels': ['red'], 'description': 'Zoé'}, 'method': 'manual'}
  assert update['before'] == create['after']
  assert update['after'] == {**create['after'], 'region': moved, 'value': None}
  assert facts.history(999) == []


def test_labels_for_autocomplete(db, inputs, sets):
  for labels in (('car', 'red car'), ('car',), ('truck', 'scar'), ('bus',)):
    facts.create_fact(sets.cars, inputs.street, labelled(*labels), 1, NOW)
  deleted = facts.create_fact(sets.cars, inputs.street, labelled('bus'), 1, NOW)
  facts.change_fact(facts.fact_by_id(deleted), 'delete', {}, 1, NOW)
  facts.create_fact(sets.night, inputs.street, labelled('car'), 1, NOW)
  # boxes without labels don't count
  facts.create_fact(sets.cars, inputs.street, labelled(description='?'), 1, NOW)
  assert facts.labels_of_set(sets.cars) == [
    {'label': 'car', 'count': 2}, {'label': 'bus', 'count': 1}, {'label': 'red car', 'count': 1}, {'label': 'scar', 'count': 1}, {'label': 'truck', 'count': 1}]
  # those starting with it first, case-insensitively
  assert [label['label'] for label in facts.labels_of_set(sets.cars, 'CAR')] == ['car', 'red car', 'scar']
  assert facts.labels_of_set(sets.cars, 'c', limit=1) == [{'label': 'car', 'count': 2}]
  # LIKE's wildcards are searched literally
  assert facts.labels_of_set(sets.cars, '%') == []
  assert facts.labels_of_set(sets.sub) == []


def test_deleting_inputs_sets_and_users(db, inputs, sets):
  first = facts.create_fact(sets.cars, inputs.ab, box(), 2, NOW)
  facts.change_fact(facts.fact_by_id(first), 'update', {'key': 'x'}, 2, NOW)
  db.cursor.execute("UPDATE fact_sets SET created_by = NULL WHERE created_by = 2")
  db.cursor.execute("DELETE FROM users WHERE id = 2")
  f = facts.fact_by_id(first)
  assert (f['created_by_id'], f['updated_by_id']) == (None, None)
  assert facts.history(first)[0]['changed_by_id'] is None
  # an input deleted: its facts and their history go
  db.cursor.execute("DELETE FROM input_projects WHERE test_input_id = %s", (inputs.ab,))
  db.cursor.execute("DELETE FROM outputs WHERE test_input_id = %s", (inputs.ab,))
  db.cursor.execute("DELETE FROM test_inputs WHERE id = %s", (inputs.ab,))
  assert facts.fact_by_id(first) is None
  assert one(db.cursor, "SELECT count(*) AS n FROM fact_changes")['n'] == 0
  # a set deleted with its project
  facts.create_fact(sets.sub, inputs.b_only, box(), 1, NOW)
  db.cursor.execute("DELETE FROM input_projects WHERE project_id = 'a/b'")
  db.cursor.execute("DELETE FROM ci_commits WHERE project_id = 'a/b'")
  db.cursor.execute("DELETE FROM projects WHERE id = 'a/b'")
  assert facts.set_by_id(sets.sub) is None
  assert facts.sets_on_input(inputs.b_only, ['a/b', 'a'], 2) == []


def test_facts_by_ref(db, inputs, sets):
  first = facts.create_fact(sets.cars, inputs.street, box(), 1, NOW)
  public_id = facts.fact_by_id(first)['public_id']
  assert [f['id'] for f in facts.facts_by_ref([first])] == [first]
  assert [(f['id'], f['set_id'], f['input_id']) for f in facts.facts_by_ref([public_id])] == [(first, sets.cars, inputs.street)]
  # what a collection keeps of the box
  saved = facts.fact_by_id(first)
  assert [(f['key'], f['value'], f['version']) for f in facts.facts_by_ref([first])] == [(saved['key'], saved['value'], saved['version'])]
  assert facts.facts_by_ref([]) == [] and facts.facts_by_ref([999, 'abcdefghijklmnop']) == []


# The Inputs page

@pytest.fixture
def annotated(db, inputs, sets):
  """street: 2 cars (car, red) + 1 night (car); rain1: 1 car (bus); rain2: 1 deleted car; b_only: 1 in a/b's set; other: bob's"""
  facts.create_fact(sets.cars, inputs.street, labelled('car', 'red'), 1, NOW)
  facts.create_fact(sets.cars, inputs.street, labelled('car'), 1, NOW)
  facts.create_fact(sets.night, inputs.street, labelled('car'), 1, NOW)
  facts.create_fact(sets.cars, inputs.rain1, labelled('bus'), 1, NOW)
  deleted = facts.create_fact(sets.cars, inputs.rain2, labelled('car'), 1, NOW)
  facts.change_fact(facts.fact_by_id(deleted), 'delete', {}, 1, NOW)
  facts.create_fact(sets.sub, inputs.b_only, labelled('car'), 2, NOW)
  facts.create_fact(sets.bobs, inputs.other, labelled('mine'), 2, NOW)
  return sets


def test_fact_counts_of_a_page(db, inputs, annotated):
  shown = [annotated.cars, annotated.night]
  assert facts.fact_counts([inputs.street, inputs.rain1, inputs.rain2, inputs.other], shown) == {inputs.street: 3, inputs.rain1: 1}
  assert facts.fact_counts([inputs.street], [annotated.night]) == {inputs.street: 1}
  assert facts.fact_counts([], shown) == {} and facts.fact_counts([inputs.street], []) == {}


def test_find_facts(db, inputs, annotated):
  sets = [annotated.cars, annotated.night, annotated.sub]
  # on an input that a doesn't see
  hidden = facts.create_fact(annotated.cars, inputs.ab, labelled('car'), 1, NOW)
  def found(sets=sets, scope=('a', 'a/b'), projects=('a',), **kwargs):
    rows = facts.find_facts(sets, scope, projects, **kwargs)
    return None if rows is None else [(r['input_id'], r['set_id'], r['key']) for r in rows]
  everything = [(inputs.b_only, annotated.sub, 'car'), (inputs.rain1, annotated.cars, 'bus'),
                (inputs.street, annotated.cars, 'car'), (inputs.street, annotated.cars, 'car'), (inputs.street, annotated.night, 'car')]
  assert found() == everything
  assert found(sets=[annotated.night]) == everything[-1:] and found(sets=[]) == []
  # any of the labels, the first (`key`) or another (`value`)
  assert found(labels=['red', 'bus']) == everything[1:3] and found(labels=['re']) == []
  assert found(scope=['a']) == everything[1:]
  assert found(input_ids=[inputs.rain1, inputs.rain2]) == everything[1:2] and found(input_ids=[]) == []
  row = facts.find_facts(sets, ['a'], ['a'], input_ids=[inputs.rain1])[0]
  assert (row['input_database'], row['input_path'], row['set_id']) == ('/data', 'night/rain/1.png', annotated.cars) and 'input_metadata' in row
  # page by page
  pages, after = [], None
  while page := facts.find_facts(sets, ['a', 'a/b'], ['a'], after=after, limit=2):
    pages, after = [*pages, *((r['input_id'], r['set_id'], r['key']) for r in page)], page[-1]['id']
  assert pages == everything
  # a page that ended on a fact deleted since goes on
  second = facts.find_facts(sets, ['a', 'a/b'], ['a'], limit=2)[1]
  facts.change_fact(facts.fact_by_id(second['id']), 'delete', {}, 1, NOW)
  assert found(after=second['id']) == everything[2:]
  # not a fact of this request: where its input is isn't said
  assert found(after=hidden) is None and found(after=0) is None
  # unless it's asked for: the API checked who asks
  assert found(input_ids=[inputs.ab]) == [(inputs.ab, annotated.cars, 'car')]


def test_inputs_named_and_seen(db, inputs, annotated):
  street = facts.inputs_named([('/data', 'night/street.png'), ('/data', 'none.png'), ('/', 'data/night/street.png')], [''])
  assert street == [inputs.street]
  assert facts.inputs_named([('/data', 'night/street.png')], ['ns/x']) == [] and facts.inputs_named([], ['']) == []
  assert facts.inputs_seen([inputs.street, inputs.ab, inputs.b_only], ['a'], ['a']) == [inputs.street]
  assert facts.inputs_seen([], ['a'], ['a']) == []
  # in a collection that the user sees
  catalog.create_collection('a', 'mine', '', [inputs.ab], '', 1, shared=False)
  assert facts.inputs_seen([inputs.ab], ['a'], ['a'], 1) == [inputs.ab] and facts.inputs_seen([inputs.ab], ['a'], ['a'], 2) == []
  facts.create_fact(annotated.night, inputs.ab, labelled('car'), 1, NOW)
  assert [[r['input_id'] for r in facts.find_facts([annotated.night], ['a'], ['a'], user)] for user in (1, 2)] == [[inputs.ab, inputs.street], [inputs.street]]


def test_sets_on_inputs(db, inputs, annotated):
  found = lambda ids, projects, user_id=None: [r['id'] for r in facts.sets_on_inputs(ids, projects, user_id)]
  assert found([inputs.street, inputs.rain1, inputs.rain2], ['a']) == [annotated.cars, annotated.night]
  # its only fact was deleted; another project; someone's own
  assert found([inputs.rain2], ['a']) == [] and found([inputs.street], ['ab']) == []
  assert found([inputs.other], ['a'], 1) == [] and found([inputs.other], ['a'], 2) == [annotated.bobs]


def test_filter_inputs_by_facts(db, inputs, annotated):
  shown = [annotated.cars, annotated.night, annotated.sub]
  def listed(**kwargs):
    return paths(catalog.list_inputs(['a', 'a/b'], InputFilters(fact_sets=shown, **kwargs), sort='path'))
  assert listed(has_facts=True) == [('/data', 'b-only.png'), ('/data', 'night/rain/1.png'), ('/data', 'night/street.png')]
  assert listed(fact_set=annotated.night) == [('/data', 'night/street.png')]
  assert listed(label='car') == [('/data', 'b-only.png'), ('/data', 'night/street.png')]
  assert listed(label='bus', fact_set=annotated.night) == []
  assert listed(label='red', has_facts=True) == [('/data', 'night/street.png')]
  # bob's personal set isn't shown: its facts don't count
  assert listed(label='mine') == []
  # nothing shown: no facts
  assert paths(catalog.list_inputs(['a'], InputFilters(has_facts=True))) == []
  # "Select all matching" has the same filters
  found = catalog.list_input_ids(['a', 'a/b'], InputFilters(fact_sets=shown, label='car'), sort='path')
  assert found['ids'] == [inputs.b_only, inputs.street]


def test_regions_of_the_inputs_filtered(db, inputs, annotated):
  """What the Inputs page saves as a collection when a set or a label filters it: the regions, not the whole inputs"""
  shown = [annotated.cars, annotated.night, annotated.sub]
  def regions(cap=100, **kwargs):
    found = catalog.list_regions(['a', 'a/b'], InputFilters(fact_sets=shown, **kwargs), sort='path', cap=cap)
    boxes = facts.facts_by_ref([r['region']['fact'] for r in found['regions']])
    by_id = {box['public_id']: box for box in boxes}
    assert all(r['region'] == {**by_id[r['region']['fact']]['region'], 'fact': r['region']['fact']} for r in found['regions'])
    return [(r['input'], by_id[r['region']['fact']]['key']) for r in found['regions']], found['too_many']
  assert regions(fact_set=annotated.cars) == ([(inputs.rain1, 'bus'), (inputs.street, 'car'), (inputs.street, 'car')], False)
  assert regions(label='car') == ([(inputs.b_only, 'car')] + [(inputs.street, 'car')] * 3, False)
  assert regions(label='red', fact_set=annotated.cars) == ([(inputs.street, 'car')], False)
  assert regions(label='car', folder='/data/night/rain') == ([], False)
  assert regions(label='car', cap=3) == ([], True)


def test_fact_facets(db, inputs, annotated):
  shown = [annotated.cars, annotated.night, annotated.sub]
  found = catalog.list_inputs(['a', 'a/b'], InputFilters(fact_sets=shown))
  assert found['total'] == 5
  assert sorted((g['id'], g['count']) for g in found['fact_sets']) == sorted([(annotated.cars, 2), (annotated.night, 1), (annotated.sub, 1)])
  assert found['labels'] == [{'label': 'car', 'count': 2}, {'label': 'bus', 'count': 1}, {'label': 'red', 'count': 1}]

  # each facet ignores its own filter, not the others
  found = catalog.list_inputs(['a', 'a/b'], InputFilters(fact_sets=shown, fact_set=annotated.cars, label='car'))
  assert found['total'] == 1
  # the sets with car boxes
  assert sorted((g['id'], g['count']) for g in found['fact_sets']) == sorted([(annotated.cars, 1), (annotated.night, 1), (annotated.sub, 1)])
  # the labels of cars' boxes
  assert found['labels'] == [{'label': 'bus', 'count': 1}, {'label': 'car', 'count': 1}, {'label': 'red', 'count': 1}]
  # the other facets follow the facts' filters
  assert found['databases'] == [{'database': '/data', 'count': 1}]
  # one match: the folders start at its own folder
  assert (found['location'], found['here'], found['folders']) == ('/data/night', 1, [])
  # and the metadata's counts too
  assert found['metadata'] == [] or all(k['count'] <= 1 for k in found['metadata'])
  found = catalog.list_inputs(['a', 'a/b'], InputFilters(fact_sets=shown, folder='/data/night/rain', has_facts=True))
  assert (found['total'], found['labels']) == (1, [{'label': 'bus', 'count': 1}])

  # not counted after the first page, nor without sets
  found = catalog.list_inputs(['a', 'a/b'], InputFilters(fact_sets=shown), offset=1)
  assert (found['fact_sets'], found['labels']) == (None, None)
  found = catalog.list_inputs(['a'], InputFilters())
  assert (found['fact_sets'], found['labels']) == ([], [])


# Public ids, image sizes, regions of collections' members

def test_public_ids(db, inputs, sets):
  fact_set = facts.set_by_id(sets.cars)
  assert len(fact_set['public_id']) == 16
  fact_id = facts.create_fact(sets.cars, inputs.street, box(), 1, NOW)
  row = facts.fact_by_id(fact_id)
  assert len(row['public_id']) == 16 and row['set_public_id'] == fact_set['public_id']
  assert row['input_public_id'] is None  # inputs added by the test have none: the API sends their integer id
  from backend.inputs.facts import serialize_fact, serialize_set
  answer = serialize_fact(row)
  assert (answer['set_id'], answer['set_public_id'], answer['input_id'], answer['public_id']) == (sets.cars, fact_set['public_id'], inputs.street, row['public_id'])
  # the sets' lists don't count facts (a scan per request): only one input's do
  assert 'count' not in serialize_set(fact_set) and serialize_set(fact_set, count=3)['count'] == 3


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
  left = {'x': 0, 'y': 0, 'w': 10, 'h': 10, 'image_width': 100, 'image_height': 80, 'fact': 'abcdefghijklmnop'}
  right = {'x': 50, 'y': 5, 'w': 10, 'h': 10}
  collection_id = catalog.create_collection('a', 'crops', '', [(inputs.street, left), (inputs.street, right), inputs.rain1], '', 1, NOW)
  version = catalog.version_of(collection_id, 1)
  assert version['size'] == 3
  assert [(r['id'], r['region']) for r in catalog.member_refs(version['id'])] == [(inputs.street, left), (inputs.street, right), (inputs.rain1, None)]
  assert [r['region'] for r in catalog.member_refs(version['id'], with_metadata=True)] == [left, right, None]
  page = catalog.members(version['id'], ['a'])
  assert [(r['id'], r['position'], r['region']) for r in page['inputs']] == [(inputs.street, 0, left), (inputs.street, 1, right), (inputs.rain1, 2, None)]
  assert page['total'] == 3 and catalog.member_ids(version['id']) == {inputs.street, inputs.rain1}
  assert [(r['test_input_id'], r['region']) for r in catalog.member_regions(version['id'])] == [(inputs.street, left), (inputs.street, right)]
  # the next version keeps what it's given
  assert catalog.add_version(collection_id, 1, [(inputs.street, right)], '', 1, NOW) == 2
  assert [r['region'] for r in catalog.member_refs(catalog.version_of(collection_id, 2)['id'])] == [right]


def test_fact_filters_count_with_the_other_facets(db, inputs, annotated):
  """The metadata facets, the database and the total follow the facts' filters"""
  db.cursor.execute("UPDATE test_inputs SET data = '{\"metadata\": {\"iso\": 800}}' WHERE id = %s", (inputs.street,))
  db.cursor.execute("UPDATE test_inputs SET data = '{\"metadata\": {\"iso\": 100}}' WHERE id = %s", (inputs.rain1,))
  shown = [annotated.cars, annotated.night, annotated.sub]
  found = catalog.list_inputs(['a', 'a/b'], InputFilters(fact_sets=shown, label='car'))
  iso = next(k for k in found['metadata'] if k['key'] == 'iso')
  assert (found['total'], iso['count']) == (2, 1)
  # a metadata filter narrows the facts' facets
  found = catalog.list_inputs(['a', 'a/b'], InputFilters(fact_sets=shown, metadata={'iso': {'min': 500, 'max': None}}))
  assert found['labels'] == [{'label': 'car', 'count': 1}, {'label': 'red', 'count': 1}]


def test_cached_facets_and_facts(db, inputs, annotated, monkeypatch):
  """
  The facts' facets are cached apart, with their own generation: a box drawn doesn't recount the metadata
  facets of every project, and the sets the user sees are in the metadata facets' key only when a facts filter is on
  """
  shown = [annotated.cars, annotated.night, annotated.sub]
  # the sets seen (per user) don't change the other facets' key without a facts filter
  assert InputFilters(fact_sets=shown).key(facts=False) == InputFilters(fact_sets=[annotated.cars]).key(facts=False) == InputFilters().key(facts=False)
  assert InputFilters(fact_sets=shown, label='car').key(facts=False) != InputFilters(fact_sets=shown).key(facts=False)
  assert InputFilters.from_key(InputFilters(fact_sets=shown, label='car').key()).label == 'car'
  # facts are seen from every project: one generation
  monkeypatch.setattr(catalog, 'redis_available', lambda: False)
  before = catalog.facts_generation()
  catalog.facts_changed()
  assert catalog.facts_generation() != before

  catalog.cached_facets.cache_clear()
  catalog.cached_fact_facets.cache_clear()
  counted = []
  facets_of, fact_facets_of = catalog.facets_of, catalog.fact_facets_of
  monkeypatch.setattr(catalog, 'facets_of', lambda *args, **kwargs: counted.append('facets') or facets_of(*args, **kwargs))
  monkeypatch.setattr(catalog, 'fact_facets_of', lambda *args, **kwargs: counted.append('facts') or fact_facets_of(*args, **kwargs))
  def listed(**kwargs):
    return catalog.list_inputs(['a', 'a/b'], InputFilters(fact_sets=shown, **kwargs), cached=True)
  assert listed()['labels'] == [{'label': 'car', 'count': 2}, {'label': 'bus', 'count': 1}, {'label': 'red', 'count': 1}]
  assert counted == ['facets', 'facts']
  # another user, other sets: the metadata facets are the same
  catalog.list_inputs(['a', 'a/b'], InputFilters(fact_sets=[annotated.cars]), cached=True)
  assert counted == ['facets', 'facts', 'facts']
  # a box drawn: only the facts' facets are counted again
  facts.create_fact(annotated.cars, inputs.rain1, labelled('truck'), 1, NOW)
  catalog.facts_changed()
  found = listed()
  assert counted == ['facets', 'facts', 'facts', 'facts']
  assert {'label': 'truck', 'count': 1} in found['labels']
  catalog.cached_facets.cache_clear()
  catalog.cached_fact_facets.cache_clear()
