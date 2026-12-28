"""
QA-Board's runs from Python: the runs a web app page shows, as `Run` objects.

    import qaboard as qb
    for run in qb.runs("https://qaboard/my/project/commit/abc123?batch=ci&filter=night"):
        print(run.input, run.metrics.get("psnr"), run.output_dir / "output.png")

The URL is the one in the browser: `runs()` reads the project, commit, batch and filter from it like the web app
(webapp/src/selection.js) and asks the server for the runs, filtered like the web app does (qaboard/filters.py).
`qa runs <url>` does the same from the shell.

`run.log_metrics({...})` adds metrics to a run: the server merges them and remembers who added them, with which
script. `run.log_artifact(name, file)` adds a file to the run's folder, without overwriting anything.
`run.series(key)` and `run.media(key)` read what it logged while it ran. Runs created without `qa` as the entrypoint (training loops,
evals: `qaboard.start_run()`, qaboard/active_run.py) give the same `Run`. Its attributes are named like the
`context` your `run()` function gets (qaboard/run.py): `configs`, `params`, `output_dir`, `input_path`...

This module doesn't need a qaboard.yaml: it only talks to the server, found in the URL. It reads the token to send
like the rest of qa (qaboard/credentials.py).
"""
import datetime
import hashlib
import math
import re
import shutil
import sys
from dataclasses import dataclass, field, fields
from pathlib import Path
from types import MappingProxyType
from typing import Any
from collections.abc import Mapping, Sequence
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

from .compat import url_to_dir
from .credentials import resolve_token, default_server, same_server, read_hosts, find_login, ENV_TOKENS
from .filters import filter_runs, run_params
from .metrics import declared_metrics, merge_definitions, normalize
from .series import Point
# how we talk to the server, shared with qaboard/upload.py, commit_artifacts.py, run_files.py...
from .http_client import ResultsError, request_json, request as http_request  # noqa: F401 (ResultsError: imported from here)


# Runs of `qa optimize`'s iterations: the web app doesn't show them with the batch's runs
HIDDEN_RUN_TYPES = ('optim_iteration',)
# runs(side=): the runs compared, or those of the reference bar. The web app may compare with several references one day (?compare=)
SIDES = ('new', 'reference')


@dataclass(frozen=True)
class _Side:
  """One bar of the web app's commit page: a project's commit, one of its batches, maybe filtered."""
  project: str
  commit: str | None          # a commit id (or its start), a branch, a tag; None for the latest with results
  batch: str = 'default'
  filter: str | None = None
  branch: str | None = None   # without a commit: the latest commit with results on this branch

  def query(self) -> dict[str, Any]:
    params: dict[str, Any] = {'project': self.project, 'batch': self.batch, 'metrics': '{}'}
    if self.branch and not self.commit:
      params['branch'] = self.branch
    return params


@dataclass(frozen=True)
class _Selection:
  """What a web app URL shows: the server, the runs compared (`new`), and the reference they are compared to."""
  server: str
  new: _Side
  reference: _Side
  url: str | None = None


def _text(query: dict[str, list[str]], key: str) -> str | None:
  """`?filter=a&filter=b` is one filter, "a b", like in the web app. None when absent or empty."""
  values = [v for v in query.get(key, []) if v]
  return ' '.join(values) if values else None


def _strip_prefix(path: str, prefix: str) -> str | None:
  """`path` without the `prefix` segments, None when it doesn't start with them"""
  segments, prefix_segments = [s for s in path.split('/') if s], [s for s in prefix.split('/') if s]
  if segments[:len(prefix_segments)] != prefix_segments:
    return None
  return '/' + '/'.join(segments[len(prefix_segments):])


def parse_url(url: str, server: str | None = None) -> _Selection:
  """
  Reads a web app URL like `https://qaboard/<project>/commit/<commit>?batch=ci&filter=night&reference=<id>&batch_ref=…`,
  the way the web app does (webapp/src/selection.js).

  The project is everything before `/commit/` (project ids contain slashes). `/<project>/commit` is the latest commit
  with results (on `?branch=` if given). Give `server` when QA-Board is served under a path prefix, e.g.
  `https://tools.example.com/qaboard`: the URL alone can't say where the project's name starts.
  """
  parts = urlsplit(url.strip())
  if not parts.scheme or not parts.netloc:
    raise ValueError(f"Not a QA-Board URL: {url!r}. Copy the address of a commit's page in the web app, like https://qaboard/my/project/commit/abc123?batch=ci")
  path = unquote(parts.path)
  if server:
    server = server.rstrip('/')
    prefix = urlsplit(server).path
    stripped = _strip_prefix(path, prefix) if prefix.strip('/') else path
    if stripped is None:
      raise ValueError(f"{url} is not under the server {server}")
    path = stripped
  else:
    server = f"{parts.scheme}://{parts.netloc}"
  segments = [s for s in path.split('/') if s]
  query = parse_qs(parts.query, keep_blank_values=True)
  route_index = next((i for i, s in enumerate(segments) if s == 'commit'), None)
  if route_index is None or route_index == 0:
    lists = any(s in ('commits', 'trends', 'history', 'dashboard', 'committer') for s in segments)
    what = "a list of commits, not a commit's runs" if lists else "not the page of a commit's runs"
    raise ValueError(f"{url} is {what}. Open a commit in the web app (its address has /commit/) and copy the address, or name the runs: runs(project='group/repo', branch='main', batch='ci')")
  project = '/'.join(segments[:route_index])
  commit = '/'.join(segments[route_index + 1:]) or None
  batch = _text(query, 'batch') or _text(query, 'batch_new') or 'default'
  # users can compare results from different projects
  new = _Side(project=_text(query, 'new_project') or project, commit=commit, branch=_text(query, 'branch') if not commit else None,
              batch=batch, filter=_text(query, 'filter'))
  reference = _Side(
    project=_text(query, 'ref_project') or project,
    commit=_text(query, 'reference'),
    batch=_text(query, 'batch_ref') or 'default',
    filter=_text(query, 'filter_ref'),
  )
  return _Selection(server=server, new=new, reference=reference, url=url)


