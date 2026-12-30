"""
The API of inputs and collections (api/inputs.py, api/collections.py) with the SQL mocked (backend/inputs/catalog.py):
permissions, validation, the answers. The SQL itself is tested in test_input_catalog.py. See tests/TESTING.md.
"""
import datetime
from urllib.parse import quote
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from flask import jsonify

DATE = datetime.datetime(2026, 11, 20, 10, 30)


def collection_row(**kwargs):
  return {
    'id': 3, 'project_id': 'a', 'name': 'night/hard', 'description': '', 'created_at': DATE, 'updated_at': DATE,
    'archived_at': None, 'latest_version': 2, 'size': 2,
    'created_by_id': 1, 'created_by_user_name': 'alice', 'created_by_full_name': 'Alice A', **kwargs,
  }


def version_row(version=2, **kwargs):
  return {'id': 10 + version, 'version': version, 'created_at': DATE, 'notes': '', 'size': 2, 'created_by_id': 2,
          'created_by_user_name': 'bob', 'created_by_full_name': 'Bob B', **kwargs}


class Permissions:
  """Who can do what in the tests: {(project, permission)}. Like the real require_project_access, answers 401/403."""
  def __init__(self, *allowed):
    self.allowed = set(allowed)
    self.checked = []

  def grant(self, project, *permissions):
    for permission in permissions:
      self.allowed.add((project, permission))

  def require(self, user_info, project_id, permission='runs.act'):
    self.checked.append((project_id, permission))
    if (project_id, permission) in self.allowed:
      return None
    return jsonify({"error": "Forbidden", "reason": "missing_role"}), 403

  def can(self, permission, project_id, actor=None):
    return (project_id, permission) in self.allowed


@pytest.fixture
def apis(monkeypatch):
  from backend.inputs import catalog
  from backend.api import inputs, collections
  permissions = Permissions()
  # bob reads a and its subprojects, develops in a
  permissions.grant('a', 'project.read', 'collections.write')
  permissions.grant('a/b', 'project.read')
  user = {'is_authenticated': True, 'user_id': 2, 'user_name': 'bob'}
  for module in (inputs, collections):
    monkeypatch.setattr(module, 'require_project_access', permissions.require)
    monkeypatch.setattr(module, 'can', permissions.can)
    monkeypatch.setattr(module, 'get_current_user', lambda to_jsonify=True: user, raising=False)
  # like the real one: what the caller can't see answers like what doesn't exist
  monkeypatch.setattr(collections, 'hidden_refusal', lambda project_id, not_found: None if permissions.can('project.read', project_id) else not_found)
  db_session = MagicMock()
  monkeypatch.setattr(collections, 'db_session', db_session)
  monkeypatch.setattr(inputs, 'db_session', db_session)
  audited = []
  for module in (inputs, collections):
    monkeypatch.setattr(module, 'audit', lambda *args, **kwargs: audited.append((args, kwargs)))
  # every SQL function is a mock, configured by the tests
  fake = SimpleNamespace()
  for name in ('scope_projects', 'project_exists', 'list_inputs', 'list_input_ids', 'input_by_id', 'input_in_scope', 'input_stats', 'in_collections_of',
               'input_runs', 'input_batches', 'input_collections', 'inputs_outside', 'collections_of', 'collection_by_id', 'find_collection', 'name_taken',
               'create_collection', 'add_version', 'update_collection', 'versions_of', 'version_of', 'members', 'member_ids',
               'member_refs', 'favorite_ids', 'set_favorite', 'pins_of', 'region_counts', 'set_pin', 'group_ids_of', 'groups_of', 'group_exists', 'add_inputs', 'clear_pins', 'archived_count', 'metadata_values', 'inputs_at', 'version_changes', 'list_regions',
               'image_sizes_of', 'image_size_of', 'record_image_size', 'member_regions'):
    mock = MagicMock(name=name)
    monkeypatch.setattr(catalog, name, mock)
    setattr(fake, name, mock)
  fake.scope_projects.side_effect = lambda project: [project, f"{project}/b", f"{project}/secret"]
  fake.favorite_ids.return_value = set()
  fake.pins_of.return_value = {}
  fake.region_counts.return_value = {}
  fake.group_ids_of.return_value = []
  fake.groups_of.return_value = []
  fake.archived_count.return_value = 0
  fake.inputs_at.return_value = []
  fake.version_changes.return_value = {}
  fake.inputs_outside.return_value = []
  fake.name_taken.return_value = None
  fake.collection_by_id.return_value = collection_row()
  fake.version_of.side_effect = lambda collection_id, version: version_row(version) if version <= 2 else None
  fake.project_exists.return_value = True
  fake.image_sizes_of.return_value = []
  fake.image_size_of.return_value = (None, None)
  fake.record_image_size.return_value = True
  fake.member_regions.return_value = []
  # the sets the Inputs page and collections count annotations in (backend/inputs/annotation_catalog.py)
  from backend.inputs import annotation_catalog
  for name in ('sets_of', 'annotation_counts', 'set_by_id', 'annotations_by_ref'):
    mock = MagicMock(name=f"annotations.{name}")
    monkeypatch.setattr(annotation_catalog, name, mock)
    setattr(fake, name, mock)
  fake.sets_of.return_value = []
  fake.annotation_counts.return_value = {}
  fake.annotations_by_ref.return_value = []
  yield SimpleNamespace(inputs=inputs, collections=collections, sql=fake, permissions=permissions, user=user, db=db_session, audited=audited)


def call(dummy_app, handler, *args, url='/api/v1/x', method='GET', json=None):
  with dummy_app.test_request_context(url, method=method, json=json):
    response = handler(*args)
    if isinstance(response, tuple):
      response, status = response
      response.status_code = status
    return response


# ==========================================
# Inputs
# ==========================================

def test_inputs_of_the_subprojects_the_user_can_read(apis, dummy_app):
  apis.sql.list_inputs.return_value = {"inputs": [{'id': 1, 'database': '/d', 'path': 'n/a.png', 'data': {}, 'runs': 2, 'first_run_at': DATE, 'last_run_at': DATE}],
                                       "total": 1, "databases": [{"database": "/d", "count": 1}], "folders": []}
  response = call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&q=night&folder=/n/&live=0&sort=path&limit=10&offset=20')
  assert response.status_code == 200
  data = response.get_json()
  assert data['inputs'][0]['name'] == 'a.png' and data['inputs'][0]['thumbnail_url'] == '/api/v1/inputs/1/thumbnail?project=a'
  assert (data['total'], data['limit'], data['offset']) == (1, 10, 20)
  projects, filters, sort, limit, offset = apis.sql.list_inputs.call_args[0]
  # a/secret is a subproject bob can't read
  assert projects == ['a', 'a/b']
  assert (filters.tokens, filters.folder, filters.live, filters.database, sort, limit, offset) == (['night'], '/n', False, None, 'path', 10, 20)
  # not the first page: no facets
  assert apis.sql.list_inputs.call_args.kwargs == {'with_facets': False, 'with_metadata': True, 'with_folders': True, 'with_page': True, 'cached': True}
  assert data['inputs'][0]['full_path'] == '/d/n/a.png' and filters.metadata == {}
  call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&meta=%7B%22weather%22%3A%5B%22rain%22%5D%7D')
  assert apis.sql.list_inputs.call_args[0][1].metadata == {'weather': ['rain']}
  assert call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&meta=rain').status_code == 400
  call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&meta=' + quote('{"iso": {"min": 200, "max": 800}, "lux": {"min": 1.5}}'))
  assert apis.sql.list_inputs.call_args[0][1].metadata == {'iso': {'min': 200, 'max': 800}, 'lux': {'min': 1.5, 'max': None}}
  assert call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&meta=' + quote('{"iso": {"min": "a"}}')).status_code == 400


def test_metadata_values_with_the_filters(apis, dummy_app):
  apis.sql.metadata_values.return_value = {"key": "city", "count": 1, "distinct": 1, "type": "string", "values": [{"value": "Paris", "count": 1}]}
  meta = quote('{"weather": ["rain"]}')
  response = call(dummy_app, apis.inputs.list_metadata_values, url=f'/api/v1/inputs/metadata-values?project=a&q=night&folder=/n&meta={meta}&key=city&search=par')
  assert response.status_code == 200 and response.get_json()['values'] == [{"value": "Paris", "count": 1}]
  projects, filters, key, search = apis.sql.metadata_values.call_args[0]
  assert (projects, filters.tokens, filters.folder, filters.metadata, key, search) == (['a', 'a/b'], ['night'], '/n', {'weather': ['rain']}, 'city', 'par')
  assert call(dummy_app, apis.inputs.list_metadata_values, url='/api/v1/inputs/metadata-values?project=a').status_code == 400
  assert call(dummy_app, apis.inputs.list_metadata_values, url='/api/v1/inputs/metadata-values?project=other&key=city').status_code == 403


def test_inputs_facets_on_the_first_page_only(apis, dummy_app):
  apis.sql.list_inputs.return_value = {"inputs": [], "total": None, "databases": None, "folders": None}
  call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a')
  assert apis.sql.list_inputs.call_args.kwargs == {'with_facets': True, 'with_metadata': True, 'with_folders': True, 'with_page': True, 'cached': True}
  data = call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&offset=200').get_json()
  assert apis.sql.list_inputs.call_args.kwargs == {'with_facets': False, 'with_metadata': True, 'with_folders': True, 'with_page': True, 'cached': True}
  assert (data['total'], data['databases'], data['folders']) == (None, None, None)
  # asked for
  call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&offset=200&facets=1')
  assert apis.sql.list_inputs.call_args.kwargs == {'with_facets': True, 'with_metadata': True, 'with_folders': True, 'with_page': True, 'cached': True}
  # the folders only: the tree of folders; no page, the counts only
  call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&folder=/n&facets=folders&limit=1')
  assert apis.sql.list_inputs.call_args.kwargs == {'with_facets': True, 'with_metadata': False, 'with_folders': True, 'with_page': False, 'cached': True}
  # ...and the metadata without them
  call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&facets=metadata&limit=1')
  assert apis.sql.list_inputs.call_args.kwargs == {'with_facets': True, 'with_metadata': True, 'with_folders': False, 'with_page': False, 'cached': True}
  call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&facets=0')
  assert apis.sql.list_inputs.call_args.kwargs == {'with_facets': False, 'with_metadata': True, 'with_folders': True, 'with_page': True, 'cached': True}


