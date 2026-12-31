"""How long results are kept: projects' settings, what subprojects inherit, admins' overrides, and what cleanups delete (backend/retention.py)"""
import datetime

import pytest

from .test_jobs import admin, storage, world, artifacts, count_queries, job, now, run_jobs, start  # noqa: F401 (fixtures)
from .test_migrations import alembic, sql  # noqa: F401 (fixture)


OWN = {"results": "1year", "artifacts": "results", "keep_artifacts": ["reports"], "reference_branch": True}


def yaml(**garbage):
  return {"qatools_config": {"project": {"name": "group/repo"}, "storage": {"garbage": garbage}}}


def save(client, project, retention):
  return client.post('/api/v1/project/settings/retention', json={"project": project, "retention": retention})


def override(client, project, value):
  return client.post('/api/v1/project/settings/retention/override', json={"project": project, "override": value})


def shown(client, project):
  response = client.get(f'/api/v1/project/settings?project={project}')
  assert response.status_code == 200, response.get_json()
  return response.get_json()["retention"]


def server(client, **values):
  response = client.post('/api/v1/admin/settings', json={f"retention.{key}": value for key, value in values.items()})
  assert response.status_code == 200, response.get_json()


def applies(client, project):
  found = shown(client, project)["applies"]
  return found["results"], found["artifacts"], found["source"], found["source_project"]


def old_run(world, project_id, hexsha, days, **kwargs):  # noqa: F811
  """A run whose commit got nothing new for `days`"""
  batch = world.batch(project_id, hexsha=hexsha)
  run = world.run(batch, deleted=False, files=True, size=100, **kwargs)
  batch.ci_commit.latest_output_datetime = batch.ci_commit.authored_datetime = now() - datetime.timedelta(days=days)
  return run


def is_deleted(run):
  from backend.database import db_session
  from backend.models import Output
  db_session.expire_all()
  return db_session.get(Output, run.id).deleted


def clean(admin, **params):  # noqa: F811
  answer = start(admin, kind='garbage_collect', **params)
  run_jobs()
  return job(admin, answer["id"])


def test_subprojects_inherit_and_admins_override(admin, world):  # noqa: F811
  for project_id in ('group/repo', 'group/repo/a', 'group/repo/a/b', 'group/repo2'):
    world.project(project_id)
  world.commit()
  assert applies(admin, 'group/repo/a') == ('1month', 'forever', 'server', None)

  assert save(admin, 'group/repo', OWN).status_code == 200
  assert applies(admin, 'group/repo') == ('1year', '1year', 'project', 'group/repo')
  assert applies(admin, 'group/repo/a/b') == ('1year', '1year', 'parent', 'group/repo')
  assert applies(admin, 'group/repo2') == ('1month', 'forever', 'server', None), "a name that starts the same isn't a parent"

  # its own, then back to the parent's
  assert save(admin, 'group/repo/a', {"results": "2weeks"}).status_code == 200
  page = shown(admin, 'group/repo/a')
  assert page["own"] == {"results": "2weeks", "artifacts": "forever", "keep_artifacts": [], "reference_branch": False}
  assert page["own_updated"]["by"] == 'root' or page["own_updated"]["by"]
  assert page["inherited"]["results"] == '1year' and page["inherited"]["source_project"] == 'group/repo'
  assert applies(admin, 'group/repo/a/b') == ('2weeks', 'forever', 'parent', 'group/repo/a')
  # the server's default, explicitly
  save(admin, 'group/repo/a', {"results": None})
  assert applies(admin, 'group/repo/a')[0] == '1month'
  save(admin, 'group/repo/a', None)
  assert applies(admin, 'group/repo/a') == ('1year', '1year', 'parent', 'group/repo')

  # an override wins over the project's, its subprojects', and the server's maximum
  assert override(admin, 'group/repo', {"results": "forever", "reason": "Audit until June"}).status_code == 200
  save(admin, 'group/repo/a', {"results": "2weeks"})
  page = shown(admin, 'group/repo/a')
  assert page["applies"]["results"] == 'forever' and page["own"]["results"] == '2weeks'
  assert (page["inherited"]["results"], page["inherited"]["source_project"]) == ('1year', 'group/repo'), "overrides aside"
  assert page["override"]["project"] == 'group/repo' and page["override"]["reason"] == 'Audit until June' and page["override"]["at"]
  server(admin, max='1month')
  assert applies(admin, 'group/repo/a')[0] == 'forever'
  assert override(admin, 'group/repo', None).status_code == 200
  assert shown(admin, 'group/repo')["override"] is None and applies(admin, 'group/repo')[0] == '1month', "capped"