def _runs_page(url: str, server: str | None = None) -> dict[str, Any] | None:
  """
  What the web app's Runs page shows, from its address: `https://qaboard/<project>/runs/<experiment>?scope=mine&days=7`.
  None for other pages. The keys are runs()'s arguments (webapp/src/runs/state.js writes them).
  """
  parts = urlsplit(url.strip())
  if not parts.scheme or not parts.netloc:
    return None
  path = unquote(parts.path)
  if server:
    prefix = urlsplit(server.rstrip('/')).path
    stripped = _strip_prefix(path, prefix) if prefix.strip('/') else path
    if stripped is None:
      return None
    path = stripped
  segments = [s for s in path.split('/') if s]
  # like the web app's routes (webapp/src/route_paths.js): the project is everything before the last "runs"
  index = next((i for i in reversed(range(len(segments))) if segments[i] == 'runs'), None)
  if index is None or index == 0:
    return None
  # the web app's routes for commits, trends... come first: /ml/runs/commit/abc is a commit of the project "ml/runs"
  if any(segment in FIRST_ROUTES for segment in segments[1:]) or _exact_route(segments):
    return None
  query = parse_qs(parts.query, keep_blank_values=True)
  days = _text(query, 'days')
  experiment = '/'.join(segments[index + 1:]) or None
  include_ci = _text(query, 'ci') == '1'
  start, end = _day(_text(query, 'from')), _day(_text(query, 'to'))
  statuses = [s for s in (_text(query, 'status') or '').split(',') if s in STATUSES]
  # the runs' public ids, or integer ids in links from before them
  selected = [i.strip() for i in (_text(query, 'selected') or '').split(',') if RUN_REF.fullmatch(i.strip())]
  # the run open in the page: its link gives that run
  opened = _text(query, 'run')
  return {
    'server': (server or f"{parts.scheme}://{parts.netloc}").rstrip('/'),
    'project': '/'.join(segments[:index]),
    'experiment': experiment,
    # like the web app (webapp/src/runs/state.js): what it doesn't know is the default
    'scope': 'mine' if _text(query, 'scope') == 'mine' else 'all',
    'since': start or (min(int(days), MAX_DAYS) if days and days.isdigit() and int(days) > 0
                       # a project's latest runs, all those of an experiment
                       else 30 if not experiment else MAX_DAYS_WITH_CI if include_ci else MAX_DAYS),
    'until': end,
    'status': statuses or None,
    'filter': _text(query, 'q'),
    'user': _text(query, 'user'),
    'include_ci': include_ci,
    'selected': [opened] if opened and RUN_REF.fullmatch(opened) else selected,
    # how many rows were selected, when their ids were too many for the address
    'nb_selected': _text(query, 'nb_selected'),
  }


# How many runs the server takes by their ids, and the longest time window (backend/backend/api/runs.py)
MAX_IDS = 200
MAX_DAYS = 3650
# With the CI's runs
MAX_DAYS_WITH_CI = 90
# The web app's project routes matched before the Runs page (webapp/src/route_paths.js)
FIRST_ROUTES = ('committer', 'commits', 'commit', 'dashboard', 'trends', 'history', 'milestone')
# a run in the Runs page's address: its public id, or its integer id
RUN_REF = re.compile(r'[a-z2-7]{16}|\d+')


def _day(text: str | None) -> datetime.date | None:
  """A day of a page's address, 2026-12-05. Like the web app, what isn't one is ignored"""
  try:
    return datetime.date.fromisoformat(text) if text and len(text) == 10 else None
  except ValueError:
    return None


def _exact_route(segments: list[str]) -> bool:
  """The pages matched before the Runs page when they end the address (route_paths.js exact_route_names)"""
  last, before = segments[-1], (segments[-2] if len(segments) > 1 else None)
  return (last in ('access', 'inputs', 'collections') or (before == 'admin' and last in ('gate', 'storage', 'audit'))
          or (before == 'collections' and RUN_REF.fullmatch(last) is not None))


# Run's fields given as read-only mappings
_MAPPINGS = ('extra_parameters', 'params', 'metrics', 'input_metadata', 'data')


def _plain(value: Any) -> Any:
  """A copy of `value` with plain dicts and lists, for JSON"""
  if isinstance(value, Mapping):
    return {k: _plain(v) for k, v in value.items()}
  if isinstance(value, (list, tuple)):
    return [_plain(v) for v in value]
  return value


