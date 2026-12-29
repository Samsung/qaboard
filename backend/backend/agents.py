"""
Agents: `qa agent run`, started by a team on a machine that can run its batches, asks which batches people
requested for its projects and runs `qa batch` for them. The server keeps the requests and never connects to
agents. Design, and what an agent trusts (its checkout, not us): docs/design/batch-agents.md.

- An agent is a service account's token with the `agent` scope alone (SCOPE): refused everywhere but on the agents'
  endpoints (actor.resolve_actor), for the projects its account and its patterns cover: a namespace, a folder or a
  project, with what is under them.
- On servers that start no batches themselves they run every batch of their projects; on the others, those that
  ask for them (`run_on`: exclusive(), wanted()).
- A request: waiting → claimed → running → done / failed / stopped, or expired. Claimed once, by one agent (an
  UPDATE of the waiting row: one wins): only that agent reports on it, with the claim's id. Never given again.
- What we send an agent is data: the commit, the batch names, the label, the platform, the tuning values. It reads
  the batches, the runner and the code in its own checkout.
- The batch's token is minted when the request is claimed, for who asked, if they still may start batches.
- Agents started with export folders (`--export-to NAME=FOLDER`, `export_roots`) also claim the exports people ask
  for into them, with the same claim: its answer's `kind` says "batch" or "export" (backend/export_agents.py, which
  api/agents.py passes to claim: this module knows nothing of exports). Agents without any never get one; agents
  without repositories (`batches`: false) only get exports.
- Agents also describe the parameters of a commit for the tuning form (`params`): the claim's `kind` is "params", and
  nothing of it is in the database (backend/params_agents.py, passed to claim like exports).
"""
import datetime
import logging
import uuid
from typing import Callable, List, Optional, Sequence

logger = logging.getLogger(__name__)

SCOPE = 'agent'
WAITING, CLAIMED, RUNNING, DONE, FAILED, STOPPED, EXPIRED = 'waiting', 'claimed', 'running', 'done', 'failed', 'stopped', 'expired'
ENDED = (DONE, FAILED, STOPPED, EXPIRED)
# an agent that isn't the one to run a request (not one of its repositories or branches, a user it doesn't run as)
# gives it back: it waits again, for another agent
DECLINED = 'declined'
# what agents report
REPORTED = (RUNNING, DONE, FAILED, STOPPED, DECLINED)
# what we note in a request for ourselves: never sent to agents
OURS = ('dispatched', 'agent', 'declined', 'run_ids', 'notify')

# an agent asks every few seconds: seen within this, it is online
ONLINE = datetime.timedelta(seconds=90)
# an export its agent couldn't take for this long fails (export_destinations/agent.py). Batches: wait_minutes()
EXPIRE_AFTER = datetime.timedelta(minutes=15)
# a claimed request whose agent says nothing for this long failed
SILENT_AFTER = datetime.timedelta(minutes=5)
# how often we save that an agent was seen
SEEN_EVERY = datetime.timedelta(seconds=20)
# requests of a person waiting in a project
MAX_WAITING = 5
LOG_TAIL = 64 * 1024
# the CI's results: an agent's runs must not replace them
RESERVED_LABELS = ('default',)


def utcnow() -> datetime.datetime:
  from . import clock
  return clock.utcnow()


# how often a process looks for requests to expire, at most
EXPIRE_EVERY = datetime.timedelta(seconds=20)
_expired_at: Optional[datetime.datetime] = None


def is_agent_token(token) -> bool:
  return token is not None and SCOPE in (token.scopes or [])


# What an agent's service account needs on a project to run its batches and exports, with its token's `agent` scope:
# it sends results as the people who start batches (migration 9d1e4c7a2b35 made existing agents' accounts developers)
AGENT_PERMISSION = 'runs.ingest'


def covers(token, project_id: str) -> bool:
  """Whether the agent's token reaches the project: its patterns, and its account's role there"""
  from . import tokens as tokens_lib
  from .access import authorize
  from .actor import Actor
  from .service_accounts import allows_project
  return (tokens_lib.matches_project(token.projects or [], project_id) and allows_project(token.user, project_id)
          and authorize(Actor(token.user), AGENT_PERMISSION, project_id).allowed)


# projects named to an agent whose account may not run their batches
MAX_NOT_ALLOWED = 5


