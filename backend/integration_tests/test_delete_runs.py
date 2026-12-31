"""POST /api/v1/runs/delete (backend/api/runs.py): several runs, or a whole experiment, deleted from the Runs page"""
import datetime

import pytest

from .test_jobs import World, exists, now, storage  # noqa: F401 (fixtures)

PROJECT = 'proj/a'
URL = '/api/v1/runs/delete'


@pytest.fixture
def world(storage):
  return World(storage)


@pytest.fixture
def sweep(world, logged_in):
  """
  Alice's and Bob's runs of lr-sweep on two commits, one of the CI's, and one that runs.
  Returns (alice's client, {name: run}), each with its files
  """
  from backend.models import User
  alice = logged_in('alice')
  alice_id = User.query.filter_by(user_name='alice').one().id
  def batch(label, hexsha, origin='local', user_name=None, user_id=None, data=None):
    batch = world.batch(PROJECT, hexsha * 40, label=label)
    batch.origin, batch.user_name, batch.user_id, batch.data = origin, user_name, user_id, data or {'sdk': True}
    batch.latest_output_datetime = now()
    return batch
  mine = batch('@alice| lr-sweep', 'a', user_name='alice', user_id=alice_id)
  bobs = batch('@bob| lr-sweep/warmup', 'b', user_name='bob')
  ci = batch('lr-sweep', 'c', origin='ci')
  options = dict(deleted=False, files=True, size=10, created=now() - datetime.timedelta(hours=1))
  runs = {
    'mine': world.run(mine, **options), 'mine-2': world.run(mine, **options),
    'old': world.run(mine, **{**options, 'created': now() - datetime.timedelta(days=200)}),
    'bobs': world.run(bobs, **options), 'running': world.run(bobs, **options, pending=True), 'ci': world.run(ci, **options),
  }
  world.commit()
  return alice, runs


def preview(client, **body):
  answer = client.post(URL, json={"project": PROJECT, "dry_run": True, **body})
  assert answer.status_code == 200, answer.get_json()
  return answer.get_json()


def refs(*runs):
  from backend.models import Output
  return [Output.query.filter_by(id=run.id).one().public_id for run in runs]


def delete(client, ids, **body):
  answer = client.post(URL, json={"project": PROJECT, "ids": ids, **body})
  return answer.status_code, answer.get_json()


def test_an_experiment_is_previewed_then_deleted(sweep):
  from backend.models import AuditEvent, Batch, DeletedBatch, Output
  alice, runs = sweep
  everything = dict(experiment='lr-sweep', since_days=3650, origin='webapp,local')
  said = preview(alice, **everything)
  assert sorted(said['ids']) == sorted(refs(runs['mine'], runs['mine-2'], runs['old'], runs['bobs']))
  assert (said['total'], said['running'], said['bytes'], said['ci'], said['more']) == (5, 1, 40, 0, False)
  assert said['others'] == {'count': 1, 'users': {'bob': 1}}
  assert said['oldest'] < said['newest']
  # nothing was deleted
  assert all(exists(Output, run.id) and run.output_dir.exists() for run in runs.values())
  # like the page: the time window, whose, the text filter
  assert len(preview(alice, experiment='lr-sweep', origin='webapp,local')['ids']) == 3
  assert preview(alice, experiment='lr-sweep', origin='webapp,local', scope='mine')['others']['count'] == 0
  assert preview(alice, origin='webapp,local', q='user:bob')['ids'] == refs(runs['bobs'])

  # anyone who develops can delete anyone's
  batch_ids = {run.batch_id for run in runs.values()}
  status, answer = delete(alice, said['ids'])
  assert status == 200 and sorted(answer['deleted']) == sorted(said['ids']) and answer['kept'] == [] and answer['files_kept'] == 0
  for name, run in runs.items():
    assert exists(Output, run.id) == run.output_dir.exists() == (name in ('running', 'ci')), name
  # the experiment isn't left without runs, and its commit remembers that Alice ran there
  assert {batch_id for batch_id in batch_ids if not exists(Batch, batch_id)} == {runs['mine'].batch_id}
  [remembered] = DeletedBatch.query.all()
  assert (remembered.label, remembered.deleted_by) == ('@alice| lr-sweep', 'alice')
  # each run is in the audit log
  events = AuditEvent.query.filter_by(action='run.delete').all()
  assert len(events) == 4 and {event.meta['together'] for event in events} == {4} and not any(event.meta['soft'] for event in events)
  # again: done
  assert delete(alice, said['ids']) == (200, {'deleted': [], 'kept': [], 'files_kept': 0})


