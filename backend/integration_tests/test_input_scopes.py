"""
Who shares an input (backend/inputs/scopes.py, docs/design/input-identity.md): every project of the server by default,
a namespace's projects with inputs.shared_by: namespace (and then a repository's projects for inputs in the repository).
"""
import pytest

from .conftest import new_token, bearer
from .test_ingest import send, STORAGE

DATABASE = str(STORAGE / "database")


def inputs():
  """{(scope, database, path): (id, metadata)}"""
  from backend.database import db_session
  from backend.models import TestInput
  db_session.remove()
  return {(i.scope, i.database, i.path): (i.id, (i.data or {}).get('metadata')) for i in TestInput.query.all()}


@pytest.fixture
def per_namespace(monkeypatch):
  monkeypatch.setenv('QABOARD_INPUTS_SHARED_BY', 'namespace')
  from backend import settings
  settings.invalidate_cache()


@pytest.fixture
def root(logged_in):
  """An admin's client, and the headers of a token of theirs: they send results to any project"""
  client = logged_in('root', is_admin=True)
  return client, bearer(new_token(client)['token'])


def run(client, headers, project, **extra):
  response = send(client, 'output', headers=headers, project=project, **extra)
  assert response.status_code == 200, response.get_json()


def test_inputs_are_shared_by_the_server_by_default(client):
  for project in ('acme/app', 'other/app'):
    assert send(client, 'output', project=project, input_metadata={"from": project}).status_code == 200
    assert send(client, 'output', project=project, database='tests/data').status_code == 200
  assert set(inputs()) == {('', DATABASE, 'inputs/a.txt'), ('', 'tests/data', 'inputs/a.txt')}
  assert inputs()[('', DATABASE, 'inputs/a.txt')][1] == {"from": "other/app"}


def test_each_namespace_has_its_inputs(client, root, per_namespace):
  _, token = root
  # without a token, anyone could name any namespace's project: refused, whatever ingest.auth says
  refused = send(client, 'output', project='acme/app')
  assert refused.status_code == 403 and refused.get_json()['reason'] == 'ingest_token_required'

  run(client, token, 'acme/app', input_metadata={"owner": "acme"})
  run(client, token, 'other/app', input_metadata={"owner": "other"})
  run(client, token, 'acme/lib')
  found = inputs()
  assert set(found) == {('ns/acme', DATABASE, 'inputs/a.txt'), ('ns/other', DATABASE, 'inputs/a.txt')}
  # each its metadata; a namespace's projects share theirs
  assert found[('ns/acme', DATABASE, 'inputs/a.txt')][1] == {"owner": "acme"}
  assert found[('ns/other', DATABASE, 'inputs/a.txt')][1] == {"owner": "other"}

  # each project lists its namespace's input
  from backend.inputs import catalog as input_catalog
  listed = {project: [i['id'] for i in input_catalog.list_inputs([project], input_catalog.InputFilters())['inputs']] for project in ('acme/app', 'acme/lib', 'other/app')}
  assert listed['acme/app'] == listed['acme/lib'] == [found[('ns/acme', DATABASE, 'inputs/a.txt')][0]]
  assert listed['other/app'] == [found[('ns/other', DATABASE, 'inputs/a.txt')][0]]


def test_inputs_in_the_repository_are_their_repositorys(client, root, per_namespace):
  from backend import projects
  from backend.database import db_session
  _, token = root
  run(client, token, 'acme/app', database='tests/data')
  # a subproject: its paths are relative to the repository's root, it shares the root project's inputs
  run(client, token, 'acme/app/tools', database='tests/data')
  # another repository of the namespace
  run(client, token, 'acme/lib', database='tests/data')
  assert set(inputs()) == {('repo/acme/app', 'tests/data', 'inputs/a.txt'), ('repo/acme/lib', 'tests/data', 'inputs/a.txt')}

  # a project can't choose another's inputs by linking itself to its repository
  projects.link_repo('acme/app', 'git.example.com', 'acme/app')
  run(client, token, 'other/thief', database='tests/data')
  projects.link_repo('other/thief', 'git.example.com', 'acme/app', subdir='thief')
  db_session.commit()
  run(client, token, 'other/thief', database='tests/data', configurations=["again"])
  assert ('repo/other/thief', 'tests/data', 'inputs/a.txt') in inputs()
  assert len(inputs()) == 3


