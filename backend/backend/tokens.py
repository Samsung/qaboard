"""
API tokens: their format, how we store and check them.

Format: `qab_pat_` + 40 random base62 characters + a 6-character base62 checksum (crc32 of the random part).
Service accounts' tokens start with `qab_svc_` (backend/service_accounts.py), and the short-lived tokens the server
issues (CI jobs' token exchange, backend/ci_trust.py; the apps users allow, backend/oauth.py) with `qab_tmp_`.
- The prefix tells what it is, so secret scanners (and people) recognize leaked QA-Board tokens.
- The checksum rejects typos and random strings without a database lookup.
We only store sha256(token): it has ~238 random bits, a salt or a slow hash wouldn't make it harder to guess.
Tokens created before this format (64 hex characters) still work, they're hashed the same way.
"""
import logging
import re
import hashlib
import datetime
from backend import clock
import secrets
import zlib
from fnmatch import fnmatchcase
from typing import Optional, List

from qaboard.conventions import BATCH_TOKEN_PREFIX, Reason

logger = logging.getLogger(__name__)

PREFIX = 'qab_pat_'
SERVICE_PREFIX = 'qab_svc_'
TEMPORARY_PREFIX = 'qab_tmp_'
# the token of a batch QA-Board starts (tokens.mint_for_batch): runners forward it to the runs' pods
BATCH_PREFIX = BATCH_TOKEN_PREFIX
# token kinds that the server issues for a short time
TEMPORARY_KINDS = ('ci', 'batch', 'oauth', 'images', 'export')
BASE62 = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'
RANDOM_LENGTH = 40
CHECKSUM_LENGTH = 6
# what we show to recognize a token
DISPLAY_LENGTH = 12

# What tokens can do, on top of what their user can do. Sessions can do everything their user can.
SCOPES = {
  'read': "Read projects, runs and files",
  'ingest': "Send runs, batches and commits (qa run, qa batch)",
  'act': "Redo runs, start or delete batches, save milestones",
  'admin': "Use the admin API (admins only)",
  # alone on a service account's token: it is refused everywhere else (backend/agents.py)
  'agent': "Run the batches people start, as an agent (qa agent run): nothing else",
}
# What tokens created before scopes can do: everything but the admin API, which came later
LEGACY_SCOPES = ['read', 'ingest', 'act']
# tokens created by `qa auth login`
CLI_SCOPES = ['read', 'ingest', 'act']


def base62(number: int, length: int) -> str:
  chars = []
  for _ in range(length):
    number, remainder = divmod(number, 62)
    chars.append(BASE62[remainder])
  return ''.join(reversed(chars))


def checksum(random_part: str) -> str:
  return base62(zlib.crc32(random_part.encode()), CHECKSUM_LENGTH)


def generate(prefix: str = PREFIX) -> str:
  random_part = ''.join(secrets.choice(BASE62) for _ in range(RANDOM_LENGTH))
  return f"{prefix}{random_part}{checksum(random_part)}"


TOKEN_RE = re.compile(rf'^(?:{PREFIX}|{SERVICE_PREFIX}|{TEMPORARY_PREFIX}|{BATCH_PREFIX})([0-9A-Za-z]{{{RANDOM_LENGTH}}})([0-9A-Za-z]{{{CHECKSUM_LENGTH}}})$')
LEGACY_RE = re.compile(r'^[0-9a-f]{64}$')

def is_well_formed(token: str) -> bool:
  """Whether this looks like one of our tokens, checksum included"""
  match = TOKEN_RE.match(token)
  if match:
    return checksum(match.group(1)) == match.group(2)
  return bool(LEGACY_RE.match(token))


def hash_token(token: str) -> str:
  return hashlib.sha256(token.encode()).hexdigest()


def display_prefix(token: str) -> str:
  return token[:DISPLAY_LENGTH]


def utcnow() -> datetime.datetime:
  return clock.utcnow()


def status(token, now: Optional[datetime.datetime] = None) -> str:
  """active, revoked, expired, or idle_expired (unused for too long)"""
  now = now or utcnow()
  if token.revoked or token.revoked_at:
    return 'revoked'
  if token.expires_at and now >= token.expires_at:
    return 'expired'
  if token.idle_expiry_days:
    last_used = token.last_used_at or token.created_at
    if last_used and now >= last_used + datetime.timedelta(days=token.idle_expiry_days):
      return 'idle_expired'
  return 'active'