def test_ids_of_every_matching_input(apis, dummy_app):
  apis.sql.list_input_ids.return_value = {"ids": [3, 1, 2], "total": 3, "too_many": False}
  response = call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&q=night&folder=n&sort=path&fields=id&limit=10&offset=20')
  assert response.status_code == 200
  assert response.get_json() == {"ids": [3, 1, 2], "total": 3, "too_many": False, "max": 50_000}
  projects, filters, sort = apis.sql.list_input_ids.call_args[0]
  assert projects == ['a', 'a/b'] and (filters.tokens, filters.folder, filters.live, sort) == (['night'], 'n', True, 'path')
  # as many as a version holds, whatever the page asked
  assert apis.sql.list_input_ids.call_args.kwargs == {'cap': 50_000}
  apis.sql.list_inputs.assert_not_called()
  # too many: the web app asks to narrow the filters
  apis.sql.list_input_ids.return_value = {"ids": [], "total": None, "too_many": True}
  assert call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&fields=id').get_json()['too_many'] is True
  # only ids, and readers only
  assert call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&fields=path').status_code == 400
  assert call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=other&fields=id').status_code == 403


def test_regions_of_every_matching_input(apis, dummy_app):
  region = {'input': 3, 'region': {'type': 'bbox', 'x': 0, 'y': 0, 'w': 1, 'h': 1, 'annotation': 'abcdefghijklmnop'}}
  apis.sql.list_regions.return_value = {"regions": [region], "too_many": False}
  response = call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&label=car&fields=regions')
  assert response.get_json() == {"regions": [region], "too_many": False, "max": 50_000}
  projects, filters, _ = apis.sql.list_regions.call_args[0]
  assert (projects, filters.label) == (['a', 'a/b'], 'car')
  assert call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=other&fields=regions').status_code == 403


def test_inputs_need_a_readable_project(apis, dummy_app):
  assert call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs').status_code == 400
  assert call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a/../x').status_code == 400
  assert call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=other').status_code == 403
  assert call(dummy_app, apis.inputs.list_inputs, url='/api/v1/inputs?project=a&sort=id').status_code == 400
  apis.sql.list_inputs.assert_not_called()


def add(dummy_app, apis, body):
  return call(dummy_app, apis.inputs.add_inputs, url='/api/v1/inputs', method='POST', json=body)


def test_add_inputs_before_any_run(apis, dummy_app):
  apis.sql.add_inputs.return_value = [{'id': 7, 'database': '/d', 'path': 'n/a.raw', 'new': True}, {'id': 8, 'database': '/d', 'path': 'n/b.raw', 'new': False}]
  body = {'project': 'a', 'inputs': [
    {'database': '/d', 'path': '/n/a.raw', 'metadata': {'sensor': 'imx766'}}, {'database': '/d', 'path': 'n\\b.raw'}, {'database': '/d', 'path': 'n/a.raw'},
  ]}
  response = add(dummy_app, apis, body)
  assert response.status_code == 200, response.get_json()
  assert response.get_json() == {'inputs': [{'id': 7, 'public_id': None, 'database': '/d', 'path': 'n/a.raw', 'new': True}, {'id': 8, 'public_id': None, 'database': '/d', 'path': 'n/b.raw', 'new': False}], 'added': 1, 'known': 1}
  # databases like runs send them: /d/ and /d are one
  body = {'project': 'a', 'inputs': [{'database': d, 'path': 'x'} for d in ('/d/', '/d', '//d', '//srv/share/', 'C:\\data\\')]}
  add(dummy_app, apis, body)
  assert [i['database'] for i in apis.sql.add_inputs.call_args[0][1]] == ['/d', '//d', '//srv/share', 'C:/data']
  add(dummy_app, apis, {'project': 'a', 'inputs': [{'database': '/d', 'path': '/n/a.raw', 'metadata': {'sensor': 'imx766'}}, {'database': '/d', 'path': 'n\\b.raw'}, {'database': '/d', 'path': 'n/a.raw'}]})
  # paths relative to their database, once each
  assert apis.sql.add_inputs.call_args[0] == ('a', [{'database': '/d', 'path': 'n/a.raw', 'metadata': {'sensor': 'imx766'}}, {'database': '/d', 'path': 'n/b.raw', 'metadata': None}])
  assert ('a', 'collections.write') in apis.permissions.checked
  assert apis.db.commit.call_count == 3
  (action, *_), kwargs = apis.audited[-1]
  # audited when metadata changes, even without new inputs
  assert len(apis.audited) == 3
  assert action == 'input.add' and kwargs['meta']['added'] == 1 and kwargs['meta']['with_metadata'] == 1 and kwargs['project_id'] == 'a'


def test_add_inputs_checks(apis, dummy_app):
  assert add(dummy_app, apis, {'project': 'a/b', 'inputs': [{'database': '/d', 'path': 'x'}]}).status_code == 403  # a viewer of a/b
  for inputs in ([], None, [{'database': '/d'}], [{'path': 'x'}], [{'database': '/d', 'path': '../x'}], [{'database': '/d', 'path': 'x', 'metadata': [1]}]):
    response = add(dummy_app, apis, {'project': 'a', 'inputs': inputs})
    assert (response.status_code, response.get_json()['reason']) == (400, 'invalid_inputs'), inputs
  assert add(dummy_app, apis, {'project': 'a', 'inputs': [{'database': '/d', 'path': f'{i}'} for i in range(10_001)]}).status_code == 413
  assert add(dummy_app, apis, ['not', 'an', 'object']).status_code == 400
  apis.sql.project_exists.return_value = False
  assert add(dummy_app, apis, {'project': 'a', 'inputs': [{'database': '/d', 'path': 'x'}]}).status_code == 404
  apis.sql.add_inputs.assert_not_called()
  assert not apis.audited


def test_an_input_with_its_runs(apis, dummy_app):
  apis.sql.input_in_scope.return_value = {'id': 1, 'database': '/d', 'path': 'a.png', 'data': {}, 'runs': 1, 'first_run_at': DATE, 'last_run_at': DATE}
  apis.sql.input_runs.return_value = [{
    'id': 9, 'project': 'a/b', 'batch': 'default', 'commit': 'abc', 'branch': 'main', 'user': 'bob', 'origin': 'ci', 'platform': 'linux',
    'configurations': ['base'], 'created_date': DATE, 'deleted': False, 'is_failed': True, 'is_pending': False, 'is_running': False,
    'missed': [{'reason': 'too dark'}], 'output_dir_override': '/storage/run', 'input_git': 'untracked',
  }]
  apis.sql.input_batches.return_value = [{'batch': 'default', 'project': 'a/b', 'runs': 3, 'last_run_at': DATE, 'commit': 'abc', 'branch': 'main'}]
  apis.sql.input_collections.return_value = [{'id': 4, 'name': 'night', 'project': 'a', 'latest_version': 2, 'versions': 1, 'in_latest': False}]
  data = call(dummy_app, apis.inputs.get_input, 1, url='/api/v1/inputs/1?project=a').get_json()
  # what uses it: the batches of the projects the user reads, the collections the project sees (the user's too)
  assert data['batches'] == [{'batch': 'default', 'project': 'a/b', 'runs': 3, 'last_run_at': "2026-11-20T10:30:00Z", 'commit': 'abc', 'branch': 'main'}]
  assert data['collections'] == [{'id': 4, 'public_id': None, 'name': 'night', 'project': 'a', 'latest_version': 2, 'versions': 1, 'in_latest': False}]
  assert apis.sql.input_batches.call_args[0] == (1, ['a', 'a/b'])
  assert apis.sql.input_collections.call_args[0] == (1, ['a'], 2)
  # `runs` is the list of the latest: how many in all, and how many are listed at most
  assert (data['runs_count'], data['runs_limit']) == (1, 50)
  assert data['id'] == 1 and data['runs'] == [{
    'id': 9, 'public_id': None, 'project': 'a/b', 'batch': 'default', 'commit': 'abc', 'branch': 'main', 'user': 'bob', 'origin': 'ci', 'platform': 'linux',
    'configurations': ['base'], 'created_date': "2026-11-20T10:30:00Z", 'deleted': False, 'is_failed': True, 'missed': [{'reason': 'too dark'}], 'is_pending': False,
    'is_running': False, 'output_dir_url': '/s/storage/run',
    # its input is in the repository, and its commit doesn't have it: it can't be reproduced from it
    'input_git': 'untracked',
  }]
  assert apis.sql.input_runs.call_args[0] == (1, ['a', 'a/b'])


def test_inputs_by_their_path(apis, dummy_app):
  get = lambda query: call(dummy_app, apis.inputs.get_inputs_by_path, url=f'/api/v1/inputs/by-path?{query}')
  street, other = ({'id': i, 'public_id': None, 'database': database, 'path': 'night/a.png', 'data': {}, 'runs': 1} for i, database in ((1, '/d'), (2, 's3://frames')))
  apis.sql.inputs_at.return_value = [street, other]
  # several databases have the path: all of them, never one of them
  assert [i['database'] for i in get('project=a&path=night/a.png').get_json()['inputs']] == ['/d', 's3://frames']
  assert apis.sql.inputs_at.call_args[0] == ('night/a.png', None, ['a', 'a/b'], ['a'], 2)
  get('project=a/b&path=1&database=s3://frames')
  assert apis.sql.inputs_at.call_args[0] == ('1', 's3://frames', ['a/b'], ['a/b', 'a'], 2)
  # an input says which others have its path
  apis.sql.input_in_scope.return_value = street
  for name in ('input_runs', 'input_batches', 'input_collections'):
    getattr(apis.sql, name).return_value = []
  assert call(dummy_app, apis.inputs.get_input, 1, url='/api/v1/inputs/1?project=a').get_json()['same_path'] == [{'id': 2, 'public_id': None, 'database': 's3://frames'}]
  # none: like an unknown id
  apis.sql.inputs_at.return_value = []
  assert (get('project=a&path=x').status_code, get('project=a&path=x').get_json()['reason']) == (404, 'input_not_found')
  assert get('project=a&path=%00').status_code == 404 and get('project=a').status_code == 400
  assert get('project=other&path=x').status_code == 403


