"""
Batches run by a CI job, for projects without an agent of their own online (docs/design/batch-agents.md, step 4).

A project's owners (or a folder's) say which workflow of their repository runs `qa agent run --once`. When a batch
waits and no agent of the project is online, we start that workflow: its job asks for the batch like any agent, with
the agent's token it has as a CI secret. Nothing about the batch goes through the CI: we send it no input.

- GitHub Actions (`workflow_dispatch`), on github.com or a GitHub host the admins configured: the token is only
  ever sent to that host's API. The token that starts the workflow is the project's (encrypted, never sent back),
  else the server's own for that host, when the admins let the server start CI jobs (`actions.ci_jobs`).
- GitLab CI (a pipeline started with a *pipeline trigger token*, which can do nothing else), on gitlab.com or a
  GitLab host the admins configured. The pipeline gets one variable, `QABOARD_AGENT=1`: the project's
  .gitlab-ci.yml runs its agent job for it. Always the project's token: we can't check it before the first batch.
"""
import re
import logging
from typing import TYPE_CHECKING, Optional, Tuple

from . import encryption
from .clock import utcnow

if TYPE_CHECKING:
  from .models import AgentDispatch

logger = logging.getLogger(__name__)

GITHUB = 'https://github.com'
GITLAB = 'https://gitlab.com'
PROVIDERS = {'github': GITHUB, 'gitlab': GITLAB}
REPO = re.compile(r'[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}')
# GitLab projects can be in groups of groups
GITLAB_PROJECT = re.compile(r'[A-Za-z0-9_.-]{1,100}(/[A-Za-z0-9_.-]{1,100}){1,10}')
# what the pipeline we start is told, for the project's .gitlab-ci.yml to run its agent job (and only it)
GITLAB_VARIABLE = 'QABOARD_AGENT'
# a workflow's file name, or its id
WORKFLOW = re.compile(r'[A-Za-z0-9_.-]{1,200}\.ya?ml|\d{1,20}')
REF = re.compile(r'[A-Za-z0-9_.-][A-Za-z0-9_./-]{0,200}')


class DispatchError(Exception):
  def __init__(self, message: str, status: int = 400):
    super().__init__(message)
    self.status = status


def for_project(project_id: str):
  """The dispatch of the project: its own, else its closest folder's"""
  from .models import AgentDispatch
  parts = project_id.strip('/').split('/')
  prefixes = ['/'.join(parts[:n]) for n in range(len(parts), 0, -1)]
  rows = {row.project: row for row in AgentDispatch.query.filter(AgentDispatch.project.in_(prefixes)).all()}
  return next((rows[p] for p in prefixes if p in rows), None)


def _server_host(url: str, provider: str = 'github'):
  """The GitHub (or GitLab) host the admins configured at this URL, None if they didn't"""
  from .git_hosts import git_hosts
  try:
    host = git_hosts.find(url, type=provider)
  except Exception:  # hosts' configuration problems are the admins' to read, elsewhere
    return None
  return host if host is not None and host.type == provider else None


def label(row) -> str:
  """What we start, for people: qaboard-agent.yml of acme/app, a pipeline of acme/app"""
  return f"a pipeline of {row.repo}" if row.provider == 'gitlab' else f"{row.workflow} of {row.repo}"


def host_of(row, token: Optional[str] = None):
  """
  (the host to call with the token that starts the workflow, None) or (None, why we can't), for people.
  `token`: the project's, not saved yet.
  """
  from .git_hosts.github import GitHubHost
  from .server_actions import enabled
  if token is None and row.secret_encrypted:
    try:
      token = encryption.decrypt(row.secret_encrypted)
    except Exception:
      return None, "The token saved for the workflow can't be read anymore (the server's encryption key changed): save it again."
  if row.provider == 'gitlab':
    from .git_hosts.gitlab import GitLabHost
    configured = _server_host(row.host, 'gitlab')
    if configured is None and row.host != GITLAB:
      return None, f"{row.host} isn't a GitLab host this server knows: ask its administrators to add it."
    if not token:
      return None, "Give a pipeline trigger token of the project (GitLab: Settings > CI/CD > Pipeline trigger tokens)."
    return GitLabHost(configured.url if configured else GITLAB, token=token, api_url=configured.api_url if configured else None), None
  configured = _server_host(row.host)
  if configured is None and row.host != GITHUB:
    return None, f"{row.host} isn't a GitHub host this server knows: ask its administrators to add it."
  if token:
    # the host's own addresses, never the project's: the token only goes there
    return GitHubHost(configured.url if configured else GITHUB, token=token, api_url=configured.api_url if configured else None), None
  if configured is None or not configured.token:
    return None, f"Give a token that starts the workflow: this server has none for {row.host}."
  if not enabled('ci_jobs'):
    return None, "Give a token that starts the workflow: this server's administrators don't let it start CI jobs with its own."
  return configured, None


