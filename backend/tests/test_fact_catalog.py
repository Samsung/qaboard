"""
The SQL of facts about inputs (backend/fact_catalog.py), the Inputs page's filters by facts, the sizes of inputs and
the regions of collections' members (backend/input_catalog.py), on a real PostgreSQL: set QABOARD_TEST_DATABASE_URL.
Same temporary tables as test_input_catalog.py, in a transaction that is rolled back.
"""
import datetime
from types import SimpleNamespace

import pytest

from backend import fact_catalog as facts
from backend import input_catalog as catalog
from backend.input_catalog import InputFilters
from .test_input_catalog import db, inputs, people, one, add_input, add_run, NOW, paths


def box(x=10, y=20, w=30, h=40, key='', value=None, image_width=None, image_height=None, **values):
  region = {'x': x, 'y': y, 'w': w, 'h': h, **({'image_width': image_width, 'image_height': image_height} if image_width else {})}
  return {'region': region, 'key': key, 'value': value, 'method': 'manual', **values}


def labelled(*labels, note=None):
  """A box's key and value from its labels: the first in key, the others in value"""
  value = {**({'labels': list(labels[1:])} if labels[1:] else {}), **({'note': note} if note else {})}
  return box(key=labels[0] if labels else '', value=value or None)


@pytest.fixture
def sets(db, inputs, people):
  """a's shared sets cars (alice's) and night, a/b's own, bob's personal one in a, and ab's (not a's ancestor)"""
  ids = SimpleNamespace(
    cars=facts.create_set('a', 'isp/cars', 'Cars', True, 1, NOW),
    night=facts.create_set('a', 'night', '', True, 1, NOW),
    sub=facts.create_set('a/b', 'b-only', '', True, 2, NOW),
    bobs=facts.create_set('a', 'sandbox', '', False, 2, NOW),
    ab=facts.create_set('ab', 'elsewhere', '', True, 1, NOW),
  )
  return ids


def test_sets_seen_from_a_project(db, sets):
  names = lambda rows: [r['name'] for r in rows]
  # a project and its ancestors, personal ones their creator's only
  assert names(facts.sets_of(['a/b', 'a'], user_id=1)) == ['b-only', 'isp/cars', 'night']
  assert names(facts.sets_of(['a/b', 'a'], user_id=2)) == ['b-only', 'isp/cars', 'night', 'sandbox']
  assert names(facts.sets_of(['a'])) == ['isp/cars', 'night']
  night = facts.set_by_id(sets.night)
  assert (night['kind'], night['shared'], night['created_by_user_name']) == ('project', True, 'alice')
  bobs = facts.set_by_id(sets.bobs, for_update=True)
  assert (bobs['kind'], bobs['shared']) == ('personal', False)
  assert facts.set_by_id(999) is None
  assert facts.visible_sets_exist(['a'], 1) and facts.visible_sets_exist(['a'], 2)
  assert facts.visible_sets_exist(['a/b']) and not facts.visible_sets_exist(['c'])


def test_rename_share_archive_and_names(db, sets):
  assert facts.set_name_taken('a', 'night') == sets.night
  assert facts.set_name_taken('a', 'night', except_id=sets.night) is None
  assert facts.set_name_taken('a/b', 'night') is None
  # personal sets' names are the project's too, like collections'
  assert facts.set_name_taken('a', 'sandbox') == sets.bobs
  db.cursor.execute("SAVEPOINT s")
  with pytest.raises(Exception):
    facts.create_set('a', 'night', '', True, 1, NOW)
  db.cursor.execute("ROLLBACK TO SAVEPOINT s")
  later = NOW + datetime.timedelta(hours=1)
  facts.update_set(sets.night, {'name': 'night/street', 'description': 'Lights', 'archived': True}, later)
  row = facts.set_by_id(sets.night)
  assert (row['name'], row['description'], row['archived_at'], row['updated_at']) == ('night/street', 'Lights', later, later)
  assert [r['name'] for r in facts.sets_of(['a'])] == ['isp/cars']
  assert [r['name'] for r in facts.sets_of(['a'], archived=True)] == ['isp/cars', 'night/street']
  # archiving again keeps the date
  facts.update_set(sets.night, {'archived': True}, later + datetime.timedelta(hours=1))
  assert facts.set_by_id(sets.night)['archived_at'] == later
  facts.update_set(sets.night, {'archived': False}, NOW)
  assert facts.set_by_id(sets.night)['archived_at'] is None
  # shared: its kind follows
  facts.update_set(sets.bobs, {'shared': True}, NOW)
  assert (facts.set_by_id(sets.bobs)['kind'], facts.set_by_id(sets.bobs)['shared']) == ('project', True)
  facts.update_set(sets.bobs, {'shared': False}, NOW)
  assert facts.set_by_id(sets.bobs)['kind'] == 'personal'
  facts.update_set(sets.night, {})
  # a kind that doesn't follow shared: refused
  db.cursor.execute("SAVEPOINT s")
  with pytest.raises(Exception, match='ck_fact_sets_kind'):
    db.cursor.execute("UPDATE fact_sets SET kind = 'personal' WHERE id = %s", (sets.night,))
  db.cursor.execute("ROLLBACK TO SAVEPOINT s")