def test_inputs_of_other_projects_are_not_found(apis, dummy_app):
  apis.sql.input_in_scope.return_value = None
  apis.sql.in_collections_of.return_value = False
  response = call(dummy_app, apis.inputs.get_input, 1, url='/api/v1/inputs/1?project=a/b')
  assert response.status_code == 404
  apis.sql.input_by_id.assert_not_called()
  # ...unless a collection the project sees has it: a/b sees a's collections
  apis.sql.in_collections_of.return_value = True
  apis.sql.input_by_id.return_value = {'id': 1, 'database': '/d', 'path': 'a.png', 'data': {}}
  apis.sql.input_stats.return_value = {'runs': 0, 'first_run_at': None, 'last_run_at': None}
  apis.sql.input_runs.return_value = []
  response = call(dummy_app, apis.inputs.get_input, 1, url='/api/v1/inputs/1?project=a/b')
  assert response.status_code == 200 and response.get_json()['runs'] == []
  # bob's personal collections count, not others'
  assert apis.sql.in_collections_of.call_args[0] == (1, ['a/b', 'a'], 2)


# ==========================================
# Thumbnails and files
# ==========================================

@pytest.fixture
def image(apis, storage_in_tmp, tmp_path, monkeypatch):
  from PIL import Image
  Image.new('RGB', (600, 300), (200, 20, 20)).save(tmp_path / 'red.png')
  (tmp_path / 'raw.bin').write_bytes(b'\x00' * 64)
  rows = {
    1: {'id': 1, 'database': str(tmp_path), 'path': 'red.png', 'data': {}},
    2: {'id': 2, 'database': str(tmp_path), 'path': 'raw.bin', 'data': {}},
    3: {'id': 3, 'database': str(tmp_path), 'path': 'gone.png', 'data': {}},
    4: {'id': 4, 'database': 'relative', 'path': 'a.png', 'data': {}},
    5: {'id': 5, 'database': '/etc', 'path': 'passwd', 'data': {}},
  }
  apis.sql.input_by_id.side_effect = rows.get
  # runs of the project used them all
  apis.sql.input_in_scope.side_effect = lambda input_id, scope: rows.get(input_id)
  apis.sql.in_collections_of.return_value = False
  from backend import thumbnails, files
  from backend.api import files as files_api
  monkeypatch.setattr(thumbnails, 'site_decoders', lambda: ())
  # no Redis in tests: compute
  monkeypatch.setattr(thumbnails, 'cached_thumbnail', lambda path, mtime_ns, size: thumbnails.make_thumbnail(path, size))
  monkeypatch.setattr(files_api, 'check_read_access', lambda path: None)
  return tmp_path


def test_an_input_lists_its_sidecars(apis, image, dummy_app, monkeypatch):
  for name in ('red.metadata.yaml', 'red.imgprops', 'red/red.cde', 'redder.metadata.yaml'):
    (image / name).parent.mkdir(exist_ok=True)
    (image / name).write_text('{}')
  monkeypatch.setenv('QABOARD_INPUT_SIDECARS', '{".png": ["{stem}.imgprops", "{stem}/{stem}.cde"]}')
  apis.sql.input_in_scope.return_value = {'id': 1, 'database': str(image), 'path': 'red.png', 'data': {}, 'runs': 0, 'first_run_at': DATE, 'last_run_at': DATE}
  apis.sql.input_runs.return_value = []
  data = call(dummy_app, apis.inputs.get_input, 1, url='/api/v1/inputs/1?project=a').get_json()
  assert [(f['name'], f['size']) for f in data['sidecars']] == [('red.metadata.yaml', 2), ('red.imgprops', 2), ('red/red.cde', 2)]
  assert data['sidecars'][2]['url'] == f"/s{image}/red/red.cde"
  # outside the storage: the server doesn't say
  apis.sql.input_in_scope.return_value = {'id': 5, 'database': '/etc', 'path': 'passwd', 'data': {}, 'runs': 1, 'first_run_at': DATE, 'last_run_at': DATE}
  assert call(dummy_app, apis.inputs.get_input, 5, url='/api/v1/inputs/5?project=a').get_json()['sidecars'] is None


def test_where_viewers_read_inputs_that_arent_images(apis, image, dummy_app):
  """Audio, text, folders...: the web app opens them with its viewers, from the file browser's URL"""
  from PIL import Image
  (image / 'clip.wav').write_bytes(b'RIFF')
  (image / 'slice' / 'images').mkdir(parents=True)
  (image / 'slice' / 'labels.json').write_text('{}')
  Image.new('RGB', (40, 20), (20, 200, 20)).save(image / 'slice' / 'images' / 'b.png')
  Image.new('RGB', (40, 20), (20, 20, 200)).save(image / 'slice' / 'images' / 'a.png')
  rows = {6: {'id': 6, 'database': str(image), 'path': 'clip.wav', 'data': {}, 'runs': 1, 'first_run_at': DATE, 'last_run_at': DATE},
          7: {'id': 7, 'database': str(image), 'path': 'slice', 'data': {}, 'runs': 1, 'first_run_at': DATE, 'last_run_at': DATE},
          5: {'id': 5, 'database': '/etc', 'path': 'passwd', 'data': {}, 'runs': 1, 'first_run_at': DATE, 'last_run_at': DATE}}
  apis.sql.input_in_scope.side_effect = lambda input_id, scope: rows.get(input_id)
  apis.sql.input_runs.return_value = []
  data = call(dummy_app, apis.inputs.get_input, 6, url='/api/v1/inputs/6?project=a').get_json()
  assert (data['file_url'], data['size']) == (f"/s{image}/clip.wav", 4) and 'files' not in data
  data = call(dummy_app, apis.inputs.get_input, 7, url='/api/v1/inputs/7?project=a').get_json()
  assert data['is_folder'] and not data['files_truncated']
  assert [(f['name'], f['url']) for f in data['files']] == [
    ('labels.json', f"/s{image}/slice/labels.json"), ('images/a.png', f"/s{image}/slice/images/a.png"), ('images/b.png', f"/s{image}/slice/images/b.png")]
  # a folder's thumbnail is its first image
  from PIL import Image as PILImage
  import io
  response = call(dummy_app, apis.inputs.input_thumbnail, 7, url='/api/v1/inputs/7/thumbnail?project=a')
  assert response.status_code == 200
  assert PILImage.open(io.BytesIO(response.get_data())).convert('RGB').getpixel((10, 5))[2] > 150
  # without one, it says so
  (image / 'empty').mkdir()
  rows[8] = {**rows[7], 'id': 8, 'path': 'empty'}
  response = call(dummy_app, apis.inputs.input_thumbnail, 8, url='/api/v1/inputs/8/thumbnail?project=a')
  assert (response.status_code, response.get_json()['reason'], response.get_json()['is_folder']) == (404, 'no_thumbnail', True)
  # outside the storage, or in the repository: nothing to read
  data = call(dummy_app, apis.inputs.get_input, 5, url='/api/v1/inputs/5?project=a').get_json()
  assert data['id'] and 'file_url' not in data


def test_the_image_server_shows_only_upright_images(apis, image, dummy_app):
  """Annotations are in the pixels as browsers show them, and the image server ignores or half-applies EXIF orientations"""
  from PIL import Image
  import struct, zlib
  def exif(orientation):
    tags = Image.Exif()
    tags[0x0112] = orientation
    return tags
  picture = Image.new('RGB', (40, 20), (200, 20, 20))
  picture.save(image / 'plain.jpg')
  picture.save(image / 'plain.png')
  picture.save(image / 'upright.jpg', exif=exif(1))
  picture.save(image / 'rotated.jpg', exif=exif(6))
  picture.save(image / 'mirrored.jpg', exif=exif(2))
  picture.save(image / 'rotated.png', exif=exif(6))
  picture.convert('CMYK').save(image / 'cmyk.jpg')
  (image / 'broken.jpg').write_bytes(b'not a jpeg')
  # the EXIF of PNGs can come after their pixels
  png, tags = (image / 'plain.png').read_bytes(), exif(6).tobytes().removeprefix(b'Exif\0\0')
  end = png.index(b'IEND') - 4
  chunk = struct.pack('>I', len(tags)) + b'eXIf' + tags + struct.pack('>I', zlib.crc32(b'eXIf' + tags))
  (image / 'late.png').write_bytes(png[:end] + chunk + png[end:])
  apis.sql.input_runs.return_value = []
  def tiles(name):
    apis.sql.input_in_scope.side_effect = None
    apis.sql.input_in_scope.return_value = {'id': 6, 'database': str(image), 'path': name, 'data': {}, 'runs': 1, 'first_run_at': DATE, 'last_run_at': DATE}
    data = call(dummy_app, apis.inputs.get_input, 6, url='/api/v1/inputs/6?project=a').get_json()
    assert data['file_url'] == f"/s{image}/{name}"
    return data.get('tiles', False)
  assert [name for name in ('plain.jpg', 'plain.png', 'upright.jpg') if not tiles(name)] == []
  assert [name for name in ('rotated.jpg', 'mirrored.jpg', 'rotated.png', 'late.png', 'cmyk.jpg', 'broken.jpg') if tiles(name)] == []