def status_sql(now: Optional[datetime.datetime] = None):
  """`status`, as a SQL expression on Token: to count and filter tokens without loading them. Keep both the same."""
  from sqlalchemy import DateTime, case, func, literal, or_
  from .models import Token
  now = now or utcnow()
  # a condition that is NULL (no date) doesn't match, as in `status`
  unused_for = literal(now, DateTime) - func.coalesce(Token.last_used_at, Token.created_at)
  return case(
    (or_(Token.revoked.is_(True), Token.revoked_at.isnot(None)), 'revoked'),
    (Token.expires_at <= now, 'expired'),
    ((Token.idle_expiry_days != 0) & (unused_for >= func.make_interval(0, 0, 0, Token.idle_expiry_days)), 'idle_expired'),
    else_='active',
  )


def scopes_of(token) -> List[str]:
  """Legacy tokens predate scopes"""
  if token.kind == 'legacy':
    return list(LEGACY_SCOPES)
  return list(token.scopes or [])


def matches_project(patterns: List[str], project_id: Optional[str]) -> bool:
  """
  Whether a token restricted to `patterns` can access a project. A pattern also covers its sub-projects:
  "group/repo" covers "group/repo/sub", and "group/*" covers every project of the group.
  """
  if not patterns:
    return True
  if not project_id:
    return False
  for pattern in patterns:
    pattern = pattern.strip().rstrip('/')
    if not pattern:
      continue
    if project_id == pattern or project_id.startswith(pattern + '/'):
      return True
    if any(c in pattern for c in '*?[') and (fnmatchcase(project_id, pattern) or fnmatchcase(project_id, pattern + '/*')):
      return True
  return False


def clean_project_patterns(patterns) -> List[str]:
  if patterns is None:
    return []
  if isinstance(patterns, str):
    patterns = [p for p in re.split(r'[\s,]+', patterns)]
  if not isinstance(patterns, list) or not all(isinstance(p, str) for p in patterns):
    raise ValueError("`projects` must be a list of project patterns, e.g. [\"group/repo\", \"group/*\"]")
  cleaned = []
  for p in patterns:
    p = p.strip().strip('/')
    if p and p not in cleaned:
      cleaned.append(p)
  return cleaned


def serialize(token, with_user=False) -> dict:
  info = {
    "id": token.id, "public_id": token.public_id,
    "name": token.name,
    "kind": token.kind,
    "prefix": token.prefix,
    "scopes": scopes_of(token),
    "projects": token.projects or [],
    "created_at": iso(token.created_at),
    "expires_at": iso(token.expires_at),
    "idle_expiry_days": token.idle_expiry_days,
    "last_used_at": iso(token.last_used_at),
    "last_used_ip": token.last_used_ip,
    "revoked_at": iso(token.revoked_at),
    "status": status(token),
    "legacy": token.kind == 'legacy',
    "data": token.data or {},
  }
  if with_user:
    user = token.user
    info["user"] = {"id": user.id, "public_id": user.public_id, "user_name": user.user_name, "full_name": user.full_name} if user else None
  return info


def iso(date: Optional[datetime.datetime]) -> Optional[str]:
  # naive datetimes are UTC
  if date is None:
    return None
  if date.tzinfo is None:
    date = date.replace(tzinfo=datetime.timezone.utc)
  return date.isoformat()


def mint(user, name: str, scopes: List[str], kind: str = 'personal', projects: Optional[List[str]] = None,
         expires_at: Optional[datetime.datetime] = None, idle_expiry_days: Optional[int] = None,
         created_by=None, data: Optional[dict] = None, actor=None, audit_action: Optional[str] = 'token.create',
         audit_meta: Optional[dict] = None):
  """
  Creates a token for the user, added to the database session (the caller commits) and audited (`audit_action`, e.g.
  token.exchange for CI jobs' tokens, with `audit_meta`; None for routine tokens, like an app's hourly refresh, the
  caller audited their first). Returns (token, secret): the secret is only known now.
  """
  from backend.database import db_session
  from .models import Token
  from .audit import audit
  secret = generate(SERVICE_PREFIX if kind == 'service' else BATCH_PREFIX if kind == 'batch' else TEMPORARY_PREFIX if kind in TEMPORARY_KINDS else PREFIX)
  token = Token(
    token_hash=hash_token(secret),
    prefix=display_prefix(secret),
    kind=kind,
    name=name,
    user_id=user.id,
    user=user,
    created_by_id=created_by.id if created_by is not None else None,
    scopes=[s for s in SCOPES if s in scopes],
    projects=projects or [],
    created_at=utcnow(),
    expires_at=expires_at,
    idle_expiry_days=idle_expiry_days,
    revoked=False,
    data=data or {},
  )
  db_session.add(token)
  db_session.flush()
  if audit_action is not None:
    audit(audit_action, 'token', token.id, name, meta={
      "user": user.user_name, "kind": kind, "scopes": token.scopes, "projects": token.projects,
      "expires_at": iso(expires_at), "idle_expiry_days": idle_expiry_days, **(audit_meta or {}),
    }, actor=actor)
  return token, secret



