"""
Exports people get later, rather than in the answer to their request: a zip the server prepares (an archive), a
folder in the project's bucket, a folder on a team's machine. One record, one lifecycle, several destinations
(backend/export_destinations/: what each is, the only code that knows).

- The record: a row of `exports` (models/Export.py) with its `destination`, its `state` (queued, running, done,
  failed), the `request` it plans again, and `message`, `expires_at`, `job_id`. People see theirs in Storage usage →
  Exports, with the others, and delete them there (the delete_exports job).
- Creating one (start): the request is read and checked like any export (api/export_files.py read_request, the same
  plan, names and limits as the preview), then the row and, for destinations the server writes itself, a job of the
  `export` kind (jobs/export.py, in the worker's lane for exports). POST /api/v1/exports/<destination> (api/exports.py).
- Making it: whoever makes it, the server's job (run, write) or an agent (backend/export_agents.py), plans the
  request again as who asked (plan_again: their access is checked again; requester), writes the plan with the
  same pipeline (export_files.write_with_report: the same files, names, crops and report as every export), and
  ends the record (finish, or fail): its state, size and files, and tells who asked (notify: an email when emails
  are set up; always the row, which the dialog and Storage usage show).
- Stopping: deleting an export that's still made stops it (the job notices within TICK_EVERY, an agent when it next
  reports) and what it wrote is removed (its destination's `discard`), also when it ends meanwhile (finish checks).
  A cancelled job fails its export; a worker that stops (a deploy) queues it again; a worker that went silent and was
  replaced leaves it to the new one.
- Retention (expire, from the jobs worker's housekeeping): exports with `expires_at` (zips once ready, and every
  failed export) are deleted then, by a delete_exports job; exports whose job ended without them, and those that
  nobody will make (expire_stale: e.g. no agent takes them) are failed.

Who sees, downloads, deletes: who asked and admins, like other exports (exports.is_theirs).
"""
from __future__ import annotations

import datetime
import logging
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from backend import clock
from .export_destinations import DESTINATIONS, destination_class
from .settings import setting

if TYPE_CHECKING:
  from .export_problems import Problems
  from .models import Export

logger = logging.getLogger(__name__)


ACTIVE = ('queued', 'running')
STATES = ('queued', 'running', 'done', 'failed')
# where the server keeps archives, in its exports folder (else its uploads' folder)
ARCHIVES = '.archives'
# how often a running export saves its progress and checks if it should stop, in seconds
TICK_EVERY = 2.0
# the export made later's job (jobs/export.py) was cancelled, or ended without it
CANCELLED = "This export was stopped before it was ready: it was cancelled. Export again if you still need it."
GAVE_UP = "QA-Board stopped before the export was ready (the server restarted too often). Export again."


class ExportFailed(Exception):
  """The export can't be made, for people: the row's message. `status`: the HTTP status, where an endpoint says it"""
  def __init__(self, message: str, status: int = 400):
    super().__init__(message)
    self.status = status


class Stopped(Exception):
  """
  The export stops: its job was cancelled, its worker is stopping (`interrupted`: it runs again), it was deleted, or
  another worker took the job over (`taken_over`: this one went silent; the export is the other's now)
  """
  def __init__(self, interrupted=False, deleted=False, taken_over=False):
    super().__init__('interrupted' if interrupted else 'deleted' if deleted else 'taken over' if taken_over else 'cancelled')
    self.interrupted, self.deleted, self.taken_over = interrupted, deleted, taken_over


@dataclass
class Written:
  """What a destination wrote: export_files.write_files' results, and what the export weighs now"""
  exported: list
  problems: Problems
  bytes: Optional[int] = None
  files: Optional[int] = None
  details: dict = field(default_factory=dict)


def utcnow():
  return clock.utcnow()


# --- settings ---

def link_from() -> int:
  """Zips bigger than this many bytes are prepared, not downloaded at once (storage.export_link_from_mb)"""
  return max(0, int(setting('storage.export_link_from_mb') or 0)) * 1024 * 1024


def link_days() -> int:
  """How long prepared zips, and failed exports, are kept (storage.export_link_days)"""
  return max(1, int(setting('storage.export_link_days') or 7))


