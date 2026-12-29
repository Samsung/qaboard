"""What people do on GitLab, with its API: projects, commits, merge requests, pipelines. And CI jobs' tokens on QA-Board"""
import base64
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from typing import Any, Dict, List, Optional

from lab import HERE, QABOARD, REPO, GitLab, opener, wait_for

SNIPPETS = REPO / 'website' / 'snippets' / 'ci'
OVER = {'success', 'failed', 'canceled', 'skipped', 'manual'}
DEVELOPER, MAINTAINER, REPORTER, GUEST = 30, 40, 20, 10
COMMITTING = threading.Lock()


def quoted(path: str) -> str:
  return urllib.parse.quote(path, safe='')


def snippet(name: str) -> str:
  """A pipeline of the docs, with the only thing they ask to fill in"""
  text = (SNIPPETS / name).read_text()
  assert 'http://<your-qaboard>' in text, f"{name} changed: update tests/realworld/gitlab"
  return text.replace('http://<your-qaboard>', QABOARD)


def person(root: GitLab, name: str) -> GitLab:
  """A user of GitLab, and their token"""
  found = root('GET', f'users?username={name}')
  user = found[0] if found else root('POST', 'users', {'username': name, 'name': name.title(), 'email': f'{name}@example.com', 'password': secrets.token_urlsafe(16), 'skip_confirmation': True})
  token = root('POST', f"users/{user['id']}/personal_access_tokens", {'name': f'realworld-{secrets.token_hex(3)}', 'scopes': ['api'], 'expires_at': time.strftime('%Y-%m-%d', time.gmtime(time.time() + 20 * 86400))})
  gitlab = GitLab(token['token'])
  gitlab.id, gitlab.name = user['id'], name  # type: ignore[attr-defined]
  return gitlab


class Project:
  def __init__(self, gitlab: GitLab, path: str, id: Optional[int] = None):
    self.gitlab, self.path = gitlab, path
    self.id = id or gitlab('GET', f'projects/{quoted(path)}')['id']

  def __call__(self, method: str, path: str = '', body: Any = None, by: Optional[GitLab] = None) -> Any:
    return (by or self.gitlab)(method, f"projects/{self.id}{'/' + path if path else ''}", body)

  def variable(self, key: str, value: str, masked: bool = True, protected: bool = False) -> None:
    status, _ = self.gitlab.ask('PUT', f'projects/{self.id}/variables/{key}', {'value': value, 'masked': masked, 'protected': protected})
    if status == 404:
      self('POST', 'variables', {'key': key, 'value': value, 'masked': masked, 'protected': protected})

  def token(self, name: str, scopes: List[str], level: int) -> GitLab:
    """A project access token"""
    expires = time.strftime('%Y-%m-%d', time.gmtime(time.time() + 20 * 86400))
    return GitLab(self('POST', 'access_tokens', {'name': name, 'scopes': scopes, 'access_level': level, 'expires_at': expires})['token'])

  def commit(self, branch: str, message: str, files: Dict[str, Optional[str]], start: Optional[str] = None, by: Optional[GitLab] = None) -> str:
    """Writes files (None: deletes them) in a commit that is pushed. Its sha"""
    existing = set()
    for item in self.gitlab('GET', f'projects/{self.id}/repository/tree?recursive=true&per_page=100&ref={quoted(start or branch)}') if not self.is_empty() else []:
      existing.add(item['path'])
    actions = [{'action': 'delete', 'file_path': path} if text is None else
               {'action': 'update' if path in existing else 'create', 'file_path': path, 'content': base64.b64encode(text.encode()).decode(), 'encoding': 'base64'}
               for path, text in files.items()]
    # one at a time: a GitLab that just started, with this little memory, answers *Deadline Exceeded* to several at once
    with COMMITTING:
      return self('POST', 'repository/commits', {'branch': branch, 'commit_message': message, 'actions': actions, **({'start_branch': start} if start else {})}, by=by)['id']

  def is_empty(self) -> bool:
    return self.gitlab('GET', f'projects/{self.id}')['empty_repo']

  def merge_request(self, source: str, title: str, target: str = 'main', by: Optional[GitLab] = None, **more) -> int:
    return self('POST', 'merge_requests', {'source_branch': source, 'target_branch': target, 'title': title, **more}, by=by)['iid']

  def pipelines(self, sha: str) -> List[dict]:
    return self('GET', f'pipelines?sha={sha}&order_by=id&sort=asc')

  def pipeline(self, sha: str, source: Optional[str] = None, seconds: float = 400) -> dict:
    """The commit's pipeline, once it's over"""
    def over():
      found = [p for p in self.pipelines(sha) if source is None or p['source'] == source]
      return found and found[0]['status'] in OVER and self('GET', f"pipelines/{found[0]['id']}")
    return wait_for(f"the pipeline of {sha[:8]}", over, seconds)

  def jobs(self, pipeline: dict) -> Dict[str, dict]:
    return {job['name']: job for job in self('GET', f"pipelines/{pipeline['id']}/jobs?per_page=100")}

  def log(self, job: dict) -> str:
    """What the job's commands printed, without the runner's timestamps and colors"""
    text = re.sub(r'\x1b\[[0-9;]*[mK]', '', self('GET', f"jobs/{job['id']}/trace") or '')
    return '\n'.join(re.sub(r'^\S+Z \d\d[OE][+ ]?', '', line) for line in text.splitlines())

  def statuses(self, sha: str) -> List[dict]:
    return self('GET', f'repository/commits/{sha}/statuses?per_page=100&all=true')

  def notes(self, iid: int) -> List[dict]:
    return [note for note in self('GET', f'merge_requests/{iid}/notes?sort=asc&order_by=created_at&per_page=100') if not note['system']]

  def mergeable(self, iid: int, seconds: float = 300) -> str:
    """GitLab's detailed_merge_status, once it has decided"""
    def decided():
      status = self('GET', f'merge_requests/{iid}')['detailed_merge_status']
      return status if status not in ('checking', 'unchecked', 'preparing', 'approvals_syncing', 'ci_still_running') else None
    return wait_for(f"whether !{iid} can be merged", decided, seconds)


