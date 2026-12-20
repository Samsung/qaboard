"""
Who speaks for a project, among those who may send it results.

Developers send results, commits and artifacts. Two things they send decide what *others* get: a commit's artifacts
(what batches started on it run) and the project's configuration (its integrations, reference branch, protected
milestones: taken from the commits of its reference branch). For those, a developer's word isn't enough:

- **trusted senders** are the project's owners (who manage its access anyway), and service accounts (the bots its
  owners or the admins created, e.g. its CI's);
- a CI job's token (exchanged from the CI's ID token, backend/ci_trust.py) knows which branch the job really ran on:
  it speaks for the reference branch only when that is its branch;
- requests without an identity (servers that accept results from anyone on their network, `ingest.auth`) are as
  before: there is nobody to tell apart.

Design: docs/warts.md (Security) said what this closes.
"""
import logging
from typing import Optional

from flask import g, has_request_context

logger = logging.getLogger(__name__)


def current_actor():
  return g.get('actor') if has_request_context() else None


def is_anonymous(actor=None) -> bool:
  actor = actor if actor is not None else current_actor()
  return actor is None or getattr(actor, 'user', None) is None


def is_trusted(project_id: str, actor=None) -> bool:
  """An owner of the project, or a service account: who may replace what others run and read"""
  from .access import authorize
  actor = actor if actor is not None else current_actor()
  if is_anonymous(actor):
    return False
  if getattr(actor.user, 'kind', None) == 'service':
    return True
  return bool(authorize(actor, 'project.access', project_id).allowed)


def verified_branch(actor=None) -> Optional[str]:
  """The branch a CI job's token was issued for (its ID token's `ref`), None for other credentials and for tags"""
  actor = actor if actor is not None else current_actor()
  token = getattr(actor, 'token', None)
  if token is None or getattr(token, 'kind', None) != 'ci':
    return None
  ref = (token.data or {}).get('ref')
  if not isinstance(ref, str) or not ref:
    return None
  if ref.startswith('refs/'):
    return ref[len('refs/heads/'):] if ref.startswith('refs/heads/') else None
  return ref


def speaks_for_branch(project_id: str, branch: Optional[str], actor=None) -> bool:
  """
  Whether a commit sent as being on `branch` may change what the project takes from that branch (its configuration).
  Anonymous senders, as before. Else trusted senders only, and a CI job only for the branch it ran on.
  """
  actor = actor if actor is not None else current_actor()
  if is_anonymous(actor):
    return True
  if not is_trusted(project_id, actor):
    logger.info("The configuration of %s isn't updated from a commit sent by %s as on %s: only its owners and service accounts speak for its reference branch",
                project_id, getattr(actor.user, 'user_name', None), branch)
    return False
  token = getattr(actor, 'token', None)
  if token is not None and getattr(token, 'kind', None) == 'ci':
    job_branch = verified_branch(actor)
    # (CI tokens whose provider says no ref, e.g. other OIDC issuers: the policy's conditions are what was checked)
    if (token.data or {}).get('ref') and job_branch != branch:
      logger.info("The configuration of %s isn't updated: the CI job ran on %s, not %s", project_id, (token.data or {}).get('ref'), branch)
      return False
  return True