def test_the_servers_maximum_and_default(admin, world):  # noqa: F811
  world.project('proj')
  world.commit()
  assert shown(admin, 'proj')["server"] == {"default": "1month", "max": "forever"}, "no maximum unless admins set one"
  assert save(admin, 'proj', {"results": "forever"}).status_code == 200
  server(admin, max='1year', default='2weeks')
  page = shown(admin, 'proj')
  assert page["applies"]["results"] == '1year' and page["applies"]["artifacts"] == '1year' and page["applies"]["capped"] is True
  refused = save(admin, 'proj', {"results": "2years"})
  assert refused.status_code == 400 and 'at most 1year' in refused.get_json()["error"]
  assert save(admin, 'proj', {"results": "forever"}).status_code == 400
  assert save(admin, 'proj', {"results": "365days"}).status_code == 200, "the maximum, in other words"
  save(admin, 'proj', None)
  assert applies(admin, 'proj')[0] == '2weeks'
  for value in ('soon', '0days', '', '99999years'):
    response = admin.post('/api/v1/admin/settings', json={"retention.default": value})
    assert response.status_code == 400, value


def test_only_admins_override_and_owners_change(admin, world, make_user, logged_in):  # noqa: F811
  from backend.models import AuditEvent
  world.project('proj')
  world.commit()
  bob = logged_in('bob')
  assert save(bob, 'proj', OWN).status_code == 403
  assert override(bob, 'proj', {"results": "1year"}).status_code == 403
  for value in ({"results": "soon"}, {"results": "0days"}, {"results": 30}, {"older": "1month"}, {"keep_artifacts": "reports"}, {"reference_branch": "yes"}, "1month"):
    assert save(admin, 'proj', value).status_code == 400, value
  for value in ({}, {"reason": "because"}, {"results": "soon"}, {"results": "1year", "keep_artifacts": []}):
    assert override(admin, 'proj', value).status_code == 400, value
  assert admin.post('/api/v1/project/settings/retention', json={"project": "proj"}).status_code == 400
  save(admin, 'proj', OWN)
  save(admin, 'proj', OWN)  # no change
  override(admin, 'proj', {"results": "2years"})
  events = AuditEvent.query.filter(AuditEvent.action == 'project_settings.update').order_by(AuditEvent.id).all()
  assert [e.meta["section"] for e in events] == ['retention', 'retention_override']
  assert events[0].project_id == 'proj' and events[0].changes["results"] == {"from": None, "to": "1year"}


