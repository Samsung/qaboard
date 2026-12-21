"""
Whom users find in the member pickers (GET /api/v1/directory), with users.directory "shared": on servers whose users
come from several organizations, people don't browse each other's names, emails and pictures.

They share something with the people and groups that:
- have a grant on one of the projects they have a grant on, on a project above it (its namespace...) or under it;
- are in one of their groups, or are those groups.
Admins, and users with a grant on all projects, find everyone. Anyone else is found by their exact user name or verified
email (a group by its exact name): to add a colleague, one must already know who they are.
"""
from dataclasses import dataclass, field
from typing import Set


@dataclass
class Shared:
  user_ids: Set[int] = field(default_factory=set)
  group_ids: Set[int] = field(default_factory=set)


def sees_everyone(user) -> bool:
  from .access import context_of
  context = context_of(user)
  return context.is_admin or any(resource_type == 'instance' for resource_type, *_ in context.grants)


def shared_with(user) -> Shared:
  from sqlalchemy import or_
  from .access import context_of, now
  from .access.policy import prefixes
  from .models import RoleGrant, GroupMember
  from .search import escape_like
  shared = Shared()
  if user is None:
    return shared
  context = context_of(user)
  shared.user_ids.add(user.id)
  shared.group_ids.update(context.group_ids)
  resources = {resource_id.strip('/') for resource_type, resource_id, *_ in context.grants if resource_type == 'project' and resource_id.strip('/')}
  if resources:
    above = {path for resource in resources for path in prefixes(resource)}
    related = [RoleGrant.resource_id.in_(sorted(above)),
               *[RoleGrant.resource_id.like(f"{escape_like(resource)}/%", escape='\\') for resource in sorted(resources)]]
    rows = (RoleGrant.query.with_entities(RoleGrant.subject_type, RoleGrant.subject_id)
            .filter(RoleGrant.resource_type == 'project', or_(*related))
            .filter(or_(RoleGrant.expires_at.is_(None), RoleGrant.expires_at > now()))
            .all())
    for subject_type, subject_id in rows:
      (shared.user_ids if subject_type == 'user' else shared.group_ids).add(subject_id)
  if shared.group_ids:
    members = GroupMember.query.with_entities(GroupMember.user_id).filter(GroupMember.group_id.in_(sorted(shared.group_ids))).all()
    shared.user_ids.update(user_id for (user_id,) in members)
  return shared