def run_filter(id: Any, public_id: str | None = None) -> str | None:
  """
  The web app's filter that shows only this run: its public id (random: nothing else matches it), else its integer id,
  at the end of the text searched (filters are regular expressions: id:12 would match id:123).
  """
  if public_id:
    return f"id:{public_id}"
  return f"id:{id}$" if id is not None else None


@dataclass
class Run:
  """
  One run: an input processed with some configurations and parameters, on a commit, in a batch, as the server knows it.

  `qa runs --json` prints these fields (see `to_dict`). Read-only: the mappings are `MappingProxyType` views and
  `configs` a tuple, since changing them would change nothing on the server; `log_metrics()` does.
  """
  project: str
  commit: str | None
  batch: str                                   # the batch's label in the web app; data['batch'] is the batch of qaboard.yaml it comes from
  input: str                                   # the input's path, relative to its database
  database: str | None = None               # where the inputs are
  platform: str = 'linux'
  configs: tuple[Any, ...] = ()                # the configurations, strings and mappings, then the tuning parameters: like context.configs
  params: Mapping[str, Any] = field(default_factory=dict)            # the mappings of configs merged, and the parameters the run reported: like context.params
  extra_parameters: Mapping[str, Any] = field(default_factory=dict)  # the tuning parameters alone (qa --tuning): rarely needed, they're in configs
  metrics: Mapping[str, Any] = field(default_factory=dict)
  type: str = ''                               # the input type (qaboard.yaml's inputs.types), 'optim_iteration' for qa optimize's iterations
  id: int | str | None = None               # QA-Board's id (a public id from servers that hide integer ids), None until the server knows the run
  public_id: str | None = None              # what links use instead of `id`: None for runs older than it, and older servers
  output_dir: Path | None = None            # where its files are
  is_pending: bool = True
  is_running: bool = False
  is_failed: bool = False
  missed: list[dict[str, Any]] = field(default_factory=list)  # the targets it misses: {metric, value, target...}, or {reason}. Empty too from servers that don't say
  deleted: bool = False                        # its files were deleted
  input_metadata: Mapping[str, Any] = field(default_factory=dict)
  data: Mapping[str, Any] = field(default_factory=dict)    # what else the server knows: who ran it, where...
  created_at: str | None = None
  finished_at: str | None = None
  server: str | None = None

  def __post_init__(self) -> None:
    # read-only views: changing a run read from the server would change nothing on the server, run.log_metrics() does
    self.configs = tuple(self.configs)
    for name in _MAPPINGS:
      setattr(self, name, MappingProxyType(dict(getattr(self, name))))
    # how `log()` talks to the server: set by runs(), not fields
    self._token: str | None = None
    self._dry_run: bool = False
    # where the server serves its files: for local_path(), set by from_api()
    self._output_dir_url: str | None = None

  @classmethod
  def from_api(cls, output: dict[str, Any], *, project: str, commit: str | None, batch: str, server: str | None = None) -> 'Run':
    """A run as the API gives it, an "output" of /api/v1/commit/<id>"""
    data: dict[str, Any] = output['data'] if isinstance(output.get('data'), dict) else {}
    extra_parameters: dict[str, Any] = dict(output.get('extra_parameters') or {})
    # the effective parameters a run reported, shown over the tuning parameters (webapp/src/api/normalize.js)
    reported = data['params'] if isinstance(data.get('params'), dict) else {}
    run = cls(
      project=project,
      commit=commit,
      batch=batch,
      input=str(output.get('test_input_path', '')),
      database=output.get('test_input_database'),
      platform=output.get('platform') or 'linux',
      configs=(*(output.get('configurations') or ()), *([extra_parameters] if extra_parameters else [])),
      extra_parameters=extra_parameters,
      params=run_params(output.get('configurations'), {**extra_parameters, **reported}),
      metrics=dict(output.get('metrics') or {}),
      type=output.get('output_type') or '',
      id=output.get('id'),
      public_id=output.get('public_id'),
      output_dir=url_to_dir(output['output_dir_url']) if output.get('output_dir_url') else None,
      is_pending=bool(output.get('is_pending')),
      is_running=bool(output.get('is_running')),
      is_failed=bool(output.get('is_failed')),
      missed=[dict(m) for m in output.get('missed') or [] if isinstance(m, Mapping)],
      deleted=bool(output.get('deleted')),
      input_metadata=dict(output.get('test_input_metadata') or {}),
      data=dict(data),
      created_at=output.get('created_date'),
      finished_at=output.get('finished_at'),
      server=server,
    )
    run._output_dir_url = output.get('output_dir_url') or None
    return run

  @property
  def experiment(self) -> str:
    """The batch without the "@you| " of runs made outside the CI: what the web app's Runs page groups runs by"""
    return re.sub(r'^@[^|]+\| ', '', self.batch or 'default')

  @property
  def state(self) -> str:
    """`pending` (not started), `running`, or `finished`, however it went: `status` says it"""
    if self.is_running:
      return 'running'
    return 'pending' if self.is_pending else 'finished'

  @property
  def status(self) -> str:
    """
    How the run goes, or went, in one word, as `runs(status=...)` takes them: `pending`, `running`, `failed`, `missed`
    (it worked and misses its targets: `missed` says which, or why), else `finished`.
    """
    if self.state != 'finished':
      return self.state
    return 'failed' if self.is_failed else 'missed' if self.missed else 'finished'

  @property
  def input_path(self) -> Path | None:
    """The input's full path, when its database is known: like context.input_path"""
    if not self.database:
      return None
    # in a bucket (s3://...): where this machine has it, mounted or downloaded by `qa run` (qaboard/bucket_inputs.py)
    from .bucket_inputs import location
    return (location(self.database) or Path(self.database)) / self.input

  @property
  def rel_input_path(self) -> Path:
    """`input` as a Path: like context.rel_input_path"""
    return Path(self.input)

  @property
  def url(self) -> str | None:
    """The run in the web app"""
    if not (self.server and self.commit):
      return None
    query = urlencode({'batch': self.batch, 'filter': run_filter(self.id, self.public_id) or self.input})
    # (quoted: runs outside git have a placeholder commit, "<local:alice>")
    return f"{self.server}/{quote(self.project)}/commit/{quote(self.commit, safe='')}?{query}"

  def log_metrics(self, metrics: Mapping[str, Any], *, note: str | None = None, overwrite: bool = False, dry_run: bool | None = None) -> dict[str, Any]:
    """
    Adds metrics to the run, e.g. computed by your script from its files: `run.log_metrics({"sharpness": 0.4})`.

    The server merges them into the run's metrics (the run's own metrics.json isn't changed) and remembers in the run's
    `data["added_metrics"]` who added each one (the token's user), when and with which script. Values are numbers,
    booleans, short texts or None (NaN is None), nested mappings are flattened; wrap them in `Metric(...)` to declare them (unit, which way is better...).
    Metrics the run itself returned are refused unless `overwrite=True`: the run's value is then kept as `replaced`.
    If the run is run again and its code returns a metric of the same name, the run's value wins. Returns what was
    added, with its provenance.

    Needs to be signed in with a token with the ingest scope (`qa auth login`), and the developer role on the project.
    `dry_run=True` (or `runs(url, dry_run=True)`) prints what it would add instead.
    """
    if not isinstance(metrics, Mapping) or not metrics:
      raise ValueError("run.log_metrics() takes a mapping of metrics, e.g. run.log_metrics({'sharpness': 0.4})")
    for key in metrics:
      if not isinstance(key, str) or not key:
        raise ValueError(f"metrics' names are non-empty strings, not {key!r}")
    values, definitions = normalize(metrics)
    definitions = merge_definitions(values, declared_metrics(), definitions)
    for key, value in values.items():
      if value is not None and not isinstance(value, (bool, int, float, str)):
        raise ValueError(f"{key}: metrics added to runs are numbers, booleans, texts or None, not {type(value).__name__}")
    if self._dry_run if dry_run is None else dry_run:
      source = _script_source(note)
      print(f"[dry run] would add to {self!r}: {values} (by {source.get('user')}, {source.get('script')})", file=sys.stderr)
      return {k: {'value': v, 'dry_run': True, **source} for k, v in values.items()}
    if self.id is None or not self.server:
      raise ResultsError("This run isn't on a server yet: only runs from runs(url) can be logged to for now")
    payload: dict[str, Any] = {'metrics': values, 'source': _script_source(note)}
    if overwrite:
      payload['overwrite'] = True
    if definitions:
      payload['metrics_definitions'] = definitions
    answer = _request(self.server, f"output/{self.id}/metrics", method='PATCH', json=payload, token=self._token)
    self.metrics = MappingProxyType(dict(answer.get('metrics') or {**self.metrics, **values}))
    if isinstance(answer.get('data'), dict):
      self.data = MappingProxyType(dict(answer['data']))
    return answer.get('added') or {}

  def log_artifact(self, name: str | Path, source: str | Path | bytes, *, overwrite: bool = False, dry_run: bool | None = None) -> Path | None:
    """
    Adds a file to the run, e.g. a map your script computed: `run.log_artifact("sharpness/map.png", path_or_bytes)`.

    `name` is the file's path in the run's folder (subfolders are created); `source` a file to copy (`str`/`Path`),
    or the content to write (`bytes`). Nothing is overwritten unless `overwrite=True`: runs'
    folders are shared, and the run's own files stay the run's. The web app then lists the file with the run's
    (its manifest is refreshed), and shows it with the viewer its extension picks. Returns the file's path.

    Writes in the shared storage as you, like `qa run --share`: you need write access to the run's folder.
    `dry_run=True` (or `runs(url, dry_run=True)`) prints what it would write instead.
    """
    if not self.output_dir:
      raise ResultsError(f"{self!r} has no folder (its files were deleted?): nothing to add a file to")
    relative = Path(name)
    if relative.is_absolute() or '..' in relative.parts or not relative.name:
      raise ValueError(f"log_artifact() takes a path inside the run's folder, like 'sharpness/map.png', not {str(name)!r}")
    target = self.output_dir / relative
    if isinstance(source, bytes):
      source_path, content = None, source
    else:
      source_path, content = Path(source), b''
      if not source_path.is_file():
        raise ValueError(f"{source!r} is not a file to copy. To write text, pass bytes: log_artifact(name, text.encode())")
    if self._dry_run if dry_run is None else dry_run:
      what = f"copy {source_path}" if source_path else f"write {len(content)} bytes"
      print(f"[dry run] would {what} to {target}", file=sys.stderr)
      return None
    if target.exists() and not overwrite:
      raise ResultsError(f"{target} exists: pass overwrite=True to replace it (not for files the run itself wrote)")
    target.parent.mkdir(parents=True, exist_ok=True)
    if source_path:
      shutil.copyfile(source_path, target)
    else:
      target.write_bytes(content)
    if self.id is not None and self.server:
      try:
        _request(self.server, f"output/{self.id}/manifest", method='POST', token=self._token)
      except ResultsError as e:
        from .ui import warning
        warning(f"{target} is written, but the web app may not list it yet: {e}")
    return target

  def local_path(self, name: str | Path) -> Path:
    """
    A file of the run as a path on this machine, e.g. a checkpoint to start from:
    `torch.load(run.local_path("checkpoints/last.pt"))`.

    `name` is the file's path in the run's folder. When that folder is on this machine (a shared storage), it is
    the file there. Otherwise the file is downloaded from QA-Board, once, into a cache
    (*~/.cache/qaboard/files*, at most `$QABOARD_CACHE_MAX_GB`, 20 by default: the least recently used files are
    removed first), and you get the copy: read it, don't change it. A folder (`"checkpoints"`) gives a folder
    with the files the run's manifest lists in it. Files of a run that still runs are downloaded again each time.

    Raises FileNotFoundError when the run has no such file.
    """
    from .run_files import local_path
    run = {'id': self.id, 'output_dir_url': self._output_dir_url, 'finished_at': self.finished_at,
           'is_pending': self.is_pending or self.is_running}
    return local_path(self.server, run, name, token=self._token, folder=self.output_dir)

  def series(self, key: str) -> 'list[Point]':
    """
    What the run logged for `key` while it ran, with `run.log({key: value}, step=...)`: `(step, value, time)` rows,
    from its series.jsonl (qaboard/series.py). Empty when it logged no such series.

    Read in the run's folder when it is on this machine, else downloaded like `local_path()` does.
    """
    from .series import HISTORY, read_series
    if self.output_dir and self.output_dir.is_dir():
      return read_series(self.output_dir, key)
    try:
      return read_series(self.local_path(HISTORY).parent, key)
    except FileNotFoundError:
      return []

  def media(self, key: str | None = None) -> list[dict[str, Any]]:
    """
    What the run logged as media (of `key`) while it ran, with `run.log_image()` and the like: the lines of its
    media.jsonl (qaboard/media.py), by key, step and index: `{"_step": 10, "key": "val/samples", "kind": "image",
    "path": "media/val/samples/10_0.png", "caption": ...}`. Empty when it logged none.

    Read in the run's folder when it is on this machine, else downloaded like `local_path()` does, which also gives
    the files: `run.local_path(item["path"])` (histograms have none, their values are in the item).
    """
    from .media import INDEX, read_media
    if self.output_dir and self.output_dir.is_dir():
      return read_media(self.output_dir, key)
    try:
      return read_media(self.local_path(INDEX).parent, key)
    except FileNotFoundError:
      return []

  def to_dict(self) -> dict[str, Any]:
    """The run as JSON-friendly data: what `qa runs --json` prints"""
    d = {f.name: _plain(getattr(self, f.name)) for f in fields(self)}
    d['output_dir'] = str(self.output_dir) if self.output_dir else None
    d['state'] = self.state
    d['status'] = self.status
    d['url'] = self.url
    return d

  def __repr__(self) -> str:
    where = f" id={self.id}" if self.id is not None else ''
    return f"<Run{where} {self.input} {list(self.configs)} {self.state}{outcome_text(self)}>".replace('  ', ' ')


