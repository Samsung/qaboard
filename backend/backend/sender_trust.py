"""
Who speaks for a project, among those who may send it results.

Developers send results, commits and artifacts. Two things they send decide what *others* get: a commit's artifacts
(what batches started on it run) and the project's configuration (its integrations, reference branch, protected
milestones: taken from the commits of its reference branch). For those, a developer's word isn't enough:

- **trusted senders** are the project's owners (who manage its access anyway), and service accounts (the bots its
  owners or the admins created, e.g. its CI's);
- a CI job's token (exchanged from the CI's ID token, backend/ci_trust.py) knows which branch the job really ran on:
  it never speaks for another one;
- requests without an identity (servers that accept results from anyone on their network, `ingest.auth`) are as
  before: there is nobody to tell apart.

Only trusted senders replace artifacts. For the configuration, admins choose (`projects.configuration_from`): many
servers' CIs run as people, with their tokens, and "anyone" keeps those projects' configuration up to date.

Which commits are on the reference branch, or tagged, is less: it doesn't change what runs. Any CI job says it, from its
environment variables (CiCommit.update_branch, git_refs.py), unless its token shows that it ran elsewhere (`ran_elsewhere`).

Design: docs/todo/security.md said what this closes.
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


def ran_elsewhere(name: Optional[str], actor=None, tag: bool = False) -> bool:
  """Whether the sender is a CI job whose token shows that it didn't run on this branch (or this tag), whatever it says"""
  actor = actor if actor is not None else current_actor()
  token = getattr(actor, 'token', None)
  if token is None or getattr(token, 'kind', None) != 'ci':
    return False
  # (CI tokens whose provider says no ref, e.g. other OIDC issuers: the policy's conditions are what was checked)
  ref = (token.data or {}).get('ref')
  if not ref or (ref in (name, f'refs/tags/{name}') if tag else verified_branch(actor) == name):
    return False
  logger.info("A CI job that ran on %s doesn't speak for %s", ref, name)
  return True


def speaks_for_branch(project_id: str, branch: Optional[str], actor=None) -> bool:
  """
  Whether what a commit sent as being on `branch`, the reference branch, declares becomes the project's: its
  configuration, and its metrics. Never from a CI job that ran elsewhere, always without an identity (as before).
  """
  from .settings import setting
  actor = actor if actor is not None else current_actor()
  if is_anonymous(actor):
    return True
  if ran_elsewhere(branch, actor):
    return False
  if setting('projects.configuration_from') == 'anyone' or is_trusted(project_id, actor):
    return True
  logger.info("The configuration of %s isn't updated from a commit sent by %s as on %s: projects.configuration_from is \"verified\", and only its owners and service accounts are",
              project_id, getattr(actor.user, 'user_name', None), branch)
  return False


def warn_not_updated(project_id: str, branch: str):
  """Tells the CI's logs that the project keeps its configuration: `qa` prints this header (actor.after_request)"""
  if has_request_context() and not g.get('qaboard_warning'):
    g.qaboard_warning = (f"The settings of {project_id} (integrations, reference branch...) don't follow this qaboard.yaml: on this server, only results "
                         f"sent from {branch} with the token of a service account, or of an owner of the project, update them. "
                         "Ask an owner for a service account's token for your CI. Your results are saved as usual.")