def not_allowed(token) -> Optional[dict]:
  """
  What the agent's token was made for and its account can't do: {account, projects}, or None. Only projects its
  account reads: the others look like they don't exist. Per pattern of the token (e.g. `acme/cam*`), and nothing for
  a pattern with a project whose batches it runs: people may give a wide pattern, and a role in some projects only.
  """
  from . import tokens as tokens_lib
  from .access import authorize
  from .actor import Actor
  from .models import Project
  from .service_accounts import allows_project
  actor = Actor(token.user)
  ids = [id for (id,) in Project.query.with_entities(Project.id).order_by(Project.id).all() if allows_project(token.user, id)]
  found: List[str] = []
  for patterns in [[pattern] for pattern in token.projects or []] or [[]]:
    refused = []
    for project_id in ids:
      if not tokens_lib.matches_project(patterns, project_id):
        continue
      if authorize(actor, AGENT_PERMISSION, project_id).allowed:
        refused = []
        break
      if len(refused) < MAX_NOT_ALLOWED and authorize(actor, 'project.read', project_id).allowed:
        refused.append(project_id)
    found += [project_id for project_id in refused if project_id not in found]
  return {"account": token.user.user_name, "projects": found[:MAX_NOT_ALLOWED]} if found else None


def agent_tokens(project_id: Optional[str] = None) -> list:
  """The tokens of agents that still work, those that cover the project if given"""
  from .models import Token
  now = utcnow()
  found = []
  for token in Token.query.filter(Token.kind == 'service', Token.revoked.is_(False)).all():
    if not is_agent_token(token) or (token.expires_at is not None and token.expires_at <= now):
      continue
    if token.user is None or token.user.status != 'active':
      continue
    if project_id is None or covers(token, project_id):
      found.append(token)
  return found


def expired_agent_tokens(project_id: str) -> list:
  """Agents' tokens that expired (not those revoked: someone removed them): their agents stopped, and say why"""
  from .models import Token
  now = utcnow()
  return [token for token in Token.query.filter(Token.kind == 'service', Token.revoked.is_(False)).all()
          if is_agent_token(token) and token.expires_at is not None and token.expires_at <= now
          and token.user is not None and token.user.status == 'active' and covers(token, project_id)]


def seen_at(token) -> Optional[datetime.datetime]:
  value = ((token.data or {}).get('agent') or {}).get('seen_at')
  try:
    return datetime.datetime.fromisoformat(value) if value else None
  except ValueError:
    return None


def is_online(token, now: Optional[datetime.datetime] = None) -> bool:
  seen = seen_at(token)
  return seen is not None and (now or utcnow()) - seen <= ONLINE


def describe(token, now: Optional[datetime.datetime] = None) -> dict:
  info = (token.data or {}).get('agent') or {}
  seen = seen_at(token)
  return {
    "id": token.id, "public_id": token.public_id, "name": token.name, "account": token.user.user_name, "projects": token.projects or [],
    "seen_at": seen.isoformat() + 'Z' if seen else None, "online": is_online(token, now),
    "version": info.get('version'), "refs": info.get('refs'), "repositories": info.get('repositories'),
    "busy": bool(info.get('busy')), "server_batches": bool(info.get('server_batches')),
    # the folders it writes exports into (backend/export_agents.py), and whether it runs batches
    "export_roots": info.get('export_roots') or [], "batches": info.get('batches') is not False,
    # whether it describes parameters for the tuning form (backend/params_agents.py)
    "params": info.get('params') is True,
    "expires_at": token.expires_at.isoformat() + 'Z' if token.expires_at else None,
    "expired": token.expires_at is not None and token.expires_at <= (now or utcnow()),
  }


def serving(project_id: str) -> List[dict]:
  """The agents of the project, those online first"""
  now = utcnow()
  agents = [describe(t, now) for t in agent_tokens(project_id)]
  # expired ones are listed (never online): else their agents look like they were never set up
  names = {a['name'] for a in agents}
  agents += [{**describe(t, now), "online": False} for t in expired_agent_tokens(project_id) if t.name not in names]
  return sorted(agents, key=lambda a: (not a['online'], a['name']))


def exclusive() -> bool:
  """
  Where the server starts no batches itself, a project's agents run all of them. Where it does
  (QABOARD_TUNING_RUNNER), agents run the batches people ask them to (`run_on`): e.g. on another site's cluster.
  """
  from .server_runner import server_runner
  return server_runner() is None