def archives_root() -> Optional[Path]:
  """Where archives are kept: <storage.exports_root>/.archives, else <QABOARD_UPLOAD_ROOT>/.archives, else nowhere"""
  root = setting('storage.exports_root')
  if root:
    return Path(root) / ARCHIVES
  from . import uploads
  upload_root = uploads.upload_root()
  return Path(upload_root) / ARCHIVES if upload_root else None


def delivery(size: int) -> str:
  """How the web app gets a zip of `size` bytes: "download" at once, or "archive": prepared (POST /exports/archive)"""
  if archives_root() is None:
    return 'download'
  threshold = link_from()
  return 'archive' if threshold == 0 or size > threshold else 'download'


def email_to(user_name: Optional[str]) -> Optional[str]:
  """Where we email about exports made later, if emails are set up"""
  from .notifications.mail import email_settings, recipient_for
  settings = email_settings()
  if not settings.enabled or not user_name:
    return None
  try:
    return recipient_for(user_name, settings=settings)
  except Exception:
    return None


def later_info(user_name: Optional[str]) -> dict:
  """
  What previews say of exports made later: `archive`, from what size zips are prepared, for how long they're kept,
  whether the server prepares any; `email`, whom we tell when it's ready (None: nobody, look in Storage usage)
  """
  return {"archive": {"from": link_from(), "days": link_days(), "available": archives_root() is not None}, "email": email_to(user_name)}


# --- creating ---

def start(req, body, destination, user) -> Export:
  """
  The row of an export made later, and its job if the server makes it: `req` was checked (read_request, the plan,
  the names, the limit). The caller audits and commits.
  """
  import os
  from .database import db_session
  from .models import Export
  from .jobs import queue
  key = os.urandom(8).hex()
  new = req.sides.get('new') or {}
  now = utcnow()
  # what read_request reads: plan_again plans it again. With its project, also when the request said it in its URL
  request_json = {**body, "project": req.project_id}
  export = Export(
    path=destination.path(key), destination=destination.kind, state='queued', request=request_json,
    project_id=req.project_id, hexsha=new.get('commit'), batch_label=new.get('batch'), created_by=user.user_name, owner=user.user_name,
    source='web', created_at=now, updated_at=now,
    data={"name": req.details.get('name'), "user_id": user.id, "key": req.key, "nb_files": None, "nb_done": 0,
          "exports": [{"at": now.isoformat() + 'Z', "by": user.user_name, "project": req.project_id, "commit": new.get('commit'),
                       "batch": new.get('batch'), "filter": new.get('filter'), "destination": destination.kind}],
          "exported_by": [user.user_name], **destination.row_data()},
  )
  db_session.add(export)
  db_session.flush()
  if destination.made_by == 'server':
    job = queue.create('export', {"export_id": export.id, "description": describe(export)}, user=user)
    export.job_id = job.id
  return export


def quoted(name: Optional[str]) -> str:
  return f"“{name}”" if name else ''


def describe(export: Export) -> str:
  name = (export.data or {}).get('name')
  what = destination_class(export.destination).what(export) if export.destination in DESTINATIONS else export.destination
  return f"Export {quoted(name) + ' ' if name else ''}of {export.project_id} as {what}, for {export.created_by}"


# --- making it ---

def requester(export: Export):
  """Who asked for the export, if they can still sign in, else None"""
  from .database import db_session
  from .models import User
  user_id = (export.data or {}).get('user_id')
  user = db_session.get(User, user_id) if user_id else None
  if user is None and export.created_by:
    user = User.query.filter(User.user_name == export.created_by).one_or_none()
  return user if user is not None and getattr(user, 'status', 'active') == 'active' else None


def no_requester(export: Export) -> str:
  return f"{export.created_by}'s account can't sign in anymore: the export isn't made."


@contextmanager
def as_requester(export: Export):
  """
  A request context as who asked for the export: their access is what read_request checks again. Raises
  ExportFailed if they can't sign in anymore. Within an app context (run): leaving the request's doesn't end the
  database session
  """
  from flask import g
  from backend.flask_app import app
  from .actor import Actor
  user = requester(export)
  if user is None:
    raise ExportFailed(no_requester(export))
  with app.test_request_context(f"/api/v1/exports/{export.public_id or export.id}", method='POST', query_string={"project": export.project_id or ''}):
    from .api.auth import get_current_user
    g.actor = Actor(user)
    g.user = get_current_user(to_jsonify=False)
    yield user


