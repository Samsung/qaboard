"""
The results that `qa gate --init`, `--explain` and `--backtest` read from the server, besides the comparisons of gate.py: the
commits of a branch, and what the project says of its metrics. They only read, and do without what an older server, or none,
doesn't answer. See gate.py for the command.
"""
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from .gate_checks import Comparison, run_total
from .gate_config import section_label
from .http_client import LOG_HOOKS

# Long enough for a server that computes, not for one that isn't reachable from here
TIMEOUT = (10, 60)
PAGE_SIZE = 50
MAX_PAGES = 40


@dataclass
class Server:
  """How to ask the server about the project"""
  api_prefix: str
  project: str
  headers: dict[str, str]
  verify: Any = True
  token_source: str | None = None

  def get(self, path: str, **params: Any) -> tuple[Any, str | None, dict[str, str]]:
    """GET /api/v1/<path>?project=: (its JSON, None, the headers), or (None, why not, {})"""
    import requests
    from .credentials import check_destination
    from .gate_forges import redact
    from .ui import is_connection_error, request_problem
    url = f"{self.api_prefix}/{path}"
    try:
      check_destination(url)
      r = requests.get(url, params={'project': self.project, **params}, headers=self.headers, verify=self.verify, timeout=TIMEOUT, hooks=LOG_HOOKS)
      r.raise_for_status()
      return r.json(), None, dict(r.headers)
    except (requests.RequestException, ValueError) as e:
      response = getattr(e, 'response', None)
      problem = f"answered {response.status_code}" if response is not None else request_problem(e) if is_connection_error(e) else str(e)
      return None, redact(f"QA-Board at {self.api_prefix}: {problem}", self.headers.get('Authorization')), {}

  def commits(self, branch: str | None, label: str, count: int, finished: bool = False, with_failed: bool = False) -> tuple[list[dict[str, Any]], str | None]:
    """
    The latest `count` commits of the branch (None: of any) that have results with this label, the newest first, or why we can't
    know. `finished`: without those that still have runs to come. `with_failed`: also those whose runs all failed.
    """
    label = section_label(label)
    found: list[dict[str, Any]] = []
    for page in range(MAX_PAGES):
      commits, error, headers = self.get(f"commits/{quote(branch, safe='/')}" if branch else 'commits', batch=label, limit=PAGE_SIZE, offset=page * PAGE_SIZE,
                                         # else only the last days are listed
                                         **{'from': '1970-01-01T00:00:00.000Z'})
      if error is not None or not isinstance(commits, list):
        return found, error or "QA-Board didn't answer with a list of commits"
      for commit in commits:
        batch = (commit.get('batches') or {}).get(label) or {}
        if (batch.get('valid_outputs') or (with_failed and batch.get('failed_outputs'))) and not (finished and batch.get('pending_outputs')):
          found.append(commit)
      if len(found) >= count or len(commits) < PAGE_SIZE or headers.get('X-Has-More') == 'false':
        break
    return found[:count], None

  def settings(self) -> dict[str, Any]:
    """What the project's owners set, and what the server knows of its reference branch. {} when it doesn't say"""
    settings, _, _ = self.get('project/settings')
    return settings if isinstance(settings, dict) else {}

  def reference_branch(self) -> str | None:
    branch = (self.settings().get('reference') or {}).get('branch')
    return str(branch) if branch else None

  def metrics(self) -> dict[str, Any]:
    """What the project measures and how much it usually moves (backend/backend/metrics_recap.py). {} when it doesn't say"""
    recap, _, _ = self.get('project/metrics')
    return recap if isinstance(recap, dict) else {}


def usual_changes(recap: dict[str, Any]) -> dict[str, dict[str, Any]]:
  """{metric: {relative, absolute, changes}}: how much it usually moves between two commits of the reference branch"""
  return {metric['metric']: metric['usual_change'] for metric in recap.get('metrics') or [] if metric.get('usual_change')}


@dataclass
class Found:
  """The results that say what the project measures: the commit's, else the reference branch's latest"""
  data: dict[str, Any]
  label: str
  # said to people when they aren't the commit's
  note: str | None = None


def find_results(server: Server, commit: str | None, labels: list[str], branches: list[str], fetch: Callable[[str], Comparison],
                 fetch_commit: Callable[[str, str], Comparison]) -> tuple[Found | None, str]:
  """
  The commit's results, compared with the reference, else the latest that finished on the first of `branches` that has some,
  else of any branch: a commit that was just made has none yet. Or (None, why there are none).
  `fetch(label)`: the comparison of the commit. `fetch_commit(sha, label)`: another commit's
  """
  problem = None
  if commit:
    for label in labels:
      data, error = fetch(label)
      if data is not None and run_total(data, 'commit'):
        return Found(data, label), ''
      problem = problem or error
      if error and 'could not reach' in error:
        return None, error
  for branch in [*dict.fromkeys(branches), None]:
    for label in labels:
      commits, error = server.commits(branch, label, 1, finished=True)
      if not commits:
        problem = problem or error
        continue
      sha = commits[0]['id']
      data, error = fetch_commit(sha, label)
      if data is None or not run_total(data, 'commit'):
        problem = problem or error
        continue
      whose = f"the latest of {branch}" if branch else "the project's latest"
      return Found(data, label, f"{commit[:8] if commit else 'This checkout'} has no results yet: used those of {sha[:8]}, {whose}."), ''
  return None, problem or f"no commit of {server.project} has results labelled {' or '.join(labels)} yet"


def one_line(text: Any, length: int = 0) -> str:
  """Text from the server in one line, without what a terminal or YAML would read: names and messages are anyone's"""
  line = ' '.join(''.join(c if c.isprintable() else ' ' for c in str(text or '')).split())
  return f"{line[:length - 1].rstrip()}…" if length and len(line) > length else line


def describe_results(data: dict[str, Any]) -> str:
  """`25 runs of fee08b74 (main)`"""
  commit = data.get('commit') or {}
  runs, branch = run_total(data, 'commit'), one_line(commit.get('branch'))
  return f"{runs} run{'s' if runs > 1 else ''} of {str(commit.get('id') or '')[:8]}{f' ({branch})' if branch else ''}"
