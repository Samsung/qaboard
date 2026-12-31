"""
Parameters agents describe: where a project's batches run on its team's machines (`qa agent run`, agents.py), the
server has neither the commit's code nor its inputs. The tuning form's question (api/tuning_params.py) waits here for
an agent, which runs `qa batch --list-params` in its own checkout and sends the answer: params_answers.py keeps it.

- A question is a value in Redis, not a row like a batch's request: nobody needs it once the form is closed. It
  ends by itself when nobody asks for it anymore (ASKED_SECONDS) or its agent goes silent (agents.SILENT_AFTER). Its
  id is the answer's key: people who ask the same share it.
- Agents say they answer them (`params` when they ask for work: older ones, and `--once` jobs, don't), and are given
  questions before batches: they're short, and someone is waiting.
- Same trust as for batches: we send data, the agent's own lists decide what it runs. Its token reads what the batch's
  runs would, as who asked, and sends no result.
"""
import datetime
import logging
import time
import uuid
from types import SimpleNamespace
from typing import Optional

from qaboard.params_contract import check_description

from . import agents, hybrid_cache, params_answers

logger = logging.getLogger(__name__)

QUESTION, WAITING, LAST = 'params:question:{}', 'params:waiting', 'params:last:{}'
# a question nobody asked again for this long isn't given to agents: the form asks every few seconds
ASKED_SECONDS = 45
CLAIMED_SECONDS = int(agents.SILENT_AFTER.total_seconds())
# questions of a person waiting for agents
MAX_WAITING = 5
# questions looked at when an agent asks for work
MAX_LISTED = 200
TOKEN_LIFETIME = datetime.timedelta(hours=2)


class TooMany(Exception):
  pass


def answering(project_id: str, run_on=None) -> list:
  """The tokens of the agents online that would answer a question of the project (the one asked for by name, if any)"""
  name, now = agents.named(run_on), agents.utcnow()
  return [t for t in agents.agent_tokens(project_id)
          if name in (None, t.name) and agents.is_online(t, now) and agents.runs_batches(t) and ((t.data or {}).get('agent') or {}).get('params') is True]


def _read(id: str) -> Optional[dict]:
  return params_answers.load(QUESTION.format(id))


def _write(question: dict, seconds: int, only_new: bool = False) -> bool:
  return params_answers.save(QUESTION.format(question['id']), question, seconds, only_new=only_new)


def _delete(id: str) -> None:
  params_answers.in_redis(lambda client: client.delete(QUESTION.format(id)))


def _waiting() -> list:
  """The ids of the questions that wait, oldest first"""
  found = params_answers.in_redis(lambda client: client.zrange(WAITING, 0, MAX_LISTED - 1), default=[])
  return [id.decode() if isinstance(id, bytes) else id for id in found]


def _queue(id: str) -> None:
  params_answers.in_redis(lambda client: client.zadd(WAITING, {id: time.time()}, nx=True))


def _unqueue(id: str) -> bool:
  """Whether it was waiting: of several agents that take it, one gets True"""
  return bool(params_answers.in_redis(lambda client: client.zrem(WAITING, id)))


def ask(key: str, project_id: str, hexsha: str, user_id: int, data: dict) -> Optional[dict]:
  """
  The question `key`, waiting for an agent or answered by one: asked now if nobody did. None when Redis is down.
  `data`: {batches, changes, batches_files?, agent?}, what the agent gets. Raises TooMany.
  """
  question = _read(key)
  if question is None:
    if params_answers.kept(key) is not None:
      return {"status": agents.DONE}  # answered since the caller looked
    others = [q for q in map(_read, _waiting()) if q is not None]
    if sum(q['requested_by_id'] == user_id for q in others) >= MAX_WAITING:
      raise TooMany(f"{MAX_WAITING} questions of yours already wait for an agent of the project: wait for their answers.")
    question = {"id": key, "status": agents.WAITING, "project": project_id, "commit": hexsha, "requested_by_id": user_id, "declined": {}, "data": data}
    if not _write(question, ASKED_SECONDS, only_new=True):
      return _read(key)
  elif question['status'] == agents.WAITING:
    params_answers.in_redis(lambda client: client.expire(QUESTION.format(key), ASKED_SECONDS))
  else:
    return question
  # (again when it's there: whoever took it off the queue may have stopped before it said so)
  _queue(key)
  return question


def batches_turn(token) -> bool:
  """Whether the last thing the agent got was a question: a batch goes first then, or new questions could hold batches forever"""
  return bool(params_answers.in_redis(lambda client: client.delete(LAST.format(token.id))))


