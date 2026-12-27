"""
Posts the quality gate's result on GitHub and GitLab: a commit status, and one comment per pull request that each `qa gate` of
the commit updates (docs/rfcs/gate-scopes-and-comments.md). On GitHub, also reads the comments that accept a regression, and who can
(read_acceptances, docs/rfcs/gate-accept.md).
"""
import os
import re
import json
import time
from typing import Any
from collections.abc import Callable, Mapping
from urllib.parse import quote

from .gate_accept import Discussion, apply_acceptances, find_commands
from .gate_checks import overall_verdict, verdict_of
from .gate_config import EXIT_CODES, EXPERIMENTAL_NOTICE, GateConfig, section_label
from .gate_report import ICONS, count_accepted, markdown_refused, markdown_rules_changes, markdown_section, markdown_text, markdown_title, status_description
from .http_client import LOG_HOOKS, credentials_stay_on_host


def forge_token(forge: str) -> str | None:
  """The token for GitHub's or GitLab's API. Without the whitespace secrets often end with: requests would refuse
  the header, and quote it, token included, in its error"""
  from .site_config import site_config
  token = os.environ.get('GITHUB_TOKEN') if forge == 'github' else site_config('GITLAB_ACCESS_TOKEN')
  return str(token).strip() or None if token else None


def redact(text: str, *secrets: Any) -> str:
  """Errors we print can quote what we sent: never the tokens"""
  for secret in secrets:
    if not secret:
      continue
    for value in {str(secret), str(secret).strip(), *str(secret).split()}:
      # not the short words of headers' values, like "Bearer"
      if len(value) >= 8 and value.lower() not in ('bearer', 'private-token'):
        text = text.replace(value, '***')
  return text


def post_commit_status(forge: str, result: dict[str, Any], context: str, project_root: str) -> str | None:
  """Posts a commit status that links to the Metrics diff. Returns an error message, or None."""
  import requests
  from .site_config import site_config
  verdict = result['verdict']
  target_url = next((b['url'] for b in result['batches'] if b['verdict'] == verdict and b.get('url')), None)
  if not target_url and result['batches']:
    target_url = result['batches'][0].get('url')
  description = status_description(result)
  sha = result['commit']
  # --allow-undecidable: a status that's required must not block. The description says that nothing was decided
  allowed = verdict == 'undecidable' and result.get('exit_code') == 0
  try:
    if forge == 'github':
      token, repository = forge_token('github'), os.environ.get('GITHUB_REPOSITORY')
      if not token or not repository:
        return "--post-status github needs GITHUB_TOKEN and GITHUB_REPOSITORY (set by GitHub Actions)"
      api = os.environ.get('GITHUB_API_URL', 'https://api.github.com').rstrip('/')
      state = {'pass': 'success', 'fail': 'failure', 'undecidable': 'success' if allowed else 'error'}[verdict]
      r = with_retry(lambda: requests.post(
        f"{api}/repos/{repository}/statuses/{sha}",
        json={'state': state, 'target_url': target_url, 'description': description, 'context': context},
        headers={'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'},
        timeout=60, hooks=LOG_HOOKS,
      ))
    else:
      token = forge_token('gitlab')
      if not token:
        return "--post-status gitlab needs a token with the `api` scope in GITLAB_ACCESS_TOKEN"
      api = os.environ.get('CI_API_V4_URL') or f"{site_config('GITLAB_HOST', 'https://gitlab.com').rstrip('/')}/api/v4"
      project_id = os.environ.get('CI_PROJECT_ID') or quote(project_root, safe='')
      state = {'pass': 'success', 'fail': 'failed', 'undecidable': 'success' if allowed else 'failed'}[verdict]
      payload = {'state': state, 'name': context, 'target_url': target_url, 'description': description}
      if os.environ.get('CI_PIPELINE_ID'):
        payload['pipeline_id'] = os.environ['CI_PIPELINE_ID']
      if os.environ.get('CI_COMMIT_REF_NAME'):
        payload['ref'] = os.environ['CI_COMMIT_REF_NAME']
      headers = {'PRIVATE-TOKEN': token}
      # requests would send this header to the hosts it's redirected to
      with credentials_stay_on_host(api, headers) as session:
        r = with_retry(lambda: session.post(f"{api}/projects/{project_id}/statuses/{sha}", json=payload, headers=headers, timeout=60))
    r.raise_for_status()
  except Exception as e:
    response = getattr(e, 'response', None)
    details = f" {response.text[:300]}" if response is not None else ''
    return redact(f"could not post the commit status to {forge}: {e}{details}", forge_token(forge))
  return None