def test_the_image_server_shows_the_tiffs_it_reads(apis, image, dummy_app):
  """The others it answers with other pixels, not with an error: turned, noise, nothing (tried on Cantaloupe 5.0.8)"""
  import numpy as np
  import tifffile
  from PIL import Image
  gray, rgb = np.zeros((20, 40)), np.zeros((20, 40, 3))
  (image / 'frames').mkdir()
  (image / 'depth').mkdir()
  tifffile.imwrite(image / 'gray16.tif', gray.astype('uint16'))
  tifffile.imwrite(image / 'rgb16.TIFF', rgb.astype('uint16'), photometric='rgb', compression='zlib')
  tifffile.imwrite(image / 'upright.tif', rgb.astype('uint8'), photometric='rgb', extratags=[(274, 'H', 1, 1, True)])
  Image.new('RGB', (40, 20)).save(image / 'jpeg.tif', compression='jpeg')
  tifffile.imwrite(image / 'turned.tif', rgb.astype('uint16'), photometric='rgb', extratags=[(274, 'H', 1, 3, True)])
  tifffile.imwrite(image / 'float.tif', gray.astype('float32'))
  tifffile.imwrite(image / 'uint32.tif', gray.astype('uint32'))
  Image.new('RGB', (40, 20)).save(image / 'zstd.tif', compression='zstd')
  Image.new('CMYK', (40, 20)).save(image / 'cmyk.tif')
  (image / 'broken.tif').write_bytes(b'not a tiff')
  for i in range(3):
    tifffile.imwrite(image / 'frames' / f'{i}.tif', gray.astype('uint16') + 1000 * i)
    tifffile.imwrite(image / 'depth' / f'{i}.tif', gray.astype('float32') + i)
  apis.sql.input_runs.return_value = []
  def tiles(name):
    apis.sql.input_in_scope.side_effect = None
    apis.sql.input_in_scope.return_value = {'id': 6, 'database': str(image), 'path': name, 'data': {}, 'runs': 1, 'first_run_at': DATE, 'last_run_at': DATE}
    data = call(dummy_app, apis.inputs.get_input, 6, url='/api/v1/inputs/6?project=a').get_json()
    assert data['file_url'] == f"/s{image}/{name}"
    return data.get('tiles', False)
  assert [name for name in ('gray16.tif', 'rgb16.TIFF', 'upright.tif', 'jpeg.tif', 'frames') if not tiles(name)] == []
  assert [name for name in ('turned.tif', 'float.tif', 'uint32.tif', 'zstd.tif', 'cmyk.tif', 'broken.tif', 'depth') if tiles(name)] == []


def test_thumbnails(apis, image, dummy_app):
  from PIL import Image
  import io
  response = call(dummy_app, apis.inputs.input_thumbnail, 1, url='/api/v1/inputs/1/thumbnail?project=a&size=100')
  assert response.status_code == 200 and response.mimetype == 'image/jpeg'
  assert response.headers['Cache-Control'] == 'private, max-age=86400' and response.headers['ETag']
  thumbnail = Image.open(io.BytesIO(response.get_data()))
  assert thumbnail.size == (128, 64) and thumbnail.format == 'JPEG'
  etag = response.headers['ETag']
  with dummy_app.test_request_context('/api/v1/inputs/1/thumbnail?project=a&size=100', headers={'If-None-Match': etag}):
    assert apis.inputs.input_thumbnail(1).status_code == 304


def test_big_thumbnails_stay_longer_in_browsers(apis, image, dummy_app):
  response = call(dummy_app, apis.inputs.input_thumbnail, 1, url='/api/v1/inputs/1/thumbnail?project=a&size=1024')
  assert response.status_code == 200 and response.headers['ETag']
  assert response.headers['Cache-Control'] == 'private, max-age=604800'


def test_thumbnails_when_busy(apis, image, dummy_app, monkeypatch):
  from backend import thumbnails
  def busy(path, size, **kwargs):
    raise thumbnails.Busy()
  monkeypatch.setattr(thumbnails, 'make_thumbnail', busy)
  response = call(dummy_app, apis.inputs.input_thumbnail, 1, url='/api/v1/inputs/1/thumbnail?project=a&size=1024')
  assert (response.status_code, response.get_json()['reason']) == (503, 'busy')
  assert response.headers['Retry-After'] == '2' and response.headers['Cache-Control'] == 'no-store'
  assert 'ETag' not in response.headers


def test_no_thumbnails(apis, image, dummy_app):
  response = call(dummy_app, apis.inputs.input_thumbnail, 2, url='/api/v1/inputs/2/thumbnail?project=a')
  assert (response.status_code, response.get_json()['reason']) == (404, 'no_thumbnail')
  response = call(dummy_app, apis.inputs.input_thumbnail, 3, url='/api/v1/inputs/3/thumbnail?project=a')
  assert (response.status_code, response.get_json()['reason']) == (404, 'missing_file')
  response = call(dummy_app, apis.inputs.input_thumbnail, 4, url='/api/v1/inputs/4/thumbnail?project=a')
  assert (response.status_code, response.get_json()['reason']) == (404, 'not_a_file')
  response = call(dummy_app, apis.inputs.input_thumbnail, 99, url='/api/v1/inputs/99/thumbnail?project=a')
  assert response.status_code == 404


def test_folders_the_server_doesnt_see_said_as_they_are(apis, monkeypatch):
  """Where people don't open the server's folders (storage.shared_paths), the list hides none of their inputs"""
  inputs = apis.inputs
  monkeypatch.setattr(inputs.storage, 'shared_paths', lambda: True)
  assert inputs.unreachable_inputs() == "Its inputs are hidden from the list by default."
  monkeypatch.setattr(inputs.storage, 'shared_paths', lambda: False)
  monkeypatch.setattr(inputs.input_previews, 'enabled', lambda: True)
  assert inputs.unreachable_inputs() == "Runs send a preview when they use this input."
  monkeypatch.setattr(inputs.input_previews, 'enabled', lambda: False)
  assert "hidden" not in inputs.unreachable_inputs()


def test_thumbnails_only_of_files_in_the_storage(apis, image, dummy_app):
  response = call(dummy_app, apis.inputs.input_thumbnail, 5, url='/api/v1/inputs/5/thumbnail?project=a')
  assert (response.status_code, response.get_json()['reason']) == (403, 'not-listable')
  response = call(dummy_app, apis.inputs.input_file_content, 5, url='/api/v1/inputs/5/file?project=a')
  assert response.status_code == 403


def test_thumbnails_follow_the_file_rules(apis, image, dummy_app, monkeypatch):
  from backend.api import files as files_api
  monkeypatch.setattr(files_api, 'check_read_access', lambda path: (jsonify({"error": "no", "reason": "forbidden"}), 403))
  assert call(dummy_app, apis.inputs.input_thumbnail, 1, url='/api/v1/inputs/1/thumbnail?project=a').status_code == 403
  assert call(dummy_app, apis.inputs.input_file_content, 1, url='/api/v1/inputs/1/file?project=a').status_code == 403
  # and the project
  assert call(dummy_app, apis.inputs.input_thumbnail, 1, url='/api/v1/inputs/1/thumbnail?project=other').status_code == 403


@pytest.mark.parametrize('endpoint', ['thumbnail', 'file'])
def test_thumbnails_and_files_need_the_project(apis, image, dummy_app, endpoint):
  handler = apis.inputs.input_thumbnail if endpoint == 'thumbnail' else apis.inputs.input_file_content
  # ids are sequential: without the project, the file rules alone would show any project's inputs
  response = call(dummy_app, handler, 1, url=f'/api/v1/inputs/1/{endpoint}')
  assert (response.status_code, response.get_json()['reason']) == (400, 'invalid_project')
  apis.sql.input_by_id.assert_not_called()
  apis.sql.input_in_scope.assert_not_called()
  # a project the user can't read
  response = call(dummy_app, handler, 1, url=f'/api/v1/inputs/1/{endpoint}?project=other')
  assert response.status_code == 403
  apis.sql.input_in_scope.assert_not_called()
  # no run of the project (or of the subprojects bob reads) used it, and no collection it sees has it: as if it didn't exist
  apis.sql.input_in_scope.side_effect = None
  apis.sql.input_in_scope.return_value = None
  response = call(dummy_app, handler, 1, url=f'/api/v1/inputs/1/{endpoint}?project=a/b')
  assert (response.status_code, response.get_json()['reason']) == (404, 'input_not_found')
  assert apis.sql.input_in_scope.call_args[0] == (1, ['a/b'])
  assert apis.sql.in_collections_of.call_args[0] == (1, ['a/b', 'a'], 2)
  apis.sql.input_by_id.assert_not_called()
  # an input that doesn't exist answers the same
  response = call(dummy_app, handler, 99, url=f'/api/v1/inputs/99/{endpoint}?project=a')
  assert (response.status_code, response.get_json()['reason']) == (404, 'input_not_found')
  # a collection the project sees has it (a/b sees a's): the image
  apis.sql.in_collections_of.return_value = True
  response = call(dummy_app, handler, 1, url=f'/api/v1/inputs/1/{endpoint}?project=a/b')
  response.direct_passthrough = False
  assert response.status_code == 200 and response.mimetype == ('image/jpeg' if endpoint == 'thumbnail' else 'image/png')
  response.close()


def test_files(apis, image, dummy_app, monkeypatch):
  response = call(dummy_app, apis.inputs.input_file_content, 1, url='/api/v1/inputs/1/file?project=a')
  response.direct_passthrough = False
  assert response.status_code == 200 and response.mimetype == 'image/png'
  assert response.get_data() == (image / 'red.png').read_bytes()
  response.close()
  # the thumbnail's link names the input like links do: its public id, else its integer id (backend/public_ids.py ref_of)
  monkeypatch.setattr(apis.inputs.db_session, 'get', lambda model, id: SimpleNamespace(id=id, public_id=None))
  response = call(dummy_app, apis.inputs.input_file_content, 2, url='/api/v1/inputs/2/file?project=a')
  assert (response.status_code, response.get_json()['reason']) == (415, 'unsupported_format')
  assert response.get_json()['thumbnail_url'] == '/api/v1/inputs/2/thumbnail?project=a&size=1024'


# ==========================================
# Collections
# ==========================================

