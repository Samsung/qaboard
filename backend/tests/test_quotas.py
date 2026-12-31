"""Storage quotas: which limit applies to whom (backend/quotas.py). With a database: integration_tests/test_quotas.py"""
from random import Random

import pytest

from backend import quotas
from backend.quotas import Quota, QuotaError

GB = 1000 ** 3


def rows(*specs):
  return tuple(Quota(i, *spec) for i, spec in enumerate(specs, 1))


def test_a_project_gets_its_own_limit_else_the_closest_default():
  limits = rows(('project', '*', '', 'server', 100 * GB), ('project', 'team/', '', 'server', 500 * GB), ('project', 'team/big', '', 'server', None))
  limit_of = lambda project: quotas.effective('project', project, '', 'server', limits).limit
  assert limit_of('other/x') == 100 * GB
  assert limit_of('team/a') == 500 * GB and limit_of('team/sub/a') == 500 * GB
  # an explicit "no limit" wins over the defaults
  assert limit_of('team/big') is None
  # a project's limit isn't its sub-projects', nor a namesake's
  assert limit_of('team/big/sub') == 500 * GB and limit_of('team-b/x') == 100 * GB
  # limits on the server's storage say nothing of projects' own buckets
  assert quotas.effective('project', 'team/a', '', 'bucket', limits) is None


def test_a_member_gets_their_limit_else_the_projects_default_else_the_servers():
  limits = rows(('member', '*', '*', 'server', 10 * GB), ('member', 'team/', '*', 'server', 20 * GB),
                ('member', 'team/a', '*', 'server', 50 * GB), ('member', 'team/a', 'alice', 'server', 200 * GB))
  limit_of = lambda project, user: quotas.effective('member', project, user, 'server', limits).limit
  assert limit_of('team/a', 'alice') == 200 * GB
  assert limit_of('team/a', 'bob') == 50 * GB
  assert limit_of('team/b', 'alice') == 20 * GB
  assert limit_of('other/x', 'alice') == 10 * GB


def test_limits_are_found_like_by_reading_them_all():
  """effective() looks them up by name: whatever the limits, the one with the most specific scope wins"""
  def by_reading(subject, project_id, user_name, place, limits):
    best, best_score = None, 0
    for row in limits:
      if row.subject != subject or row.place != place:
        continue
      specific = quotas.covers(row.scope, project_id)
      if subject == 'user':
        score = 2 if row.user_name == user_name else 1 if row.user_name == '*' else 0
      elif subject == 'project':
        score = specific
      else:
        score = 0 if not specific or (row.user_name != '*' and (row.user_name != user_name or quotas.is_group(row.scope))) else 2 * specific + (row.user_name == user_name)
      if score > best_score:
        best, best_score = row, score
    return best
  scopes = ('*', 'team/', 'team/a', 'team/a/', 'team/a/b', 'team', 'team-a', 'other/x')
  projects = ('team', 'team/a', 'team/a/b', 'team/a/b/c', 'team-a', 'team/ab', 'other/x', 'other')
  specs = [('project', scope, '', place, 1) for scope in scopes for place in ('server', 'bucket')] + [
    ('member', scope, user, place, 1) for scope in scopes for user in ('*', 'alice') for place in ('server', 'bucket')
    if user == '*' or not quotas.is_group(scope)] + [('user', '', user, 'server', 1) for user in ('*', 'alice')]
  random = Random(0)
  for _ in range(100):
    limits = rows(*random.sample(specs, random.randrange(len(specs))))
    for subject in ('project', 'member', 'user'):
      for project in projects:
        for user in ('alice', 'bob', '*'):
          for place in ('server', 'bucket'):
            assert quotas.effective(subject, project, user, place, limits) == by_reading(subject, project, user, place, limits)


def test_users_have_a_limit_for_all_their_projects():
  limits = rows(('user', '', '*', 'server', 100 * GB), ('user', '', 'alice', 'server', 1000 * GB))
  assert quotas.effective('user', '', 'alice', 'server', limits).limit == 1000 * GB
  assert quotas.effective('user', '', 'bob', 'server', limits).limit == 100 * GB
  assert quotas.effective('user', '', 'bob', 'server', ()) is None


def test_a_file_must_fit_in_every_limit_above_it():
  limits = rows(('member', 'team/a', '*', 'server', 50 * GB), ('user', '', '*', 'server', 100 * GB), ('project', 'team/a', '', 'server', 500 * GB),
                ('group', 'team/', '', 'server', 2000 * GB), ('group', '*', '', 'server', 9000 * GB), ('group', 'other/', '', 'server', 1),
                ('project', 'team/a', '', 'bucket', 700 * GB), ('project', 'team/', '', 'server', None))
  assert [(scope, id) for scope, id, _ in quotas.checks('team/a', 'alice', 'server', limits)] == [
    ('member', 'alice in team/a'), ('user', 'alice'), ('project', 'team/a'), ('group', 'team/'), ('group', '*')]
  # in the project's own bucket, only its owners' limits count; results nobody signed for have no user's limit
  assert [(scope, row.limit) for scope, _, row in quotas.checks('team/a', None, 'bucket', limits)] == [('project', 700 * GB)]
  # "no limit" rows aren't checks
  assert [scope for scope, _, _ in quotas.checks('team/b', None, 'server', limits)] == ['group', 'group']