# One comment per pull request and gate (a subproject has its own): we find ours by this hidden line, and update it
def comment_marker(context: str) -> str:
  return f"<!-- {context} -->"


# GitHub refuses comments over 65,536 characters, GitLab over 1,000,000
MAX_COMMENT_LENGTH = 60_000
MAX_PULL_REQUESTS = 3
MAX_COMMENT_PAGES = 20


def section_marker(context: str, label: str, verdict: str, commit: str, accepted: int = 0) -> str:
  """
  Where a label's section starts, and what it says: other `qa gate` runs of the commit keep it. Values are
  percent-encoded, with `-` too: HTML comments can't have `--`. `accepted`: how many regressions people accepted
  """
  def encode(value: str) -> str:
    return quote(str(value), safe='').replace('-', '%2D')
  return f"<!-- {context} section label={encode(label)} verdict={encode(verdict)} commit={encode(commit)}{f' accepted={accepted}' if accepted else ''} -->"


def section_end(context: str) -> str:
  return f"<!-- {context} end -->"


def comment_sections(body: str | None, context: str) -> list[dict[str, Any]]:
  """
  The sections of a comment we wrote: [{label, verdict, commit, body}], and `accepted` when there are some. Markers are lines of their own: what we
  write inside sections can't start a line with `<!--` (see markdown_text). Comments edited in the forges' web
  pages come back with Windows' line ends.
  """
  from urllib.parse import unquote
  if not body:
    return []
  body = body.replace('\r\n', '\n')
  pattern = re.compile(rf"^<!-- {re.escape(context)} section (?P<attrs>[^>\n]*?) -->\n(?P<body>.*?)^{re.escape(section_end(context))}$", re.S | re.M)
  sections = []
  for match in pattern.finditer(body):
    attrs = dict(part.split('=', 1) for part in match.group('attrs').split() if '=' in part)
    if not {'label', 'verdict', 'commit'} <= set(attrs):
      continue
    section: dict[str, Any] = {key: unquote(attrs[key]) for key in ('label', 'verdict', 'commit')}
    if re.fullmatch(r'[0-9]{1,6}', attrs.get('accepted', '')):
      section['accepted'] = int(attrs['accepted'])
    if section['verdict'] not in EXIT_CODES:
      continue
    sections.append({**section, 'body': match.group('body')})
  return sections


def cut_text(text: str, length: int) -> str:
  """At most about `length` characters, cut at a line"""
  if len(text) <= length:
    return text
  kept = text[:max(length, 0)].rsplit('\n', 1)[0]
  # the lines to copy are in code blocks: one left open would take the rest of the comment
  fence = ''
  for ticks in re.findall(r'^(`{3,})$', kept, re.M):
    fence = '' if ticks == fence else fence or ticks
  is_folded = kept.count('<details') > kept.count('</details>')
  return kept + (f'\n{fence}' if fence else '') + ('\n\n</details>' if is_folded else '') + '\n\n…the rest is in the Metrics diff.\n\n'


