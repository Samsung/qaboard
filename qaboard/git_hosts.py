"""
Talks to the project's git host (GitLab, GitHub...) from the CI:
- `qa batch` sets a commit status with a link to the results,
- `qa check-bit-accuracy` asks it for the merge base in shallow clones (see `merge_base_of_host`), and can wait for the CI of the reference commit (see `lastest_successful_ci_commit`).

We find the host from the CI's environment (GitHub Actions, GitLab CI), else from qaboard.yaml's project.url,
using QABOARD_GIT_HOSTS like the server does: a JSON list of {type, url, token or token_env, api_url, hostnames},
or the path to a JSON/YAML file with the list, or a list (e.g. from YAML secrets or a site package).
We only use the github and gitlab hosts.
Tokens: GITHUB_TOKEN (GitHub Actions doesn't set it in the environment: workflows map it from secrets.GITHUB_TOKEN)
or GITHUB_ACCESS_TOKEN, GITLAB_ACCESS_TOKEN, or the hosts' `token`.
Like settings, they can come from the environment, the secrets files (QA_SECRETS, ~/.qaboard/secrets.yaml) or the site package.
"""
import os
import re
import json
import time
from collections.abc import Mapping
from functools import lru_cache
from urllib.parse import quote, urlparse

from . import ui
from .http_client import credentials_stay_on_host
from .site_config import site_config


class GitHostClient:
  """The API of a git host, for one repository."""
  type = 'generic'

  def __init__(self, url: str, api_url: str, repo: str, token: str | None):
    self.url = url.rstrip('/')
    self.api_url = api_url.rstrip('/')
    self.repo = repo # e.g. group/repo
    self.token = token

  def __repr__(self):
    return f"<{self.__class__.__name__} {self.url}/{self.repo}>"

  def headers(self) -> dict[str, str]:
    return {}

  def request(self, method, path, **kwargs):
    url = f"{self.api_url}{path}"
    with credentials_stay_on_host(url, self.headers()) as session:
      r = session.request(method, url, headers=self.headers(), timeout=60, **kwargs)
    r.raise_for_status()
    return r

  def update_status(self, commit_id: str, state: str, name: str, target_url: str, description: str):
    raise NotImplementedError

  def statuses(self, commit_id: str, ref: str | None = None) -> list[dict]:
    """The CI jobs of a commit, as [{name, status, allow_failure}] with GitLab's statuses: success, failed, canceled, running..."""
    raise NotImplementedError

  def merge_base(self, commit_id: str, reference: str) -> str | None:
    """The latest commit that both commits have in their history"""
    raise NotImplementedError


def gitlab_pipeline(commit_id: str, env: Mapping[str, str] | None = None) -> tuple[str, dict[str, str]]:
  """
  Where to post a commit's status to have it in the pipeline of this CI job, next to its jobs: (commit, parameters).
  Without the pipeline's id, GitLab takes the commit's newest pipeline, or makes one. It answers 404 when the commit isn't the pipeline's,
  or with a `ref` that isn't either: we send none, as no variable says it. Merge requests' pipelines are on refs/merge-requests/<iid>/head,
  or on the branch when they run in a fork, with the same variables.
  """
  env = os.environ if env is None else env
  pipeline, pipeline_commit = env.get('CI_PIPELINE_ID'), env.get('CI_COMMIT_SHA')
  # merged results pipelines run on a temporary merge commit, for the results of the branch's last one
  if not pipeline or not pipeline_commit or commit_id not in (pipeline_commit, env.get('CI_MERGE_REQUEST_SOURCE_BRANCH_SHA')):
    return commit_id, {}
  return pipeline_commit, {'pipeline_id': pipeline}


# What GitLab wants to post a status, besides the scope: a project's access token is often a Developer's
GITLAB_STATUS_HINT = "GITLAB_ACCESS_TOKEN needs the `api` scope, and a role that can push to the branch or merge into it: Developer, or Maintainer on a protected branch. CI_JOB_TOKEN can't post one"