# The runners through which QA-Board starts batches whose jobs don't get the server's environment, so no token
RUNNERS_WITHOUT_TOKEN = ('lsf', 'bridge')
# After the batch's last run ended, its driver may still send the end of its log
ENDED_BATCH_GRACE = datetime.timedelta(minutes=10)


def batch_needs_token(ci_commit) -> bool:
  """
  Whether the runs of a batch QA-Board starts on this commit need a token of their own: they send their files over
  HTTP (artifacts `qa save-artifacts` sent, CiCommit.uploaded_artifacts_dir: always, backend/uploads.py), or the
  server refuses results without a token (ingest.auth: token).
  """
  if ci_commit.uploaded_artifacts_dir is not None:
    return True
  from .settings import setting
  return setting('ingest.auth') == 'token'


def mint_for_batch(actor, ci_commit, command_id: str, runner: Optional[str], *, batch_label: str, log_dir=None, until_stopped: bool = False,
                   optimize: bool = False, runs: Optional[List[int]] = None, outputs_dir=None) -> Optional[str]:
  """
  The token of the runs of a batch QA-Board starts (tuning, redo, `qa batch --commit`) with `runner`, if they need
  one (batch_needs_token), else None. None too for RUNNERS_WITHOUT_TOKEN: artifacts.runner_unsupported refuses them
  first when a token is needed. It is `actor`'s, who starts the batch:
  - limited to the project, to reading and sending results (`read`, `ingest`), and it only sends the results of its own
    batch: the commit and `batch_label` (and with `optimize`, the `qa optimize` iterations "<label>|iter<N>"), see
    batch_allows;
  - revoked when the batch is stopped (revoke_batch_tokens), or ENDED_BATCH_GRACE after its last run ended
    (end_batch_token), unless `until_stopped`: `qa optimize` starts batch after batch with the same command id, and a
    redo runs pending runs that `qa batch` doesn't register again under its command id;
  - unused for a day it expires (runs report every 2 minutes), and after 30 days in any case;
  - in the environment of `qa batch`, in the driver pod's on Kubernetes. Runners forward it to the runs, unlike other
    secrets: its prefix says what it is (qaboard/runners/env.py). Who reads a namespace's ConfigMaps can use it while
    it is valid: a namespace is a trust domain (docs/design/kubernetes-runner.md).
  `log_dir`: the batch's folder of scripts and logs, where its driver may send its log (PUT .../submissions/<id>/log).
  `runs`: a redo's, the ids of the runs it does again: the only ones it changes (run_allowed).
  `outputs_dir`: on a storage shared with the server, where the batch saves its runs (QA_OUTPUTS_COMMIT): they
  can't say they are elsewhere (output_dir_allowed).
  Saved in the database. Raises ValueError without a signed-in user.
  """
  if runner in RUNNERS_WITHOUT_TOKEN or not batch_needs_token(ci_commit):
    return None
  user = actor.user if actor is not None else None
  if user is None:
    raise ValueError("Sign in to start runs: they send their results with a token of yours.")
  from backend.database import db_session
  _, secret = mint(
    user, name=f"Batch {command_id[:8]} of {ci_commit.project_id}", scopes=['read', 'ingest'], kind='batch',
    projects=[ci_commit.project_id], expires_at=utcnow() + datetime.timedelta(days=30), idle_expiry_days=1,
    created_by=user, actor=actor, data={
      "command_id": command_id, **({"log_dir": str(log_dir)} if log_dir else {}), **({"until_stopped": True} if until_stopped else {}),
      # its batch (batch_allows)
      "project": ci_commit.project_id, "commit": ci_commit.hexsha, "batch": batch_label, **({"optimize": True} if optimize else {}),
      **({"runs": [int(i) for i in runs]} if runs is not None else {}), **({"outputs_dir": str(outputs_dir)} if outputs_dir else {}),
    },
  )
  db_session.commit()
  return secret