def ran_by_agent(outputs) -> bool:
  """Whether these runs were started by a batch an agent ran: their batch's token says which agent"""
  from .models import Token
  ids = set()
  for output in outputs[:20]:
    submitted_by = (output.data or {}).get('submitted_by')
    if isinstance(submitted_by, dict) and isinstance(submitted_by.get('token_id'), int):
      ids.add(submitted_by['token_id'])
  if not ids:
    return False
  return any((token.data or {}).get('agent') for token in Token.query.filter(Token.id.in_(ids), Token.kind == 'batch').all())


def named(run_on) -> Optional[str]:
  """The agent that "agent:<name>" asks for, None for any ("agent") and for what isn't an agent"""
  if isinstance(run_on, str) and run_on.startswith('agent:') and run_on[6:].strip():
    return run_on[6:].strip()[:200]
  return None


def asked(run_on) -> bool:
  return isinstance(run_on, str) and (run_on == 'agent' or named(run_on) is not None)


def wanted(project_id: str, run_on=None) -> bool:
  """Whether a batch of the project goes to its agents: all of them without a server runner, else those that ask"""
  if exclusive():
    # (an agent whose token expired is still the project's: people are told to renew it, not that the server runs nothing)
    return bool(agent_tokens(project_id) or expired_agent_tokens(project_id))
  return asked(run_on)


def runs_batches(agent) -> bool:
  """
  Whether the agent runs batches (its token, or what describe says of it): those started with --export-to and
  without --repos only write exports
  """
  info = agent if isinstance(agent, dict) else ((agent.data or {}).get('agent') or {})
  return info.get('batches') is not False


def online_names(project_id: str, now: Optional[datetime.datetime] = None, batches: bool = False) -> set:
  """The names of the project's agents online now, those that run batches with `batches`"""
  return {t.name for t in agent_tokens(project_id) if is_online(t, now) and (not batches or runs_batches(t))}


def refusal(project_id: str, run_on=None) -> Optional[str]:
  """Why no agent would run a batch of the project now, for people. None if one is online (the one asked for, if any)."""
  agents = [a for a in serving(project_id) if runs_batches(a)]
  name = named(run_on)
  if name is not None:
    agent = next((a for a in agents if a['name'] == name), None)
    if agent is None:
      known = ", ".join(a['name'] for a in agents[:5]) or "it has none"
      return f"{project_id} has no agent named {name!r} ({known})."
    if not agent['online']:
      return f"The agent {name} of {project_id} isn't running: start it where it runs (`qa agent run`), or choose another."
    return None
  if not agents and asked(run_on):
    return f"{project_id} has no agent: its owners create one from its Access page (a service account's token with the Agent scope)."
  if any(a['online'] for a in agents):
    return None
  if agents and all(a['expired'] for a in agents):
    names = ", ".join(a['name'] for a in agents[:3])
    return (f"The token of the project's agent expired ({names}): its owners create a new one for the same service account "
            "(the project's Access page), and restart the agent with it.")
  if agents:
    # a CI job can be the agent: we start it with the batch (backend/agent_dispatch.py)
    from . import agent_dispatch
    if agent_dispatch.available(project_id):
      return None
    names = ", ".join(a['name'] for a in agents[:3])
    return (f"No agent of {project_id} is running ({names}): start it where it runs (`qa agent run`), "
            "or start the batch from CI or a terminal with `qa batch`.")
  return None


def mark_seen(token, info: dict):
  """The agent asked: remembered on its token, at most every SEEN_EVERY"""
  from sqlalchemy.orm.attributes import flag_modified
  now = utcnow()
  before = (token.data or {}).get('agent') or {}
  seen = seen_at(token)
  kept = {k: info.get(k) for k in ('version', 'refs', 'repositories', 'busy', 'server_batches', 'export_roots', 'batches', 'params')}
  if seen is not None and now - seen < SEEN_EVERY and all(before.get(k) == v for k, v in kept.items()):
    return
  token.data = {**(token.data or {}), "agent": {**kept, "seen_at": now.isoformat()}}
  flag_modified(token, "data")


# --- requests ---------------------------------------------------------------------------------------------------------