class GitLab(GitHostClient):
  type = 'gitlab'

  def headers(self):
    return {'Private-Token': self.token} if self.token else {}

  @property
  def project_id(self):
    return quote(self.repo, safe='')

  def update_status(self, commit_id, state, name, target_url, description):
    # https://docs.gitlab.com/ee/api/commits.html#set-the-pipeline-status-of-a-commit
    pipeline: dict[str, str] = {}
    if os.environ.get('CI_PROJECT_PATH') == self.repo:
      commit_id, pipeline = gitlab_pipeline(commit_id)
    self.request('POST', f"/projects/{self.project_id}/statuses/{commit_id}", params={
      **pipeline,
      "state": state,
      "name": name,
      "target_url": target_url,
      "description": description,
    })

  def statuses(self, commit_id, ref=None):
    # https://docs.gitlab.com/ee/api/commits.html#list-the-statuses-of-a-commit
    params = {"per_page": 100, **({"ref": ref} if ref else {})}
    return self.request('GET', f"/projects/{self.project_id}/repository/commits/{commit_id}/statuses", params=params).json()

  def merge_base(self, commit_id, reference):
    # https://docs.gitlab.com/ee/api/repositories.html#merge-base
    return self.request('GET', f"/projects/{self.project_id}/repository/merge_base", params={"refs[]": [commit_id, reference]}).json().get('id')


class GitHub(GitHostClient):
  type = 'github'

  def headers(self):
    return {
      "Accept": "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      **({"Authorization": f"Bearer {self.token}"} if self.token else {}),
    }

  def update_status(self, commit_id, state, name, target_url, description):
    # https://docs.github.com/en/rest/commits/statuses#create-a-commit-status
    github_state = {'success': 'success', 'failed': 'failure', 'canceled': 'error'}.get(state, 'pending')
    self.request('POST', f"/repos/{self.repo}/statuses/{commit_id}", json={
      "state": github_state,
      "context": name,
      "target_url": target_url,
      "description": description[:140],
    })

  def statuses(self, commit_id, ref=None):
    # GitHub has commit statuses (like the one `qa batch` sets) and check runs (e.g. GitHub Actions jobs)
    # https://docs.github.com/en/rest/commits/statuses#get-the-combined-status-for-a-specific-reference
    combined = self.request('GET', f"/repos/{self.repo}/commits/{commit_id}/status", params={"per_page": 100}).json()
    statuses = [
      {"name": s['context'], "status": {'success': 'success', 'pending': 'pending'}.get(s['state'], 'failed')}
      for s in combined.get('statuses', [])
    ]
    # https://docs.github.com/en/rest/checks/runs#list-check-runs-for-a-git-reference
    check_runs = self.request('GET', f"/repos/{self.repo}/commits/{commit_id}/check-runs", params={"per_page": 100}).json()
    for run in check_runs.get('check_runs', []):
      statuses.append({"name": run['name'], "status": check_run_status(run)})
    return statuses

  def merge_base(self, commit_id, reference):
    # https://docs.github.com/en/rest/commits/commits#compare-two-commits
    comparison = self.request('GET', f"/repos/{self.repo}/compare/{reference}...{commit_id}", params={"per_page": 1}).json()
    return (comparison.get('merge_base_commit') or {}).get('sha')


def check_run_status(run):
  if run['status'] != 'completed':
    return 'running' if run['status'] == 'in_progress' else 'pending'
  conclusion = run.get('conclusion')
  if conclusion in ('success', 'neutral', 'skipped'):
    return 'success' if conclusion == 'success' else 'skipped'
  if conclusion in ('cancelled', 'stale'):
    return 'canceled'
  return 'failed' # failure, timed_out, action_required...


CLIENTS = {'gitlab': GitLab, 'github': GitHub}


def hostname_of(url: str | None) -> str | None:
  """https://host:8080/a/b => host, git@host:a/b.git => host"""
  if not url:
    return None
  if '://' in url:
    return (urlparse(url).hostname or '').lower() or None
  match = re.match(r'(?:[^@/\s]+@)?([^:/@\s]+)', url)
  return match.group(1).lower() if match else None

def repo_path_of(url: str | None) -> str | None:
  """https://host/a/b.git => a/b, git@host:a/b.git => a/b"""
  if not url:
    return None
  path = urlparse(url).path if '://' in url else re.sub(r'^(?:[^@/\s]+@)?[^:/@\s]+(:[0-9]+)?[:/]', '', url)
  return re.sub(r'\.git$', '', path.strip('/')) or None


def configured_hosts() -> list[dict]:
  value = site_config('QABOARD_GIT_HOSTS')
  if not value:
    return []
  try:
    if isinstance(value, list): # e.g. from a site package, or a YAML secrets file
      hosts = value
    elif value.strip().startswith('['):
      hosts = json.loads(value)
    else:
      import yaml
      with open(os.path.expanduser(value.strip())) as f:
        hosts = yaml.safe_load(f) or []
  except (OSError, ValueError, AttributeError) as e:
    ui.warning(f"Could not read QABOARD_GIT_HOSTS: {e}")
    return []
  return [h for h in hosts if isinstance(h, dict) and h.get('url')] if isinstance(hosts, list) else []