def test_list_the_projects_and_its_ancestors_collections(apis, dummy_app):
  apis.sql.collections_of.return_value = [collection_row(), collection_row(id=4, project_id='a/b', name='mine')]
  apis.sql.favorite_ids.return_value = {4}
  apis.sql.pins_of.return_value = {3: [{'id': None, 'name': None}]}
  apis.sql.region_counts.return_value = {3: {'regions': 2, 'region_inputs': 1}}
  data = call(dummy_app, apis.collections.list_collections, url='/api/v1/collections?project=a/b').get_json()
  assert apis.sql.collections_of.call_args == ((['a/b', 'a'],), {'archived': False, 'user_id': 2})
  first, second = data['collections']
  assert (first['ref'], first['inherited'], first['pinned'], first['favorite'], first['can_edit']) == ('a:night/hard', True, True, False, True)
  assert (second['ref'], second['favorite'], second['can_edit']) == ('mine', True, False)
  # how many are regions, where it's quick to count
  assert ([first.get(key) for key in ('regions', 'region_inputs')], 'regions' in second) == ([2, 1], False)
  # bob reads a/b: he makes personal collections there, not shared ones
  assert (data['my_groups'], data['can_pin_everyone'], data['can_create'], data['can_share'], first['can_pin_everyone']) == ([], False, True, False, False)
  # bob's groups, for the pin menu; owners of a pin for everyone
  apis.sql.groups_of.return_value = [{'id': 5, 'name': 'night-team'}]
  apis.permissions.grant('a', 'project.access')
  data = call(dummy_app, apis.collections.list_collections, url='/api/v1/collections?project=a').get_json()
  assert (data['my_groups'], data['can_pin_everyone'], data['can_create'], data['can_share']) == ([{'id': 5, 'public_id': None, 'name': 'night-team'}], True, True, True)
  assert data['collections'][0]['can_pin_everyone'] is True
  apis.sql.pins_of.return_value = {3: [{'id': 5, 'name': 'night-team'}]}
  assert call(dummy_app, apis.collections.list_collections, url='/api/v1/collections?project=a').get_json()['collections'][0]['pinned'] is True
  call(dummy_app, apis.collections.list_collections, url='/api/v1/collections?project=a&archived=1')
  assert apis.sql.collections_of.call_args == ((['a'],), {'archived': True, 'user_id': 2})
  assert call(dummy_app, apis.collections.list_collections, url='/api/v1/collections?project=other').status_code == 403


def test_create(apis, dummy_app):
  apis.sql.create_collection.return_value = 3
  body = {'project': 'a', 'name': ' night / hard ', 'description': 'Hard', 'inputs': [5, 6, 5], 'notes': 'first'}
  response = call(dummy_app, apis.collections.create_collection, url='/api/v1/collections', method='POST', json=body)
  assert response.status_code == 201
  # members: (input, region), None for a whole input
  assert apis.sql.create_collection.call_args[0] == ('a', 'night/hard', 'Hard', [(5, None), (6, None)], 'first', 2)
  assert apis.sql.inputs_outside.call_args[0] == ([5, 6], ['a', 'a/b'])
  apis.db.commit.assert_called_once()
  assert response.get_json()['id'] == 3


def test_personal_collections(apis, dummy_app):
  """Anyone who reads the project makes personal collections: only their creator sees and edits them"""
  def create(body):
    return call(dummy_app, apis.collections.create_collection, url='/api/v1/collections', method='POST', json=body)
  apis.sql.create_collection.return_value = 4
  apis.sql.collection_by_id.return_value = collection_row(id=4, project_id='a/b', shared=False, created_by_id=2)
  # bob only reads a/b
  assert create({'project': 'a/b', 'name': 'x', 'inputs': []}).status_code == 403
  response = create({'project': 'a/b', 'name': 'x', 'inputs': [], 'shared': False})
  assert response.status_code == 201, response.get_json()
  assert apis.sql.create_collection.call_args[1] == {'shared': False}
  assert (response.get_json()['shared'], response.get_json()['mine'], response.get_json()['can_edit']) == (False, True, True)
  assert create({'project': 'a/b', 'name': 'x', 'inputs': [], 'shared': 'no'}).status_code == 400
  # he edits it without collections.write, and can't share it there
  edit = lambda body: call(dummy_app, apis.collections.edit_collection, 4, url='/api/v1/collections/4', method='PATCH', json=body)
  assert edit({'description': 'mine'}).status_code == 200
  assert edit({'shared': True}).status_code == 403
  apis.sql.update_collection.assert_called_once_with(4, {'description': 'mine'})
  # no pins on personal collections
  response = call(dummy_app, apis.collections.pin_collection, 4, url='/api/v1/collections/4/pins', method='PUT', json={'group': None})
  assert (response.status_code, response.get_json()['reason']) == (400, 'personal_collection')
  # someone else's: as if it didn't exist
  apis.sql.collection_by_id.return_value = collection_row(id=4, project_id='a/b', shared=False, created_by_id=1)
  assert call(dummy_app, apis.collections.read_collection, 4, url='/api/v1/collections/4').status_code == 404
  assert edit({'description': 'theirs'}).status_code == 404
  # resolved for their creator only
  apis.sql.find_collection.return_value = None
  call(dummy_app, apis.collections.resolve_collection, url='/api/v1/collections/resolve?project=a&ref=x')
  assert apis.sql.find_collection.call_args[1] == {'user_id': 2}


def test_names_taken_by_someone_elses_personal_collection(apis, dummy_app):
  apis.sql.name_taken.return_value = 4
  apis.sql.collection_by_id.return_value = collection_row(id=4, shared=False, created_by_id=1)
  response = call(dummy_app, apis.collections.create_collection, url='/api/v1/collections', method='POST', json={'project': 'a', 'name': 'x', 'inputs': [], 'shared': False})
  assert response.status_code == 409 and 'id' not in response.get_json()
  # yours: its id, to open it
  apis.sql.collection_by_id.return_value = collection_row(id=4, shared=False, created_by_id=2)
  response = call(dummy_app, apis.collections.create_collection, url='/api/v1/collections', method='POST', json={'project': 'a', 'name': 'x', 'inputs': [], 'shared': False})
  assert response.get_json()['id'] == 4


def test_share_a_personal_collection(apis, dummy_app):
  edit = lambda body: call(dummy_app, apis.collections.edit_collection, 3, url='/api/v1/collections/3', method='PATCH', json=body)
  apis.sql.collection_by_id.return_value = collection_row(shared=False, created_by_id=2)
  assert edit({'shared': True}).status_code == 200
  assert apis.sql.update_collection.call_args[0] == (3, {'shared': True})
  apis.sql.clear_pins.assert_not_called()
  # personal again: its pins go
  apis.sql.collection_by_id.return_value = collection_row(shared=True, created_by_id=2)
  assert edit({'shared': False}).status_code == 200
  apis.sql.clear_pins.assert_called_once_with(3)
  # a developer can't make someone else's shared collection personal
  apis.sql.collection_by_id.return_value = collection_row(shared=True, created_by_id=1)
  response = edit({'shared': False})
  assert (response.status_code, response.get_json()['reason']) == (403, 'not_the_owner')


def test_create_checks(apis, dummy_app):
  def create(body):
    return call(dummy_app, apis.collections.create_collection, url='/api/v1/collections', method='POST', json=body)
  assert create({'project': 'a/b', 'name': 'x', 'inputs': []}).status_code == 403  # a viewer of a/b
  assert create({'project': 'a', 'name': 'a:b', 'inputs': []}).get_json()['reason'] == 'invalid_name'
  assert create({'project': 'a', 'name': 'x', 'inputs': list(range(1, 50_002))}).status_code == 413
  assert create({'project': 'a', 'name': 'x', 'inputs': [1], 'description': 'd' * 20_001}).status_code == 413
  apis.sql.inputs_outside.return_value = [7]
  response = create({'project': 'a', 'name': 'x', 'inputs': [1, 7]})
  assert (response.status_code, response.get_json()['reason']) == (400, 'unknown_inputs')
  apis.sql.name_taken.return_value = 3
  response = create({'project': 'a', 'name': 'x', 'inputs': [1]})
  assert (response.status_code, response.get_json()) == (409, {'error': 'a already has a collection named x.', 'reason': 'name_taken', 'id': 3})
  apis.sql.project_exists.return_value = False
  assert create({'project': 'a', 'name': 'x', 'inputs': []}).status_code == 404
  apis.sql.create_collection.assert_not_called()
  apis.user['is_authenticated'] = False
  assert create({'project': 'a', 'name': 'x', 'inputs': []}).status_code == 401


def test_read_with_a_version(apis, dummy_app):
  apis.sql.versions_of.return_value = [version_row(2), version_row(1)]
  data = call(dummy_app, apis.collections.read_collection, 3, url='/api/v1/collections/3?version=1').get_json()
  assert data['version']['version'] == 1 and [v['version'] for v in data['versions']] == [2, 1]
  assert data['version']['created_by'] == {'id': 2, 'public_id': None, 'user_name': 'bob', 'full_name': 'Bob B'}
  response = call(dummy_app, apis.collections.read_collection, 3, url='/api/v1/collections/3?version=9')
  assert (response.status_code, response.get_json()['reason']) == (404, 'version_not_found')
  assert call(dummy_app, apis.collections.read_collection, 3, url='/api/v1/collections/3?version=x').status_code == 400


def test_collections_are_seen_from_their_project_and_subprojects(apis, dummy_app):
  apis.sql.versions_of.return_value = []
  assert call(dummy_app, apis.collections.read_collection, 3, url='/api/v1/collections/3?project=a/b').get_json()['ref'] == 'a:night/hard'
  # a/b's collection, from a: not found
  apis.sql.collection_by_id.return_value = collection_row(project_id='a/b')
  assert call(dummy_app, apis.collections.read_collection, 3, url='/api/v1/collections/3?project=a').status_code == 404
  # a subproject bob can't read, an ancestor's collection: 403 before anything
  apis.sql.collection_by_id.return_value = collection_row()
  assert call(dummy_app, apis.collections.read_collection, 3, url='/api/v1/collections/3?project=a/secret').status_code == 403
  # without ?project=, the collection's project: who can't see it gets what collections that don't exist get
  apis.sql.collection_by_id.return_value = collection_row(project_id='other')
  assert call(dummy_app, apis.collections.read_collection, 3, url='/api/v1/collections/3').status_code == 404
  apis.sql.collection_by_id.return_value = None
  assert call(dummy_app, apis.collections.read_collection, 3, url='/api/v1/collections/3').status_code == 404


def test_collection_inputs(apis, dummy_app):
  apis.sql.members.return_value = {'inputs': [{'id': 5, 'database': '/d', 'path': 'x.png', 'data': {}, 'runs': 0, 'position': 0}], 'total': 1}
  data = call(dummy_app, apis.collections.collection_inputs, 3, url='/api/v1/collections/3/inputs?project=a/b&q=x&limit=5').get_json()
  assert (data['total'], data['version'], data['limit'], data['inputs'][0]['position']) == (1, 2, 5, 0)
  assert apis.sql.members.call_args[0] == (12, ['a/b'], ['x'], 5, 0)
  # their thumbnails, seen from the project asked about
  assert data['inputs'][0]['thumbnail_url'] == '/api/v1/inputs/5/thumbnail?project=a%2Fb'