def claim(token, info: dict, now: datetime.datetime) -> Optional[dict]:
  """The oldest question the agent answers, claimed for it, with the token to answer it (agents.claim `first`). Commits."""
  from backend.database import db_session
  from .actor import Actor
  from .models import CiCommit, User
  from .tokens import mint
  if not info.get('params') or not agents.runs_batches(info):
    return None
  for id in _waiting():
    question = _read(id)
    if question is None or question['status'] != agents.WAITING:
      _unqueue(id)  # nobody asks for it anymore, or an agent has it
      continue
    project_id, data = question['project'], question['data']
    if data.get('agent') not in (None, token.name) or token.name in question['declined'] or not agents.covers(token, project_id):
      continue
    if not _unqueue(id):
      continue
    ci_commit = CiCommit.query.filter(CiCommit.project_id == project_id, CiCommit.hexsha == question['commit']).first()
    user = db_session.get(User, question['requested_by_id'])
    problem = agents.requester_may_still(SimpleNamespace(project_id=project_id, requested_by_id=question['requested_by_id']))
    if problem or ci_commit is None or user is None:
      _fail(question, problem or "QA-Board doesn't know this commit anymore.")
      continue
    claim_id = uuid.uuid4().hex
    # a batch's token that only reads: no `ingest` scope, no batch of its own (tokens.batch_allows). Its log is ours, below
    minted, secret = mint(
      user, name=f"Parameters of {project_id}", scopes=['read'], kind='batch', projects=[project_id], expires_at=now + TOKEN_LIFETIME,
      created_by=user, actor=Actor(user), audit_action=None,
      data={"command_id": claim_id, "project": project_id, "commit": ci_commit.hexsha, "agent": token.name, "params": True},
    )
    db_session.commit()
    _write({**question, "status": agents.CLAIMED, "claim_id": claim_id, "agent_token_id": token.id, "agent": token.name, "token_id": minted.id}, CLAIMED_SECONDS)
    params_answers.in_redis(lambda client: client.set(LAST.format(token.id), 1, ex=CLAIMED_SECONDS))
    logger.info("The agent %s describes the parameters of %s %s for %s", token.name, project_id, ci_commit.hexsha, user.user_name)
    return {
      "kind": "params", "id": id, "claim_id": claim_id, "project": project_id, "commit": ci_commit.hexsha,
      "repository": agents.repository_of(ci_commit), "requested_by": user.user_name, "token": secret,
      **{k: v for k, v in data.items() if k != 'agent'},
    }
  return None


def report(token, id: str, body: dict) -> dict:
  """
  What an agent says of a question it claimed: {claim_id, status, answer?, message?} => {status, stop}. `answer`, once
  done: what `qa batch --list-params` printed. Commits.
  """
  question = _read(id)
  if question is None and not hybrid_cache.redis_available():
    # not "it ended", which would stop the agent: it carries on, and tries its answer again
    raise agents.ReportError("QA-Board's cache (Redis) doesn't answer: try again.", status=503)
  if question is None or question.get('agent_token_id') != token.id or not body.get('claim_id') or question.get('claim_id') != body['claim_id']:
    # it ended (a silence), or never was this agent's: the same answer
    return {"status": agents.EXPIRED, "stop": True}
  status = body.get('status')
  if status not in agents.REPORTED:
    raise agents.ReportError(f"`status` is one of: {', '.join(agents.REPORTED)}")
  message = str(body['message'])[:2000] if body.get('message') else None
  if status == agents.RUNNING:
    _write({**question, "status": agents.RUNNING}, CLAIMED_SECONDS)
    return {"status": status, "stop": False}
  _revoke(question)
  if status == agents.DECLINED:
    _decline(question, token, message or "The agent doesn't run it.")
  elif status == agents.DONE:
    try:
      answer = check_description(body.get('answer'))
    except ValueError as e:
      _fail(question, f"The agent {token.name} sent something else than parameters: {e}.")
    else:
      params_answers.keep(id, answer, agents.utcnow().isoformat() + 'Z')
      if not answer["available"]:
        params_answers.remember_no_hook(question['project'], question['commit'])
      _delete(id)
  else:
    _fail(question, message or f"The agent {token.name} stopped before it answered.")
  return {"status": status, "stop": status == agents.DECLINED}


def _fail(question: dict, error: str) -> None:
  params_answers.keep_failure(question['id'], error, 500)
  _delete(question['id'])


def _decline(question: dict, token, message: str) -> None:
  """Another agent of the project may answer it: it waits again, and fails with this reason when there's none"""
  declined = {**question['declined'], token.name: message}
  if any(t.name not in declined for t in answering(question['project'], f"agent:{question['data']['agent']}" if question['data'].get('agent') else None)):
    _write({**{k: question[k] for k in ('id', 'project', 'commit', 'requested_by_id', 'data')}, "status": agents.WAITING, "declined": declined}, ASKED_SECONDS)
    _queue(question['id'])
  else:
    _fail(question, message)


def _revoke(question: dict) -> None:
  from backend.database import db_session
  from .models import Token
  # not audited, like its creation (tokens.clean_up deletes them)
  Token.query.filter(Token.id == question.get('token_id')).update({"revoked": True, "revoked_at": agents.utcnow()}, synchronize_session=False)
  db_session.commit()