def comment_body(result: dict[str, Any], context: str, existing: str | None = None) -> str:
  """
  The Markdown of the comment: a section per label, with the gate's table and what reviewers should know, then the
  rules that changed and which commit it's about. `existing`: the comment as it is now. Its sections for other
  labels of the same commit stay: several jobs share the comment. Sections about an earlier commit are dropped.
  """
  sha = str(result.get('commit') or '')
  project = result.get('project') or ''
  ours = [{'label': section_label(b['batch']), 'verdict': b['verdict'], 'commit': sha, 'batch': b, 'accepted': count_accepted([b])} for b in result['batches']]
  our_labels = {s['label'] for s in ours}
  kept = [s for s in comment_sections(existing, context) if s['commit'] == sha and section_label(s['label']) not in our_labels]
  # the same order whichever job writes: CI first
  sections: list[dict[str, Any]] = sorted([*kept, *ours], key=lambda s: (s['label'] != 'default', s['label']))
  verdict = overall_verdict([s['verdict'] for s in sections])

  # the marker comes first: it's how we tell our comment from those that quote it (find_comments)
  head = [comment_marker(context), markdown_title(verdict, sum(s.get('accepted', 0) for s in sections)), '']
  if len(sections) > 1:
    head += [' · '.join(f"{ICONS[s['verdict']]} **{markdown_text('CI' if s['label'] == 'default' else s['label'])}**: {s['verdict']}" for s in sections), '']
  tail = [*markdown_refused(result), *markdown_rules_changes(result), f"<sub>For commit {markdown_text(sha[:10])}. `qa gate` updates this comment when new results come in. {EXPERIMENTAL_NOTICE}</sub>"]

  def render(details: bool) -> list[str]:
    return [s['body'] if 'body' in s else '\n'.join(markdown_section(s['batch'], project, details=details)) + '\n' for s in sections]
  bodies = render(details=True)
  markers = sum(len(section_marker(context, s['label'], s['verdict'], s['commit'], s.get('accepted', 0))) + len(section_end(context)) + 2 for s in sections)
  budget = MAX_COMMENT_LENGTH - len('\n'.join(head + tail)) - markers - 100
  if sum(len(b) for b in bodies) > budget:
    # too long: first without the lists of tests, then each section gets its share, so that none disappears
    bodies = render(details=False)
  if sum(len(b) for b in bodies) > budget:
    lengths = sorted(len(b) for b in bodies)
    share, left, count = budget, budget, len(bodies)
    for length in lengths:
      share = left // count
      if length > share:
        break
      left, count = left - length, count - 1
    bodies = [cut_text(b, share) for b in bodies]
  lines = head
  for section, text in zip(sections, bodies):
    lines += [section_marker(context, section['label'], section['verdict'], section['commit'], section.get('accepted', 0)), text.rstrip('\n') + '\n', section_end(context), '']
  return '\n'.join(lines + tail) + '\n'


# Answers worth a second try: rate limits, and the forge being down for a moment
RETRY_DELAY = 5.0
MAX_RETRY_DELAY = 60.0


def is_rate_limited(r: Any) -> bool:
  """The request wasn't done: try again later. GitHub's secondary rate limits answer 403 (or 429) with Retry-After,
  or with no requests left"""
  status = getattr(r, 'status_code', None)
  headers = response_headers(r)
  return status == 429 or (status == 403 and (headers.get('Retry-After') is not None or headers.get('X-RateLimit-Remaining') == '0'))


def should_retry(r: Any) -> bool:
  status = getattr(r, 'status_code', None)
  if not isinstance(status, int):
    return False
  return is_rate_limited(r) or status >= 500


def response_headers(r: Any) -> Mapping[str, Any]:
  headers = getattr(r, 'headers', None)
  return headers if isinstance(headers, Mapping) else {}


def retry_delay(r: Any) -> float | None:
  """How long to wait before trying again, as the forge says. None when it's longer than we wait: a CI job
  shouldn't sleep for the rate limit's hour, and trying sooner would only be refused again."""
  headers = response_headers(r)
  try:
    delay = float(headers['Retry-After'])
  except (KeyError, TypeError, ValueError):
    # Retry-After can also be a date: we don't parse those, we wait our usual delay
    delay = None
  if delay is None and headers.get('X-RateLimit-Remaining') == '0':
    try:
      delay = float(headers['X-RateLimit-Reset']) - time.time()
    except (KeyError, TypeError, ValueError):
      delay = None
  if delay is None:
    return RETRY_DELAY
  delay = max(0.0, delay)
  return delay if delay <= MAX_RETRY_DELAY else None


def with_retry(send: Callable[[], Any], idempotent: bool = True) -> Any:
  """
  Sends a request to GitHub or GitLab, and once more after a rate limit or a server error. Requests that create
  something (a comment) aren't sent again after a server error: it may have been created anyway.
  """
  r = send()
  if should_retry(r) and (idempotent or is_rate_limited(r)):
    delay = retry_delay(r)
    if delay is None:
      return r
    time.sleep(delay)
    r = send()
  return r


