"""
Agents that write exports on a team's machine (`qa agent run --export-to NAME=FOLDER`): how they claim the exports
people send there, and what they report (the destination itself: export_destinations/agent.py). Like the batches
people start (backend/agents.py), which calls nothing here: api/agents.py adds `claim` to what agents claim.

- Agents opt in: `--export-to NAME=FOLDER` (repeatable) gives them roots, which they advertise when they ask for work
  (`export_roots`, kept with what agents say of themselves: agents.mark_seen). Only agents that advertise roots ever
  get exports: older agents never do.
- Claim (claim, when no batch waits for the agent): the oldest export queued for this agent, in a root it has, of a
  project its token covers. queued → running, once (an UPDATE of the queued row: one wins). With it the agent gets a
  token of who asked (tokens.mint_for_export), for this export's endpoints only: its plan, each of its files, its
  report's files (api/export_agents.py). Their access is checked again with each, as for any export (read_request).
- The agent plans the export (export_jobs.plan_again: the same plan, names, crops and checks as every export),
  fetches each file and writes it under its root (never outside: the agent checks), then asks for the report's files
  (0.export.csv... with what failed), and reports done or failed, with counts (report: export_jobs.finish, fail). It
  reports while it works, at least every few seconds: it learns there when the export was deleted, or failed.
- Timeouts: export_jobs.expire_stale (AgentFolder.expire_stale), also from the agents' claims.
"""
import datetime
import logging
import uuid
from typing import Any, Optional

from qaboard.conventions import EXPORT_ROOT_NAME
from .export_destinations.agent import KIND

logger = logging.getLogger(__name__)

MAX_ROOTS = 20
# what the agent says failed, at most (the report's files list them)
MAX_FAILED = 20_000
REPORTED = ('running', 'done', 'failed')
# exports nobody takes are failed from the agents' claims too, once in a while in each process (export_jobs.expire_stale)
EXPIRE_EVERY = datetime.timedelta(seconds=20)
_expired_at: Optional[datetime.datetime] = None


def utcnow() -> datetime.datetime:
  from . import clock
  return clock.utcnow()


def clean_roots(value) -> Optional[list]:
  """The roots an agent advertises: their names (EXPORT_ROOT_NAME), None if it has none"""
  if not isinstance(value, list):
    return None
  roots = [str(v) for v in value[:MAX_ROOTS] if isinstance(v, str) and EXPORT_ROOT_NAME.match(v)]
  return sorted(set(roots)) or None


def projects_of(export) -> list:
  """The projects of the export's runs (its own, and its references'): what the claim's token reads"""
  from backend.database import db_session
  from .models import Output, Batch, CiCommit
  from .public_ids import id_of
  ids = [i for i in (id_of(Output, r.get('id')) for r in (export.request or {}).get('runs') or [] if isinstance(r, dict)) if i is not None]
  found = {p for (p,) in db_session.query(CiCommit.project_id).join(Batch, Batch.ci_commit_id == CiCommit.id)
           .join(Output, Output.batch_id == Batch.id).filter(Output.id.in_(ids)).distinct() if p} if ids else set()
  return sorted(found | {export.project_id})


# --- the claim -------------------------------------------------------------------------------------------------------

