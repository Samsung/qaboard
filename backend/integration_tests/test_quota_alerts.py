"""Emails when a storage quota is nearly full, then full (backend/quota_alerts.py), after the storage usage is computed"""
import pytest

from .conftest import new_token
from .test_access import team, PROJECT  # noqa: F401 (fixtures)
from .test_buckets import s3, start_run  # noqa: F401 (fixtures)
from .test_quotas import fresh_quotas, set_quota, send, end_run, setting, KB  # noqa: F401 (fixtures)


@pytest.fixture
def emails(monkeypatch):
  """What would be sent: [(to, subject, text)]"""
  from backend import settings
  monkeypatch.setenv('QABOARD_SMTP_HOST', 'smtp.example.com')
  monkeypatch.setenv('QABOARD_URL', 'https://qaboard.example.com')
  settings.invalidate_cache()
  class Sent(list):
    pass
  sent = Sent()
  def check():
    from backend import quota_alerts, quotas
    quotas.invalidate()
    return quota_alerts.check(send=lambda to, subject, html, text: sent.append((sorted(to), subject, text)))
  sent.check = check
  return sent


def levels():
  from backend.database import db_session
  from backend.models import QuotaAlert
  db_session.remove()
  return {(a.subject, a.subject_id, a.place): a.level for a in QuotaAlert.query.all()}


def test_owners_hear_when_their_project_fills(team, s3, emails):
  assert set_quota(team['root'], 'project', 100 * KB).status_code == 200
  token = new_token(team['bob'])["token"]
  start_run(team['bob'], token)
  end_run(team['bob'], token, 50 * KB)
  assert emails.check() == {"checked": 1, "sent": 0, "failed": 0} and emails == [] and levels() == {}

  # nearly full (storage.quota_warn_at: 80%): the project's owners, once
  end_run(team['bob'], token, 90 * KB)
  assert emails.check()["sent"] == 1
  to, subject, text = emails[0]
  assert to == ['alice@example.com']
  assert subject == f"[QA-Board] Storage 90% full: {PROJECT} uses 90 KB of 100 KB"
  assert f"The project {PROJECT} uses 90 KB of a storage quota of 100 KB (90%)." in text
  assert "the files that runs send are refused" in text
  assert f"https://qaboard.example.com/storage/batches?scope=all&project={PROJECT}" in text
  assert levels() == {('project', PROJECT, 'server'): 'warning'}
  assert emails.check()["sent"] == 0 and len(emails) == 1

  # full
  end_run(team['bob'], token, 120 * KB)
  assert emails.check()["sent"] == 1
  assert emails[1][1] == f"[QA-Board] Storage full: {PROJECT} uses 120 KB of 100 KB"
  assert "files they send are refused until there is room" in emails[1][2]
  assert emails.check()["sent"] == 0 and levels() == {('project', PROJECT, 'server'): 'full'}

  # room again (runs deleted, or more storage): nothing is sent, and the next time it fills is told again
  assert set_quota(team['root'], 'project', 1000 * KB).status_code == 200
  assert emails.check()["sent"] == 0 and levels() == {}
  assert set_quota(team['root'], 'project', 130 * KB).status_code == 200
  assert emails.check()["sent"] == 1 and "92% full" in emails[2][1]


def test_people_hear_about_their_own_quota_and_admins_about_the_rest(team, s3, emails):
  from backend import access
  from backend.database import db_session
  from backend.models import RoleGrant
  # everyone's default: 10 KB in all their projects; all projects together: 60 KB
  assert set_quota(team['root'], 'user', 10 * KB, scope='', user_name='*').status_code == 200
  assert set_quota(team['root'], 'group', 60 * KB, scope='*').status_code == 200
  token = new_token(team['bob'])["token"]
  start_run(team['bob'], token)
  end_run(team['bob'], token, 55 * KB)
  assert emails.check()["sent"] == 2
  by_recipient = {tuple(to): subject for to, subject, _ in emails}
  assert by_recipient[('bob@example.com',)].startswith("[QA-Board] Storage full: bob uses 55 KB of 10 KB")
  # a quota on all projects has no owner: the admins
  assert "91% full: * uses" in by_recipient[('root@example.com',)]
  assert emails.check()["sent"] == 0

  # a project without owners: the admins too
  RoleGrant.query.filter(RoleGrant.role == 'owner').delete()
  db_session.commit()
  assert access  # (grants are read from the database)
  assert set_quota(team['root'], 'project', 50 * KB).status_code == 200
  assert emails.check()["sent"] == 1 and emails[-1][0] == ['root@example.com']


def test_nothing_is_sent_when_turned_off_or_without_emails(team, s3, emails, monkeypatch):
  from backend import settings
  assert set_quota(team['root'], 'project', 10 * KB).status_code == 200
  token = new_token(team['bob'])["token"]
  start_run(team['bob'], token)
  end_run(team['bob'], token, 20 * KB)
  setting('storage.quota_emails', False)
  assert emails.check() == {"checked": 0, "sent": 0, "failed": 0}
  setting('storage.quota_emails', True)
  monkeypatch.delenv('QABOARD_SMTP_HOST')
  settings.invalidate_cache()
  assert emails.check() == {"checked": 0, "sent": 0, "failed": 0} and emails == []
  # an email that can't be sent is tried at the next check
  monkeypatch.setenv('QABOARD_SMTP_HOST', 'smtp.example.com')
  settings.invalidate_cache()
  from backend import quota_alerts, quotas
  def broken(*args):
    raise OSError("the SMTP server is away")
  quotas.invalidate()
  assert quota_alerts.check(send=broken) == {"checked": 1, "sent": 0, "failed": 1} and levels() == {}
  assert emails.check()["sent"] == 1


def test_the_storage_usage_job_checks_the_quotas(team, s3, emails, monkeypatch):
  from backend import quota_alerts
  from backend.jobs import usage
  assert set_quota(team['root'], 'project', 10 * KB).status_code == 200
  token = new_token(team['bob'])["token"]
  start_run(team['bob'], token)
  end_run(team['bob'], token, 20 * KB)
  check = quota_alerts.check
  monkeypatch.setattr(quota_alerts, 'check', lambda: check(send=lambda to, subject, html, text: emails.append((sorted(to), subject, text))))
  logs = []
  class Report:
    progress = {}
    def set(self, **values): self.progress.update(values)
    def add(self, **values): pass
    def should_stop(self): return False
    def log(self, message, level='info'): logs.append(message)
  usage.run({}, Report())
  assert len(emails) == 1 and "storage quotas: 1 emails sent, 0 could not be sent" in logs