def test_only_the_files(sweep):
  from backend.models import Batch, Output
  alice, runs = sweep
  ids = refs(runs['mine'], runs['mine-2'], runs['old'])
  assert delete(alice, ids, soft=True)[1]['deleted'] == ids
  for name in ('mine', 'mine-2', 'old'):
    assert exists(Output, runs[name].id) and not (runs[name].output_dir / 'image.png').exists()
  assert exists(Batch, runs['mine'].batch_id)
  said = preview(alice, ids=ids, soft=True)
  assert said['ids'] == [] and said['files_already_deleted'] == 3
  # the runs themselves can still be deleted
  assert preview(alice, ids=ids)['ids'] == ids


def test_what_is_kept(sweep, world):
  from backend.models import Output
  alice, runs = sweep
  milestone = alice.post('/api/v1/milestones', json={"project": PROJECT, "label": "v1", "commit": 'a' * 40, "batch": "@alice| lr-sweep", "shared": True})
  assert milestone.status_code == 201, milestone.get_json()
  world.db.query(Output).filter_by(id=runs['mine-2'].id).update({'is_failed': True})
  world.commit()
  ids = refs(runs['mine'], runs['mine-2'], runs['running'])
  said = preview(alice, ids=ids)
  # milestones' failed runs aren't kept
  assert said['ids'] == [ids[1]] and said['running'] == 1 and said['milestones'] == {'count': 1, 'names': ['"v1"']}
  # their files can go
  assert preview(alice, ids=ids, soft=True)['ids'] == ids[:2]
  # said again when deleting: things change meanwhile
  status, answer = delete(alice, ids)
  assert status == 200 and answer['deleted'] == [ids[1]]
  assert [run['id'] for run in answer['kept']] == [ids[0], ids[2]]
  assert 'milestone ("v1")' in answer['kept'][0]['error'] and "didn't end" in answer['kept'][1]['error']


@pytest.mark.parametrize('commit, batch, named', [
  ('a' * 40, '@alice| lr-sweep', True), ('a' * 7, '@alice| lr-sweep', True), ('a' * 12, '@alice| lr-sweep', True),
  # too short to say which commit, another one, another batch
  ('a' * 6, '@alice| lr-sweep', False), ('a' * 11 + 'b', '@alice| lr-sweep', False), ('a' * 40, 'default', False), ('a' * 40, '', False), ('A' * 40, '@alice| lr-sweep', False),
])
@pytest.mark.parametrize('elsewhere', [False, True])
def test_the_preview_finds_the_milestones_deleting_does(sweep, world, commit, batch, named, elsewhere):
  from backend.api.batch import milestone_names
  from backend.models import Milestone, Output, Project
  alice, runs = sweep
  if elsewhere:
    # listed in another project; and one of this project, about results of another
    world.db.add(Project(id='proj/other', data={}))
    world.db.flush()
    world.db.add(Milestone(project_id=PROJECT, number=2, shared=True, label='of others', commit_hexsha='a' * 40, commit_project_id='proj/other', batch='@alice| lr-sweep', data={}))
  world.db.add(Milestone(project_id='proj/other' if elsewhere else PROJECT, number=1, shared=True, label='v1', commit_hexsha=commit, commit_project_id=PROJECT if elsewhere else None, batch=batch, data={}))
  world.commit()
  said = preview(alice, ids=refs(runs['mine'], runs['bobs']))
  assert said['milestones'] == ({'count': 1, 'names': ['"v1"']} if named else {'count': 0, 'names': []})
  assert milestone_names(world.db.get(Output, runs['mine'].id).batch, None) == said['milestones']['names']


def test_batches_with_commands_and_the_ci_s_stay(sweep, world):
  from backend.models import Batch
  alice, runs = sweep
  world.db.query(Batch).filter_by(id=runs['mine'].batch_id).update({'data': {'commands': {'x': {}}}})
  world.commit()
  ids = refs(runs['mine'], runs['mine-2'], runs['old'], runs['ci'])
  assert preview(alice, ids=ids)['ci'] == 1
  assert delete(alice, ids)[1]['deleted'] == ids
  assert exists(Batch, runs['mine'].batch_id) and exists(Batch, runs['ci'].batch_id)


