"""
People's pages (/~alice in the web app, docs/design/user-pages.md): who they are, and the projects they work on.
What they ran comes from /api/v1/batches?scope=mine&user=alice and /api/v1/activity: like those, everything here is
filtered to the projects the caller can read, counts included. Signed-in callers only. Read-only: nothing to audit.

People are named by their user name, else their account's public id, else the name `qa` claimed (QA_USER, $USER)
for runs sent by someone without an account (mine.identity_named).
"""
import datetime

from flask import jsonify, request, g
from sqlalchemy import func

from backend.flask_app import app
from backend.database import db_session
from backend import clock
from .auth import login_required
from ..models import User, Batch, CiCommit
from ..mine import user_named, strict_identity_of, Identity, batch_is_mine
from ..public_ids import find, parse_ref
from ..sign_in.profiles import avatar_url


DEFAULT_DAYS = 365
MAX_DAYS = 3650
# what we show of `users.profile` to others: what the sign-in methods say about their job (sign_in/profiles.py)
PROFILE_FIELDS = ('title', 'department', 'organization')
HIDDEN_STATUSES = ('pending', 'unverified')


def readable():
  """can('project.read') for the caller, memoized for the request"""
  from ..access import can
  cache = {}
  def can_read(project_id):
    if project_id not in cache:
      cache[project_id] = bool(project_id) and can('project.read', project_id)
    return cache[project_id]
  return can_read


def person(name: str):
  """(account or None, identity), or (None, None) when nobody is called like that"""
  name = (name or '').strip()
  if not name or len(name) > 200:
    return None, None
  user = user_named(name)
  if user is None and parse_ref(name) is not None and not name.isdigit():
    # /~<public id>: links that last when people are renamed. Integer ids would let anyone enumerate accounts.
    user = find(User, name)
  if user is not None and user.status in HIDDEN_STATUSES and not g.actor.acts_as_admin:
    # sign-ups waiting for an admin or for their email's confirmation: not people of this server yet
    user = None
  if user is not None and not visible(user):
    return None, None
  if user is not None:
    return user, strict_identity_of(user)
  return None, Identity(user_name=name)


def visible(user) -> bool:
  """
  With users.directory "shared" (servers whose users come from several organizations, backend/directory.py), only the
  people who share a project, namespace or group with the caller have a page for them: not even their name otherwise.
  """
  from ..settings import setting
  from .. import directory
  me = g.actor.user
  if setting('users.directory') != 'shared' or (me is not None and (me.id == user.id or directory.sees_everyone(me))):
    return True
  return user.id in directory.shared_with(me).user_ids


def claimed_projects(user_name: str, can_read) -> list:
  """The readable projects where someone without an account sent runs, with the name `qa` claimed"""
  rows = (db_session.query(CiCommit.project_id).join(Batch, Batch.ci_commit_id == CiCommit.id)
          .filter(Batch.user_id.is_(None), Batch.user_name == user_name).distinct().limit(1000).all())
  return [p for (p,) in rows if can_read(p)]


def links_for(user, is_me: bool) -> dict:
  """The pages about them the caller may open"""
  from .storage import others_projects
  actor = g.actor
  others = others_projects()
  return {
    # their storage usage: admins, and members of projects where they see others' usage (filtered there too)
    "storage": is_me or others is None or bool(others),
    # what they have waiting or running: the activity page filters to the projects the caller reads
    "activity": True,
    "admin": user is not None and bool(actor.acts_as_admin),
  }


NOBODY = "QA-Board knows nobody with this name."


