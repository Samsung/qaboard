"""
The results that `qa gate --init`, `--explain` and `--backtest` read from the server, besides the comparisons of gate/command.py: the
commits of a branch, and what the project says of its metrics. They only read, and do without what an older server, or none,
doesn't answer. See gate/command.py for the command.
"""
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from .checks import run_total
from .config import section_label
from ..http_client import LOG_HOOKS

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
    from ..credentials import check_destination
    from .forges import redact
    from ..ui import is_connection_error, request_problem
    url = f"{self.api_prefix}/{path}"
    try:
      check_destination(url)
      params = {'project': self.project, **params}
      r = requests.get(url, params=params, headers=self.headers, verify=self.verify, timeout=TIMEOUT, hooks=LOG_HOOKS)
      r.raise_for_status()
      return r.json(), None, dict(r.headers)
    except (requests.RequestException, ValueError) as e:
      response = getattr(e, 'response', None)
      problem = f"answered {response.status_code}" if response is not None else request_problem(e) if is_connection_error(e) else str(e)
      return None, redact(f"QA-Board at {self.api_prefix}: {problem}", self.headers.get('Authorization')), {}

  def commits(self, branch: str | None, label: str, count: int, with_failed: bool = False) -> tuple[list[dict[str, Any]], str | None]:
    """
    The latest `count` commits of the branch (None: of any) whose results with this label are all there, the newest first, or why
    we can't know. `with_failed`: also those whose runs all failed.
    """
    label = section_label(label)
    path = f"commits/{quote(branch, safe='/')}" if branch else 'commits'
    found: list[dict[str, Any]] = []
    for page in range(MAX_PAGES):
      # without `from` only the last days are listed
      since = {'from': '1970-01-01T00:00:00.000Z'}
      commits, error, headers = self.get(path, batch=label, limit=PAGE_SIZE, offset=page * PAGE_SIZE, **since)
      if error is not None or not isinstance(commits, list):
        return found, error or "QA-Board didn't answer with a list of commits"
      for commit in commits:
        batch = (commit.get('batches') or {}).get(label) or {}
        has_results = batch.get('valid_outputs') or (with_failed and batch.get('failed_outputs'))
        if has_results and not batch.get('pending_outputs'):
          found.append(commit)
      if len(found) >= count or len(commits) < PAGE_SIZE or headers.get('X-Has-More') == 'false':
        break
    return found[:count], None

  def settings(self) -> dict[str, Any]:
    """What the project's owners set. {} when the server doesn't say"""
    settings, _, _ = self.get('project/settings')
    return settings if isinstance(settings, dict) else {}

  def metrics(self) -> dict[str, Any]:
    """What the project measures and how much it usually moves (backend/backend/metrics_recap.py). {} when it doesn't say"""
    recap, _, _ = self.get('project/metrics')
    return recap if isinstance(recap, dict) else {}


def one_line(text: Any, length: int = 0) -> str:
  """Text from the server in one line, without what a terminal or YAML would read: names and messages are anyone's"""
  line = ' '.join(''.join(c if c.isprintable() else ' ' for c in str(text or '')).split())
  return f"{line[:length - 1].rstrip()}…" if length and len(line) > length else line


def describe_results(data: dict[str, Any]) -> str:
  """`25 runs of fee08b74 (main)`"""
  commit = data.get('commit') or {}
  runs, branch = run_total(data, 'commit'), one_line(commit.get('branch'))
  return f"{runs} run{'s' if runs > 1 else ''} of {str(commit.get('id') or '')[:8]}{f' ({branch})' if branch else ''}"