def test_root_projects(make_user):
  from backend.inputs import scopes as input_scopes
  from backend import projects
  from backend.database import db_session
  from backend.models import Project
  db_session.add(Project(id='group/mono/tools/cli', data={"git": {"path_with_namespace": "group/mono"}}))
  db_session.add(Project(id='group/renamed', data={"git": {"path_with_namespace": "elsewhere/repo"}}))
  for project_id, subdir in (('team/product', ''), ('team/product/sdk', 'sdk'), ('team/docs', 'documentation')):
    db_session.add(Project(id=project_id, data={}))
    db_session.flush()
    projects.link_repo(project_id, 'git.example.com', 'team/monorepo', subdir=subdir)
  db_session.commit()
  assert input_scopes.root_project('group/mono/tools/cli') == 'group/mono'
  # the repository isn't a parent of the project: the project itself
  assert input_scopes.root_project('group/renamed') == 'group/renamed'
  assert input_scopes.root_project('unknown/project') == 'unknown/project'
  assert input_scopes.root_project('team/product') == 'team/product'
  assert input_scopes.root_project('team/product/sdk') == 'team/product'
  assert input_scopes.root_project('team/docs') == 'team/docs'


def test_added_inputs_have_their_scope(client, root, per_namespace):
  admin, token = root
  for project in ('acme/app', 'other/app'):
    run(client, token, project)
    added = admin.post('/api/v1/inputs', json={"project": project, "inputs": [
      {"database": DATABASE, "path": "inputs/a.txt", "metadata": {"by": project}},
      {"database": "/datasets", "path": "new.png"},
      {"database": "tests/data", "path": "b.png"},
    ]})
    assert added.status_code == 200, added.get_json()
    assert [i['new'] for i in added.get_json()['inputs']] == [False, True, True]
  found = inputs()
  assert set(found) == {
    ('ns/acme', DATABASE, 'inputs/a.txt'), ('ns/acme', '/datasets', 'new.png'), ('repo/acme/app', 'tests/data', 'b.png'),
    ('ns/other', DATABASE, 'inputs/a.txt'), ('ns/other', '/datasets', 'new.png'), ('repo/other/app', 'tests/data', 'b.png'),
  }
  assert found[('ns/acme', DATABASE, 'inputs/a.txt')][1] == {"by": "acme/app"}
  assert found[('ns/other', DATABASE, 'inputs/a.txt')][1] == {"by": "other/app"}


def test_what_is_relative():
  from backend.inputs.scopes import is_relative
  for database in ('tests/data', '.', '', 'data', './data'):
    assert is_relative(database), database
  for database in ('/datasets', '//server/share', 's3://bucket/data', 'P:/night', 'c:\\data', '\\\\server\\share'):
    assert not is_relative(database), database


@pytest.mark.real_ingest_default
def test_sharing_is_chosen_on_new_servers(client, root):
  admin, token = root
  def save(**settings):
    return admin.post('/api/v1/admin/settings', json=settings)
  # results must need a token first
  assert save(**{"ingest.auth": "off"}).status_code == 200
  refused = save(**{"inputs.shared_by": "namespace"})
  assert refused.status_code == 400 and "token" in refused.get_json()['error']
  assert save(**{"ingest.auth": "token"}).status_code == 200
  assert save(**{"inputs.shared_by": "namespace"}).status_code == 200
  # and then keep needing one
  refused = save(**{"ingest.auth": "warn"})
  assert refused.status_code == 400 and "inputs.shared_by" in refused.get_json()['error']
  run(client, token, 'acme/app')
  assert set(inputs()) == {('ns/acme', DATABASE, 'inputs/a.txt')}
  # not once the server has inputs
  for value in ("server", None):
    refused = save(**{"inputs.shared_by": value})
    assert refused.status_code == 400 and "already has inputs" in refused.get_json()['error']
  assert save(**{"inputs.shared_by": "namespace"}).status_code == 200