@app.route('/api/v1/people/<name>', methods=['GET'])
@app.route('/api/v1/people/<name>/', methods=['GET'])
@login_required
def get_person(name):
  """
  Someone's card: {user_name, full_name, public_id, kind, status, profile: {title, department, organization},
  avatar_url, has_account, is_me, owner (service accounts' project), links: {storage, activity, admin}}.
  Never their email (admins see it in Admin → Users). 404 for names that are neither an account nor a name runs
  were sent as in a project the caller reads.
  """
  user, identity = person(name)
  if identity is None:
    return jsonify({"error": NOBODY}), 404
  can_read = readable()
  me = g.actor.user
  if user is None:
    if not claimed_projects(identity.user_name, can_read):
      return jsonify({"error": NOBODY}), 404
    return jsonify({
      "user_name": identity.user_name, "full_name": None, "public_id": None, "kind": 'human', "status": None,
      "profile": {}, "avatar_url": None, "has_account": False, "is_me": False, "owner": None,
      "links": links_for(None, False),
    })
  owner = None
  if user.kind == 'service':
    if user.owner_type == 'project':
      # a project's bots: only for those who read the project, it says the project exists
      if not can_read(user.owner_id):
        return jsonify({"error": NOBODY}), 404
      owner = {"type": 'project', "project": user.owner_id}
    else:
      owner = {"type": user.owner_type or 'instance'}
  is_me = me is not None and me.id == user.id
  profile = user.profile or {}
  return jsonify({
    "user_name": user.user_name,
    "full_name": user.full_name,
    "public_id": user.public_id,
    "kind": user.kind,
    "status": user.status,
    "profile": {k: profile[k] for k in PROFILE_FIELDS if isinstance(profile.get(k), str) and profile[k].strip()},
    "avatar_url": avatar_url(user),
    "has_account": True,
    "is_me": is_me,
    "owner": owner,
    "links": links_for(user, is_me),
  })


@app.route('/api/v1/people/<name>/projects', methods=['GET'])
@app.route('/api/v1/people/<name>/projects/', methods=['GET'])
@login_required
def get_person_projects(name):
  """
  GET /api/v1/people/<name>/projects?days=365: the projects they work on, among those the caller reads, the latest
  first: [{project, batches (theirs, outside the CI), ci_batches (theirs from the CI: service accounts'), commits
  (they wrote), last_activity}]. Commits they wrote count even when only the CI ran them: the web app folds projects
  without batches of theirs ("only from the CI").
  """
  user, identity = person(name)
  if identity is None:
    return jsonify({"error": NOBODY}), 404
  try:
    days = int(request.args.get('days') or DEFAULT_DAYS)
  except ValueError:
    return jsonify({"error": "`days` must be a number"}), 400
  days = max(1, min(days, MAX_DAYS))
  # naive UTC, like batches' dates
  since = clock.utcnow() - datetime.timedelta(days=days)
  can_read = readable()
  projects = {}
  def entry(project_id):
    return projects.setdefault(project_id, {"project": project_id, "batches": 0, "ci_batches": 0, "commits": 0, "last_activity": None})
  def seen(row, when):
    if when is not None and (row['last_activity'] is None or when > row['last_activity']):
      row['last_activity'] = when

  is_ci = func.coalesce(Batch.origin, 'ci') == 'ci'
  batches = (db_session.query(CiCommit.project_id, is_ci, func.count(Batch.id), func.max(Batch.latest_output_datetime))
             .join(CiCommit, Batch.ci_commit_id == CiCommit.id)
             .filter(batch_is_mine(identity), Batch.latest_output_datetime >= since)
             .group_by(CiCommit.project_id, is_ci))
  for project_id, ci, count, latest in batches:
    if not can_read(project_id):
      continue
    row = entry(project_id)
    row['ci_batches' if ci else 'batches'] += count
    seen(row, latest)

  if identity.emails:
    from .commit_lists import commit_is_listed
    commits = (db_session.query(CiCommit.project_id, func.count(CiCommit.id), func.max(CiCommit.authored_datetime))
               .filter(CiCommit.author_email.in_(sorted(identity.emails)), commit_is_listed())
               .filter(CiCommit.authored_datetime >= since.replace(tzinfo=datetime.timezone.utc))
               .group_by(CiCommit.project_id))
    for project_id, count, latest in commits:
      if not can_read(project_id):
        continue
      row = entry(project_id)
      row['commits'] += count
      # commits' dates have a timezone, batches' are naive UTC
      seen(row, latest.astimezone(datetime.timezone.utc).replace(tzinfo=None) if latest is not None else None)

  rows = sorted(projects.values(), key=lambda r: (r['last_activity'] or datetime.datetime.min, r['project']), reverse=True)
  for row in rows:
    row['last_activity'] = f"{row['last_activity'].isoformat()}Z" if row['last_activity'] else None
  return jsonify({"user_name": user.user_name if user is not None else identity.user_name, "days": days, "projects": rows})