class Forge:
  """The comments API of GitHub (issue comments on pull requests) or GitLab (merge requests' notes)"""
  def __init__(self, name: str, session: Any, api: str, repository: str):
    self.name, self.session, self.api, self.repository = name, session, api, repository
    self.prefix = '#' if name == 'github' else '!'
    self.kind = 'pull request' if name == 'github' else 'merge request'

  def request(self, method: str, url: str, **kwargs) -> Any:
    return with_retry(lambda: self.session.request(method, url, timeout=60, hooks=LOG_HOOKS, **kwargs), idempotent=method != 'POST')

  def pull_requests(self, sha: str) -> list[int]:
    if self.name == 'github':
      return github_pull_requests(self, sha)
    return gitlab_merge_requests(self, sha)

  def comments_url(self, number: int) -> str:
    if self.name == 'github':
      return f"{self.api}/repos/{self.repository}/issues/{number}/comments"
    return f"{self.api}/projects/{self.repository}/merge_requests/{number}/notes"

  def comment_url(self, number: int, comment_id: Any) -> str:
    if self.name == 'github':
      return f"{self.api}/repos/{self.repository}/issues/comments/{comment_id}"
    return f"{self.comments_url(number)}/{comment_id}"

  def comments(self, number: int, marker: str) -> list[dict[str, Any]]:
    # GitLab lists the newest notes first unless asked: we want the oldest of ours, the one we always update
    params = {'sort': 'asc', 'order_by': 'created_at'} if self.name == 'gitlab' else {}
    return find_comments(self, self.comments_url(number), marker, params)

  def read(self, number: int, comment: dict[str, Any]) -> dict[str, Any] | None:
    """The comment as it is now. None if it's gone."""
    r = self.request('GET', self.comment_url(number, comment['id']))
    if r.status_code == 404:
      return None
    r.raise_for_status()
    fresh = r.json()
    return fresh if isinstance(fresh, dict) and 'body' in fresh else comment

  def update(self, number: int, comment: dict[str, Any], body: str) -> Any:
    return self.request('PATCH' if self.name == 'github' else 'PUT', self.comment_url(number, comment['id']), json={'body': body})

  def post(self, number: int, body: str) -> Any:
    return self.request('POST', self.comments_url(number), json={'body': body})


def make_forge(forge: str, project_root: str) -> tuple[Forge | None, str | None]:
  """The forge's API, with the token from the environment. Or why we can't talk to it."""
  import requests
  from .site_config import site_config
  if forge == 'github':
    session = requests.Session()
    token, repository = forge_token('github'), os.environ.get('GITHUB_REPOSITORY')
    if not token or not repository:
      return None, "--post-comment github needs GITHUB_TOKEN and GITHUB_REPOSITORY (set by GitHub Actions)"
    # GitHub Enterprise Server: GitHub Actions sets its API's URL
    api = os.environ.get('GITHUB_API_URL', 'https://api.github.com').rstrip('/')
    session.headers.update({'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'})
    return Forge('github', session, api, repository), None
  token = forge_token('gitlab')
  if not token:
    return None, "--post-comment gitlab needs a token with the `api` scope in GITLAB_ACCESS_TOKEN"
  # self-hosted GitLab: its CI sets the API's URL, elsewhere GITLAB_HOST
  api = os.environ.get('CI_API_V4_URL') or f"{site_config('GITLAB_HOST', 'https://gitlab.com').rstrip('/')}/api/v4"
  # A merge request's number is its target project's: a merge request from a fork can run its pipeline in the fork
  merge_request_project = os.environ.get('CI_MERGE_REQUEST_PROJECT_ID') if os.environ.get('CI_MERGE_REQUEST_IID') else None
  project_id = merge_request_project or os.environ.get('CI_PROJECT_ID') or quote(project_root, safe='')
  # requests would send this header to the hosts it's redirected to
  session = credentials_stay_on_host(api, ('PRIVATE-TOKEN',))
  session.headers.update({'PRIVATE-TOKEN': token})
  return Forge('gitlab', session, api, project_id), None


def github_event_pull_request() -> dict[str, Any] | None:
  """
  The pull request of the workflow's event: `pull_request`, and `pull_request_target`, whose GITHUB_REF is the base
  branch. Other events (push, merge_group...) have none.
  """
  if not os.environ.get('GITHUB_EVENT_NAME', '').startswith('pull_request') or not os.environ.get('GITHUB_EVENT_PATH'):
    return None
  try:
    with open(os.environ['GITHUB_EVENT_PATH'], encoding='utf-8') as f:
      pull = json.load(f).get('pull_request')
  except (OSError, ValueError, AttributeError):
    return None
  return pull if isinstance(pull, dict) and isinstance(pull.get('number'), int) else None