# Why a batch token is refused (the `reason` of the 403s): it was used outside of its batch
BATCH_TOKEN_REFUSAL = Reason.BATCH_TOKEN_LIMITED


def is_batch_token(token) -> bool:
  return getattr(token, 'kind', None) == 'batch'


# How long a viewer outside the web app streams the images it was given
IMAGES_TOKEN_LIFETIME = datetime.timedelta(hours=1)
# ... and how many images at once: an image and what it's compared with
MAX_IMAGES = 8


def mint_for_images(actor, paths: List[str]):
  """
  A token that reads these image files from the image server (/iiif/), and nothing else, for IMAGES_TOKEN_LIFETIME:
  for viewers that run where the user's session isn't, like the app of `qa mcp` in a chat client's frame, which must
  never hold a token that reads what the user can. Returns (secret, expires_at).
  - It is the user's: what they can't read anymore, it can't either (files.authorize_files checks again, each time).
  - Refused everywhere but there (actor.resolve_actor), and there for any other file (images_allow).
  - With the projects of the token that asks for it, if any.
  The caller checked that the user can read `paths` (absolute, normalized), and commits. Not audited: one per image
  people look at, and it reads nothing they didn't just read.
  """
  expires_at = utcnow() + IMAGES_TOKEN_LIFETIME
  asking = actor.token
  _, secret = mint(
    actor.user, name=f"Viewing {len(paths)} image{'s' if len(paths) > 1 else ''}", scopes=['read'], kind='images',
    projects=list(asking.projects or []) if asking is not None else None, expires_at=expires_at,
    created_by=actor.user, actor=actor, audit_action=None, data={"paths": list(paths)},
  )
  return secret, expires_at


# How long expired temporary tokens stay listed (Admin → Tokens, a service account's tokens), by kind, before the jobs
# worker deletes them (clean_up). Batch tokens stay: runs' `submitted_by` say which, and their data says which agent
# ran the batch (agents.ran_by_agent). Apps' tokens: oauth.clean_up.
EXPIRED_KEPT = {
  # one per image someone opens outside the web app: nothing refers to them, they're never audited
  'images': datetime.timedelta(days=1),
  # one per CI job (backend/ci_trust.py): the audit log keeps their exchange, with the job and its claims
  'ci': datetime.timedelta(days=90),
  # one per export an agent claims (mint_for_export), revoked when it ends: the audit log keeps the claim
  'export': datetime.timedelta(days=7),
}
PARAMS_KEPT = datetime.timedelta(days=1)


def clean_up(now: Optional[datetime.datetime] = None) -> dict:
  """
  Deletes the temporary tokens that expired, or were revoked, over EXPIRED_KEPT ago (the jobs worker calls it hourly).
  Nothing here works anymore, and the audit log keeps its own events: not audited. Returns how many of each kind,
  the caller commits.
  """
  from sqlalchemy import and_, or_
  from .models import Token
  now = now or utcnow()
  # tokens of agents that described parameters (params_agents.py), kind batch: no run says them, unlike batches'
  described = and_(Token.kind == 'batch', Token.data['params'].astext == 'true', or_(Token.expires_at < now - PARAMS_KEPT, Token.revoked_at < now - PARAMS_KEPT))
  return {
    'params': Token.query.filter(described).delete(synchronize_session=False),
    **{kind: Token.query.filter(Token.kind == kind, or_(Token.expires_at < now - kept, Token.revoked_at < now - kept)).delete(synchronize_session=False)
       for kind, kept in EXPIRED_KEPT.items()},
  }


def is_images_token(token) -> bool:
  return getattr(token, 'kind', None) == 'images'


# How long the token of an export an agent claims works, at most: an export that takes longer is failed by its silence first
EXPORT_TOKEN_LIFETIME = datetime.timedelta(days=2)