def check_request(data: dict) -> List[str]:
  """What is wrong with a request that an agent would run, for people"""
  from .api.tuning import selected_batches, check_tuning_search
  errors = []
  label = str(data.get('batch_label') or '').strip()
  if not label:
    errors.append("Give a name to the batch.")
  elif label in RESERVED_LABELS:
    errors.append(f"Name the batch something else than '{label}': it is the CI's, and an agent's runs would replace its results.")
  _, batch_errors = selected_batches(data)
  errors += batch_errors
  errors += check_tuning_search(data.get('tuning_search') or {})
  return errors


def takes_server_batches(project_id: str) -> bool:
  """Whether an agent of the project that is online also runs batches that aren't its commit's (`--server-batches`)"""
  now = utcnow()
  return any(is_online(t, now) and ((t.data or {}).get('agent') or {}).get('server_batches') for t in agent_tokens(project_id))


# what a request carries of batches files, at most
BATCHES_FILES_MAX, BATCHES_FILES_SIZE = 20, 1_000_000


def batches_files_of(project_id: str, data: dict) -> list:
  """
  The batches files a request brings an agent, as data: those people keep in QA-Board for the project (`groups`: the
  shared one, the requester's), then those sent with the request (read last, they win). The agent uses them only
  when who runs it asked (`--server-batches`).
  """
  from .api.tuning import get_groups_path
  files = []
  for group in list(data.get('groups') or [])[:BATCHES_FILES_MAX]:
    try:
      path = get_groups_path(project_id, name=group, create=False)
      if path.exists() and path.stat().st_size <= BATCHES_FILES_SIZE:
        files.append({"path": f"qaboard/{group}.yml", "content": path.read_text(encoding='utf-8', errors='replace')})
    except (ValueError, OSError):
      continue
  for file in list(data.get('batches_files') or [])[:BATCHES_FILES_MAX]:
    if isinstance(file, dict) and isinstance(file.get('content'), str) and len(file['content']) <= BATCHES_FILES_SIZE:
      files.append({"path": str(file.get('path') or 'sent.yaml')[:200], "content": file['content']})
  return files[:BATCHES_FILES_MAX]


def waiting_of(user_id: int, project_id: str) -> int:
  from .models import BatchRequest
  return BatchRequest.query.filter(BatchRequest.requested_by_id == user_id, BatchRequest.project_id == project_id,
                                   BatchRequest.status == WAITING).count()


def repository_of(ci_commit) -> dict:
  """Where the agent finds the commit: what the project says of its repository. The agent checks it against its own list."""
  from . import projects
  project = ci_commit.project
  config = ((project.data or {}).get('qatools_config') or {}).get('project') or {}
  root = ((project.data or {}).get('git') or {}).get('path_with_namespace') or (projects.default_repo(project.id) or {}).get('repo_path') or project.id
  root = str(root).strip('/')
  subdir = project.id[len(root):].strip('/') if project.id == root or project.id.startswith(root + '/') else ''
  return {"url": config.get('url') if isinstance(config.get('url'), str) else None, "path": root, "subdir": subdir}


def create_request(ci_commit, batch, data: dict, user, command_id: str):
  """The request of a batch, waiting for an agent, in the session: the caller commits"""
  from backend.database import db_session
  from .models import BatchRequest
  from .api.tuning import selected_batches
  names, _ = selected_batches(data)
  request = BatchRequest(
    id=command_id, project_id=ci_commit.project_id, batch_id=batch.id, hexsha=ci_commit.hexsha, status=WAITING,
    requested_by_id=user.id, created_at=utcnow(),
    request={
      "batch_label": str(data['batch_label']).strip(), "batches": names,
      "platform": str(data['platform']) if data.get('platform') else None,
      "tuning_search": data.get('tuning_search') or {},
      "overwrite": data.get('overwrite') in ("on", True),
      # batches that aren't the commit's: kept in QA-Board, or sent for this run. Used by agents that take them.
      **({"batches_files": files} if (files := batches_files_of(ci_commit.project_id, data)) else {}),
      # the agent asked for by name (`run_on: agent:<name>`): only it takes the request
      **({"agent": named(data.get('run_on'))} if named(data.get('run_on')) else {}),
      # they don't want emails about it, e.g. a script (notifications/batches.py notify_expired)
      **({"notify": False} if data.get('notify', 'email') not in ('email', True) else {}),
    },
  )
  db_session.add(request)
  return request