def outcome_text(run: Run) -> str:
  """After a run's state, for people: " failed", ", misses its targets", or nothing"""
  return ' failed' if run.is_failed else ', misses its targets' if run.status == 'missed' else ''


class Runs(list):
  """The runs of a selection, in the order the server gives them. `side` says what they are. Slices are plain lists."""
  def __init__(self, runs: list[Run], side: _Side | None = None, commit: str | None = None, server: str | None = None):
    super().__init__(runs)
    self.side = side
    self.commit = commit # the full commit id, resolved by the server
    self.server = server

  def __repr__(self) -> str:
    side = f" of {self.side.project}@{(self.commit or self.side.commit or self.side.branch or '')[:8]} batch={self.side.batch!r}" if self.side else ''
    return f"<Runs {len(self)}{side}>"


def _script_source(note: str | None = None) -> dict[str, Any]:
  """
  What the server records about the script that adds metrics: its name and the first 16 hex digits of its SHA-256, the
  qaboard version, a note. Who added them is the token's user: the server doesn't take the script's word for it.
  """
  from . import __version__
  source: dict[str, Any] = {'qaboard_version': __version__}
  script = Path(sys.argv[0]) if sys.argv and sys.argv[0] else None
  if script and script.name and script.name not in ('-c', '-m') and 'ipykernel' not in script.name:
    source['script'] = script.name
    try:
      source['script_sha256'] = hashlib.sha256(script.read_bytes()).hexdigest()[:16]
    except OSError:
      pass
  else:
    source['script'] = '<notebook>' if script and 'ipykernel' in script.name else '<interactive>'
  if note:
    source['note'] = str(note)
  return source