def test_cleanups_follow_each_projects_retention(admin, world, storage):  # noqa: F811
  for project_id in ('default', 'long', 'long/sub', 'kept', 'overridden'):
    world.project(project_id)
  runs = {(project_id, days): old_run(world, project_id, hexsha * 40, days)
          for project_id in ('default', 'long', 'long/sub', 'kept', 'overridden')
          for hexsha, days in (('1', 40), ('2', 400))}
  world.commit()
  save(admin, 'long', {"results": "1year"})
  save(admin, 'kept', {"results": "forever"})
  save(admin, 'overridden', {"results": "1month"})
  override(admin, 'overridden', {"results": "forever"})

  previews = {}
  for project_id in ('default', 'long', 'long/sub', 'kept', 'overridden'):
    answer = admin.post('/api/v1/project/settings/retention/preview', json={"project": project_id}).get_json()
    previews[project_id] = (answer["deletes"]["runs"], answer["deletes"]["commits"], answer["deletes"]["bytes"])
    assert answer["cleanup"] is None, "nothing is scheduled"
  assert previews == {'default': (2, 2, 200), 'long': (1, 1, 100), 'long/sub': (1, 1, 100), 'kept': (0, 0, 0), 'overridden': (0, 0, 0)}
  # with other settings
  trial = admin.post('/api/v1/project/settings/retention/preview', json={"project": 'kept', "retention": {"results": "2months"}}).get_json()
  assert trial["deletes"]["runs"] == 1 and trial["applies"]["results"] == '2months'
  assert shown(admin, 'kept')["applies"]["results"] == 'forever', "nothing is saved"
  assert admin.post('/api/v1/project/settings/retention/preview', json={"project": 'kept', "retention": {"results": "soon"}}).status_code == 400

  dry = clean(admin, dry_run=True)
  assert dry["progress"]["outputs"] == 4 and not any(is_deleted(run) for run in runs.values())
  done = clean(admin)
  assert done["status"] == 'done', done
  assert {key for key, run in runs.items() if is_deleted(run)} == {('default', 40), ('default', 400), ('long', 400), ('long/sub', 400)}

  from backend.models import AuditEvent
  sources = {e.project_id: (e.meta["older_than"], e.meta["older_than_source"]) for e in AuditEvent.query.filter(AuditEvent.action == 'storage.garbage_collect')}
  assert sources == {'default': ('1month', 'default'), 'long': ('1year', 'project'), 'long/sub': ('1year', 'project')}


def test_artifacts_have_their_own_duration(admin, world, storage):  # noqa: F811
  _, old = artifacts(world, storage, '1' * 40, days=40)
  _, older = artifacts(world, storage, '2' * 40, days=100)
  _, oldest = artifacts(world, storage, '3' * 40, days=400)
  run = old_run(world, 'proj', '2' * 40, 100)
  world.commit()
  there = lambda: [(folder / 'build' / 'app').exists() for folder in (old, older, oldest)]  # noqa: E731
  # artifacts longer than the results, then the reverse
  save(admin, 'proj', {"results": "2months", "artifacts": "1year", "keep_artifacts": ["build/keep.txt"]})
  assert admin.post('/api/v1/project/settings/retention/preview', json={"project": 'proj'}).get_json()["deletes"]["artifacts"] == 1
  clean(admin)
  assert there() == [True, True, False] and (oldest / 'build' / 'keep.txt').exists()
  assert is_deleted(run)
  save(admin, 'proj', {"results": "forever", "artifacts": "2months"})
  recent = world.run(world.batch('proj', hexsha='2' * 40, label='later'), deleted=False, files=True)
  world.commit()
  clean(admin)
  assert there() == [True, False, False] and not is_deleted(recent)


def test_milestones_and_pending_runs_are_in_no_preview(admin, world):  # noqa: F811
  from backend.models import Milestone
  old_run(world, 'proj', '1' * 40, 100)
  old_run(world, 'proj', '2' * 40, 100, pending=True)
  old_run(world, 'proj', '3' * 40, 100)
  world.db.add(Milestone(project_id='proj', commit_hexsha='3' * 40, batch='default', label='v1', shared=True))
  world.commit()
  save(admin, 'proj', {"results": "1month", "artifacts": "results"})
  deletes = admin.post('/api/v1/project/settings/retention/preview', json={"project": 'proj'}).get_json()["deletes"]
  assert (deletes["runs"], deletes["commits"], deletes["artifacts"], deletes["milestone_batches_kept"]) == (1, 1, 1, 1)


