"""
Who can do what on a project (docs/design/user-management.md, Appendix D). `authorize` is the only check:
the endpoints call it through `require_project_access`, `is_authorized_user` and `ingest_access` (api/auth.py).

A user's role on a project is the highest of:
- their grants and their groups' grants, on all projects or on the project or a prefix of it (a/b covers a/b/c);
- what the project's visibility gives: public projects give viewer to anyone, public and internal ones give
  signed-in users `projects.signed_in_role`, private ones nothing;
- QABOARD_LOGIN_RESTRICTED_YAML's rules, while it's there: its projects are private, the users it matches developers;
- owner for instance admins.
Tokens never have more than their user, their scopes and their projects allow.
"""
import datetime
from backend import clock
from dataclasses import dataclass, field
from functools import cache, cached_property
from typing import TYPE_CHECKING, Collection, Dict, Iterable, List, Optional, Tuple

from flask import g, has_request_context, jsonify

from .policy import ROLES, VISIBILITIES, RESTRICTIVENESS, required_role, required_scope, highest, allows, prefixes, all_prefixes, applies_to, is_valid_project_id

if TYPE_CHECKING:
  from ..models import User
  from .refresh import Refreshed


@dataclass
class Decision:
  allowed: bool
  permission: str
  project_id: Optional[str]
  role: Optional[str] = None
  # how the user got their role: admin, grant, group, signed_in, visibility, yaml
  via: Optional[str] = None
  # why not: sign_in_required, missing_role, missing_scope, token_project, invalid_project
  reason: Optional[str] = None
  required: Optional[str] = None
  # refusals: what reading the user's groups again found (access/refresh.py), once `groups_checked`
  groups: Optional["Refreshed"] = None
  groups_checked: bool = False


@dataclass
class Context:
  """What we need to know about a user to decide, loaded once per request"""
  user: Optional["User"]
  is_admin: bool = False
  # (resource_type, resource_id, role, via)
  grants: list = field(default_factory=list)

  @cached_property
  def group_ids(self) -> List[int]:
    """Read when asked for: deciding only needs the grants"""
    if self.user is None:
      return []
    from ..models import GroupMember
    return [m.group_id for m in GroupMember.query.filter(GroupMember.user_id == self.user.id).all()]


def _request_cache() -> dict:
  if not has_request_context():
    return {}
  # asked for each project of a list: `g` finds the request's object each time we use it
  request_globals = g._get_current_object()
  try:
    return request_globals._access
  except AttributeError:
    request_globals._access = {}
    return request_globals._access


def now():
  return clock.utcnow()


# Nearly every request makes those two queries. SQLAlchemy takes longer to build a query than PostgreSQL to answer those:
# we build them once, and read columns, not objects.
@cache
def _grants_query():
  from ..models import GroupMember, RoleGrant
  from sqlalchemy import and_, bindparam, or_, select
  user_id = bindparam('user_id')
  group_ids = select(GroupMember.group_id).where(GroupMember.user_id == user_id)
  return (select(RoleGrant.resource_type, RoleGrant.resource_id, RoleGrant.role, RoleGrant.subject_type)
          .where(or_(
            and_(RoleGrant.subject_type == 'user', RoleGrant.subject_id == user_id),
            and_(RoleGrant.subject_type == 'group', RoleGrant.subject_id.in_(group_ids)),
          ))
          .where(or_(RoleGrant.expires_at.is_(None), RoleGrant.expires_at > bindparam('now'))))


@cache
def _visibility_query():
  from ..models import ProjectVisibility
  from sqlalchemy import select
  return select(ProjectVisibility.path, ProjectVisibility.visibility)


def context_of(user) -> Context:
  cache = _request_cache()
  key = ('context', getattr(user, 'id', None))
  if key in cache:
    return cache[key]
  if user is None:
    context = Context(user=None)
  else:
    from ..admins import is_admin
    from ..database import db_session
    rows = db_session.execute(_grants_query(), {'user_id': user.id, 'now': now()})
    grants = [(resource_type, resource_id, role, 'grant' if subject_type == 'user' else 'group') for resource_type, resource_id, role, subject_type in rows]
    context = Context(user=user, is_admin=is_admin(user), grants=grants)
  cache[key] = context
  return context


def visibility_rules() -> dict:
  """{path: visibility}: a small table, read once per request"""
  cache = _request_cache()
  if 'visibility' not in cache:
    from ..database import db_session
    cache['visibility'] = {path: visibility for path, visibility in db_session.execute(_visibility_query())}
  return cache['visibility']


def yaml_key(project_id: Optional[str]) -> Optional[str]:
  """The key of QABOARD_LOGIN_RESTRICTED_YAML's projects that restricts the project, if it has rules"""
  from ..api.auth import is_login_restricted, restricted_project_key, restrictions
  if not is_login_restricted or not project_id:
    return None
  key = restricted_project_key(project_id)
  return key if key is not None and restrictions('projects').get(key) else None