# the biggest search we keep for a tuning (the agent sends none above it: qaboard/agent.py)
JOURNAL_MAX = 2_000_000


def previous_journal(request) -> Optional[str]:
  """
  The search of the same automated tuning (project, commit, label, platform) as its latest request that sent one
  left it: what this one continues. None for a first one, and for other batches.
  """
  from .models import BatchRequest
  if not is_optimization(request):
    return None
  earlier = BatchRequest.query.filter(
    BatchRequest.project_id == request.project_id, BatchRequest.hexsha == request.hexsha, BatchRequest.batch_id == request.batch_id,
    BatchRequest.id != request.id, BatchRequest.journal.isnot(None),
  ).order_by(BatchRequest.created_at.desc()).limit(20).all()
  wanted = (request.request or {}).get('platform')
  return next((r.journal for r in earlier if is_optimization(r) and (r.request or {}).get('platform') == wanted), None)


def is_optimization(request) -> bool:
  """An automated tuning: the agent runs `qa optimize`, which starts a batch per evaluation"""
  return ((request.request or {}).get('tuning_search') or {}).get('search_type') == 'optimize'


def _update_submission(request, **fields):
  """What people see of the request: the batch's submission"""
  from backend.database import db_session
  from sqlalchemy.orm.attributes import flag_modified
  from .models import Batch
  batch = db_session.get(Batch, request.batch_id)
  if batch is None:
    return
  submissions = (batch.data or {}).get('submissions') or {}
  if request.id not in submissions:
    return
  submissions[request.id] = {**submissions[request.id], **fields}
  batch.data = {**(batch.data or {}), "submissions": submissions}
  flag_modified(batch, "data")


def end(request, status: str, message: Optional[str] = None, exit_code: Optional[int] = None):
  """The request is over: its submission says so, its token doesn't work anymore unless its runs go on (done)"""
  request.status, request.message, request.exit_code = status, message, exit_code
  _update_submission(request, status={DONE: 'done', STOPPED: 'stopped'}.get(status, 'failed'), agent_status=status,
                     **({"error": message} if message else {}), **({"exit_code": exit_code} if exit_code is not None else {}))
  # (`qa optimize` waits for its runs: nothing goes on after it)
  if status != DONE or is_optimization(request):
    from backend.database import db_session
    from . import tokens as tokens_lib
    db_session.commit()
    tokens_lib.revoke_batch_tokens([request.id], reason=f"its request {status}")


def stop_batch(batch_id: int, by: Optional[str] = None) -> int:
  """
  The batch was stopped (Batch.stop): its requests that wait or run end as stopped. Waiting ones are never given;
  the agent of a running one learns it at its next report (every few seconds) and stops what it runs. Returns how
  many. The caller commits.
  """
  from .models import BatchRequest
  requests = BatchRequest.query.filter(BatchRequest.batch_id == batch_id, BatchRequest.status.in_((WAITING, CLAIMED, RUNNING))).all()
  for request in requests:
    end(request, STOPPED, f"Stopped{f' by {by}' if by else ''} from QA-Board.")
  return len(requests)


def log_of(request_id: str):
  """(project, the end of the driver's output) of a request, or None"""
  from .models import BatchRequest
  request = BatchRequest.query.filter(BatchRequest.id == request_id).one_or_none()
  return (request.project_id, request.log or '') if request is not None else None


def wait_minutes(project_id: str) -> int:
  """How long the project's batches wait while no agent can take them: what its owners set, else the server's. 0: forever"""
  from backend.database import db_session
  from .project_settings import agents_settings
  from .settings import setting
  own = (agents_settings(db_session, project_id) or {}).get('wait_minutes')
  return own if own is not None else setting('agents.wait_minutes')


def said(minutes: int) -> str:
  """In the biggest unit that fits: 90 minutes, 2 hours, 1 day"""
  for unit, size in (('day', 24 * 60), ('hour', 60), ('minute', 1)):
    if minutes % size == 0:
      return f"{minutes // size} {unit}{'' if minutes == size else 's'}"
  raise AssertionError(minutes)