def claim(token, info: dict, now: Optional[datetime.datetime] = None) -> Optional[dict]:
  """
  For agents with export folders (`info['export_roots']`): the oldest export queued for this agent (by its name), in
  one of its roots, claimed for it, with what it needs to write it, and the claim's token (the only time it is shown).
  None when there is none. Commits.
  """
  from backend.database import db_session
  from sqlalchemy.orm.attributes import flag_modified
  from .models import Export
  from . import agents, export_jobs, tokens
  from .actor import Actor
  from .audit import audit
  global _expired_at
  roots = clean_roots(info.get('export_roots')) or []
  if not roots:
    return None
  now = now or utcnow()
  if _expired_at is None or now - _expired_at >= EXPIRE_EVERY:
    _expired_at = now
    export_jobs.expire_stale(now)
  queued = (Export.query.filter(Export.destination == KIND, Export.state == 'queued', Export.deleted_at.is_(None),
                                Export.data['agent'].astext == token.name)
            .order_by(Export.created_at, Export.id).limit(50).all())
  for export in queued:
    data = export.data or {}
    if data.get('root') not in roots or not agents.covers(token, export.project_id):
      continue
    user = export_jobs.requester(export)
    if user is None:
      export_jobs.fail(export, export_jobs.no_requester(export))
      continue
    # one agent gets it: whoever changes the row first, the others see no row to change
    claimed = Export.query.filter(Export.id == export.id, Export.state == 'queued', Export.deleted_at.is_(None)).update(
      {"state": 'running', "updated_at": now}, synchronize_session=False)
    if not claimed:
      db_session.rollback()
      continue
    db_session.refresh(export)
    claim_id = uuid.uuid4().hex
    secret = tokens.mint_for_export(user, export, token.name, claim_id, projects_of(export))
    export.data = {**(export.data or {}), "nb_done": 0,
                   "claim": {"id": claim_id, "token_id": token.id, "agent": token.name, "at": now.isoformat(), "reported_at": now.isoformat()}}
    flag_modified(export, "data")
    audit('storage.claim_export', 'export', export.public_id or export.id, data.get('name') or export.path, project_id=export.project_id,
          actor=Actor(token.user, token), meta={"agent": token.name, "root": data.get('root'), "folder": data.get('folder'), "requested_by": user.user_name})
    db_session.commit()
    return {
      "kind": "export", "id": str(export.public_id or export.id), "claim_id": claim_id, "project": export.project_id,
      "requested_by": user.user_name, "token": secret, "name": data.get('name'), "root": data.get('root'), "folder": data.get('folder'),
    }
  db_session.commit()
  return None


# --- what the agent says ---------------------------------------------------------------------------------------------

class ReportError(Exception):
  def __init__(self, message: str, status: int = 400, reason: Optional[str] = None):
    super().__init__(message)
    self.status, self.reason = status, reason


def claim_of(export) -> dict:
  return (export.data or {}).get('claim') or {}


def stopped(export) -> bool:
  """The agent stops writing it: deleted, or failed meanwhile (e.g. for its silence)"""
  return export.deleted_at is not None or export.state != 'running'


def report(token, export_id, body: dict) -> dict:
  """
  What the agent says of an export it claimed: {claim_id, status: running|done|failed, done, failed, files, bytes,
  path, message}. Answers {state, stop}: stop when it was deleted or failed meanwhile. Commits.
  """
  from backend.database import db_session
  from sqlalchemy.orm.attributes import flag_modified
  from .models import Export
  from . import export_jobs, tokens
  export = Export.query.filter(Export.id == export_id).with_for_update().one_or_none() if export_id is not None else None
  # the same answer whether it exists or is another agent's
  if export is None or export.destination != KIND or claim_of(export).get('token_id') != token.id or not body.get('claim_id') \
     or body.get('claim_id') != claim_of(export).get('id'):
    raise ReportError("This isn't an export this agent claimed.", 404, 'not_claimed')
  status = body.get('status')
  if status not in REPORTED:
    raise ReportError(f"`status` is one of: {', '.join(REPORTED)}")
  if stopped(export):
    db_session.commit()
    return {"state": 'deleted' if export.deleted_at is not None else export.state, "stop": True}
  now = utcnow()
  def count(key):
    value = body.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
  data: dict[str, Any] = {**(export.data or {}), "claim": {**claim_of(export), "reported_at": now.isoformat()}}
  if count('done') is not None:
    data['nb_done'] = count('done')
  if count('failed') is not None:
    data['nb_failed'] = count('failed')
  export.data = data
  flag_modified(export, "data")
  message = str(body['message'])[:2000] if body.get('message') else None
  if status == 'running':
    db_session.commit()
    return {"state": export.state, "stop": False}
  if status == 'failed':
    db_session.commit()
    export_jobs.fail(export, message or f"{token.name} couldn't write the export.")
    return {"state": 'failed', "stop": True}
  path = body.get('path')
  state = export_jobs.finish(export, nb_planned=data.get('nb_files'), nb_exported=data.get('nb_done') or 0, nb_failed=data.get('nb_failed') or 0,
                             files=count('files'), message=message, why_none=f"0.export-errors.txt in {path or 'its folder'} says why.",
                             details={"agent_bytes": count('bytes'), **({"agent_path": path[:2000]} if isinstance(path, str) and path else {})})
  tokens.revoke_export_tokens(export.id, "its export ended")
  return {"state": state, "stop": state != 'done'}