def _token_for(server: str, token: str | None) -> str | None:
  """
  The token to send to `server`: the one given, else the one `qa` uses for it. A token from the environment
  (QABOARD_TOKEN) is for the configured server: we don't send it to whatever server a pasted URL names.
  """
  if token is not None:
    return token or None
  found, source = resolve_token(server)
  if found and source in ENV_TOKENS and not same_server(server, default_server()[0]):
    from .ui import warning
    warning(f"Not sending {source} to {server}: it is for {default_server()[0]}.", hint=f"Sign in with `qa auth login --server {server}`, or pass token=")
    _, login = find_login(read_hosts(), server)
    found = str(login['token']).strip() if login and login.get('token') else None
  return found


def _request(server: str, path: str, params: dict[str, Any] | None = None, token: str | None = None,
             method: str = 'GET', json: dict[str, Any] | None = None, timeout: tuple[float, float] | None = None,
             data: Any = None, headers: dict[str, str] | None = None, retries: Sequence[float] = (), outlast_maintenance: bool = False,
             kept: bool = False) -> dict[str, Any]:
  """
  The API's JSON answer to `path` (under /api/v1/), else raises ResultsError: qaboard/http_client.py `request()`.
  `data`: a request body that isn't JSON, e.g. a file's content (qaboard/upload.py), with its `headers`.
  `retries`: the delays before trying again when the request may work later, none by default.
  `outlast_maintenance`: also while the server is in maintenance, for a while (http_client.maintenance_wait). `kept`: http_client.retried.
  """
  return request_json(server, path, params=params, token=token, method=method, json=json, timeout=timeout, data=data, headers=headers, retries=retries,
                      outlast_maintenance=outlast_maintenance, kept=kept)