def describe(row) -> dict:
  """For the project's people: never the token"""
  iso = lambda d: d.isoformat() + 'Z' if d else None
  return {
    "project": row.project, "provider": row.provider, "host": row.host, "repo": row.repo, "workflow": row.workflow, "ref": row.ref,
    "token": "project" if row.secret_encrypted else "server", "label": label(row),
    "updated_at": iso(row.updated_at), "dispatched_at": iso(row.dispatched_at), "last_status": row.last_status,
  }


def available(project_id: str) -> Optional[dict]:
  """The dispatch that would run a batch of the project now, None without one that can"""
  row = for_project(project_id)
  if row is None or host_of(row)[0] is None:
    return None
  return describe(row)


def send_form(url: str, data: dict):
  """POSTs a form to a git host's API, with no credential but what the form has (GitLab's trigger tokens)"""
  from .git_hosts.base import request_keeping_credentials_on_host
  return request_keeping_credentials_on_host('POST', url, data=data, timeout=20)


def _problem(response, gitlab: bool = False) -> str:
  try:
    message = response.json().get('message') or ''
    if isinstance(message, dict):
      # GitLab's {"base": ["Reference not found"]}
      message = ', '.join(str(text) for texts in message.values() for text in (texts if isinstance(texts, list) else [texts]))
    detail = str(message)[:200]
  except Exception:
    detail = ''
  if gitlab:
    hints = {
      400: "the branch doesn't exist, or its .gitlab-ci.yml has no job for this pipeline (a job with `rules: - if: $QABOARD_AGENT`)",
      401: "the trigger token isn't valid", 403: "the trigger token isn't valid for this project",
      404: "no such project, or the trigger token isn't one of its own",
    }
    hint = hints.get(response.status_code, '')
    return f"HTTP {response.status_code}" + (f": {hint}" if hint else '') + (f" ({detail})" if detail else '')
  hints = {
    401: "the token isn't valid",
    403: "the token can't do this: it needs the repository's Actions permission (read and write)",
    404: "not found, or the token doesn't see it",
    422: "the workflow needs an `on: workflow_dispatch` trigger on that branch, without required inputs",
  }
  hint = hints.get(response.status_code, '')
  return f"HTTP {response.status_code}" + (f": {hint}" if hint else '') + (f" ({detail})" if detail else '')


def save(project: str, body: dict, user) -> "Tuple[AgentDispatch, bool]":
  """
  Sets the project's (or folder's) dispatch from {repo, workflow, ref?, host?, token?}, after checking with the host
  that the workflow is there. Without `token`, the saved one is kept when the host and repository are the same.
  (row, created). Raises DispatchError. The caller audits and commits.
  """
  from backend.database import db_session
  from .models import AgentDispatch
  text = lambda key: body[key].strip() if isinstance(body.get(key), str) else ''
  repo, workflow, ref, token = text('repo'), text('workflow'), text('ref'), text('token')
  provider = text('provider') or 'github'
  if provider not in PROVIDERS:
    raise DispatchError("`provider`: github (GitHub Actions) or gitlab (GitLab CI).")
  host_url = (text('host') or PROVIDERS[provider]).rstrip('/')
  if provider == 'gitlab':
    workflow = ''
    if not GITLAB_PROJECT.fullmatch(repo):
      raise DispatchError("`repo`: the GitLab project's path, like acme/camera/app.")
    if not ref:
      raise DispatchError("`ref`: the branch the pipeline runs on, like main.")
  else:
    if not REPO.fullmatch(repo):
      raise DispatchError("`repo`: the repository of the workflow, like acme/app.")
    if not WORKFLOW.fullmatch(workflow):
      raise DispatchError("`workflow`: the workflow's file name in .github/workflows/, like qaboard-agent.yml.")
  if ref and (not REF.fullmatch(ref) or '..' in ref):
    raise DispatchError("`ref`: the branch whose workflow file is used, like main.")
  row = AgentDispatch.query.filter(AgentDispatch.project == project).one_or_none()
  created = row is None
  keeps_token = not created and not token and row.secret_encrypted and (row.provider, row.host, row.repo) == (provider, host_url, repo)
  probe = AgentDispatch(project=project, provider=provider, host=host_url, repo=repo, workflow=workflow, ref=ref or 'main',
                        secret_encrypted=row.secret_encrypted if keeps_token else None)
  if token and not encryption.can_encrypt():
    raise DispatchError("This server can't keep secrets (it has no encryption key): ask its administrators.", 409)
  host, problem = host_of(probe, token=token or None)
  if host is None:
    raise DispatchError(problem or "No host")
  r = None
  try:
    if provider == 'gitlab':
      # a trigger token starts pipelines and reads nothing: it is checked by the first batch
      pass
    elif not ref:
      r = host.api('GET', f"/repos/{repo}", timeout=15)
      if not r.ok:
        raise DispatchError(f"GitHub doesn't show {repo} to this token: {_problem(r)}.")
      ref = str(r.json().get('default_branch') or 'main')
    if provider == 'github':
      r = host.api('GET', f"/repos/{repo}/actions/workflows/{workflow}", timeout=15)
  except DispatchError:
    raise
  except Exception as e:
    raise DispatchError(f"Could not reach {host_url}: {e}", 502)
  if r is not None and not r.ok:
    raise DispatchError(f"GitHub doesn't show the workflow {workflow} of {repo}: {_problem(r)}.")
  if r is not None and r.json().get('state') not in (None, 'active'):
    raise DispatchError(f"The workflow {workflow} of {repo} is disabled on GitHub: enable it there.")
  if created:
    row = AgentDispatch(project=project, created_by_id=user.id if user is not None else None, created_at=utcnow())
    db_session.add(row)
  row.provider, row.host, row.repo, row.workflow, row.ref, row.updated_at = provider, host_url, repo, workflow, ref, utcnow()
  if token:
    row.secret_encrypted = encryption.encrypt(token)
  elif not keeps_token:
    row.secret_encrypted = None
  return row, created