def mint_for_export(user, export, agent_name: str, claim_id: str, projects: List[str]) -> str:
  """
  The token an agent gets when it claims an export (backend/export_agents.py), of who asked (`user`): it reads that
  export's plan, files and report's files only (actor.EXPORT_TOKEN_ENDPOINTS, api/export_agents.py claimed), as long
  as the claim is the agent's. Limited to `projects`, those of the export's runs, to reading. Revoked when the
  export ends (revoke_export_tokens); unused for a day it expires, and after EXPORT_TOKEN_LIFETIME in any case.
  Not audited: the claim is (storage.claim_export). The caller commits. Returns the secret, only known now.
  """
  from .actor import Actor
  _, secret = mint(
    user, name=f"Export {export.public_id or export.id} by the agent {agent_name}", scopes=['read', 'act'], kind='export',
    projects=projects, expires_at=utcnow() + EXPORT_TOKEN_LIFETIME, idle_expiry_days=1, created_by=user, actor=Actor(user),
    audit_action=None, data={"export_id": export.id, "claim_id": claim_id, "agent": agent_name},
  )
  return secret


def is_export_token(token) -> bool:
  """The token an agent gets when it claims an export (mint_for_export): for that export's files only"""
  return getattr(token, 'kind', None) == 'export'


def revoke_export_tokens(export_id: int, reason: str) -> int:
  """
  Revokes the tokens agents got with an export (e.g. it ended, or was deleted), and commits. Returns how many. Never
  raises: it comes after what people asked for
  """
  from backend.database import db_session
  from .models import Token
  try:
    found = Token.query.filter(Token.kind == 'export', Token.revoked.isnot(True), Token.data['export_id'].astext == str(export_id)).all()
    revoked = [token for token in found if revoke(token, reason=reason)]
    if revoked:
      db_session.commit()
    return len(revoked)
  except Exception as e:
    logger.warning("Could not revoke the tokens of the export %s: %s: %s", export_id, type(e).__name__, e)
    db_session.rollback()
    return 0


def images_allow(token, path: Optional[str]) -> bool:
  """Whether an images token is for the image file at `path` (normalized)"""
  return bool(path) and path in ((token.data or {}).get('paths') or [])


def batch_label_allowed(data: dict, batch_label: Optional[str]) -> bool:
  """
  Whether a batch token minted with `data` may send results to the batch `batch_label`: its own, and for
  `qa optimize` the batches of its iterations, "<label>|iter<N>" (qaboard/optimize.py)
  """
  own = data.get('batch')
  if not isinstance(own, str) or not isinstance(batch_label, str):
    return False
  if batch_label == own:
    return True
  return bool(data.get('optimize')) and re.fullmatch(re.escape(own) + r"\|iter\d+", batch_label) is not None


def batch_allows(token, project_id: Optional[str], hexsha: Optional[str], batch_label: Optional[str] = None, any_batch: bool = False) -> bool:
  """
  Whether a batch token (mint_for_batch) may send results of this commit, and of this batch unless `any_batch`
  (commits). Its batch is a commit and a label, whichever way the server started it:
  - tuning and `qa batch --commit`: the label of the form;
  - `qa optimize`: the label, and its iterations' (other batches, with the same command id);
  - redo: the label of the batch whose runs are done again. Pending runs keep the command id of the `qa batch` that
    first registered them, so the command id can't tell its runs.
  Sub-projects of its project too: a batch can run theirs, e.g. a monorepo's. Batch tokens that don't say their batch
  (none shipped in a release) can't send anything. Their commit must exist: they never create commits or projects
  (CiCommit.get_or_create's existing_only).
  """
  data = token.data or {}
  commit = data.get('commit')
  # exactly its commit: the full lowercase id. Commits are looked up by prefix, and case-sensitively: another
  # spelling would create another commit (uploads.FULL_COMMIT_ID)
  if not isinstance(commit, str) or not isinstance(hexsha, str) or not re.fullmatch(r'[0-9a-f]{40}', hexsha) or hexsha != commit:
    return False
  if not data.get('project') or not project_id or not matches_project([data['project']], project_id):
    return False
  return any_batch or batch_label_allowed(data, batch_label)


def run_allowed(token, output) -> bool:
  """
  Whether a batch token changes this run of its batch (batch_allows checked the batch): a redo's, only the runs it
  does again, not the others of its batch (e.g. the CI's, still running), nor new ones.
  """
  runs = (token.data or {}).get('runs')
  return runs is None or getattr(output, 'id', None) in runs


def output_dir_allowed(token, output_directory) -> bool:
  """
  Whether a run of a batch token on a storage shared with the server may say its files are in `output_directory`:
  inside the folder the server gave its batch (mint_for_batch's `outputs_dir`), not anywhere under the storage roots,
  where the server would later delete them with the run.
  """
  outputs_dir = (token.data or {}).get('outputs_dir')
  if not outputs_dir or not output_directory:
    return True
  from pathlib import Path
  from os.path import realpath
  return Path(realpath(output_directory)).is_relative_to(realpath(outputs_dir))