def github_pull_requests(forge: Forge, sha: str) -> list[int]:
  """The open pull requests the commit belongs to: the one of the workflow's event, else those GitHub knows for the commit"""
  pull = github_event_pull_request()
  if pull is not None:
    # e.g. a workflow that runs when a pull request is closed
    return [pull['number']] if pull.get('state', 'open') == 'open' else []
  match = re.match(r'refs/pull/(\d+)/', os.environ.get('GITHUB_REF', ''))
  if match:
    return [int(match.group(1))]
  # Pushes: GitHub lists the pull requests whose branches have the commit, open or merged (on the default branch,
  # the merged one that brought it). Draft pull requests are open.
  r = forge.request('GET', f"{forge.api}/repos/{forge.repository}/commits/{sha}/pulls", params={'per_page': 100})
  r.raise_for_status()
  return [pull['number'] for pull in r.json() if pull.get('state') == 'open' and is_ours(pull, forge)][:MAX_PULL_REQUESTS]


def is_ours(pull: dict[str, Any], forge: Forge) -> bool:
  """A commit of a fork can be in pull requests of other repositories: their numbers are others' here"""
  repository = ((pull.get('base') or {}).get('repo') or {}).get('full_name')
  return repository is None or str(repository).lower() == forge.repository.lower()


def gitlab_merge_requests(forge: Forge, sha: str) -> list[int]:
  # merge request pipelines say which one. Branch pipelines don't: GitLab lists those that have the commit
  if os.environ.get('CI_MERGE_REQUEST_IID'):
    return [int(os.environ['CI_MERGE_REQUEST_IID'])]
  r = forge.request('GET', f"{forge.api}/projects/{forge.repository}/repository/commits/{sha}/merge_requests", params={'state': 'opened', 'per_page': 100})
  r.raise_for_status()
  return [mr['iid'] for mr in r.json() if mr.get('state') == 'opened'][:MAX_PULL_REQUESTS]


def is_our_comment(body: Any, marker: str) -> bool:
  return isinstance(body, str) and body.lstrip().startswith(marker)


def find_comments(forge: Forge, url: str, marker: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
  """The comments with our marker among those `url` lists"""
  # GitLab's notes include those it writes itself ("added 1 commit"). Ours start with the marker: someone who
  # quotes it, or pastes it in a longer comment, keeps their comment (a maintainer's token could edit it)
  return [c for c in list_comments(forge, url, params)[0] if not c.get('system') and is_our_comment(c.get('body'), marker)]


def list_comments(forge: Forge, url: str, params: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], bool]:
  """
  The comments that `url` lists, page by page: by the Link header's next page when there is one. And whether they're all there: we don't
  read more than MAX_COMMENT_PAGES
  """
  found: list[dict[str, Any]] = []
  next_url: str | None = url
  next_params: dict[str, Any] | None = {**(params or {}), 'per_page': 100, 'page': 1}
  for page in range(1, MAX_COMMENT_PAGES + 1):
    assert next_url is not None
    r = forge.request('GET', next_url, params=next_params)
    r.raise_for_status()
    comments = r.json()
    found += [c for c in comments if isinstance(c, dict)]
    links = getattr(r, 'links', None)
    link = links.get('next', {}).get('url') if isinstance(links, dict) else None
    if link:
      next_url, next_params = link, None
    elif len(comments) < 100:
      return found, True
    else:
      next_url, next_params = url, {**(params or {}), 'per_page': 100, 'page': page + 1}
  return found, False


# ---------------------------------------------------------------------------- /qa accept (gate_accept.py)

# Anyone can comment: how many people we ask GitHub about, those it says are of the repository first
MAX_PEOPLE = 20
ASSOCIATIONS = ('OWNER', 'MEMBER', 'COLLABORATOR', 'CONTRIBUTOR')