def effective_visibility(project_id: Optional[str]) -> dict:
  """{effective, own, inherited_from, default, parent}: the most restrictive of the rules on the project and its prefixes"""
  from ..settings import setting
  rules = visibility_rules()
  default = setting('projects.default_visibility')
  own = rules.get((project_id or '').strip('/'))
  found = [(path, rules[path]) for path in prefixes(project_id) if path in rules]
  if found:
    path, visibility = max(found, key=lambda item: RESTRICTIVENESS[item[1]])
    inherited_from = None if path == (project_id or '').strip('/') else path
  else:
    visibility, inherited_from = default, None
  # what removing the project's own rule would give ("Inherit" in the Access page)
  above = [v for path, v in found if path != (project_id or '').strip('/')]
  parent = max(above, key=lambda v: RESTRICTIVENESS[v]) if above else default
  if yaml_key(project_id) is not None:
    visibility, inherited_from, parent = 'private', 'QABOARD_LOGIN_RESTRICTED_YAML', 'private'
  return {"effective": visibility, "own": own, "inherited_from": inherited_from, "default": default, "parent": parent}


def role_of(user, project_id: Optional[str]):
  """(role, via) of a user (None: anonymous) on a project"""
  if project_id is not None and not is_valid_project_id(project_id):
    return None, None
  if not project_id or not has_request_context():
    return _role_of(user, project_id)
  unnamed = _role_without_rules(user)
  if unnamed is not None:
    named, role = unnamed
    if named.isdisjoint(prefixes(project_id)):
      return role
  return _role_of(user, project_id)


def _role_without_rules(user):
  """
  (the paths that grants or visibilities name, the user's (role, via) on projects they don't cover), or None if projects
  that no rule names can still have different roles.
  Lists of projects, and files in a folder many projects share, ask for hundreds of projects. Users have the same role on
  all those that no rule names: what they have without any project. We decide it once per request.
  """
  cache = _request_cache()
  key = ('rules', getattr(user, 'id', None))
  if key not in cache:
    from ..api.auth import is_login_restricted
    if is_login_restricted or hides_projects():
      # QABOARD_LOGIN_RESTRICTED_YAML matches the start of ids, and hidden projects depend on whether they exist
      cache[key] = None
    else:
      named = {(resource_id or '').strip('/') for resource_type, resource_id, _, _ in context_of(user).grants if resource_type == 'project'}
      cache[key] = (named | set(visibility_rules()), _role_of(user, None))
  return cache[key]


def _role_of(user, project_id: Optional[str]):
  from ..settings import setting
  context = context_of(user)
  if context.is_admin:
    return 'owner', 'admin'
  role, via = None, None
  def consider(candidate, how):
    nonlocal role, via
    if candidate is not None and highest(role, candidate) == candidate and candidate != role:
      role, via = candidate, how
  for resource_type, resource_id, grant_role, how in context.grants:
    if resource_type == 'instance' or (resource_type == 'project' and applies_to(resource_id, project_id)):
      consider(grant_role, how)
  visibility = effective_visibility(project_id)['effective']
  # projects.hide_from_outsiders: projects that don't exist are private, like those outsiders can't tell them from
  if visibility in ('public', 'internal') and project_id and hides_projects() and not project_exists(project_id):
    visibility = 'private'
  if visibility == 'public':
    consider('viewer', 'visibility')
  if visibility in ('public', 'internal') and user is not None:
    consider(setting('projects.signed_in_role'), 'signed_in')
  key = yaml_key(project_id)
  if key is not None and user is not None:
    from ..api.auth import restrictions, matches_rules, get_current_user
    user_info = get_current_user(to_jsonify=False) if _is_current(user) else {"user_name": user.user_name, "email": user.email}
    if matches_rules(user_info, restrictions('projects')[key]):
      consider('developer', 'yaml')
  return role, via


def _is_current(user) -> bool:
  actor = g.get('actor') if has_request_context() else None
  return actor is not None and actor.user is not None and actor.user.id == user.id


def authorize(actor, permission: str, project_id: Optional[str]) -> Decision:
  required = required_role(permission)
  decision = Decision(allowed=False, permission=permission, project_id=project_id, required=required)
  user = actor.user if actor is not None else None
  # None: what the instance allows, e.g. to list projects
  if project_id is not None and not is_valid_project_id(project_id):
    decision.reason = 'invalid_project'
    return decision
  if actor is not None and actor.token is not None:
    if not actor.has_scope(required_scope(permission)):
      decision.reason, decision.required = 'missing_scope', required_scope(permission)
      return decision
    if not actor.allows_project(project_id):
      decision.reason = 'token_project'
      return decision
  decision.role, decision.via = role_of(user, project_id)
  if allows(decision.role, permission):
    decision.allowed = True
  else:
    decision.reason = 'sign_in_required' if user is None else 'missing_role'
  return decision