def batch_description(token) -> str:
  data = token.data or {}
  commit, label = data.get('commit') or '?', data.get('batch') or '?'
  iterations = f" (and its iterations, {label}|iter<N>)" if data.get('optimize') else ''
  return f"the batch \"{label}\"{iterations} of the commit {commit[:8]} of {data.get('project') or '?'}"


def active_batch_tokens(command_ids: List[str]):
  """The batch tokens of these commands that are not revoked or expired"""
  from .models import Token
  ids = [str(i) for i in command_ids if i]
  if not ids:
    return []
  return (Token.query
          .filter(Token.kind == 'batch', Token.revoked.isnot(True), Token.revoked_at.is_(None),
                  Token.expires_at > utcnow(), Token.data['command_id'].astext.in_(ids))
          .all())


def batch_token_for(actor, command_id: str):
  """The token the request came with, if it is the batch `command_id`'s own and knows its folder of logs, else None"""
  token = actor.token if actor is not None else None
  data = (token.data or {}) if token is not None else {}
  if token is None or token.kind != 'batch' or data.get('command_id') != command_id or not data.get('log_dir') or len(token.projects or []) != 1:
    return None
  return token


def revoke_batch_tokens(command_ids: List[str], reason: str, actor=None) -> int:
  """
  Revokes the tokens of these batches (e.g. they were stopped), and commits. Returns how many. Never raises: it
  happens after what users asked for (stopping a batch, reporting why it failed to start), which must not fail.
  """
  from backend.database import db_session
  try:
    revoked = [token for token in active_batch_tokens(command_ids) if revoke(token, reason=reason, actor=actor)]
    if revoked:
      db_session.commit()
    return len(revoked)
  except Exception as e:
    logger.warning("Could not revoke the tokens of the batches %s: %s: %s", command_ids, type(e).__name__, e)
    db_session.rollback()
    return 0


def end_batch_token(session, command_id: Optional[str]) -> None:
  """
  Called when a run of the batch `command_id` ended (POST /api/v1/output/): once none of its runs are pending, the
  batch's token expires ENDED_BATCH_GRACE later, time for its driver to send the end of its log. `qa batch` tells
  QA-Board about all its runs before it starts any, and runs started by nested `qa batch` commands (pipelines) end
  before the run that started them. Not for tokens `until_stopped`. Never raises: it must not get in the way of
  saving results.
  """
  if not command_id:
    return
  try:
    tokens = [t for t in active_batch_tokens([command_id]) if not (t.data or {}).get('until_stopped')]
    if not tokens:
      return
    from .notifications.batches import has_pending_runs
    if session.execute(has_pending_runs, {"command_id": str(command_id)}).first():
      return
    expires_at = utcnow() + ENDED_BATCH_GRACE
    for token in tokens:
      token.expires_at = min(token.expires_at, expires_at) if token.expires_at else expires_at
    session.commit()
  except Exception as e:
    logger.warning("Could not end the token of the batch %s: %s: %s", command_id, type(e).__name__, e)
    session.rollback()


def revoke(token, by=None, reason: Optional[str] = None, actor=None):
  """
  Revokes a token (added to the session, the caller commits) and audits it. An app's access token (kind oauth) also
  revokes what the user allowed the app: its refresh tokens would get it new ones.
  """
  from .audit import audit
  if status(token) == 'revoked':
    return False
  token.revoked = True
  token.revoked_at = utcnow()
  token.revoked_by_id = by.id if by is not None else None
  audit('token.revoke', 'token', token.id, token.name, meta={"user": token.user.user_name if token.user else None, **({"reason": reason} if reason else {})}, actor=actor)
  if token.kind == 'oauth':
    from .oauth import revoke_grant_of
    revoke_grant_of(token, by=by, actor=actor)
  return True


def revoke_all(session, user, by=None, reason: Optional[str] = None, actor=None) -> int:
  """Revokes all of a user's tokens (the caller commits), with an event for each and one for them all. Returns how many"""
  from .audit import audit
  from .models import Token
  revoked = sum(revoke(token, by=by, reason=reason, actor=actor) for token in session.query(Token).filter(Token.user_id == user.id).all())
  audit('token.revoke_all', 'user', user.id, user.user_name, meta={"revoked": revoked, **({"reason": reason} if reason else {})}, actor=actor)
  return revoked