def github_discussed_pulls(forge: Forge, sha: str) -> list[dict[str, Any]]:
  """
  The pull requests whose comments can accept a regression of the commit, as GitHub describes them now: the one of the workflow's event or
  of the merge queue, else the open ones that the commit is the last of, else the merged one that brought it to its branch.
  """
  number, ref = None, os.environ.get('GITHUB_REF', '')
  if (pull := github_event_pull_request()) is not None:
    number = pull['number']
  elif match := re.match(r'refs/pull/(\d+)/', ref):
    number = int(match[1])
  elif os.environ.get('GITHUB_EVENT_NAME') == 'merge_group' and (match := re.fullmatch(r'refs/heads/gh-readonly-queue/.+/pr-(\d+)-[0-9a-f]{40,64}', ref)):
    # a group can have those before it in the queue too: what was accepted for them isn't read
    number = int(match[1])
  if number is not None:
    r = forge.request('GET', f"{forge.api}/repos/{forge.repository}/pulls/{number}")
    r.raise_for_status()
    return [r.json()]
  pulls = github_pulls_of(forge, sha)
  same = lambda value: isinstance(value, str) and len(sha) >= 7 and value.startswith(sha)
  # open ones have a merge commit too, that GitHub made to test them
  merged = [pull for pull in pulls if pull.get('merged_at') and same(pull.get('merge_commit_sha'))]
  is_open = [pull for pull in pulls if pull.get('state') == 'open']
  return (merged or [pull for pull in is_open if same((pull.get('head') or {}).get('sha'))] or is_open)[:MAX_PULL_REQUESTS]


def github_pulls_of(forge: Forge, sha: str) -> list[dict[str, Any]]:
  """The repository's pull requests with this commit: the open ones, and on the default branch the merged one that brought it"""
  r = forge.request('GET', f"{forge.api}/repos/{forge.repository}/commits/{sha}/pulls", params={'per_page': 100})
  if r.status_code in (404, 422):
    # not a commit of this repository
    return []
  r.raise_for_status()
  return [pull for pull in r.json() if isinstance(pull.get('number'), int) and is_ours(pull, forge)]


def github_discussion(forge: Forge, sha: str) -> Discussion:
  """The comments of the commit's pull requests, and who can write. Raises when GitHub doesn't say"""
  pulls = github_discussed_pulls(forge, sha)
  comments: list[dict[str, Any]] = []
  for pull in pulls:
    some, is_all = list_comments(forge, forge.comments_url(pull['number']))
    if not is_all:
      # the last ones can lower what was accepted before
      raise ValueError(f"#{pull['number']} has more than {len(some)} comments, too many to read")
    comments += some
  comments.sort(key=lambda c: (str(c.get('created_at')), c.get('id') if isinstance(c.get('id'), int) else 0))

  id_of = lambda user: user.get('id') if isinstance(user, Mapping) and isinstance(user.get('id'), int) else None
  rank = lambda c: ASSOCIATIONS.index(c['author_association']) if c.get('author_association') in ASSOCIATIONS else len(ASSOCIATIONS)
  asking = [id_of(c.get('user')) for c in sorted(comments, key=rank) if find_commands(c.get('body'))]
  asked = list(dict.fromkeys(person for person in asking if person is not None))[:MAX_PEOPLE]
  known: dict[int, bool] = {}
  def can_write(user: Mapping[str, Any]) -> bool | None:
    person, login = id_of(user), user.get('login')
    if person is None or not isinstance(login, str):
      return False
    if person not in asked:
      return None
    if person not in known:
      r = forge.request('GET', f"{forge.api}/repos/{forge.repository}/collaborators/{quote(login, safe='')}/permission")
      if r.status_code == 404:
        known[person] = False
      else:
        r.raise_for_status()
        answer = r.json()
        # someone else can have taken the name since. `permission` is GitHub's own level, for custom roles too: maintain is `write`
        known[person] = answer.get('permission') in ('admin', 'write') and id_of(answer.get('user')) in (person, None)
    return known[person]

  authors_known: list[set[int] | None] = []
  def authors() -> set[int] | None:
    """
    Also those of the other open pull requests with this commit: the checks of a commit are the same for all of them, and anyone can
    open another one with someone's commit
    """
    if not authors_known:
      ids = [id_of(pull.get('user')) for pull in [*pulls, *(pull for pull in github_pulls_of(forge, sha) if pull.get('state') == 'open')]]
      authors_known.append(None if None in ids else {person for person in ids if person is not None})
    return authors_known[0]
  return Discussion(pull_requests=[f"#{pull['number']}" for pull in pulls], comments=comments, can_write=can_write, authors=authors)