def _end_if(request, still: Sequence, status: str, message: str) -> bool:
  """Ends the request unless an agent or another process changed it meanwhile (`still`: what must be true): whether it did"""
  from backend.database import db_session
  from .models import BatchRequest
  # the row is locked until end() commits: an agent that claims it then sees it ended
  if not BatchRequest.query.filter(BatchRequest.id == request.id, *still).update({"status": status}, synchronize_session=False):
    db_session.rollback()
    return False
  end(request, status, message)
  return True


def expire_stale(now: Optional[datetime.datetime] = None) -> List[str]:
  """
  Requests end when no agent that could take them was online for as long as their project lets them wait, and when
  their agent went silent. Called by the jobs worker, since there may be no agent left to ask, and when agents ask.
  Returns the ids of those that expired, for tell_expired. Commits.
  """
  from backend.database import db_session
  from .audit import system_audit
  from .models import BatchRequest
  now = now or utcnow()
  expired = []
  waits: dict = {}
  agents_of: dict = {}
  for request in BatchRequest.query.filter(BatchRequest.status == WAITING).order_by(BatchRequest.created_at).all():
    project_id, asked_of = request.project_id, (request.request or {}).get('agent')
    if project_id not in waits:
      waits[project_id] = wait_minutes(project_id)
    minutes = waits[project_id]
    if not minutes or request.created_at >= now - datetime.timedelta(minutes=minutes):
      continue
    if project_id not in agents_of:
      agents_of[project_id] = [t for t in agent_tokens(project_id) if runs_batches(t)]
    takers = [t for t in agents_of[project_id] if asked_of in (None, t.name)]
    # an agent that is busy is online: its queue isn't a reason to expire. It just left: we wait for it from then on.
    seen = max((s for s in map(seen_at, takers) if s is not None), default=request.created_at)
    if any(is_online(t, now) for t in takers) or seen >= now - datetime.timedelta(minutes=minutes):
      continue
    if workflow := (request.request or {}).get('dispatched'):
      message = (f"The CI job that should run it ({workflow}) didn't ask for work in {said(minutes)}: look at its run in your CI "
                 "(did it start? does it have the agent's token and QA-Board's address?), and start the batch again.")
    else:
      message = f"No agent of {project_id} asked for work in {said(minutes)}: start one (`qa agent run`) and start the batch again."
    system_audit('batch.expire', label='agents', target_type='batch', target_id=request.batch_id, target_label=(request.request or {}).get('batch_label'),
                 project_id=project_id, meta={"commit": request.hexsha, "command_id": request.id, "waited_minutes": minutes})
    if _end_if(request, [BatchRequest.status == WAITING], EXPIRED, message):
      expired.append(request.id)
  silent_since = now - SILENT_AFTER
  claimed = (CLAIMED, RUNNING)
  for request in BatchRequest.query.filter(BatchRequest.status.in_(claimed), BatchRequest.reported_at < silent_since).all():
    _end_if(request, [BatchRequest.status.in_(claimed), BatchRequest.reported_at < silent_since], FAILED,
            f"The agent {request.agent} said nothing for {said(int(SILENT_AFTER.total_seconds() // 60))}: its machine stopped, or lost the server.")
  db_session.commit()
  return expired


def tell_expired(request_ids: Sequence[str]):
  """Emails who started these batches that they never ran. It takes seconds: not in a request"""
  from backend.database import db_session
  from .notifications.batches import notify_expired
  for request_id in request_ids:
    try:
      notify_expired(db_session, request_id)
    except Exception as e:
      # the batch says it too: the email is a bonus
      db_session.rollback()
      logger.warning("Could not email that the batch request %s expired: %s: %s", request_id, type(e).__name__, e)


def requester_may_still(request) -> Optional[str]:
  """Why who asked can't start batches in the project anymore, or None"""
  from backend.database import db_session
  from .models import User
  from .access import authorize
  from .actor import Actor
  user = db_session.get(User, request.requested_by_id) if request.requested_by_id else None
  if user is None or user.status != 'active':
    return "Who asked for this batch doesn't have an account here anymore."
  if not authorize(Actor(user), 'runs.act', request.project_id).allowed:
    return f"{user.user_name} can't start batches in {request.project_id} anymore."
  return None