def dispatch(request) -> Optional[str]:
  """
  Starts the workflow that will run the request. None when the host accepted, else why not, for who asked.
  Audited either way; the caller commits.
  """
  from .audit import audit
  from .server_actions import require
  row = for_project(request.project_id)
  if row is None:
    return f"No CI workflow runs the batches of {request.project_id}."
  host, problem = host_of(row)
  if host is None:
    return problem
  if not row.secret_encrypted:
    # the server's own credentials: what its administrators allow
    require('ci_jobs')
  gitlab = row.provider == 'gitlab'
  where = label(row) if gitlab else f"the workflow {row.workflow} of {row.repo}"
  service = "GitLab" if gitlab else "GitHub"
  meta = {"provider": row.provider, "repo": row.repo, "workflow": row.workflow, "ref": row.ref, "host": row.host, "command_id": request.id, "commit": request.hexsha,
          "uses": "project" if row.secret_encrypted else "server"}
  target = ('batch', request.batch_id, str((request.request or {}).get('batch_label') or '')[:200])
  try:
    # https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event
    # no inputs: the job asks us for the batch, with its agent's token
    if gitlab:
      # https://docs.gitlab.com/ci/triggers/: the trigger token goes in the form, with no other credential
      from urllib.parse import quote
      r = send_form(f"{host.api_url}/projects/{quote(row.repo, safe='')}/trigger/pipeline",
                    {"token": host.token, "ref": row.ref, f"variables[{GITLAB_VARIABLE}]": "1"})
    else:
      r = host.api('POST', f"/repos/{row.repo}/actions/workflows/{row.workflow}/dispatches", json={"ref": row.ref}, timeout=20)
    problem = None if r.ok else f"{service} didn't start {where}: {_problem(r, gitlab)}."
    status_code = r.status_code
  except Exception as e:
    logger.warning("Could not start %s: %s", where, e)
    problem, status_code = f"Could not reach {row.host} to start {where}: {str(e)[:200]}", None
  row.dispatched_at = utcnow()
  row.last_status = problem or "started"
  audit('batch.dispatch', *target, project_id=request.project_id, meta={
    **meta, "status": "refused" if problem else "started", **({"status_code": status_code} if status_code else {}),
    **({"error": problem[:300]} if problem else {}),
  })
  return problem


def delete(project: str) -> bool:
  from backend.database import db_session
  from .models import AgentDispatch
  row = AgentDispatch.query.filter(AgentDispatch.project == project).one_or_none()
  if row is None:
    return False
  db_session.delete(row)
  return True


def stored_secrets():
  """For `qaboard-admin encryption rotate` and its status (backend/encryption.py)"""
  from .models import AgentDispatch
  for row in AgentDispatch.query.filter(AgentDispatch.secret_encrypted.isnot(None)).all():
    def replace(value, row=row):
      row.secret_encrypted = value
    yield encryption.StoredSecret('agent_dispatch', f"CI of {row.project} ({row.repo}): token", row.secret_encrypted, replace)