def test_save_a_version(apis, dummy_app):
  apis.sql.add_version.return_value = 3
  apis.sql.member_ids.return_value = {9}
  apis.sql.version_of.side_effect = lambda collection_id, version: version_row(version)
  apis.sql.inputs_outside.return_value = [9]
  body = {'inputs': [9, 5], 'base_version': 2, 'notes': 'more'}
  response = call(dummy_app, apis.collections.save_version, 3, url='/api/v1/collections/3/versions', method='POST', json=body)
  assert response.status_code == 201
  # 9 was already in the collection
  assert apis.sql.add_version.call_args[0] == (3, 2, [(9, None), (5, None)], 'more', 2)
  assert response.get_json()['version']['version'] == 3


def test_stale_versions(apis, dummy_app):
  def save(body):
    return call(dummy_app, apis.collections.save_version, 3, url='/api/v1/collections/3/versions', method='POST', json=body)
  response = save({'inputs': [1], 'base_version': 1})
  assert (response.status_code, response.get_json()['reason'], response.get_json()['latest_version']) == (409, 'stale_version', 2)
  from backend.inputs.catalog import StaleVersion
  apis.sql.add_version.side_effect = StaleVersion(3)
  response = save({'inputs': [1], 'base_version': 2})
  assert (response.status_code, response.get_json()['latest_version']) == (409, 3)
  apis.db.rollback.assert_called_once()
  assert save({'inputs': [1]}).status_code == 400


def test_only_developers_save_versions(apis, dummy_app):
  apis.sql.collection_by_id.return_value = collection_row(project_id='a/b')
  response = call(dummy_app, apis.collections.save_version, 3, url='/api/v1/collections/3/versions', method='POST', json={'inputs': [1], 'base_version': 2})
  assert response.status_code == 403
  assert ('a/b', 'collections.write') in apis.permissions.checked
  apis.sql.add_version.assert_not_called()


def test_edit(apis, dummy_app):
  def edit(body):
    return call(dummy_app, apis.collections.edit_collection, 3, url='/api/v1/collections/3', method='PATCH', json=body)
  assert edit({'name': 'night/harder', 'description': 'x', 'archived': True}).status_code == 200
  assert apis.sql.update_collection.call_args[0] == (3, {'name': 'night/harder', 'description': 'x', 'archived': True})
  assert edit({'archived': 'yes'}).status_code == 400
  apis.sql.name_taken.return_value = 4
  assert edit({'name': 'taken'}).status_code == 409
  # renaming to its own name
  assert edit({'name': 'night/hard'}).status_code == 200


def test_favorites(apis, dummy_app):
  response = call(dummy_app, apis.collections.favorite_collection, 3, url='/api/v1/collections/3/favorite?project=a/b', method='PUT')
  assert response.get_json() == {'id': 3, 'favorite': True}
  assert apis.sql.set_favorite.call_args[0] == (2, 3, True)
  response = call(dummy_app, apis.collections.favorite_collection, 3, url='/api/v1/collections/3/favorite', method='DELETE')
  assert apis.sql.set_favorite.call_args[0] == (2, 3, False)


def test_pins_for_a_group(apis, dummy_app, monkeypatch):
  def pin(group, method='PUT', url='/api/v1/collections/3/pins'):
    return call(dummy_app, apis.collections.pin_collection, 3, url=url, method=method, json={'group': group} if group != 'none' else None)
  apis.sql.group_exists.return_value = True
  # bob isn't in group 5
  assert pin(5).status_code == 403
  apis.sql.group_ids_of.return_value = [5]
  events = []
  monkeypatch.setattr(apis.collections, 'audit', lambda action, *args, **kwargs: events.append(action))
  apis.sql.set_pin.return_value = True
  assert pin(5).status_code == 200
  assert apis.sql.set_pin.call_args[0] == (3, 5, True, 2)
  assert events == ['collection.pin']
  # already pinned: nothing changed, no event
  apis.sql.set_pin.return_value = False
  assert pin(5).status_code == 200 and events == ['collection.pin']
  apis.sql.set_pin.return_value = True
  # the group in the query string, for DELETE
  assert pin('none', 'DELETE', '/api/v1/collections/3/pins?group=5').status_code == 200
  assert apis.sql.set_pin.call_args[0] == (3, 5, False, 2)
  assert pin('none').status_code == 400
  apis.sql.group_exists.return_value = False
  assert pin(5).status_code == 404


def test_pins_for_everyone_are_for_owners(apis, dummy_app):
  response = call(dummy_app, apis.collections.pin_collection, 3, url='/api/v1/collections/3/pins', method='PUT', json={'group': None})
  assert response.status_code == 403
  assert ('a', 'project.access') in apis.permissions.checked
  apis.permissions.grant('a', 'project.access')
  response = call(dummy_app, apis.collections.pin_collection, 3, url='/api/v1/collections/3/pins?group=', method='DELETE')
  assert response.status_code == 200
  assert apis.sql.set_pin.call_args[0] == (3, None, False, 2)


def test_resolve(apis, dummy_app):
  apis.sql.find_collection.return_value = collection_row()
  apis.sql.member_refs.return_value = [{'id': 5, 'database': '/d', 'path': 'x.png'}]
  data = call(dummy_app, apis.collections.resolve_collection, url='/api/v1/collections/resolve?project=a/b&ref=night/hard@1').get_json()
  assert apis.sql.find_collection.call_args[0] == (['a/b', 'a'], 'night/hard')
  assert (data['version'], data['project'], data['ref'], data['name']) == (1, 'a', 'a:night/hard@1', 'night/hard')
  assert data['inputs'] == [{'id': 5, 'public_id': None, 'database': '/d', 'path': 'x.png'}]
  assert data['collection']['id'] == 3
  assert apis.sql.member_refs.call_args[0] == (11,)
  assert 'metadata' not in data['inputs'][0]
  # scripts ask for the inputs' metadata, `qa batch` doesn't
  apis.sql.member_refs.return_value = [{'id': 5, 'database': '/d', 'path': 'x.png', 'metadata': {'iso': 800}}, {'id': 6, 'database': '/d', 'path': 'y.png', 'metadata': None}]
  data = call(dummy_app, apis.collections.resolve_collection, url='/api/v1/collections/resolve?project=a/b&ref=night/hard@1&metadata=1').get_json()
  assert [i['metadata'] for i in data['inputs']] == [{'iso': 800}, {}]
  assert apis.sql.member_refs.call_args[1] == {'with_metadata': True}
  apis.sql.member_refs.return_value = [{'id': 5, 'database': '/d', 'path': 'x.png'}]
  # latest
  assert call(dummy_app, apis.collections.resolve_collection, url='/api/v1/collections/resolve?project=a&ref=night/hard').get_json()['version'] == 2
  # a crop: its region as saved
  region = {'type': 'bbox', 'x': 1, 'y': 2, 'w': 3, 'h': 4, 'annotation': 'abcdefghijklmnop', 'annotation': {'labels': ['sky'], 'set': 'review', 'project': 'a', 'version': 1}}
  apis.sql.member_refs.return_value = [{'id': 5, 'database': '/d', 'path': 'x.png', 'region': region}]
  data = call(dummy_app, apis.collections.resolve_collection, url='/api/v1/collections/resolve?project=a/b&ref=night/hard@1').get_json()
  assert data['inputs'][0]['region'] == region


def test_crops_are_members_with_a_region(apis, dummy_app):
  """A member is an input, or a region of it (a crop): the same input with two regions is two members"""
  apis.sql.create_collection.return_value = 3
  left, right = {'type': 'bbox', 'x': 0, 'y': 0, 'w': 10, 'h': 10}, {'type': 'bbox', 'x': 20, 'y': 5, 'w': 10, 'h': 10, 'image_width': 100, 'image_height': 80}
  def create(inputs, name='crops'):
    return call(dummy_app, apis.collections.create_collection, url='/api/v1/collections', method='POST', json={'project': 'a', 'name': name, 'inputs': inputs})
  response = create([{'input': 5, 'region': left}, {'input': 5, 'region': right}, 5, {'input': 5, 'region': dict(left)}, 6,
                     {'input': 5, 'region': {**left, 'image_width': 100, 'image_height': 80}}])
  assert response.status_code == 201
  # duplicates (the same input, the same x, y, w, h: the web app's member_key) once
  assert apis.sql.create_collection.call_args[0][3] == [(5, left), (5, right), (5, None), (6, None)]
  assert apis.sql.inputs_outside.call_args[0] == ([5, 6], ['a', 'a/b'])
  assert apis.audited[-1][1]['meta']['regions'] == 2
  # the server knows the input's size: regions are in its pixels, and get it
  apis.sql.image_sizes_of.return_value = [{'id': 5, 'image_width': 100, 'image_height': 80}]
  assert create([{'input': 5, 'region': left}]).status_code == 201
  assert apis.sql.create_collection.call_args[0][3] == [(5, {**left, 'image_width': 100, 'image_height': 80})]
  response = create([{'input': 5, 'region': {**left, 'image_width': 1024, 'image_height': 768}}])
  assert (response.status_code, response.get_json()['reason']) == (400, 'image_size_mismatch')
  response = create([{'input': 5, 'region': {'x': 95, 'y': 0, 'w': 10, 'h': 10}}])
  assert (response.status_code, response.get_json()['reason']) == (400, 'invalid_region')
  # what a region can't be
  for region in ({'x': 0, 'y': 0, 'w': 0, 'h': 1}, {'x': 0, 'y': 0, 'w': 1}, {'x': -1, 'y': 0, 'w': 1, 'h': 1}, {'x': 0, 'y': 0, 'w': 1, 'h': 1, 'color': 'red'},
                 {'x': 0, 'y': 0, 'w': 1, 'h': 1, 'image_width': 5}, {'x': 4, 'y': 0, 'w': 2, 'h': 1, 'image_width': 5, 'image_height': 5},
                 {'x': True, 'y': 0, 'w': 1, 'h': 1}, {'x': 0, 'y': 0, 'w': 1, 'h': 1, 'annotation': 'not an id'},
                 {'x': 0, 'y': 0, 'w': 1, 'h': 1, 'annotation': 1}, 'x'):
    response = create([{'input': 5, 'region': region}])
    assert (response.status_code, response.get_json()['reason']) == (400, 'invalid_region'), region
  assert create([{'region': left}]).status_code == 400
  # new versions keep them, in full
  apis.sql.add_version.return_value = 3
  apis.sql.version_of.side_effect = lambda collection_id, version: version_row(min(version, 2))
  response = call(dummy_app, apis.collections.save_version, 3, url='/api/v1/collections/3/versions', method='POST',
                  json={'base_version': 2, 'inputs': [{'input': 6, 'region': right}, 5]})
  assert response.status_code == 201
  assert apis.sql.add_version.call_args[0][2] == [(6, right), (5, None)]