def host_token(host: dict) -> str | None:
  if host.get('token'):
    return host['token']
  if host.get('token_env'):
    return site_config(host['token_env'])
  return None


def default_api_url(type, url):
  if type == 'github':
    return 'https://api.github.com' if hostname_of(url) == 'github.com' else f"{url}/api/v3"
  return f"{url}/api/v4"


def detect_git_host(env=None) -> GitHostClient | None:
  """The git host of the project, from the CI's environment or from qaboard.yaml's project.url"""
  from .config import root_qatools_config
  env = os.environ if env is None else env
  project = root_qatools_config.get('project', {})
  project_url = project.get('url')
  hosts = configured_hosts()
  find = lambda url: next((h for h in hosts if hostname_of(h['url']) == hostname_of(url) or hostname_of(url) in (h.get('hostnames') or [])), None)

  if env.get('GITHUB_ACTIONS') == 'true':
    url = env.get('GITHUB_SERVER_URL', 'https://github.com')
    host = find(url) or {}
    return GitHub(
      url=url,
      api_url=env.get('GITHUB_API_URL') or host.get('api_url') or default_api_url('github', url),
      repo=env.get('GITHUB_REPOSITORY') or repo_path_of(project_url) or project.get('name'),
      token=env.get('GITHUB_TOKEN') or site_config('GITHUB_ACCESS_TOKEN') or host_token(host),
    )

  if env.get('GITLAB_CI') == 'true':
    # GITLAB_HOST wins over CI_SERVER_URL, like before: it may be an internal URL that works better.
    url = site_config('GITLAB_HOST') or env.get('CI_SERVER_URL') or 'https://gitlab.com'
    host = find(url) or {}
    return GitLab(
      url=url,
      api_url=host.get('api_url') or default_api_url('gitlab', url),
      repo=project.get('name') or env.get('CI_PROJECT_PATH', ''),
      token=site_config('GITLAB_ACCESS_TOKEN') or host_token(host),
    )

  # Other CIs (e.g. Jenkins)
  host = (find(project_url) if project_url else None) or {}
  hostname = hostname_of(project_url) or ''
  # GITHUB_ACCESS_TOKEN is only sent to the GitHub hosts we know about, not to any hostname that looks like one
  github_hostnames = {'github.com', *[hostname_of(h.strip()) for h in str(site_config('QABOARD_GITHUB_HOSTS', '') or '').split(',') if h.strip()]}
  trusted = True
  if host:
    type, url = host.get('type'), host['url'].rstrip('/')
  elif hostname in github_hostnames:
    type, url = 'github', f"https://{hostname}"
  elif 'github' in hostname:
    ui.warning(f"qa doesn't send GITHUB_ACCESS_TOKEN to {hostname}.", hint=f"Add {hostname} to QABOARD_GITHUB_HOSTS or QABOARD_GIT_HOSTS")
    type, url, trusted = 'github', f"https://{hostname}", False
  else:
    # Before hosts were configurable, we assumed GITLAB_HOST
    type, url = 'gitlab', site_config('GITLAB_HOST', 'https://gitlab.com')
  if type not in CLIENTS:
    return None # e.g. Gitea: we don't support its API yet
  token_variable = {'gitlab': 'GITLAB_ACCESS_TOKEN', 'github': 'GITHUB_ACCESS_TOKEN'}[type]
  return CLIENTS[type](
    url=url,
    api_url=host.get('api_url') or default_api_url(type, url),
    repo=(repo_path_of(project_url) if type == 'github' else None) or project.get('name'),
    token=host_token(host) or (site_config(token_variable) if trusted else None),
  )


# process-wide: reset for tests by qaboard/_testing.py reset_process_state()
@lru_cache
def git_host() -> GitHostClient | None:
  try:
    return detect_git_host()
  except Exception as e:
    ui.warning(f"Could not find the project's git host: {e}")
    return None


def check_token(host: GitHostClient | None):
  if host and not host.token:
    variable = 'GITHUB_TOKEN' if host.type == 'github' else 'GITLAB_ACCESS_TOKEN'
    ui.warning(f"{variable} is not set: qa can't use the {host.type} API.", hint=f"Set {variable} to a token for {host.type}")
  return host and host.token