def test_qaboard_yaml_is_read_once(admin, world):  # noqa: F811
  """Projects where nobody chose, e.g. created after the upgrade with an older qaboard.yaml"""
  from backend.models import Project
  world.project('proj', data=yaml(after='1year'))
  world.project('broken', data=yaml(after=30))
  world.project('broken/sub')
  runs = [old_run(world, project_id, '1' * 40, 100) for project_id in ('proj', 'broken', 'broken/sub')]
  world.commit()
  assert applies(admin, 'proj') == ('1year', 'forever', 'qaboard.yaml', 'proj') and shown(admin, 'proj')["own"]["results"] == '1year'
  # we don't know what it wants: nothing is deleted, and its page says why
  assert 'storage.garbage.after' in shown(admin, 'broken')["applies"]["error"]
  assert admin.post('/api/v1/project/settings/retention/preview', json={"project": 'broken'}).get_json()["deletes"] is None
  done = clean(admin)
  assert done["status"] == 'done_with_errors' and done["progress"]["projects_skipped"] == 2 and done["progress"]["errors"] == {"config": 2}
  assert not any(is_deleted(run) for run in runs)

  # the cleanup saved it: the file doesn't count anymore
  assert applies(admin, 'proj') == ('1year', 'forever', 'project', 'proj')
  world.db.get(Project, 'proj').data = yaml(after='1week')
  world.commit()
  clean(admin)
  assert not is_deleted(runs[0]) and applies(admin, 'proj')[0] == '1year'
  # and choosing fixes the others
  save(admin, 'broken', {"results": "2months"})
  assert clean(admin)["status"] == 'done'
  assert is_deleted(runs[1]) and is_deleted(runs[2])


def test_new_subprojects_dont_follow_their_older_qaboard_yaml(admin, world):  # noqa: F811
  """The repository's qaboard.yaml still says 1month, which subprojects' configurations include"""
  world.project('group/repo', data=yaml(after='1month'))
  world.commit()
  save(admin, 'group/repo', {"results": "forever"})
  world.projects.clear()
  world.project('group/repo/new', data=yaml(after='1month'))
  world.commit()
  assert applies(admin, 'group/repo/new') == ('forever', 'forever', 'parent', 'group/repo')
  save(admin, 'group/repo', None)
  assert applies(admin, 'group/repo/new') == ('1month', 'forever', 'server', None)


def test_what_applies_is_read_once_whatever_the_schedules(admin, world):  # noqa: F811
  from backend.models import JobSchedule
  world.project('proj')
  world.commit()
  views = [lambda: admin.get('/api/v1/storage/rules'), lambda: admin.get('/api/v1/storage/rules?project=proj'),
           lambda: admin.post('/api/v1/project/settings/retention/preview', json={"project": 'proj', "retention": {"results": '1month'}})]
  def add(count):
    for i in range(count):
      # some have a default of their own (test_defaults_of_older_schedules_are_kept)
      world.db.add(JobSchedule(name=f's{count}-{i}', kind='garbage_collect', cron='0 1 * * *', timezone='UTC', enabled=True,
                               params={"default_older_than": '2months'} if i == 0 else {"dry_run": True}))
    world.commit()
    return [count_queries(view) for view in views]
  assert add(2) == add(9)


def test_defaults_of_older_schedules_are_kept(admin, world):  # noqa: F811
  run = old_run(world, 'proj', '1' * 40, 100)
  world.commit()
  clean(admin, default_older_than='1year')
  assert not is_deleted(run)
  clean(admin, older_than='2months', projects=['proj'])
  assert is_deleted(run)


def test_the_settings_are_read_from_the_database_or_not_at_all(world, monkeypatch):  # noqa: F811
  """backend/settings.py answers with the defaults when it can't read them: we'd delete what admins keep"""
  from backend import retention, settings
  from backend.database import db_session
  settings.save('retention.default', 'forever')
  db_session.commit()
  monkeypatch.setattr(settings, '_database_rows', lambda: {})
  assert retention.of_project(db_session, 'proj').results == 'forever'