def test_intervals_are_members(apis, dummy_app):
  """Some time of a sound or a video, with a box or not: the input's size is about the box"""
  apis.sql.create_collection.return_value = 3
  def create(*regions):
    return call(dummy_app, apis.collections.create_collection, url='/api/v1/collections', method='POST',
                json={'project': 'a', 'name': 'horns', 'inputs': [{'input': 5, 'region': region} for region in regions]})
  time, box = {'type': 'interval', 'start': 1.5, 'end': 4.0}, {'x': 0, 'y': 0, 'w': 10, 'h': 10}
  apis.sql.image_sizes_of.return_value = [{'id': 5, 'image_width': 100, 'image_height': 80}]
  size = {'image_width': 100, 'image_height': 80}
  response = create(time, {**time, 'end': 5}, dict(time), {**time, **box})
  assert response.status_code == 201, response.get_json()
  assert apis.sql.create_collection.call_args[0][3] == [(5, time), (5, {**time, 'end': 5.0}), (5, {**time, **box, **size})]
  assert create({**time, **box, 'image_width': 1000, 'image_height': 800}).get_json()['reason'] == 'image_size_mismatch'
  for bad in ({**time, 'end': 1}, {**time, 'x': 1}, {'type': 'interval', 'start': 1}):
    assert create(bad).get_json()['reason'] == 'invalid_region', bad


def test_regions_of_a_video_whose_size_was_recorded_sideways(apis, dummy_app, monkeypatch):
  apis.sql.create_collection.return_value = 3
  apis.sql.image_sizes_of.return_value = [{'id': 5, 'image_width': 640, 'image_height': 480}]
  apis.sql.input_by_id.return_value = {'id': 5, 'database': '/d', 'path': 'phone.mp4'}
  read = []
  monkeypatch.setattr(apis.inputs, 'probe_image_size', lambda row: read.append(row['path']) or (480, 640))
  box, size = {'type': 'bbox', 'x': 10, 'y': 500, 'w': 30, 'h': 40}, {'image_width': 480, 'image_height': 640}
  def create(*regions):
    return call(dummy_app, apis.collections.create_collection, url='/api/v1/collections', method='POST',
                json={'project': 'a', 'name': 'phones', 'inputs': [{'input': 5, 'region': region} for region in regions]})
  # read once for all its regions
  assert create({**box, **size}, {**box, 'x': 11}).status_code == 201
  assert apis.sql.create_collection.call_args[0][3] == [(5, {**box, **size}), (5, {**box, 'x': 11, **size})]
  assert read == ['phone.mp4']
  apis.sql.record_image_size.assert_called_once_with(5, 480, 640)
  assert create({**box, 'image_width': 960, 'image_height': 1280}).get_json()['reason'] == 'image_size_mismatch'


def test_crops_in_a_collections_pages_and_for_batches(apis, dummy_app):
  apis.sql.members.return_value = {"inputs": [
    {'id': 5, 'database': '/d', 'path': 'x.png', 'data': {}, 'position': 0, 'region': {'x': 1, 'y': 2, 'w': 3, 'h': 4}, 'image_width': 100, 'image_height': 80},
    {'id': 5, 'database': '/d', 'path': 'x.png', 'data': {}, 'position': 1, 'region': None, 'image_width': 100, 'image_height': 80},
  ], "total": 2, "missing": 0}
  apis.sql.sets_of.return_value = [{'id': 7}]
  apis.sql.annotation_counts.return_value = {5: 2}
  data = call(dummy_app, apis.collections.collection_inputs, 3, url='/api/v1/collections/3/inputs?project=a').get_json()
  assert [(i['position'], i.get('region'), i['image_width'], i['annotations']) for i in data['inputs']] == [(0, {'x': 1, 'y': 2, 'w': 3, 'h': 4}, 100, 2), (1, None, 100, 2)]
  # qa batch and scripts get the regions
  apis.sql.find_collection.return_value = collection_row()
  apis.sql.member_refs.return_value = [{'id': 5, 'database': '/d', 'path': 'x.png', 'region': {'x': 1, 'y': 2, 'w': 3, 'h': 4}}, {'id': 5, 'database': '/d', 'path': 'x.png', 'region': None}]
  data = call(dummy_app, apis.collections.resolve_collection, url='/api/v1/collections/resolve?project=a&ref=night/hard').get_json()
  assert [i.get('region') for i in data['inputs']] == [{'x': 1, 'y': 2, 'w': 3, 'h': 4}, None]
  assert 'region' not in data['inputs'][1]


def test_new_versions_check_the_crops_they_add_only(apis, dummy_app):
  """Crops already in the version saved before are kept as they were: an input whose size changed since doesn't block new versions"""
  apis.sql.add_version.return_value = 3
  apis.sql.version_of.side_effect = lambda collection_id, version: version_row(min(version, 2))
  old = {'x': 50, 'y': 50, 'w': 40, 'h': 40, 'image_width': 100, 'image_height': 100, 'annotation': 'abcdefghijklmnop'}
  apis.sql.member_regions.return_value = [{'test_input_id': 5, 'region': old}]
  # the input is now smaller: the old crop goes out of it
  apis.sql.image_sizes_of.return_value = [{'id': 5, 'image_width': 60, 'image_height': 60}]
  new = {'type': 'bbox', 'x': 0, 'y': 0, 'w': 10, 'h': 10}
  # sent back as the page shows it (maybe without its size), and a new crop
  response = call(dummy_app, apis.collections.save_version, 3, url='/api/v1/collections/3/versions', method='POST',
                  json={'base_version': 2, 'inputs': [{'input': 5, 'region': {k: old[k] for k in 'xywh'}}, {'input': 5, 'region': new}]})
  assert response.status_code == 201, response.get_json()
  assert apis.sql.add_version.call_args[0][2] == [(5, old), (5, {**new, 'image_width': 60, 'image_height': 60})]
  assert apis.sql.image_sizes_of.call_args[0] == ([5],)
  # a new crop out of the input is still refused
  response = call(dummy_app, apis.collections.save_version, 3, url='/api/v1/collections/3/versions', method='POST',
                  json={'base_version': 2, 'inputs': [{'input': 5, 'region': {'x': 55, 'y': 0, 'w': 10, 'h': 10}}]})
  assert (response.status_code, response.get_json()['reason']) == (400, 'invalid_region')


def test_crops_say_which_box_they_came_from(apis, dummy_app):
  """A crop's `annotation`: a box the user sees from the project, on that input, stored by its public id"""
  apis.sql.create_collection.return_value = 3
  def create(region, input_id=5):
    return call(dummy_app, apis.collections.create_collection, url='/api/v1/collections', method='POST',
                json={'project': 'a', 'name': 'crops', 'inputs': [{'input': input_id, 'region': region}]})
  box = {'id': 40, 'public_id': 'abcdefghijklmnop', 'set_id': 7, 'input_id': 5, 'labels': ['flat-dark', 'sky'], 'attributes': {'score': 0.5}, 'version': 3, 'deleted_at': None}
  apis.sql.annotations_by_ref.return_value = [box]
  apis.sql.set_by_id.return_value = {'id': 7, 'name': 'noise/flat', 'project_id': 'a', 'shared': True, 'created_by_id': 1}
  region = {'type': 'bbox', 'x': 0, 'y': 0, 'w': 10, 'h': 10}
  # by its integer or public id: stored by its public id, with what the box is now. Not what the client says of it
  saved = {**region, 'annotation': {'id': 'abcdefghijklmnop', 'labels': ['flat-dark', 'sky'], 'attributes': {'score': 0.5}, 'set': 'noise/flat', 'project': 'a', 'version': 3}}
  for ref in (40, 'abcdefghijklmnop'):
    for claim in ({}, {'labels': ['mine'], 'set': 'other', 'version': 99}):
      assert create({**region, 'annotation': {'id': ref, **claim}}).status_code == 201
      assert apis.sql.create_collection.call_args[0][3] == [(5, saved)]
  # someone else's set, seen from every project: it has none to name
  restricted = apis.sql.set_by_id.return_value
  apis.sql.set_by_id.return_value = {**restricted, 'project_id': None, 'created_by_id': 3}
  assert create({**region, 'annotation': {'id': 40}}).status_code == 201
  assert apis.sql.create_collection.call_args[0][3][0][1]['annotation'] == {'id': 'abcdefghijklmnop', 'labels': ['flat-dark', 'sky'], 'attributes': {'score': 0.5}, 'set': 'noise/flat', 'version': 3}
  apis.sql.set_by_id.return_value = restricted
  # which one isn't said
  for claim in ({'labels': ['mine']}, {}, 40, 'abcdefghijklmnop', {'id': True}, {'id': {}}):
    assert create({**region, 'annotation': claim}).get_json()['reason'] == 'invalid_region', claim
  # a region that isn't a box's says nothing of one
  assert create({**region, 'annotation': None}).status_code == 201
  assert apis.sql.create_collection.call_args[0][3] == [(5, region)]
  # another input's box, a box that doesn't exist
  for input_id, ref in ((6, 40), (5, 41)):
    response = create({**region, 'annotation': {'id': ref}}, input_id)
    assert (response.status_code, response.get_json()['reason']) == (400, 'annotation_not_found'), (input_id, ref)
  # a box of someone else's personal set, of a project not seen from here
  for annotation_set in ({'id': 7, 'project_id': 'a', 'shared': False, 'created_by_id': 1}, {'id': 7, 'project_id': 'z', 'shared': True, 'created_by_id': 2}):
    apis.sql.set_by_id.return_value = annotation_set
    response = create({**region, 'annotation': {'id': 40}})
    assert (response.status_code, response.get_json()['reason']) == (400, 'annotation_not_found'), annotation_set