@pytest.mark.parametrize("subject, scope, user, place, message", [
  ('team', 'a/b', '', 'server', "subject"),
  ('project', '', '', 'server', "scope"),
  ('project', '../x', '', 'server', "isn't a project"),
  ('group', 'team/a', '', 'server', "final slash"),
  ('member', 'team/a', '', 'server', "Whose limit"),
  ('member', 'team/', 'alice', 'server', "only the default"),
  ('user', '', '', 'server', "Whose limit"),
  ('user', '', 'alice', 'bucket', "own bucket"),
  ('project', 'team/', '', 'bucket', "own bucket"),
  ('project', 'team/a', '', 'disk', "place"),
])
def test_limits_that_make_no_sense_are_refused(subject, scope, user, place, message):
  with pytest.raises(QuotaError, match=message):
    quotas.clean_subject(subject, scope, user, place)


def test_subjects_are_normalized_and_described():
  assert quotas.clean_subject('project', '/team/a/', 'ignored', None) == ('project', 'team/a/', '', 'server')
  assert quotas.clean_subject('user', 'ignored', ' alice ', 'server') == ('user', '', 'alice', 'server')
  assert quotas.describe('member', 'team/a', 'alice') == "alice in team/a"
  assert quotas.describe('member', '*', '*') == "each user in each of all projects"
  assert quotas.describe('project', 'team/a', '', 'bucket') == "team/a (own bucket)"
  assert quotas.describe('group', 'team/', '') == "the projects of team/, together"
  for bad in (-1, True, '10', 10 ** 19):
    with pytest.raises(QuotaError):
      quotas.parse_limit(bad)
  assert quotas.parse_limit(None) is None and quotas.parse_limit(2.0) == 2


def test_meters_say_how_full(monkeypatch):
  monkeypatch.setattr(quotas, 'warn_at', lambda: 0.8)
  row = Quota(1, 'project', 'team/a', '', 'server', 100 * GB)
  state = lambda used, row=row: quotas.meter('project', 'team/a', 'server', used, row)["state"]
  assert [state(10 * GB), state(80 * GB), state(100 * GB), state(5, None)] == ['ok', 'warning', 'over', 'unlimited']
  # a limit of nothing is full as soon as there is something
  assert state(0, row._replace(limit=0)) == 'over'
  assert quotas.human(1500) == '1.5 KB' and quotas.human(50 * GB) == '50 GB' and quotas.human(0) == '0 B'
  assert quotas.monthly_cost(500 * GB, 23) == 11.5 and quotas.monthly_cost(500 * GB, None) is None


def test_nothing_is_read_or_refused_without_quotas(monkeypatch):
  monkeypatch.setattr(quotas, 'quotas', lambda: ())
  monkeypatch.setattr(quotas, 'used', lambda *a, **k: pytest.fail("usage is read only when something limits"))
  assert quotas.admit('team/a', 'alice', 10 ** 15, 'server') is None
  assert quotas.left('team/a', 'alice', 'server', batch_id=1) is None


@pytest.mark.parametrize("scope, user, who, ask", [
  ('member', 'alice', "alice can store 100 GB in team/a", "owners for more"),
  ('user', 'alice', "alice", "administrators"),
  ('project', None, "The project team/a can store 100 GB", "administrators"),
  ('group', None, "team/", "administrators"),
])
def test_what_is_left_is_said_like_refusals(scope, user, who, ask, monkeypatch):
  monkeypatch.setenv('QABOARD_URL', 'https://qa.example.com')
  row = Quota(1, scope, 'team/' if scope == 'group' else 'team/a', user or '', 'server', 100 * GB)
  said = quotas.left_message(scope, 'team/a', user, row, 'server', 90 * GB, True)
  assert who in said and "(90%), 10 GB left. To make room, delete runs" in said and ask in said and "refused" not in said
  # the same ways out as a refusal's
  refusal = quotas.refusal_message(scope, 'team/a', user, row, 'server', 90 * GB, 20 * GB)
  assert said.split("To make room, ")[1] == refusal.split("To continue, ")[1]
  # nearly full isn't 100%
  assert "(99%)" in quotas.left_message(scope, 'team/a', user, row, 'server', 100 * GB - 1, True)
  assert "will be refused" in quotas.left_message(scope, 'team/a', user, row, 'server', 100 * GB, True)
  reported = quotas.left_message(scope, 'team/a', user, row, 'server', 100 * GB, False)
  assert "it's full. This server only reports it, and still takes files" in reported and "refused" not in reported