def error_of(response) -> str:
  """The message of a refusal (a Flask response, or (response, status))"""
  response = response[0] if isinstance(response, tuple) else response
  try:
    return (response.get_json() or {}).get('error') or "The export was refused."
  except Exception:
    return "The export was refused."


def plan_again(export: Export, record: bool = True):
  """
  (the request, its destination, the plan) of an export, planned again as who asks now (g.user: who asked for it),
  with every check of its preview: access, destination, size, names. Raises ExportFailed. `record`: saves how many
  files it has, and what they weigh (commits)
  """
  from .database import db_session
  from .api.export_files import ExportError, read_request, plan_request, check_names
  from qaboard.export_names import ExportNameError
  body = export.request or {}
  try:
    req, refused = read_request(body, export.destination)
    if refused:
      raise ExportFailed(error_of(refused), refused[1] if isinstance(refused, tuple) else 400)
    destination = destination_class(export.destination).of_request(req, body)
    if why := destination.refusal():
      raise ExportFailed(why[0])
    plan = plan_request(req)
    size, error = destination.size(plan)
    if error:
      raise ExportFailed(error)
    check_names(plan)
  except ExportError as e:
    raise ExportFailed(str(e), e.status) from e
  except ExportNameError as e:
    raise ExportFailed(str(e)) from e
  if record:
    export.data = {**(export.data or {}), "nb_files": len(plan['files']), "nb_done": 0, "planned_bytes": size}
    db_session.commit()
  return req, destination, plan


class Ticker:
  """Called often while an export is written: saves its progress, and raises Stopped when it should stop"""
  def __init__(self, export: Export, report):
    import time
    self.export, self.report, self.monotonic = export, report, time.monotonic
    self.at = self.monotonic()
    self.nb_done = 0

  def __call__(self, nb_done: Optional[int] = None):
    """`nb_done`: the files written so far, if it changed"""
    if nb_done is not None:
      self.nb_done = nb_done
    if self.monotonic() - self.at >= TICK_EVERY:
      self.check()

  def check(self):
    from .database import db_session
    from .models import Export
    self.at = self.monotonic()
    self.export.data = {**(self.export.data or {}), "nb_done": self.nb_done}
    # also ends the transaction: writing can take longer than the database lets transactions idle
    db_session.commit()
    deleted_at = db_session.query(Export.deleted_at).filter(Export.id == self.export.id).scalar()
    db_session.commit()
    if deleted_at is not None:
      raise Stopped(deleted=True)
    if self.report.should_stop():
      if getattr(self.report, 'taken_over', False):
        raise Stopped(taken_over=True)
      # the worker is stopping (a deploy): it runs again later. Else it was cancelled
      raise Stopped(interrupted=bool(getattr(self.report, 'interrupted', False)) and not getattr(self.report, 'cancelled', False))


def run(export_id: int, report) -> Optional[str]:
  """
  Makes an export (the `export` job, jobs/export.py): plans its request again as who asked, writes it with its
  destination, saves the result and tells them. Returns its state ("deleted" if it was). Raises what isn't the
  export's fault, after failing it: the job is failed too.
  """
  from flask import has_app_context
  from backend.flask_app import app
  # the request context of as_requester ends the database session with its app context, if it pushed one
  with nullcontext() if has_app_context() else app.app_context():
    return _run(export_id, report)