def test_facts_and_their_history(db, inputs, sets):
  first = facts.create_fact(sets.cars, inputs.street, box(key='car', value={'labels': ['red'], 'note': 'Zoé'}, image_width=640, image_height=480), 1, NOW)
  second = facts.create_fact(sets.cars, inputs.street, box(x=0, method='model:yolo'), 2, NOW)
  facts.create_fact(sets.night, inputs.street, box(), 1, NOW)
  facts.create_fact(sets.cars, inputs.rain1, box(), 1, NOW)

  found = facts.facts_of_input(inputs.street, [sets.cars])
  assert [f['id'] for f in found] == [first, second]
  f = found[0]
  assert (f['region'], f['key'], f['value'], f['method'], f['version']) == (
    {'x': 10, 'y': 20, 'w': 30, 'h': 40, 'image_width': 640, 'image_height': 480}, 'car', {'labels': ['red'], 'note': 'Zoé'}, 'manual', 1)
  assert (f['created_by_user_name'], f['updated_by_user_name'], f['created_at'], f['deleted_at']) == ('alice', 'alice', NOW, None)
  assert (found[1]['method'], found[1]['key'], found[1]['value']) == ('model:yolo', '', None)
  assert facts.facts_of_input(inputs.street, []) == []
  assert facts.counts_on_input(inputs.street, [sets.cars, sets.night, sets.sub]) == {sets.cars: 2, sets.night: 1}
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
                             'value': {'labels': ['red'], 'note': 'Zoé'}, 'method': 'manual'}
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
  facts.create_fact(sets.cars, inputs.street, labelled(note='?'), 1, NOW)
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
  assert facts.counts_on_input(inputs.b_only, [sets.sub]) == {}


def test_facts_by_ref(db, inputs, sets):
  first = facts.create_fact(sets.cars, inputs.street, box(), 1, NOW)
  public_id = facts.fact_by_id(first)['public_id']
  assert [f['id'] for f in facts.facts_by_ref([first])] == [first]
  assert [(f['id'], f['set_id'], f['input_id']) for f in facts.facts_by_ref([public_id])] == [(first, sets.cars, inputs.street)]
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
  from backend.input_facts import serialize_fact, serialize_set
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
  The facts' facets are cached apart, by their sets' projects' generation: a box drawn doesn't recount the metadata
  facets of every project, and the sets the user sees are in the metadata facets' key only when a facts filter is on
  """
  shown = [annotated.cars, annotated.night, annotated.sub]
  # the sets seen (per user) don't change the other facets' key without a facts filter
  assert InputFilters(fact_sets=shown).key(facts=False) == InputFilters(fact_sets=[annotated.cars]).key(facts=False) == InputFilters().key(facts=False)
  assert InputFilters(fact_sets=shown, label='car').key(facts=False) != InputFilters(fact_sets=shown).key(facts=False)
  assert InputFilters.from_key(InputFilters(fact_sets=shown, label='car').key()).label == 'car'
  # per project: a's changes don't touch the generation of ab's sets
  monkeypatch.setattr(catalog, 'redis_available', lambda: False)
  a, ab = catalog.facts_generation([annotated.cars]), catalog.facts_generation([annotated.ab])
  catalog.facts_changed('a')
  assert catalog.facts_generation([annotated.cars]) != a and catalog.facts_generation([annotated.ab]) == ab
  assert catalog.facts_generation([]) == ()
  # without a facts filter, the version doesn't follow them
  assert catalog.facets_version(['a']) == catalog.facets_version(['a'], ())
  assert len(catalog.facets_version(['a'], [annotated.cars])) == 6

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
  catalog.facts_changed('a')
  found = listed()
  assert counted == ['facets', 'facts', 'facts', 'facts']
  assert {'label': 'truck', 'count': 1} in found['labels']
  catalog.cached_facets.cache_clear()
  catalog.cached_fact_facets.cache_clear()