def _side_runs(server: str, side: _Side, *, token: str | None, include_deleted: bool, include_hidden: bool, dry_run: bool = False) -> Runs:
  commit = _request(server, f"commit/{quote(side.commit, safe='')}" if side.commit else "commit", side.query(), token)
  batches = commit.get('batches') or {}
  if side.batch not in batches:
    # we asked for this batch only: ask which there are
    if not batches:
      try:
        everything = _request(server, f"commit/{quote(str(commit.get('id') or side.commit), safe='')}" if (commit.get('id') or side.commit) else "commit",
                              {k: v for k, v in side.query().items() if k != 'batch'}, token)
        batches = everything.get('batches') or {}
      except ResultsError:
        pass
    available = ', '.join(sorted(batches)) or 'none'
    # e.g. `qa batch` from a computer saves `@<user>| default`
    mine = [b for b in sorted(batches) if b.endswith(f"| {side.batch}")]
    hint = f" Use --batch {mine[0]!r}, or the web app's URL." if mine else ''
    raise ResultsError(f"Commit {commit.get('id', side.commit)} of {side.project} has no batch {side.batch!r}. Available: {available}.{hint}", status=404)
  outputs = batches[side.batch].get('outputs') or {}
  shown = filter_runs(side.filter, list(outputs.values()))
  runs = [Run.from_api(o, project=side.project, commit=commit.get('id'), batch=side.batch, server=server) for o in shown]
  if not include_deleted:
    runs = [r for r in runs if not r.deleted]
  if not include_hidden:
    runs = [r for r in runs if r.type not in HIDDEN_RUN_TYPES]
  for run in runs:
    run._token, run._dry_run = token, dry_run
  return Runs(runs, side=side, commit=commit.get('id'), server=server)


# The Runs page's pages: GET /api/v1/runs answers at most that many runs at a time
RUNS_PAGE = 500
SCOPES = ('all', 'mine', 'others')
STATUSES = ('running', 'pending', 'failed', 'finished', 'missed')


def _since_days(since: int | datetime.timedelta | datetime.datetime | datetime.date | None) -> int | None:
  """Days, rounded up: the server's window"""
  if since is None:
    return None
  if isinstance(since, bool) or not isinstance(since, (int, datetime.timedelta, datetime.date)):
    raise TypeError(f"since={since!r}: days, a timedelta or a date")
  if isinstance(since, int):
    days: float = since
  elif isinstance(since, datetime.timedelta):
    days = since.total_seconds() / 86400
  else:
    start = since if isinstance(since, datetime.datetime) else datetime.datetime.combine(since, datetime.time())
    now = datetime.datetime.now(start.tzinfo) if start.tzinfo else datetime.datetime.now()
    days = (now - start).total_seconds() / 86400
  if days <= 0:
    raise ValueError(f"since={since!r} is not in the past")
  return max(1, math.ceil(days))