def to_decide(actor, permission: str, project_ids: Collection[str]) -> Collection[str]:
  """
  Those of the projects for which to ask `authorize`: it allows it on the others. For the files of a storage that hundreds
  of projects share, and lists of projects: users have the same role on all those that no rule names (_role_without_rules),
  so one decision is enough for them.
  """
  if not has_request_context():
    return project_ids
  user = actor.user if actor is not None else None
  if actor is not None and actor.token is not None:
    from ..service_accounts import project_of
    if not actor.has_scope(required_scope(permission)) or actor.token.projects or project_of(user) is not None:
      return project_ids
  unnamed = _role_without_rules(user)
  if unnamed is None:
    return project_ids
  named, (role, _) = unnamed
  paths = all_prefixes(frozenset(project_ids))
  if paths is None or not allows(role, permission):
    return project_ids
  if named.isdisjoint(paths):
    return ()
  return [project_id for project_id in project_ids if not named.isdisjoint(prefixes(project_id))]


def current_actor():
  return g.get('actor') if has_request_context() else None


def can(permission: str, project_id: Optional[str], actor=None) -> bool:
  return authorize(actor if actor is not None else current_actor(), permission, project_id).allowed


def owners(project_id: str, limit=10) -> list:
  """Who to ask: the users and groups with the owner role on the project or a prefix of it"""
  from ..models import RoleGrant
  from sqlalchemy import or_
  rows = (RoleGrant.query
          .filter(RoleGrant.resource_type == 'project', RoleGrant.role == 'owner', RoleGrant.resource_id.in_(prefixes(project_id)))
          .filter(or_(RoleGrant.expires_at.is_(None), RoleGrant.expires_at > now()))
          .order_by(RoleGrant.id).limit(limit).all())
  subjects = subjects_of((r.subject_type, r.subject_id) for r in rows)
  return [subjects[r.subject_type, r.subject_id] for r in rows]


def subject_of(subject_type: str, subject_id: int) -> dict:
  return subjects_of([(subject_type, subject_id)])[subject_type, subject_id]


def subjects_of(subjects: Iterable[Tuple[str, int]]) -> Dict[Tuple[str, int], dict]:
  """{(type, id): who it is} of many users and groups, in a query for each: Access pages list hundreds of members"""
  from ..models import User, Group
  from ..sign_in.profiles import avatar_url
  asked = set(subjects)
  user_ids = sorted({id for type, id in asked if type == 'user'})
  group_ids = sorted({id for type, id in asked if type != 'user'})
  # only what we show: not `data`, everything the directory knows about each
  users = {u.id: u for u in User.query.with_entities(User.id, User.public_id, User.user_name, User.full_name, User.kind, User.profile)
           .filter(User.id.in_(user_ids))} if user_ids else {}
  groups = {group.id: group for group in Group.query.with_entities(Group.id, Group.public_id, Group.name).filter(Group.id.in_(group_ids))} if group_ids else {}
  found = {}
  for subject_type, subject_id in asked:
    if subject_type == 'user':
      user = users.get(subject_id)
      found[subject_type, subject_id] = {
        "type": "user", "id": subject_id, "public_id": user.public_id if user else None,
        "name": user.user_name if user else "a deleted user", "full_name": (user.full_name if user else None),
        "kind": user.kind if user else None, "avatar_url": avatar_url(user)}
    else:
      group = groups.get(subject_id)
      found[subject_type, subject_id] = {"type": "group", "id": subject_id, "public_id": group.public_id if group else None,
                                         "name": group.name if group else "a deleted group"}
  return found


VERBS = {
  'project.read': "see", 'runs.ingest': "send results to", 'runs.act': "change the runs of",
  'milestones.write': "save milestones in", 'collections.write': "save collections in", 'project.access': "manage who can access",
}


def project_exists(project_id: str) -> bool:
  """The project, or projects under it (e.g. a/b for a): from all the projects' ids, read once per request"""
  from ..models import Project
  path = (project_id or '').strip('/')
  cache = _request_cache()
  if 'project_paths' not in cache:
    paths = set()
    for (id,) in Project.query.with_entities(Project.id).all():
      paths.update(prefixes(id))
    cache['project_paths'] = paths
  if path in cache['project_paths']:
    return True
  # created since we read them (the first results of a project): asked again, misses aren't kept
  from ..search import escape_like
  found = Project.query.filter((Project.id == path) | Project.id.like(f"{escape_like(path)}/%", escape='\\')).first() is not None
  if found:
    cache['project_paths'].add(path)
  return found


def hides_projects() -> bool:
  from ..settings import setting
  return bool(setting('projects.hide_from_outsiders'))