def new_project(gitlab: GitLab, group: str, name: str, ci: Optional[str], files: Optional[Dict[str, Optional[str]]] = None, settings: Optional[dict] = None) -> Project:
  """The project of project/, with a first commit on main"""
  namespace = gitlab('GET', f'namespaces/{quoted(group)}')['id']
  path = f'{group}/{name}'
  created = gitlab('POST', 'projects', {'name': name, 'path': name, 'namespace_id': namespace, 'default_branch': 'main', 'initialize_with_readme': False, **(settings or {})})
  project = Project(gitlab, path, created['id'])
  sources = {str(p.relative_to(HERE / 'project')): p.read_text() for p in sorted((HERE / 'project').rglob('*')) if p.is_file() and '__pycache__' not in p.parts}
  sources['qaboard.yaml'] = sources['qaboard.yaml'].replace('camera/denoiser', path)
  if ci:
    sources['.gitlab-ci.yml'] = ci
  project.first_files = {**sources, **(files or {})}  # type: ignore[attr-defined]
  return project


class Admin:
  """QA-Board's admin in a browser: what tokens can't do, like creating tokens"""
  def __init__(self):
    self.opener = opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    self.headers = {'Origin': QABOARD}
    form = urllib.parse.urlencode({'username': 'admin', 'password': 'qaboard-dev'}).encode()
    self.opener.open(urllib.request.Request(f'{QABOARD}/api/v1/user/auth/', data=form, headers=self.headers), timeout=60).read()

  def ask(self, method: str, path: str, body: Any = None):
    request = urllib.request.Request(f'{QABOARD}/api/v1/{path}', method=method, data=json.dumps(body).encode() if body is not None else None, headers={**self.headers, 'Content-Type': 'application/json'})
    try:
      with self.opener.open(request, timeout=60) as r:
        return r.status, json.loads(r.read() or 'null')
    except urllib.error.HTTPError as e:
      content = e.read()
      try:
        return e.code, json.loads(content)
      except ValueError:
        return e.code, content.decode(errors='replace')

  def __call__(self, method: str, path: str, body: Any = None):
    status, answer = self.ask(method, path, body)
    if status >= 400:
      raise RuntimeError(f"QA-Board: {method} {path}: HTTP {status}: {str(answer)[:500]}")
    return answer
