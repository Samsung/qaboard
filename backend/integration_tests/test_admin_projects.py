"""Admin > Projects: the runs, deleted runs, storage and inputs of every project"""
import datetime

import pytest

from .test_jobs import World, admin, now, storage  # noqa: F401 (fixtures)
from .test_storage_usage import refresh


@pytest.fixture
def world(storage):
  return World(storage)


@pytest.fixture(autouse=True)
def no_cache(monkeypatch):
  from backend import projects_overview
  from backend.api import admin_projects
  monkeypatch.setattr(admin_projects, 'cached_overview', projects_overview.overview)


def test_projects_in_numbers(admin, world, logged_in):
  from backend.models import Output
  batch, other_label = world.batch('proj'), world.batch('proj', label='tuning')
  recent = now() - datetime.timedelta(days=2)
  world.run(batch, deleted=False, user='alice', size=100, created=recent)
  world.run(other_label, deleted=False, user='bob', size=50)
  left = world.run(batch, deleted=True, user='alice')
  world.run(batch, deleted=True, user='alice')
  world.db.get(Output, left.id).data = {"user": 'alice', "storage_left": 7}
  world.project('empty')
  world.commit()
  refresh()
  answer = admin.get('/api/v1/admin/projects').get_json()
  projects = {p['project_id']: p for p in answer['projects']}
  proj = projects['proj']
  assert (proj['runs'], proj['deleted_runs'], proj['deleted_percent']) == (2, 2, 50.0)
  assert (proj['bytes'], proj['deleted_bytes'], proj['deleted_unmeasured']) == (150, 7, 1)
  assert (proj['batches'], proj['commits'], proj['people']) == (2, 1, 2)
  assert proj['last_run_at'] == f"{recent.isoformat()}Z"
  assert projects['empty']['runs'] == 0 and projects['empty']['deleted_percent'] is None
  assert answer['projects'][0]['project_id'] == 'proj'
  assert answer['totals']['runs'] == 2 and answer['totals']['deleted_percent'] == 50.0 and answer['updated_at']
  csv = admin.get('/api/v1/admin/projects?format=csv')
  assert csv.mimetype == 'text/csv' and csv.get_data(as_text=True).splitlines()[1].startswith('proj,2,2,50.0,150,7,1,2,1,')
  assert logged_in('alice').get('/api/v1/admin/projects').status_code == 403


def test_batches_and_people_are_counted_once(admin, world):
  """A batch with runs of several people, people with runs in several batches, and runs of nobody"""
  shared, other = world.batch('a'), world.batch('a', label='other')
  for batch, user in [(shared, 'alice'), (shared, 'bob'), (shared, None), (other, 'alice'), (world.batch('b'), 'alice')]:
    world.run(batch, deleted=False, user=user, size=10)
  world.commit()
  refresh()
  projects = {p['project_id']: p for p in admin.get('/api/v1/admin/projects').get_json()['projects']}
  assert [(projects[id]['batches'], projects[id]['people'], projects[id]['runs']) for id in ('a', 'b')] == [(2, 2, 4), (1, 1, 1)]


def test_inputs_are_counted_per_project_and_once_in_all(admin, world):
  from sqlalchemy import text
  world.project('a')
  world.project('b')
  run = world.run(world.batch('c'), deleted=False)
  world.commit()
  input_id = world.db.execute(text("SELECT test_input_id FROM outputs WHERE id = :id"), {"id": run.id}).scalar()
  world.db.execute(text("DELETE FROM input_projects"))
  for project_id, hidden in [('a', 0), ('b', 3)]:
    world.db.execute(text("INSERT INTO input_projects (test_input_id, project_id, runs, hidden_runs, first_run_at, last_run_at) VALUES (:id, :project, 3, :hidden, now(), now())"),
                     {"id": input_id, "project": project_id, "hidden": hidden})
  world.commit()
  answer = admin.get('/api/v1/admin/projects').get_json()
  projects = {p['project_id']: p for p in answer['projects']}
  assert (projects['a']['inputs'], projects['a']['inputs_all_deleted']) == (1, 0)
  assert (projects['b']['inputs'], projects['b']['inputs_all_deleted']) == (1, 1)
  assert answer['totals']['inputs'] == 1


def test_jobs_on_exactly_the_projects_selected():
  from backend.jobs import hard_delete
  from backend.jobs.params import exactly, in_words, matches
  assert exactly('a[1]*?') == 'a[[]1][*][?]'
  assert matches('a[1]*?', [exactly('a[1]*?')], []) and not matches('a1xy', [exactly('a[1]*?')], [])
  many = [exactly(f'group/p{n}') for n in range(500)]
  assert hard_delete.describe(hard_delete.validate({"projects": many})) == "Hard-delete the deleted runs of group/p0, group/p1, group/p2, group/p3, group/p4 and 495 more"
  assert in_words(['a*', exactly('b*')]) == 'a*, b*'