def claim(token, info: dict, others: Sequence[Callable] = (), first: Sequence[Callable] = ()) -> Optional[dict]:
  """
  What the agent does next, claimed for it, with what it needs to run it (and its token, the only time it is shown):
  what the first of `first` claims for it (api/agents.py: params_agents.claim, someone waits for those); else the
  oldest batch waiting that its token covers; else what the first of `others` claims (export_agents.claim, the
  exports to write in its folders). They're called as `claims(token, info, now)`, and commit. None when
  there is nothing to do. Commits.
  """
  from backend.database import db_session
  from . import background
  global _expired_at
  now = utcnow()
  # Before it counts as online: what waited too long for it to come back isn't started, days late. (Agents ask every
  # few seconds: once in a while is enough for those that were online, in each process)
  if _expired_at is None or now - _expired_at >= EXPIRE_EVERY or not is_online(token, now):
    _expired_at = now
    if expired := expire_stale(now):
      background.submit(('batches-expired', *expired), lambda: tell_expired(expired))
  mark_seen(token, info)
  db_session.commit()
  if info.get('busy'):
    return None
  batches = [lambda token, info, now: claim_batch(token, now)] if runs_batches(info) else []
  for claims in (*first, *batches, *others):
    if (claimed := claims(token, info, now)) is not None:
      return claimed
  return None


def claim_batch(token, now: datetime.datetime) -> Optional[dict]:
  """The oldest batch request waiting that the agent's token covers, claimed for it (see claim). Commits."""
  from backend.database import db_session
  from .models import BatchRequest, CiCommit, User
  from . import tokens as tokens_lib
  from .actor import Actor
  from .audit import audit
  # this agent's projects among those with something waiting: other teams' queues, however long, aren't read
  projects = [p for (p,) in db_session.query(BatchRequest.project_id).filter(BatchRequest.status == WAITING).distinct().all() if covers(token, p)]
  if not projects:
    return None
  waiting = (BatchRequest.query.filter(BatchRequest.status == WAITING, BatchRequest.project_id.in_(projects))
             .order_by(BatchRequest.created_at, BatchRequest.id).limit(200).all())
  for request in waiting:
    if not covers(token, request.project_id):
      continue
    # asked of another agent by name, or given back by this one
    if (request.request or {}).get('agent') not in (None, token.name) or token.name in ((request.request or {}).get('declined') or {}):
      continue
    if problem := requester_may_still(request):
      end(request, FAILED, problem)
      db_session.commit()
      continue
    ci_commit = CiCommit.query.filter(CiCommit.project_id == request.project_id, CiCommit.hexsha == request.hexsha).first()
    if ci_commit is None:
      end(request, FAILED, "QA-Board doesn't know this commit anymore.")
      db_session.commit()
      continue
    user = db_session.get_one(User, request.requested_by_id)  # requester_may_still found them
    # one agent gets it: whoever changes the row first, the others see no row to change
    claimed = BatchRequest.query.filter(BatchRequest.id == request.id, BatchRequest.status == WAITING).update({
      "status": CLAIMED, "claim_id": uuid.uuid4().hex, "claimed_at": now, "reported_at": now,
      "agent_token_id": token.id, "agent": token.name,
    }, synchronize_session=False)
    if not claimed:
      db_session.rollback()
      continue
    db_session.commit()
    db_session.refresh(request)
    label = request.request['batch_label']
    # the requester's, for this commit and this batch only: revoked when the batch stops or ends (tokens.batch_allows)
    _, secret = tokens_lib.mint(
      user, name=f"Batch {request.id[:8]} of {request.project_id}", scopes=['read', 'ingest'], kind='batch',
      projects=[request.project_id], expires_at=now + datetime.timedelta(days=30), idle_expiry_days=1, created_by=user,
      actor=Actor(user), data={"command_id": request.id, "project": request.project_id, "commit": request.hexsha, "batch": label, "agent": token.name,
                                # `qa optimize` also writes its iterations' batches, "<label>|iter<N>" (tokens.batch_allows)
                                **({"optimize": True} if is_optimization(request) else {}),
                                # a redo only changes the runs it does again (tokens.run_allowed)
                                **({"runs": request.request['run_ids']} if isinstance(request.request.get('run_ids'), list) else {})},
    )
    _update_submission(request, status='submitted', agent=token.name, agent_status=CLAIMED)
    audit('batch.claim', 'batch', request.batch_id, label, project_id=request.project_id, actor=Actor(token.user, token),
          meta={"commit": request.hexsha, "command_id": request.id, "agent": token.name, "requested_by": user.user_name})
    db_session.commit()
    return {
      "id": request.id, "claim_id": request.claim_id, "project": request.project_id, "commit": request.hexsha,
      "repository": repository_of(ci_commit), "requested_by": user.user_name, "token": secret,
      # (what we noted for ourselves isn't the agent's)
      **{k: v for k, v in request.request.items() if k not in OURS},
      # an automated tuning started again continues its search, whichever agent ran it before
      **({"journal": journal} if (journal := previous_journal(request)) else {}),
    }
  db_session.commit()
  return None