@pytest.mark.parametrize('schedule, default', [(None, None), ('1month', None), ('6months', '6months')])
def test_the_migration_keeps_what_applied(alembic, admin, world, schedule, default):  # noqa: F811
  projects = {
    'root': yaml(after='1week', artifacts={"delete": True, "keep": "reports"}, can_delete_reference_branch=True),
    # its configuration includes the repository's
    'root/same': yaml(after='1week', artifacts={"delete": True, "keep": "reports"}, can_delete_reference_branch=True),
    'root/longer': yaml(after='1year'),
    # said nothing: the default applied, not the week of its parent
    'root/silent': {"qatools_config": {"project": {}}},
    'long': yaml(after='2years'),
    'long/silent': {},
    'broken': yaml(after=30),
    'string': {"qatools_config": {"storage": "/mnt/results"}},
    'nothing': {},
  }
  for project_id, data in projects.items():
    world.project(project_id, data=data)
  world.commit()
  alembic('downgrade', 'd1f3b5c7e9a0')
  sql("""INSERT INTO project_settings (project_id, data, updated, updated_at) VALUES ('long', '{"gate": {"rules": []}}', '{"gate": {"by": "alice"}}', now())""")
  if schedule:
    sql("INSERT INTO job_schedules (name, kind, params, cron, enabled, created_at, updated_at) VALUES ('old', 'garbage_collect', jsonb_build_object('default_older_than', CAST(:value AS text)), '0 2 * * *', true, now(), now())", value=schedule)
  alembic('upgrade', 'head')

  assert [value for value, in sql("SELECT value->>'value' FROM settings WHERE key = 'retention.default'")] == ([default] if default else [])
  default = default or '1month'
  found = {project_id: applies(admin, project_id)[:3] for project_id in projects}
  assert found == {
    'root': ('1week', '1week', 'project'), 'root/same': ('1week', '1week', 'parent'),
    'root/longer': ('1year', 'forever', 'project'), 'root/silent': (default, 'forever', 'project'),
    'long': ('2years', 'forever', 'project'), 'long/silent': ('2years', 'forever', 'parent'),
    # cleanups skipped it
    'broken': ('forever', 'forever', 'project'),
    'string': (default, 'forever', 'server'), 'nothing': (default, 'forever', 'server'),
  }
  root = shown(admin, 'root')["applies"]
  assert root["keep_artifacts"] == ['reports'] and root["reference_branch"] is True
  assert sql("SELECT data->'gate' IS NOT NULL, updated->'gate'->>'by' FROM project_settings WHERE project_id = 'long'") == [(True, 'alice')]
  # running it again changes nothing
  save(admin, 'root', {"results": "3months"})
  sql("DELETE FROM job_schedules")
  alembic('stamp', 'd1f3b5c7e9a0')
  alembic('upgrade', 'head')
  assert applies(admin, 'root')[0] == '3months'


def test_one_off_cleanups_respect_what_admins_override(admin, world):  # noqa: F811
  """`older_than` (also Admin > Projects > Delete old results) is instead of what owners chose, not of an admin's override"""
  runs = {}
  for project_id in ('chosen', 'forever', 'year', 'shorter'):
    world.project(project_id)
    runs[project_id] = [old_run(world, project_id, hexsha * 40, days) for hexsha, days in (('1', 100), ('2', 400))]
  world.commit()
  save(admin, 'chosen', {"results": "forever"})
  override(admin, 'forever', {"results": "forever"})
  override(admin, 'year', {"results": "1year"})
  override(admin, 'shorter', {"results": "1week"})
  done = clean(admin, projects=list(runs), older_than='2months')
  assert done["status"] == 'done', done
  assert {project_id: [is_deleted(run) for run in those] for project_id, those in runs.items()} == {
    'chosen': [True, True], 'forever': [False, False], 'year': [False, True], 'shorter': [True, True]}
  from backend.models import AuditEvent
  sources = {e.project_id: (e.meta["older_than"], e.meta["older_than_source"]) for e in AuditEvent.query.filter(AuditEvent.action == 'storage.garbage_collect')}
  assert sources == {'chosen': ('2months', 'job'), 'year': ('1year', 'override'), 'shorter': ('2months', 'job')}


def test_deleting_artifacts_respects_what_admins_override(admin, world, storage):  # noqa: F811
  folders = {}
  for project_id, digit in (('chosen', '1'), ('forever', '2'), ('year', '3')):
    folders[project_id] = artifacts(world, storage, digit * 40, project=project_id, days=100)[1]
  world.commit()
  save(admin, 'chosen', {"results": "forever"})
  override(admin, 'forever', {"artifacts": "forever"})
  override(admin, 'year', {"artifacts": "1year"})
  answer = start(admin, kind='delete_artifacts', projects=list(folders), older_than='2months')
  run_jobs()
  assert job(admin, answer["id"])["status"] == 'done'
  assert {project_id for project_id, folder in folders.items() if not (folder / 'build' / 'app').exists()} == {'chosen'}