def test_regions_whose_annotation_changed(apis, dummy_app):
  """A version keeps regions as they were saved: it says which changed since, and a new version takes them as they are"""
  import datetime
  annotation = lambda n, **kwargs: {'id': n, 'public_id': 'abcdefgh'[n] * 16, 'set_id': 7, 'input_id': 5, 'labels': ['car'], 'description': '', 'version': 1, 'deleted_at': None,
                              'region': {'type': 'bbox', 'x': n, 'y': 0, 'w': 10, 'h': 10}, **kwargs}
  saved = lambda n, **said: {'type': 'bbox', 'x': n, 'y': 0, 'w': 10, 'h': 10, 'annotation': {'id': 'abcdefgh'[n] * 16, 'labels': ['car'], 'set': 's', 'version': 1, **said}}
  now = {n: annotation(n) for n in range(2, 8)}
  now[3] = annotation(3, region={'type': 'bbox', 'x': 33, 'y': 0, 'w': 10, 'h': 10}, version=2)
  now[4] = annotation(4, labels=['truck'], description='red', version=3)
  now[5] = annotation(5, deleted_at=datetime.datetime(2026, 11, 1), version=2)
  # only its color, or moved and put back
  now[6] = annotation(6, color='red', version=4)
  # saved before what's said of a box was kept: it can't be compared
  old = {**saved(7), 'annotation': {'id': 'h' * 16}}
  now[7] = annotation(7, labels=['truck'])
  apis.sql.annotations_by_ref.side_effect = lambda refs: [f for f in now.values() if f['public_id'] in refs]
  apis.sql.set_by_id.return_value = {'id': 7, 'name': 's', 'project_id': None, 'shared': True, 'created_by_id': 1}
  regions = [saved(2), saved(3), saved(4), saved(5), saved(6), old]
  apis.sql.member_refs.return_value = [{'id': 5, 'public_id': None, 'database': '/d', 'path': 'a.png', 'region': region} for region in regions] + [{'id': 9, 'public_id': None, 'database': '/d', 'path': 'b.png', 'region': None}]
  apis.sql.member_regions.return_value = [{'test_input_id': 5, 'region': region} for region in regions]
  data = call(dummy_app, apis.collections.changed_regions, 3, url='/api/v1/collections/3/changed-regions').get_json()
  assert (data['total'], data['counts']) == (3, {'moved': 1, 'relabeled': 1, 'described': 1, 'deleted': 1})
  assert [(r['region']['x'], r['changes'], r['now'] and (r['now']['region']['x'], r['now']['labels'], r['now']['description'])) for r in data['regions']] == [
    (3, ['moved'], (33, ['car'], '')), (4, ['relabeled', 'described'], (4, ['truck'], 'red')), (5, ['deleted'], None)]

  apis.sql.add_version.return_value = 3
  apis.sql.version_of.side_effect = lambda collection_id, version: version_row(min(version, 2))
  save = lambda **body: call(dummy_app, apis.collections.save_version, 3, url='/api/v1/collections/3/versions', method='POST', json={'base_version': 2, **body})
  assert save(update_regions=True).status_code == 201
  members, notes = apis.sql.add_version.call_args[0][2:4]
  assert notes == 'Regions updated as their annotations are now: 1 moved, 1 relabeled, 1 with a new description, 1 deleted'
  # in their places, the others untouched
  assert [(i, r and (r['x'], (r.get('annotation') or {}).get('labels'), (r.get('annotation') or {}).get('version'))) for i, r in members] == [
    (5, (2, ['car'], 1)), (5, (33, ['car'], 2)), (5, (4, ['truck'], 3)), (5, (6, ['car'], 1)), (5, (7, None, None)), (9, None)]
  assert apis.audited[-1][1]['meta']['updated'] == {'moved': 1, 'relabeled': 1, 'described': 1, 'deleted': 1}

  # adding a region that's there in an older state: it's replaced, only that one
  sent = [{'input': 5, 'region': region} for region in regions]
  added = {'input': 5, 'region': {**now[3]['region'], 'annotation': {'id': 'd' * 16}}}
  assert save(inputs=[*sent, added], update_regions=['d' * 16], notes='Mine').status_code == 201
  members, notes = apis.sql.add_version.call_args[0][2:4]
  assert [r['x'] for _, r in members] == [2, 33, 4, 5, 6, 7] and notes == 'Mine'
  assert members[2][1]['annotation']['labels'] == ['car']

  # nothing to update; what isn't a list of ids
  apis.sql.member_refs.return_value, apis.sql.member_regions.return_value = [{'id': 9, 'region': None}], []
  assert (save(update_regions=True).status_code, save(update_regions=True).get_json()['reason']) == (400, 'nothing_changed')
  assert save(update_regions='all').status_code == 400 and save(update_regions=[]).status_code == 400
  assert save().status_code == 400


def test_inputs_sizes_are_recorded(apis, image, dummy_app, monkeypatch):
  """Boxes are in the input's pixels: the server records its size when it decodes it, or reads its header"""
  from PIL import Image
  # a photo taken in portrait: 600x300 pixels, shown 300x600 (EXIF orientation 6)
  photo = Image.new('RGB', (600, 300), (20, 200, 20))
  exif = photo.getexif()
  exif[0x0112] = 6
  photo.save(image / 'portrait.jpg', exif=exif)
  apis.sql.input_in_scope.side_effect = lambda input_id, scope: {'id': input_id, 'database': str(image), 'path': 'portrait.jpg' if input_id == 6 else 'red.png', 'data': {}, 'runs': 1}
  apis.sql.input_runs.return_value = []
  # the input's page doesn't read the file (GET /inputs/<id>/annotations does, when there are sets: test_annotations_api.py)
  data = call(dummy_app, apis.inputs.get_input, 6, url='/api/v1/inputs/6?project=a').get_json()
  assert (data['image_width'], data['image_height']) == (None, None)
  apis.sql.record_image_size.assert_not_called()
  # a thumbnail records it when it decodes the input (it's shown as browsers show it: rotated)
  apis.sql.record_image_size.reset_mock()
  response = call(dummy_app, apis.inputs.input_thumbnail, 1, url='/api/v1/inputs/1/thumbnail?project=a&size=1024')
  assert response.status_code == 200
  assert apis.sql.record_image_size.call_args[0] == (1, 600, 300)
  response = call(dummy_app, apis.inputs.input_thumbnail, 6, url='/api/v1/inputs/6/thumbnail?project=a&size=1024')
  assert apis.sql.record_image_size.call_args[0] == (6, 300, 600)
  response = call(dummy_app, apis.inputs.input_thumbnail, 6, url='/api/v1/inputs/6/thumbnail?project=a&size=128')
  import io
  assert Image.open(io.BytesIO(response.get_data())).size == (64, 128)
  # known: not again
  apis.sql.record_image_size.reset_mock()
  apis.sql.input_in_scope.side_effect = lambda input_id, scope: {'id': input_id, 'database': str(image), 'path': 'red.png', 'data': {}, 'runs': 1, 'image_width': 600, 'image_height': 300}
  call(dummy_app, apis.inputs.get_input, 1, url='/api/v1/inputs/1?project=a')
  apis.sql.record_image_size.assert_not_called()


def test_resolve_errors(apis, dummy_app):
  def resolve(query):
    return call(dummy_app, apis.collections.resolve_collection, url=f'/api/v1/collections/resolve?{query}')
  apis.sql.find_collection.return_value = None
  response = resolve('project=a/b&ref=nope')
  assert (response.status_code, response.get_json()['error']) == (404, 'No collection named nope in a/b, a.')
  assert resolve('project=a&ref=bad:name:x').status_code == 400
  assert resolve('ref=nope').status_code == 400
  assert resolve('project=other&ref=nope').status_code == 403
  # a project named explicitly, that isn't an ancestor: its own readers only
  assert resolve('project=a&ref=other:nope').status_code == 403
  assert resolve('ref=a:nope').status_code == 404
  apis.sql.find_collection.return_value = collection_row()
  assert resolve('project=a&ref=night/hard@7').get_json()['reason'] == 'version_not_found'


def test_export(apis, dummy_app):
  response = call(dummy_app, apis.collections.export_collection, 3, url='/api/v1/collections/3/export.yaml?project=a/b&version=2')
  assert response.mimetype == 'text/yaml'
  assert 'collections:\n  - a:night/hard@2\n' in response.get_data(as_text=True)
  response = call(dummy_app, apis.collections.export_collection, 3, url='/api/v1/collections/3/export.yaml')
  assert 'collections:\n  - night/hard\n' in response.get_data(as_text=True)


def test_the_server_resolves_collections_in_process(apis, dummy_app):
  # api/tuning.py lists batches with qaboard.iterators: their `collections` resolve without a request to ourselves
  pytest.importorskip('qaboard.input_collections')
  from qaboard.input_collections import CollectionNotFound, CollectionError
  apis.sql.find_collection.return_value = collection_row()
  apis.sql.member_refs.return_value = [{'id': 5, 'database': '/d', 'path': 'x.png'}]
  resolve = apis.collections.in_process_resolver('a/b')
  with dummy_app.test_request_context('/api/v1/tests/group?project=a/b', method='POST'):
    # the project of the batch's listing wins over what qaboard.yaml says
    collection = resolve('night/hard@1', 'elsewhere')
    assert (collection.version, collection.project, collection.name, collection.id) == (1, 'a', 'night/hard', 3)
    assert [(i.database, i.path) for i in collection.inputs] == [('/d', 'x.png')]
    assert apis.sql.find_collection.call_args[0] == (['a/b', 'a'], 'night/hard')
    apis.sql.find_collection.return_value = None
    with pytest.raises(CollectionNotFound, match='No collection named nope'):
      resolve('nope', None)
    with pytest.raises(CollectionError, match='Forbidden'):
      apis.collections.in_process_resolver('other')('night/hard', None)