def decline(request, token, message: str):
  """
  The agent that claimed the request isn't the one to run it (its repositories, its branches, who it runs as): the
  request waits again for the project's other agents, and fails with what this one said when none is left. The
  token minted for the claim is revoked. The caller commits.
  """
  from backend.database import db_session
  from sqlalchemy.orm.attributes import flag_modified
  from . import tokens as tokens_lib
  declined = {**((request.request or {}).get('declined') or {}), token.name: message}
  request.request = {**(request.request or {}), "declined": declined}
  flag_modified(request, "request")
  db_session.commit()
  tokens_lib.revoke_batch_tokens([request.id], reason="its agent gave the request back")
  asked_of = request.request.get('agent')
  now = utcnow()
  others = [t for t in agent_tokens(request.project_id) if t.name not in declined and is_online(t, now) and runs_batches(t) and asked_of in (None, t.name)]
  if not others:
    names = ", ".join(declined)
    end(request, FAILED, message if len(declined) == 1 else f"None of the project's agents runs it ({names}). The last one said: {message}")
    return
  request.status, request.claim_id, request.agent, request.agent_token_id, request.claimed_at = WAITING, None, None, None, None
  _update_submission(request, status='submitting', agent=None, agent_status=WAITING)


class ReportError(Exception):
  def __init__(self, message: str, status: int = 400, reason: Optional[str] = None):
    super().__init__(message)
    self.status, self.reason = status, reason


def report(token, request_id: str, body: dict) -> dict:
  """What the agent says of a request it claimed: {claim_id, status, exit_code?, message?, log?}. Commits."""
  from backend.database import db_session
  from .models import BatchRequest
  request = BatchRequest.query.filter(BatchRequest.id == request_id).with_for_update().one_or_none()
  # the same answer whether it exists or is another agent's
  if request is None or request.agent_token_id != token.id or not body.get('claim_id') or body.get('claim_id') != request.claim_id:
    raise ReportError("This isn't a request this agent claimed.", 404, 'not_claimed')
  status = body.get('status')
  if status not in REPORTED:
    raise ReportError(f"`status` is one of: {', '.join(REPORTED)}")
  if request.status in ENDED:
    # e.g. it failed for silence and the agent came back: it stops what it runs
    return {"status": request.status, "stop": True}
  if status == DECLINED:
    decline(request, token, str(body['message'])[:2000] if body.get('message') else "The agent doesn't run it.")
    db_session.commit()
    return {"status": request.status, "stop": True}
  mark_seen(token, {**((token.data or {}).get('agent') or {}), "busy": status == RUNNING})
  request.reported_at = utcnow()
  if isinstance(body.get('log'), str):
    request.log = body['log'][-LOG_TAIL:]
  if isinstance(body.get('journal'), str) and is_optimization(request) and len(body['journal']) <= JOURNAL_MAX:
    request.journal = body['journal']
  message = str(body['message'])[:2000] if body.get('message') else None
  exit_code = body.get('exit_code') if isinstance(body.get('exit_code'), int) and not isinstance(body.get('exit_code'), bool) else None
  if status == RUNNING:
    request.status = RUNNING
    _update_submission(request, agent_status=RUNNING)
  else:
    end(request, status, message, exit_code)
  db_session.commit()
  return {"status": request.status, "stop": False}


def of_project(project_id: str, limit: int = 20) -> List[dict]:
  from .models import BatchRequest
  rows = BatchRequest.query.filter(BatchRequest.project_id == project_id).order_by(BatchRequest.created_at.desc()).limit(limit).all()
  return [{
    "id": r.id, "status": r.status, "commit": r.hexsha, "batch_label": (r.request or {}).get('batch_label'), "agent": r.agent,
    "created_at": r.created_at.isoformat() + 'Z', "message": r.message, "exit_code": r.exit_code,
  } for r in rows]