def _run(export_id: int, report) -> Optional[str]:
  from .database import db_session
  from .models import Export
  export = db_session.get(Export, export_id)
  if export is None:
    report.log("Nothing to do: the export doesn't exist anymore")
    return None
  cls = destination_class(export.destination)
  if export.deleted_at is not None:
    report.log("Nothing to do: the export was deleted")
    if export.state in ACTIVE:
      # what an earlier attempt wrote
      discard(export)
    return 'deleted'
  if export.state not in ACTIVE:
    report.log(f"Nothing to do: the export is {export.state} already")
    return export.state
  export.state, export.message = 'running', None
  db_session.commit()
  session = db_session()
  expire_on_commit = session.expire_on_commit
  # the plan's runs are read once: commits (each tick) don't make us read them again
  session.expire_on_commit = False
  try:
    with as_requester(export):
      return write(export, cls, report)
  except Stopped as stopped:
    db_session.rollback()
    if stopped.taken_over:
      report.log("Another worker makes the export now: this one leaves it")
      return 'running'
    if stopped.interrupted:
      export.state = 'queued'
      db_session.commit()
      return 'queued'
    if stopped.deleted:
      report.log("The export was deleted meanwhile: what it wrote is removed")
      discard(export)
      return 'deleted'
    return fail(export, CANCELLED)
  except ExportFailed as e:
    db_session.rollback()
    return fail(export, str(e))
  except Exception as e:
    db_session.rollback()
    from qaboard.export_names import ExportNameError
    from .api.export_files import ExportError
    from .storage import UnsafePathError
    if isinstance(e, (ExportError, ExportNameError, UnsafePathError)):
      return fail(export, str(e))
    if isinstance(e, OSError):
      # e.g. the server's disk is full
      logger.warning("Could not write the export %s: %s", export_id, e)
      return fail(export, f"QA-Board could not write the export ({e.strerror or e}): try again later, or tell your QA-Board admins.")
    fail(export, "Something went wrong while making the export: try again, or tell your QA-Board admins.")
    raise
  finally:
    session.expire_on_commit = expire_on_commit


def write(export: Export, cls, report) -> str:
  """Plans the request again, the destination writes it (in a request context as who asked), then finish"""
  req, destination, plan = plan_again(export)
  report.set(files_planned=len(plan['files']))
  ticker = Ticker(export, report)
  written = destination.write(export, req, plan, ticker)
  # cancelled, taken over, deleted while it ended: it isn't done
  ticker.check()
  report.set(files=written.files or 0, bytes=written.bytes or 0)
  first = (written.problems.describe('the export') or [{}])[0]
  return finish(export, nb_planned=len(plan['files']), nb_exported=len(written.exported),
                nb_failed=written.problems.count + written.problems.not_attempted, files=written.files, bytes=written.bytes,
                details=written.details, why_none=f"{first.get('message', '')} {first.get('hint', '')}".strip())


def finish(export: Export, *, nb_planned: Optional[int], nb_exported: int, nb_failed: int, files: Optional[int], bytes: Optional[int] = None,
           details: Optional[dict] = None, message: Optional[str] = None, why_none: str = '') -> str:
  """
  The export is written, by the server or an agent: done, unless none of its files could be (failed), or it was
  deleted or ended meanwhile (its files are removed). Saves its state, size, files, and when it expires, and tells
  who asked. Commits. Returns its state
  """
  from .database import db_session
  from .models import Export
  # locked: deleting it, retention, a cancel change it too. (What the caller changed first, e.g. an agent's counts)
  db_session.flush()
  export = Export.query.filter(Export.id == export.id).populate_existing().with_for_update().one()
  cls = destination_class(export.destination)
  if export.deleted_at is not None or export.state != 'running':
    db_session.commit()
    discard(export)
    return 'deleted' if export.deleted_at is not None else export.state
  if nb_planned and not nb_exported:
    db_session.commit()
    return fail(export, f"None of the {nb_planned} files could be exported. {why_none}".strip())
  now = utcnow()
  export.state = 'done'
  export.bytes, export.files, export.measured_at, export.updated_at = bytes, files, now, now
  export.expires_at = now + datetime.timedelta(days=link_days()) if cls.expires else None
  export.message = message or (f"{nb_failed} of the {nb_planned} files aren't there: 0.export-errors.txt in the export says why."
                               if nb_failed and nb_planned else None)
  export.data = {**(export.data or {}), "nb_done": nb_exported, "nb_failed": nb_failed, **(details or {})}
  db_session.commit()
  notify(export)
  return 'done'


def discard(export: Export) -> None:
  """Its destination removes what it wrote. Never raises: what people asked (a delete, a cancel) happened"""
  try:
    destination_class(export.destination).discard(export)
  except Exception as e:
    logger.warning("Could not remove what the export %s wrote: %s", export.id, e)


def fail(export: Export, message: str) -> str:
  """
  The export failed, for people: why. What it wrote is removed by its destination. Failed exports leave the list
  after the retention of prepared zips. Tells who asked. Commits
  """
  from .database import db_session
  from .models import Export
  row = db_session.get(Export, export.id)
  if row is None:
    return 'failed'
  export = row
  discard(export)
  if export.deleted_at is not None:
    # who deleted it stopped it: nothing to tell
    return 'deleted'
  now = utcnow()
  export.state, export.message, export.updated_at = 'failed', message[:2000], now
  export.expires_at = now + datetime.timedelta(days=link_days())
  db_session.commit()
  notify(export)
  return 'failed'