def read_acceptances(result: dict[str, Any], gate: GateConfig, project_root: str, subproject: str = '') -> None:
  """
  Turns what people accepted in the comments of the commit's pull request from `fail` to `accepted`, and decides the verdict again. In
  result['acceptances']: which commands weren't accepted, or why nothing could be read, and then nothing is accepted.
  """
  # nothing to accept: nothing to ask
  if not any(check['status'] == 'fail' for batch in result['batches'] if batch['verdict'] == 'fail' for check in batch['checks']):
    return
  client, _ = make_forge('github', project_root)
  if client is None:
    # post_comment says it
    return
  try:
    discussion = github_discussion(client, result['commit'])
    if not discussion.pull_requests:
      return
    apply_acceptances(result, gate, discussion, subproject)
  except Exception as e:
    status = getattr(getattr(e, 'response', None), 'status_code', None)
    hint = '. The workflow needs `pull-requests: read`' if status in (401, 403) else ''
    result['acceptances'] = {'pull_requests': [], 'refused': [], 'refused_count': 0,
                             'error': redact(f"GitHub didn't say what people commented, or who can write to the repository: {e}{hint}", forge_token('github'))}
    return
  for batch in result['batches']:
    if batch['verdict'] == 'fail':
      batch['verdict'] = verdict_of(batch['checks'])
  result['verdict'] = overall_verdict([batch['verdict'] for batch in result['batches']])
  result['exit_code'] = EXIT_CODES[result['verdict']]


def post_comment(forge: str, result: dict[str, Any], context: str, project_root: str,
                 dryrun: Callable[[str], None] | None = None) -> tuple[list[str], str | None]:
  """
  Posts the gate's result as a comment on the commit's open pull requests (GitLab: merge requests), or updates the
  comment posted before, keeping the sections of the commit's other labels: reviewers read one comment, about the
  latest results of each `qa gate` run.
  `dryrun`: prints what would be posted, and where, without writing. It still reads, to find the pull requests.
  Returns (the pull requests commented, like "#12", and why it could not, or None).
  """
  sha = result['commit']
  marker = comment_marker(context)
  client, error = make_forge(forge, project_root)
  if client is None:
    if dryrun:
      dryrun(f"Dry run: {error}, so qa gate could not look the {'pull' if forge == 'github' else 'merge'} request up. It would post:\n{comment_body(result, context)}")
    return [], error
  commented: list[str] = []
  try:
    for number in client.pull_requests(sha):
      where = f"{client.prefix}{number}"
      written = False
      for comment in client.comments(number, marker):
        # Another job may have written its section since we listed the comments: what we keep is what's there now
        fresh = client.read(number, comment)
        # gone, or edited into someone's own comment
        if fresh is None or not is_our_comment(fresh.get('body'), marker):
          continue
        body = comment_body(result, context, fresh.get('body'))
        if dryrun:
          dryrun(f"Dry run: would update the comment {comment['id']} on {client.kind} {where} (or post a new one, if the token can't edit it):\n{body}")
          written = True
          break
        r = client.update(number, comment, body)
        # Anyone can write our marker in a comment of their own: we can't edit theirs, and that must not keep the
        # gate's comment away
        if r.status_code in (403, 404):
          continue
        r.raise_for_status()
        written = True
        break
      if not written:
        body = comment_body(result, context)
        if dryrun:
          dryrun(f"Dry run: would post a new comment on {client.kind} {where}:\n{body}")
        else:
          client.post(number, body).raise_for_status()
      commented.append(where)
  except Exception as e:
    response = getattr(e, 'response', None)
    details = f" {response.text[:300]}" if response is not None else ''
    hint = ''
    if response is not None and response.status_code in (401, 403):
      hint = " The workflow needs `pull-requests: write`; pull requests from forks only get a read-only token." if forge == 'github' else " The token needs the `api` scope, and the Reporter role or more."
    return commented, redact(f"could not comment on {forge}: {e}{details}{hint}", forge_token(forge))
  if not commented:
    message = f"no open {client.kind} has the commit {sha[:10]}: nothing to comment"
    if dryrun:
      dryrun(f"Dry run: {message}. On a {client.kind}, qa gate would post:\n{comment_body(result, context)}")
    return [], message
  return commented, None