def update_ci_status(state, name, target_url, description, commit_id: str | None = None):
  """Sets a commit status, e.g. state='success' or 'failed' (GitLab's names), with a link to the results."""
  if commit_id is None:
    from .config import current
    commit_id = current().commit_id
  host = git_host()
  if not host or not check_token(host):
    return
  for attempt in range(3):
    try:
      host.update_status(commit_id, state, name, target_url, description)
      return
    except Exception as e:
      response = getattr(e, 'response', None)
      status = getattr(response, 'status_code', None)
      is_refused = status in (400, 401, 403, 404, 422)
      if attempt < 2 and not is_refused:
        time.sleep(3)
        continue
      hint = GITLAB_STATUS_HINT if host.type == 'gitlab' and status in (401, 403) else None
      reason = f"HTTP {status} {str(getattr(response, 'text', ''))[:200]}" if is_refused else e
      ui.warning(f"Could not set the commit status on {host}: {reason}", hint=hint)
      return


def merge_base_of_host(commit_id: str, reference: str, branch: str | None = None, env=None) -> str | None:
  """The merge base of a commit and the latest of a branch, from the git host: for shallow clones. None if it can't say"""
  env = os.environ if env is None else env
  # GitLab tells jobs of merge requests: no need for a token
  if env.get('CI_MERGE_REQUEST_DIFF_BASE_SHA') and branch and env.get('CI_MERGE_REQUEST_TARGET_BRANCH_NAME') == branch:
    return env['CI_MERGE_REQUEST_DIFF_BASE_SHA']
  host = git_host()
  if not host or not host.token:
    return None
  try:
    return host.merge_base(commit_id, reference) or None
  except Exception as e:
    ui.warning(f"Could not ask {host} where {commit_id[:8]} left the reference branch: {e}")
    return None


# GitLab's statuses of jobs that end without anyone's help. The jobs after a manual one stay "created"
GITLAB_WILL_RUN = ('running', 'pending', 'preparing', 'waiting_for_resource', 'waiting_for_callback', 'scheduled')

def lastest_successful_ci_commit(commit_id: str, max_parents_depth: int | None = None):
  """
  If the CI of the commit failed, or is not over, we wait or return its first parent.
  bit_accuracy.failed_ci_job_name in qaboard.yaml: only look at this job.
  bit_accuracy.on_reference_failed_ci: compare-first-parent
  """
  from .config import config, subproject
  host = git_host()
  if not host or not host.token:
    return commit_id

  from .git import git_parents
  if max_parents_depth is None:
    max_parents_depth = config.get('bit_accuracy', {}).get('max_parents_depth', 5)
  if max_parents_depth < 0:
    ui.fail("Could not find a commit that passed CI.")

  job_name = config.get('bit_accuracy', {}).get('failed_ci_job_name')
  if job_name and subproject.name:
    job_name = f"{job_name} {subproject.name}"

  wait_time = 15 # seconds
  while True:
    try:
      # on any branch: with ours, GitLab answers that the reference's commit has no jobs
      statuses = host.statuses(commit_id)
    except Exception as e:
      ui.warning(f"Could not get the CI status from {host}: {e}", hint="You may need a token with access to the CI's statuses")
      return commit_id
    if job_name:
      statuses = [s for s in statuses if s['name'] == job_name]

    commit_failed = any(s['status'] in ['failed', 'canceled'] and not s.get('allow_failure', False) for s in statuses)
    if commit_failed:
      compare_parent = config.get('bit_accuracy', {}).get('on_reference_failed_ci') == 'compare-first-parent'
      ui.warning(f"{commit_id[:8]} failed the CI pipeline (statuses: {', '.join(sorted(set(s['status'] for s in statuses)))})" + (": qa compares with its first parent." if compare_parent else "."))
      if compare_parent:
        return lastest_successful_ci_commit(git_parents(commit_id)[0], max_parents_depth=max_parents_depth - 1)
      else:
        return commit_id

    commit_success = all(s['status'] in ('success', 'skipped') or s.get('allow_failure', False) for s in statuses)
    if commit_success:
      return commit_id
    if not any(s['status'] in GITLAB_WILL_RUN for s in statuses) and any(s['status'] == 'manual' for s in statuses):
      ui.echo(f"The CI pipeline for {commit_id[:8]} waits for someone to start a manual job: qa doesn't.", fg='yellow', dim=True)
      return commit_id

    ui.echo(f"The CI pipeline for {commit_id[:8]} is not over yet (statuses: {', '.join(sorted(set(s['status'] for s in statuses)))}). Retrying in {wait_time}s", fg='yellow', dim=True)
    time.sleep(wait_time)