def no_such_project(project_id: str):
  """
  The answer for a project that doesn't exist. With projects.hide_from_outsiders, the refusal its caller would get if
  it existed and were private: who can't see a project can't tell it from one that doesn't exist.
  """
  from ..actor import error
  if not hides_projects():
    return error(404, 'not_found', f"There is no project {project_id}.")
  actor = current_actor()
  user = actor.user if actor is not None else None
  return denied(Decision(allowed=False, permission='project.read', project_id=project_id, required=required_role('project.read'),
                         reason='missing_role' if user is not None else 'sign_in_required'))


def invalid_project(project_id):
  """None, or the 400 for a project id we refuse (policy.is_valid_project_id), where `qa` sends results: it creates projects"""
  if is_valid_project_id(project_id, new=True):
    return None
  return denied(Decision(allowed=False, permission='runs.ingest', project_id=None, reason='invalid_project'))


def regained(actor, decision: Decision) -> Optional[Decision]:
  """
  A refused user may have joined a group since we last read theirs: we read them again (access/refresh.py, at most
  every few minutes) and decide again. Returns the new decision if it allows, else None; `decision.groups` says
  what we read, for the refusal's message.
  """
  if decision.allowed or decision.reason != 'missing_role':
    return None
  from .refresh import after_refusal
  refreshed = after_refusal(actor)
  decision.groups, decision.groups_checked = refreshed, True
  if refreshed is None or not refreshed.refreshed or not refreshed.changed:
    return None
  again = authorize(actor, decision.permission, decision.project_id)
  return again if again.allowed else None


def retry_request():
  """The same request again, now that it's allowed: 307 keeps the method and the body, browsers and `qa` follow it"""
  from flask import request, redirect
  from werkzeug.urls import iri_to_uri
  query = request.query_string.decode()
  return redirect(iri_to_uri(request.script_root + request.path + (f"?{query}" if query else '')), code=307)


def groups_hint(refreshed) -> str:
  """What we know of the refused user's groups, for refusals"""
  if refreshed is None:
    return ""
  sources = " and ".join(refreshed.sources) or "your sign-in"
  groups = f"you're in {', '.join(refreshed.groups)}" if refreshed.groups else "you're in no QA-Board group"
  if refreshed.refreshed:
    said = f" We read your groups from {sources} again just now: {groups}."
  elif refreshed.refreshed_at is not None:
    minutes = max(1, round((now() - refreshed.refreshed_at).total_seconds() / 60))
    said = f" We read your groups from {sources} {minutes} minute{'s' if minutes > 1 else ''} ago: {groups}."
  else:
    said = f" We couldn't read your groups from {sources}."
  if refreshed.errors:
    said += f" ({'; '.join(refreshed.errors)}.)"
  return said


def denied(decision: Decision):
  """
  The response of a refused decision: 401 to sign in, 403 with whom to ask. Refused users have their groups read
  again first: if they now have access, the same request again (307).
  """
  from ..actor import error
  project = decision.project_id or 'this project'
  if decision.reason == 'missing_role' and not decision.groups_checked and has_request_context():
    if regained(current_actor(), decision) is not None:
      return retry_request()
  if decision.reason == 'invalid_project':
    return error(400, 'invalid_project', "This isn't a valid project: send it like group/repo, without . or .. or empty parts.")
  if decision.reason == 'missing_scope':
    return jsonify({"error": f"This token can't do this: it needs the \"{decision.required}\" scope.", "reason": "missing_scope", "required": decision.required}), 403
  if decision.reason == 'token_project':
    return jsonify({"error": f"This token can't access {project}.", "reason": "token_project"}), 403
  # projects.hide_from_outsiders: who can't see the project doesn't learn whether it exists, nor who owns it (access
  # requests still reach them). `may_not_exist` tells the web app to say so, for projects that exist or not alike.
  hidden = {"may_not_exist": True} if decision.project_id and decision.role is None and hides_projects() else {}
  if decision.reason == 'sign_in_required':
    return error(401, 'sign_in_required', f"Sign in to {VERBS.get(decision.permission, 'access')} {project}.", **hidden)
  verb = VERBS.get(decision.permission, 'access')
  if hidden:
    message = f"You don't have access to {project}, or it doesn't exist."
  elif decision.role is None:
    message = f"You don't have access to {project}."
  else:
    message = f"You need the {decision.required} role to {verb} {project}: you're a {decision.role}."
  refreshed = decision.groups
  body = {
    "error": message + groups_hint(refreshed), "reason": "missing_role", "required": decision.required, "role": decision.role,
    "project": decision.project_id, "owners": owners(decision.project_id) if decision.project_id and not hidden else [],
    "can_request": bool(decision.project_id), **hidden,
    **({"groups": refreshed.as_json()} if refreshed is not None else {}),
  }
  return jsonify(body), 403
