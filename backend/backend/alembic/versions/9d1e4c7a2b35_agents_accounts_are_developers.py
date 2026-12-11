"""Agents' service accounts become developers where their tokens run batches: agents now need `runs.ingest` there
(backend/agents.py AGENT_PERMISSION), they send results as the people who start batches. The docs used to make them
viewers.

For each service account with an agent token that isn't revoked, on what its agent tokens cover:
- a token without projects covers all the account reaches: its viewer grants become developer grants;
- a token's projects (`group/repo`, `group/*`): the account's viewer grants on them, or under them, become developer
  grants; where the account was a viewer through a wider grant (on `group`, or the instance), it gets a developer grant
  on the token's project alone, that expires with the wider one. Patterns with other wildcards (`group/re*`) are left:
  their owners give the role.
Nothing is lowered, and roles from groups or the projects' visibility aren't changed: owners give those accounts the
role. Downgrading changes nothing: we can't tell these grants from those owners give.

Revision ID: 9d1e4c7a2b35
Revises: e7b9d1f3a5c8
Create Date: 2026-12-11 10:00:00.000000

"""
import datetime
import logging

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '9d1e4c7a2b35'
down_revision = 'e7b9d1f3a5c8'
branch_labels = None
depends_on = None

logger = logging.getLogger('alembic.runtime.migration')


def applies_to(resource_id: str, project_id: str) -> bool:
  """As access/policy.py: whether a grant on `resource_id` applies to `project_id`, by path segments"""
  resource_id, project_id = (resource_id or '').strip('/'), (project_id or '').strip('/')
  return bool(resource_id) and (project_id == resource_id or project_id.startswith(resource_id + '/'))


def covered(patterns):
  """What a token's projects cover, as grants' resource ids: None for everything; `group/*` is `group`"""
  if not patterns or any((pattern or '').strip() == '*' for pattern in patterns):
    return None
  found = []
  for pattern in patterns:
    pattern = (pattern or '').strip().rstrip('/')
    while pattern.endswith('/*'):
      pattern = pattern[:-2]
    if pattern and not any(c in pattern for c in '*?['):
      found.append(pattern)
    elif pattern:
      logger.warning("agent token pattern %r: not changed, its project's owners give its account the developer role", pattern)
  return found


def upgrade():
  conn = op.get_bind()
  rows = conn.execute(sa.text(
    "SELECT user_id, projects FROM tokens"
    " WHERE kind = 'service' AND scopes @> CAST('[\"agent\"]' AS jsonb) AND revoked IS NOT TRUE"
  )).all()
  everything, resources = set(), {}
  for user_id, projects in rows:
    found = covered(projects)
    if found is None:
      everything.add(user_id)
    else:
      resources.setdefault(user_id, set()).update(found)
  now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
  for user_id in everything | set(resources):
    grants = conn.execute(sa.text(
      "SELECT id, resource_type, resource_id, role, expires_at FROM role_grants WHERE subject_type = 'user' AND subject_id = :user_id"
    ), {"user_id": user_id}).all()
    if user_id in everything:
      upgraded = [g.id for g in grants if g.role == 'viewer']
      added = []
    else:
      wanted = resources[user_id]
      upgraded = [g.id for g in grants if g.role == 'viewer' and g.resource_type == 'project'
                  and any(applies_to(p, g.resource_id) for p in wanted)]
      added = []
      for project_id in sorted(wanted):
        reaching = [g for g in grants if g.resource_type == 'instance' or (g.resource_type == 'project' and applies_to(g.resource_id, project_id))]
        if not reaching or any(g.role != 'viewer' for g in reaching) or any(g.resource_type == 'project' and g.resource_id == project_id for g in reaching):
          continue
        expires = [g.expires_at for g in reaching]
        added.append((project_id, None if None in expires else max(expires)))
    if upgraded:
      conn.execute(sa.text("UPDATE role_grants SET role = 'developer' WHERE id = ANY(:ids) AND role = 'viewer'"), {"ids": upgraded})
    for project_id, expires_at in added:
      conn.execute(sa.text(
        "INSERT INTO role_grants (subject_type, subject_id, resource_type, resource_id, role, source, granted_at, expires_at)"
        " VALUES ('user', :user_id, 'project', :project_id, 'developer', 'manual', :now, :expires_at)"
        " ON CONFLICT ON CONSTRAINT uq_role_grants_subject_resource DO NOTHING"
      ), {"user_id": user_id, "project_id": project_id, "now": now, "expires_at": expires_at})
    if upgraded or added:
      logger.info("agent account %s: developer on %d grants it had, %d new", user_id, len(upgraded), len(added))


def downgrade():
  pass