# --- telling people ---

def page_url(export: Export, problem: Optional[str] = None) -> str:
  """Where people find it in the web app: Storage usage → Exports, which shows this export first"""
  from .quotas import public_url
  return f"{public_url()}/storage/exports?export={export.public_id or export.id}{f'&problem={problem}' if problem else ''}"


def notify(export: Export) -> bool:
  """Emails who asked that their export is ready, or failed, once, when emails are set up. Never raises"""
  from .database import db_session
  data = export.data or {}
  if data.get('emailed') or export.state not in ('done', 'failed') or export.deleted_at is not None:
    return False
  to = email_to(export.created_by)
  if not to:
    return False
  try:
    from .notifications.mail import send_email
    from .notifications.exports import render_export_email
    subject, html, text = render_export_email(export, serialize(export), page_url(export))
    send_email(to, subject, html, text, headers={'X-QABoard-Project': export.project_id})
  except Exception as e:
    logger.warning("Could not email %s about their export %s: %s", export.created_by, export.id, e)
    return False
  export.data = {**(export.data or {}), "emailed": utcnow().isoformat() + 'Z'}
  db_session.commit()
  return True


def serialize(export: Export) -> dict:
  """What the record says of an export, besides what every export says (merged into exports.serialize)"""
  data = export.data or {}
  answer = {
    "destination": export.destination or 'folder',
    "state": export.state or 'done',
    "message": export.message,
    "expires_at": f"{export.expires_at.isoformat()}Z" if export.expires_at else None,
    "progress": {"files": data.get('nb_files'), "done": data.get('nb_done'), "failed": data.get('nb_failed')},
  }
  try:
    cls = destination_class(export.destination)
  except KeyError:
    # a destination this server doesn't know anymore
    return answer
  answer.update({"destination_label": cls.label, **cls.details(export)})
  if answer["state"] == 'done' and export.deleted_at is None:
    answer.update(cls.links(export))
  return answer


# --- retention ---

def expire_stale(now: Optional[datetime.datetime] = None) -> int:
  """Each destination fails its exports that nobody will make (e.g. no agent takes them). Returns how many. Commits"""
  now = now or utcnow()
  return sum(destination_class(kind).expire_stale(now) for kind in DESTINATIONS)


def expire(now=None) -> dict:
  """
  From the jobs worker's housekeeping: fails the exports whose job ended without them, and those nobody will make,
  and queues the deletion of the expired ones (a delete_exports job, like people's, by "retention"). Commits
  """
  from .database import db_session
  from .models import Export
  from .models import Job
  from .jobs import queue
  from .audit import system_audit
  now = now or utcnow()
  stuck = (Export.query.join(Job, Job.id == Export.job_id).add_columns(Job.status)
           .filter(Export.state.in_(ACTIVE), Export.deleted_at.is_(None), Job.status.in_(queue.FINISHED)).all())
  for export, job_status in stuck:
    fail(export, CANCELLED if job_status == 'cancelled' else GAVE_UP)
  failed = len(stuck) + expire_stale(now)
  expired = (Export.query.filter(Export.expires_at < now, Export.deleted_at.is_(None)).order_by(Export.id).limit(1000).all())
  busy = Job.query.filter(Job.kind == 'delete_exports', Job.status.in_(queue.ACTIVE), Job.created_by_label == 'retention').first()
  if not expired or busy is not None:
    db_session.commit()
    return {"failed": failed, "expired": 0}
  job = queue.create('delete_exports', {
    "export_ids": [e.id for e in expired], "requested_by": 'retention',
    "description": f"{len(expired)} expired export{'s' if len(expired) > 1 else ''}",
  }, label='retention')
  system_audit('storage.delete_exports', label='retention', target_type='job', target_id=job.id, target_label=job.params['description'],
               meta={"paths": [e.path for e in expired][:50], "bytes": sum(e.bytes or 0 for e in expired), "expired": True})
  db_session.commit()
  return {"failed": failed, "expired": len(expired)}