def _moment(date: datetime.datetime | datetime.date, end: bool = False) -> str:
  """A date for the server, in this machine's time zone unless it says: the start of a day, or its end"""
  if not isinstance(date, datetime.datetime):
    date = datetime.datetime.combine(date + datetime.timedelta(days=1) if end else date, datetime.time())
  return date.astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _project_runs(project: str, *, experiment: str | None, since: Any, until: datetime.datetime | datetime.date | None = None, scope: str | None, user: str | None,
                  status: str | Sequence[str] | None, include_ci: bool | None, filter: str | None,
                  limit: int | None, server: str | None, token: str | None, include_deleted: bool,
                  include_hidden: bool, dry_run: bool, ids: Sequence[str] = ()) -> Runs:
  """A project's runs across commits, from GET /api/v1/runs: what the Runs page lists"""
  if scope is not None and scope not in SCOPES:
    raise ValueError(f"scope={scope!r}: expected one of {', '.join(map(repr, SCOPES))}")
  statuses = [status] if isinstance(status, str) else list(status or [])
  unknown = [s for s in statuses if s not in STATUSES]
  if unknown:
    raise ValueError(f"status={status!r}: expected some of {', '.join(map(repr, STATUSES))}")
  if limit is not None and limit < 1:
    raise ValueError(f"limit={limit!r}: at least 1")
  server_url = (server or default_server()[0]).rstrip('/')
  params: dict[str, Any] = {'project': project}
  if experiment:
    params['experiment'] = '/'.join(part for part in experiment.split('/') if part)
  days = _since_days(since)
  if days:
    params['since_days'] = days
  if isinstance(since, datetime.date):
    # the exact date. Older servers only know the days
    params['from'] = _moment(since)
  if until is not None:
    if not isinstance(until, datetime.date):
      raise TypeError(f"until={until!r}: a date, or a date and time")
    params['to'] = _moment(until, end=True)
  if scope:
    params['scope'] = scope
  if user:
    params['user'] = user
  if statuses:
    params['status'] = ','.join(statuses)
  if filter:
    params['q'] = filter
  # like the Runs page: the CI's runs are left out unless asked
  if not include_ci:
    params['origin'] = 'webapp,local'
  if ids:
    # those of a link, also when they are older than its time window. Older servers ignore it, and answer the page
    params['ids'] = ','.join(ids)
  rows: list[dict[str, Any]] = []
  seen: set = set()
  offset = 0
  scanned = None
  while limit is None or len(rows) < limit:
    page_size = RUNS_PAGE if limit is None else min(RUNS_PAGE, limit - len(rows))
    answer = http_request(server_url, 'runs', params={**params, 'limit': page_size, 'offset': offset}, token=token)
    try:
      page = answer.json()
    except ValueError as e:
      raise ResultsError(f"{server_url} answered runs with what isn't JSON: update it, or name a commit") from e
    raw = getattr(answer, 'headers', None)
    headers = {k: v for k, v in raw.items() if isinstance(v, str)} if isinstance(raw, Mapping) else {}
    if not isinstance(page, list):
      raise ResultsError(f"{server_url} doesn't list runs across commits: update it, or name a commit")
    scanned = scanned or {k.lower(): v for k, v in headers.items()}.get('x-scanned')
    new = [row for row in page if row.get('id') not in seen]
    seen.update(row.get('id') for row in new)
    rows.extend(new)
    offset += len(page)
    # the last page, or one that brings nothing new
    if len(page) < page_size or not new:
      break
  if scanned:
    print(f"WARNING: the filter {filter!r} only looked at the {scanned} latest runs: give experiment= or a shorter since= to search the others.", file=sys.stderr)
  found = [Run.from_api(row, project=project, commit=(row.get('commit') or {}).get('id'),
                        batch=(row.get('batch') or {}).get('label') or 'default', server=server_url) for row in rows]
  if not include_deleted:
    found = [r for r in found if not r.deleted]
  if not include_hidden:
    found = [r for r in found if r.type not in HIDDEN_RUN_TYPES]
  for run in found:
    run._token, run._dry_run = token, dry_run
  return Runs(found, server=server_url)