def test_who_can_delete(sweep, make_client):
  from backend.models import Output
  alice, runs = sweep
  ids = refs(runs['mine'])
  assert make_client().post(URL, json={"project": PROJECT, "ids": ids}).status_code == 401
  # the runs of another project aren't found through one's own
  other = alice.post(URL, json={"project": "proj/b", "ids": ids})
  assert other.status_code == 200 and other.get_json()['deleted'] == []
  assert exists(Output, runs['mine'].id)


def test_viewers_can_not_delete_nor_preview(sweep, monkeypatch):
  from backend.models import Output
  alice, runs = sweep
  monkeypatch.setenv('QABOARD_SIGNED_IN_ROLE', 'viewer')
  for body in ({"ids": refs(runs['mine'])}, {"ids": refs(runs['mine']), "soft": True}, {"dry_run": True, "experiment": "lr-sweep"}):
    refused = alice.post(URL, json={"project": PROJECT, **body})
    assert (refused.status_code, refused.get_json()['reason'], refused.get_json()['required']) == (403, 'missing_role', 'developer')
  assert exists(Output, runs['mine'].id) and runs['mine'].output_dir.exists()


@pytest.mark.parametrize('body', [
  {}, {"ids": []}, {"ids": "all"}, {"ids": [1] * 101},
  # deleting takes ids: not what a selection matches by then
  {"experiment": "lr-sweep"},
  {"dry_run": True, "since_days": 0}, {"dry_run": True, "since_days": "x"}, {"dry_run": True, "ids": "all"},
])
def test_bad_requests(sweep, body):
  alice, runs = sweep
  answer = alice.post(URL, json={"project": PROJECT, **body})
  assert answer.status_code == 400 and answer.get_json()['error']
  assert alice.post(URL, json=[1]).status_code == 400


def test_runs_of_a_link(sweep):
  """?ids=: whatever the page's window and filters"""
  alice, runs = sweep
  ids = refs(runs['old'], runs['mine'])
  answer = alice.get(f"/api/v1/runs?project={PROJECT}&origin=webapp,local&status=failed&ids={ids[0]},{ids[1]},{runs['ci'].id},aaaaaaaaaaaaaaaa,nope")
  assert [run['public_id'] for run in answer.get_json()] == [*ids, *refs(runs['ci'])]
  assert alice.get(f"/api/v1/runs?project=proj/b&ids={ids[0]}").get_json() == []
  answer = alice.get(f"/api/v1/runs?project={PROJECT}&origin=webapp,local&experiment=lr-sweep")
  assert answer.headers['X-Older'] == '1'


def test_deleting_the_last_run_alone_deletes_its_batch(sweep):
  from backend.models import Batch
  alice, runs = sweep
  for name in ('mine', 'mine-2', 'old'):
    assert exists(Batch, runs['mine'].batch_id)
    assert alice.delete(f"/api/v1/output/{refs(runs[name])[0]}/").status_code == 200
  assert not exists(Batch, runs['mine'].batch_id)


def test_the_list_sorts_by_what_people_measure(sweep, world):
  """On the real schema: GET /runs?sort=, a run that diverged last whatever the direction"""
  from backend.models import Output
  alice, runs = sweep
  for name, loss, data in [('mine', 0.3, {}), ('mine-2', 0.01, {'not_finite': {'loss': 12}}), ('bobs', 0.2, {'not_finite': {'other': 3}})]:
    output = Output.query.filter_by(id=runs[name].id).one()
    output.metrics, output.data = {'loss': loss}, {**(output.data or {}), **data}
  world.commit()
  def sorted_by(sort):
    answer = alice.get('/api/v1/runs', query_string={'project': PROJECT, 'origin': 'webapp,local', 'sort': sort, 'since_days': 30})
    assert answer.status_code == 200, answer.get_json()
    return [run['id'] for run in answer.get_json() if 'loss' in run['metrics']]
  assert sorted_by('metrics.loss') == [runs['bobs'].id, runs['mine'].id, runs['mine-2'].id]
  assert sorted_by('-metrics.loss') == [runs['mine'].id, runs['bobs'].id, runs['mine-2'].id]
  assert len(sorted_by('-duration')) == len(sorted_by('started')) == 3
