"""
Emails when a storage quota fills (docs/design/storage-quotas.md): once when it passes storage.quota_warn_at
(nearly full), once when it is full. Sent again only after the usage went back under the level.

Who is told:
- a project's quota: the project's owners (users with the owner role on it or a parent folder), else the admins;
- a person's quota (all their projects): that person;
- a group's quota (`team/`, or `*`): its owners, else the admins.
Members' quotas (a person in one project) send nothing yet: they see the meter in the web app and in refusals.

Checked after each "Compute storage usage" job (jobs/usage.py), when the numbers are fresh, for the 500 biggest
projects and people that a quota covers. What was sent is in `quota_alerts`: a row per quota that is at a level.
Never fails the job: what goes wrong is logged. Off with storage.quota_emails, or without emails configured.
"""
import html
import logging
from typing import List, Optional

logger = logging.getLogger(__name__)

WARNING, FULL = 'warning', 'full'
LEVELS = {None: 0, WARNING: 1, FULL: 2}


def level_of(meter: dict) -> Optional[str]:
  return {'over': FULL, 'warning': WARNING}.get(meter.get('state'))


def meters() -> List[dict]:
  """The quotas to look at: projects, people and groups with a limit, on the server's storage and in buckets"""
  from . import quotas
  rows = quotas.quotas()
  if not rows:
    return []
  found = []
  for project_id, _ in quotas.usage_by('project_id', 'TRUE', {}):
    for place in quotas.PLACES:
      found.append(quotas.project_meter(project_id, place, rows))
  if any(row.subject == 'user' for row in rows):
    for user_name, usage in quotas.usage_by('user_name', "user_name <> ''", {}):
      found.append(quotas.user_meter(user_name, rows, usage.server))
  for row in rows:
    if row.subject == 'group':
      found.append(quotas.meter('group', row.scope, row.place, quotas.used('group', row.scope).of(row.place), row))
  return [m for m in found if m['limit'] is not None]


def recipients(meter: dict) -> List[str]:
  """The emails of who can do something about the quota"""
  from .access import owners
  from .notifications.mail import recipient_for, email_settings
  settings = email_settings()
  names: list = []
  if meter['subject'] == 'user':
    names = [meter['id']]
  else:
    project_or_folder = meter['id'].rstrip('/')
    if project_or_folder not in ('', '*'):
      names = [o['name'] for o in owners(project_or_folder) if o.get('type') == 'user']
  found = [r for r in (recipient_for(name, None, settings) for name in names) if r]
  if not found and meter['subject'] != 'user':
    from .jobs.alerts import recipients as admins
    found = admins()
  return list(dict.fromkeys(found))


def describe(meter: dict) -> str:
  place = " in its bucket" if meter['place'] == 'bucket' else ""
  if meter['subject'] == 'project':
    return f"The project {meter['id']}{place}"
  if meter['subject'] == 'user':
    return f"Your runs ({meter['id']})"
  return "All projects together" if meter['id'] == '*' else f"The projects of {meter['id']}"


def email_content(meter: dict, level: str) -> dict:
  from . import quotas
  who = describe(meter)
  used, limit = quotas.human(meter['used']), quotas.human(meter['limit'])
  percent = int(100 * meter['used'] / meter['limit']) if meter['limit'] else 100
  enforced = quotas.mode() == 'enforce'
  # the pages the refusals of quotas point to (quotas.refusal_message)
  page = f"{quotas.public_url()}/storage"
  if meter['subject'] == 'project':
    link = f"{page}/batches?scope=all&project={meter['id']}"
  elif meter['subject'] == 'user':
    link = page
  else:
    link = f"{quotas.public_url()}/admin/storage/quotas"
  if level == FULL:
    subject = f"[QA-Board] Storage full: {meter['id']} uses {used} of {limit}"
    first = f"{who} uses {used}, the whole storage quota of {limit}."
    then = ("New runs still start, but the files they send are refused until there is room." if enforced
            else "Nothing is refused yet: this server only reports quotas. Its administrators may enforce them.")
  else:
    subject = f"[QA-Board] Storage {percent}% full: {meter['id']} uses {used} of {limit}"
    first = f"{who} uses {used} of a storage quota of {limit} ({percent}%)."
    then = ("When it is full, the files that runs send are refused." if enforced
            else "Nothing is refused when it is full: this server only reports quotas, for now.")
  what = ("Delete the batches nobody needs (their runs' files go with them), or ask for more storage: "
          f"{page}/quotas" + (f"?project={meter['id']}" if meter['subject'] == 'project' else ""))
  lines = [first, then, "", what, "", f"See what uses it: {link}"]
  text = "\n".join(lines)
  body = "".join(f"<p>{html.escape(line)}</p>" for line in (first + " " + then, what))
  return {"subject": " ".join(subject.split()), "text": text,
          "html": f"{body}<p><a href=\"{html.escape(link)}\">See what uses it</a></p>"}


def check(send=None) -> dict:
  """
  Looks at every quota and emails about those that reached a new level. {checked, sent, failed}.
  `send(to, subject, html, text)`: notifications.mail.send_email by default.
  """
  from backend.database import db_session
  from .models import QuotaAlert
  from .settings import setting
  from .notifications.mail import email_enabled, send_email
  from . import clock
  summary = {"checked": 0, "sent": 0, "failed": 0}
  if not setting('storage.quota_emails') or not email_enabled():
    return summary
  send = send or send_email
  # the usage was just computed: not what this process read a minute ago
  from . import quotas
  quotas.invalidate()
  known = {(a.subject, a.subject_id, a.place): a for a in QuotaAlert.query.all()}
  seen = set()
  for meter in meters():
    key = (meter['subject'], meter['id'], meter['place'])
    if key in seen:
      continue
    seen.add(key)
    summary["checked"] += 1
    level = level_of(meter)
    alert = known.get(key)
    before = alert.level if alert is not None else None
    if level == before:
      continue
    if level is None:
      # back under the warning: the next time it fills is told again
      db_session.delete(alert)
      continue
    if LEVELS[level] > LEVELS[before]:
      to = recipients(meter)
      if to:
        content = email_content(meter, level)
        try:
          send(to, content["subject"], content["html"], content["text"])
          summary["sent"] += 1
        except Exception as e:
          # tried again at the next check: the level isn't recorded
          summary["failed"] += 1
          logger.warning("Could not email about the storage quota of %s %s: %s", meter['subject'], meter['id'], e)
          continue
    if alert is None:
      alert = QuotaAlert(subject=meter['subject'], subject_id=meter['id'], place=meter['place'])
      db_session.add(alert)
    alert.level, alert.sent_at = level, clock.utcnow()
  # quotas that were removed, subjects without usage anymore
  for key, alert in known.items():
    if key not in seen:
      db_session.delete(alert)
  db_session.commit()
  return summary