def runs(url: str | None = None, *, project: str | None = None, commit: str | None = None, branch: str | None = None,
         batch: str | None = None, filter: str | None = None, side: str = 'new', server: str | None = None,
         token: str | None = None, include_deleted: bool = False, include_hidden: bool = False, dry_run: bool = False,
         experiment: str | None = None, since: int | datetime.timedelta | datetime.datetime | datetime.date | None = None,
         until: datetime.datetime | datetime.date | None = None, scope: str | None = None, user: str | None = None, status: str | Sequence[str] | None = None,
         include_ci: bool | None = None, limit: int | None = None) -> Runs:
  """
  The runs a web app page shows, as `Run` objects.

  Pass the page's address, or name the runs: `runs(project='group/repo', commit='abc123', batch='ci', filter='night')`
  (`commit` can be a branch or a tag; without it, the latest commit with results, on `branch` if given). Keyword
  arguments override what the URL says: `commit=` or `branch=` replaces the URL's. `side='reference'` gives the runs of
  the reference bar (`?reference=&batch_ref=&filter_ref=`) instead of the compared ones (`side='new'`).

  Runs across commits, like the web app's Runs page (whose address works too): give the project and `experiment=`, `since=`, `scope=`, `user=` or
  `status=`, without a commit or a URL. `runs(project='group/repo', experiment='backbone/lr-sweep', since=7)`: the runs
  of that experiment and of those under it, whoever ran them, on any commit, the running first, then the latest.
  `since`: days, a timedelta or a date (default: 30 days). `until`: a date, included: the runs that started before its end. `scope`: "mine", "others" or "all". `status`: "running",
  "pending", "failed", "finished", "missed" (finished, and it misses its targets), or several. `include_ci=True`: the CI's runs too, left out by default like on
  the page. `filter` is the web app's filter: it looks at the 5000 latest runs of the selection, and warns when there were
  more. `limit`: at most this many runs (default: all of them), before runs whose files were deleted are left out.

  `server`: the QA-Board server, when the URL doesn't say (its address, or when it is served under a path prefix).
  Without a URL, the server is the one `qa` uses (QABOARD_URL...). `token`: an API token, else the one `qa` is
  signed in with. Left out unless asked: runs whose files were deleted (`include_deleted`), and runs the web app
  doesn't list with the batch, like `qa optimize`'s iterations (`include_hidden`). With `dry_run=True`, `run.log_metrics()`
  prints what it would add instead of sending it: try scripts on it first (`run.log_metrics(..., dry_run=False)` sends anyway).
  """
  page = _runs_page(url, server) if url else None
  if page is not None:
    # the Runs page's address: what it lists, unless arguments say otherwise
    if side != 'new' or commit is not None or branch is not None or batch is not None:
      raise ValueError(f"{url} is a Runs page: it lists runs across commits, without commit=, branch=, batch= or side=")
    if page['nb_selected'] and not page['selected']:
      raise ValueError(f"{page['nb_selected']} runs were selected in the page, too many for its address, which doesn't name them. "
                       "Filter the runs in the page instead, or remove nb_selected from the address to read every run it lists.")
    narrowed = any(value is not None for value in (experiment, since, until, scope, user, status, include_ci, filter, limit))
    found = _project_runs(
      project or page['project'],
      ids=() if narrowed or len(page['selected']) > MAX_IDS else page['selected'],
      experiment=experiment if experiment is not None else page['experiment'],
      since=since if since is not None else page['since'],
      # other dates replace the page's
      until=until if until is not None or since is not None else page['until'],
      scope=scope if scope is not None else page['scope'],
      user=user if user is not None else page['user'],
      status=status if status is not None else page['status'],
      include_ci=include_ci if include_ci is not None else page['include_ci'],
      filter=filter if filter is not None else page['filter'],
      limit=limit, server=page['server'], token=token,
      include_deleted=include_deleted, include_hidden=include_hidden, dry_run=dry_run)
    if page['selected']:
      # the run open in the page, else the runs selected in the table: the page plots those
      found = Runs([r for r in found if r.public_id in page['selected'] or str(r.id) in page['selected']], server=found.server)
    return found
  across = {'experiment': experiment, 'since': since, 'until': until, 'scope': scope, 'user': user, 'status': status, 'include_ci': include_ci, 'limit': limit}
  if any(value is not None for value in across.values()):
    given = [name for name, value in (('url', url), ('commit', commit), ('branch', branch), ('batch', batch)) if value is not None]
    if given or side != 'new':
      raise ValueError(f"runs(experiment=, since=, scope=...) lists runs across commits: without {', '.join(given) or 'side'}. "
                       "For the runs of one commit, use runs(project=, commit=, batch=), or a web app URL.")
    if not project:
      raise ValueError("Which project? runs(project='group/repo', experiment='backbone/lr-sweep')")
    return _project_runs(project, experiment=experiment, since=since, until=until, scope=scope, user=user, status=status,
                         include_ci=include_ci, filter=filter, limit=limit, server=server, token=token,
                         include_deleted=include_deleted, include_hidden=include_hidden, dry_run=dry_run)
  if side not in SIDES:
    raise ValueError(f"side={side!r}: expected one of {', '.join(map(repr, SIDES))}. 'new' gives the runs compared, 'reference' those of the reference bar.")
  selected: _Side
  if url:
    selection = parse_url(url, server=server)
    selected = selection.reference if side == 'reference' else selection.new
    if side == 'reference' and not selected.commit and commit is None and branch is None:
      raise ValueError(f"{url} compares with the default reference: there is no ?reference= in it. Pick a reference in the web app, or name it: runs(project=…, commit=…)")
    server_url = selection.server
  else:
    if side == 'reference':
      raise ValueError("side='reference' needs a web app URL: without one, name the reference's runs: runs(project=…, commit=…)")
    if not project:
      raise ValueError("Give a web app URL, or the project (and commit, batch, filter): runs(project='group/repo', commit='abc123', batch='ci')")
    selected = _Side(project=project, commit=None)
    server_url = (server or default_server()[0]).rstrip('/')
  if commit is not None or branch is not None:
    side_commit, side_branch = commit or None, branch or None
  else:
    side_commit, side_branch = selected.commit, selected.branch
  selected = _Side(
    project=project or selected.project,
    commit=side_commit,
    branch=side_branch,
    batch=batch or selected.batch,
    filter=filter if filter is not None else selected.filter,
  )
  return _side_runs(server_url, selected, token=token, include_deleted=include_deleted, include_hidden=include_hidden, dry_run=dry_run)
