"""
How long a project's results and artifacts are kept: its owners say so in its Admin → Retention page, admins can
override it, and the cleanups (clean.py, jobs/garbage_collect.py) follow it.

What applies to a project, from the strongest:
1. an admin's override, of the project or the closest of its parents (the `retention_override` section of ProjectSettings),
2. what the owners set, for the project or the closest of its parents (its `retention` section): subprojects inherit it,
3. the server's `retention.default`.
The owners' values and the default are capped by the server's `retention.max`. Overrides aren't: they're how admins make exceptions.

qaboard.yaml's `storage.garbage` used to say it. A migration copied it to the settings (alembic/versions/928ba1f0b313).
It's still read, once, for projects where nobody set anything, neither for them nor their parents: until a cleanup saves
it in their settings (`adopt`). When it can't be read, we don't know what the project wants: `Retention.error` says why, and
the cleanups must skip the project, never use the default.
"""
import datetime
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from .durations import parse_time


SECTION, OVERRIDE = 'retention', 'retention_override'
# never deleted by age
FOREVER = 'forever'
# artifacts: deleted with the commit's results
WITH_RESULTS = 'results'
# with nothing set. `results: None`: the server's default
UNSET: Dict[str, Any] = {"results": None, "artifacts": FOREVER, "keep_artifacts": [], "reference_branch": False}
MAX_KEEP, MAX_REASON = 100, 500


class RetentionError(ValueError):
  """With a sentence for people: what to fix"""


def delta(value: str) -> Optional[datetime.timedelta]:
  """None: forever"""
  return None if value == FOREVER else parse_time(value)


def clean_duration(value, name: str) -> str:
  """"1month", "2weeks"... or "forever". Raises RetentionError"""
  from .clock import utcnow
  if isinstance(value, str) and value.strip().lower() in (FOREVER, 'unlimited', 'never'):
    return FOREVER
  try:
    if not isinstance(value, str) or not value.strip():
      raise ValueError()
    value = value.strip()
    if parse_time(value) <= datetime.timedelta(0):
      raise ValueError()
    utcnow() - parse_time(value)  # there is a date that long ago
  except (AssertionError, ValueError, TypeError, OverflowError):
    raise RetentionError(f"{name}: expected a duration like 1month, 2weeks or 1year, or forever, got {value!r}")
  return value


def longest(*values: str) -> str:
  return FOREVER if FOREVER in values else max(values, key=parse_time)


def shortest(*values: str) -> str:
  limited = [value for value in values if value != FOREVER]
  return min(limited, key=parse_time) if limited else FOREVER


def clean_retention(value: Any) -> Optional[Dict[str, Any]]:
  """What owners save. None: the parent project's, else the server's default. Raises RetentionError"""
  if value is None:
    return None
  if not isinstance(value, dict):
    raise RetentionError(f"retention: expected an object with {', '.join(UNSET)}")
  if unknown := set(value) - set(UNSET):
    raise RetentionError(f"retention: unknown keys {', '.join(sorted(map(str, unknown)))}. Use: {', '.join(UNSET)}")
  results = value.get('results')
  artifacts = value.get('artifacts') or FOREVER
  keep = value.get('keep_artifacts') or []
  if not isinstance(keep, list) or not all(isinstance(k, str) for k in keep):
    raise RetentionError("retention.keep_artifacts: expected a list of artifact groups, paths or patterns")
  keep = [k.strip() for k in keep if k.strip()]
  if len(keep) > MAX_KEEP or any(len(k) > 500 for k in keep):
    raise RetentionError(f"retention.keep_artifacts: at most {MAX_KEEP} of them, of 500 characters")
  reference_branch = value.get('reference_branch') or False
  if not isinstance(reference_branch, bool):
    raise RetentionError("retention.reference_branch: expected true or false")
  return {
    "results": None if results is None else clean_duration(results, 'retention.results'),
    "artifacts": WITH_RESULTS if artifacts == WITH_RESULTS else clean_duration(artifacts, 'retention.artifacts'),
    "keep_artifacts": keep,
    "reference_branch": reference_branch,
  }


def check_max(retention: Optional[Dict[str, Any]], top: str) -> None:
  """
  Raises RetentionError when owners ask for more than the server's maximum. But for artifacts kept forever: it's what
  projects have when they say nothing, and it's capped.
  """
  for name in ('results', 'artifacts'):
    value = (retention or {}).get(name)
    if not value or value == WITH_RESULTS or (name == 'artifacts' and value == FOREVER):
      continue
    if delta(shortest(value, top)) != delta(value):
      raise RetentionError(f"This server keeps {name} at most {top}: ask its administrators for more")


def clean_override(value: Any) -> Optional[Dict[str, Any]]:
  """What admins impose on a project: `results`, `artifacts` or both, and why. None removes it. Raises RetentionError"""
  if value is None:
    return None
  if not isinstance(value, dict) or set(value) - {'results', 'artifacts', 'reason'}:
    raise RetentionError("override: expected an object with `results`, `artifacts` and `reason`")
  override: Dict[str, Any] = {}
  if value.get('results') is not None:
    override['results'] = clean_duration(value['results'], 'override.results')
  if value.get('artifacts') is not None:
    override['artifacts'] = WITH_RESULTS if value['artifacts'] == WITH_RESULTS else clean_duration(value['artifacts'], 'override.artifacts')
  if not override:
    raise RetentionError("override: give `results`, `artifacts` or both, or null to remove it")
  reason = value.get('reason') or ''
  if not isinstance(reason, str) or len(reason) > MAX_REASON:
    raise RetentionError(f"override.reason: expected a text, at most {MAX_REASON} characters")
  return {**override, "reason": reason.strip()}


def from_yaml(config: Any) -> Optional[Dict[str, Any]]:
  """`storage.garbage` of a qaboard.yaml as owners' settings, None if it doesn't have it. Raises RetentionError"""
  storage = config.get('storage') if isinstance(config, dict) else None
  garbage = storage.get('garbage') if isinstance(storage, dict) else None
  if not garbage:
    return None
  if not isinstance(garbage, dict):
    raise RetentionError(f"qaboard.yaml's storage.garbage: expected a mapping, got {garbage!r}")
  artifacts = garbage.get('artifacts') or {}
  if not isinstance(artifacts, dict):
    artifacts = {}
  keep = artifacts.get('keep') or []
  return clean_retention({
    "results": clean_duration(garbage['after'], "qaboard.yaml's storage.garbage.after") if 'after' in garbage else None,
    "artifacts": WITH_RESULTS if artifacts.get('delete') is True else FOREVER,
    "keep_artifacts": [keep] if isinstance(keep, str) else [str(k) for k in keep if k] if isinstance(keep, list) else [],
    "reference_branch": bool(garbage.get('can_delete_reference_branch')),
  })


class Server(NamedTuple):
  default: str
  max: str


def of_server(session) -> Server:
  """
  The settings `retention.default` and `retention.max`. Read from the caller's session, not with setting(): when it can't
  read the database, it answers with the settings' defaults, and we'd delete what admins asked to keep.
  """
  from .models import Setting
  from .settings import default
  saved = {key: (value or {}).get('value') for key, value in
           session.query(Setting.key, Setting.value).filter(Setting.key.in_(['retention.default', 'retention.max']))}
  return Server(default=clean_duration(saved.get('retention.default') or default('retention.default'), 'retention.default'),
                max=clean_duration(saved.get('retention.max') or FOREVER, 'retention.max'))


def lineage(project_id: str) -> List[str]:
  """The project, then its parents, the closest first: a/b/c, a/b, a"""
  parts = project_id.split('/')
  return ['/'.join(parts[:n]) for n in range(len(parts), 0, -1)]


class Retention(NamedTuple):
  """What applies to a project"""
  # durations, or FOREVER. Artifacts are never WITH_RESULTS here
  results: str
  artifacts: str
  keep_artifacts: List[str]
  reference_branch: bool
  # where it comes from: "project", "parent", "server", "qaboard.yaml", and the project that sets it
  source: str = 'server'
  source_project: Optional[str] = None
  # the owners' section as saved, or None
  section: Optional[Dict[str, Any]] = None
  # {results, artifacts, reason, project, at, by}
  override: Optional[Dict[str, Any]] = None
  # the server's maximum shortened what the project asks
  capped: bool = False
  # why we can't tell: nothing must be deleted
  error: Optional[str] = None

  @property
  def default_results(self) -> bool:
    """The project says nothing about its results: the server's default applies"""
    return not (self.section or {}).get('results') and not (self.override or {}).get('results')


def _rows(session, ids: List[str]) -> Dict[str, Tuple[dict, dict]]:
  from .models import ProjectSettings
  query = session.query(ProjectSettings.project_id, ProjectSettings.data, ProjectSettings.updated).filter(ProjectSettings.project_id.in_(ids))
  return {project_id: (data or {}, updated or {}) for project_id, data, updated in query}


def _yaml_of(session, ids: List[str]) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
  """(the closest project whose qaboard.yaml says something, what it says). Raises RetentionError"""
  from .models import Project
  configs = {project_id: config for project_id, config in
             session.query(Project.id, Project.data['qatools_config']).filter(Project.id.in_(ids))}
  for project_id in ids:
    if section := from_yaml(configs.get(project_id)):
      return project_id, section
  return None, None


_SAVED = object()  # not `None`: owners can try inheriting


def of_project(session, project_id: str, own=True, default: Optional[str] = None, try_section: Any = _SAVED, overrides=True) -> Retention:
  """
  What applies to a project. `own=False`: what would if its owners set nothing (what it inherits).
  `default`: used if it's longer than the server's (from schedules saved before retention.default existed).
  `try_section`: what would if its owners saved this (`clean_retention`). `overrides=False`: without the admins' overrides.
  """
  ids = lineage(project_id)
  rows = _rows(session, ids)
  if try_section is not _SAVED:
    data, updated = rows.get(project_id, ({}, {}))
    rows[project_id] = {**data, SECTION: try_section}, {**updated, SECTION: {}}
  section, source, source_project, error = None, 'server', None, None
  asked = ids if own else ids[1:]
  for id in asked:
    data, _ = rows.get(id, ({}, {}))
    if isinstance(data.get(SECTION), dict):
      section, source, source_project = data[SECTION], 'project' if id == project_id else 'parent', id
      break
  # nobody ever chose, here or in a parent: `updated` remembers those who chose the default
  if section is None and not any(SECTION in updated for _, updated in rows.values()):
    try:
      source_project, section = _yaml_of(session, asked)
      source = 'qaboard.yaml' if section else 'server'
    except RetentionError as e:
      error = str(e)

  found = {**UNSET, **(section or {})}
  server = of_server(session)
  top = server.max
  results = found['results'] or longest(*(v for v in (server.default, default) if v))
  artifacts = results if found['artifacts'] == WITH_RESULTS else found['artifacts']
  capped = shortest(results, top) != results or shortest(artifacts, top) != artifacts
  results, artifacts = shortest(results, top), shortest(artifacts, top)

  override = None
  for id in ids if overrides else []:
    data, updated = rows.get(id, ({}, {}))
    if isinstance(data.get(OVERRIDE), dict):
      saved = data[OVERRIDE]
      change = updated.get(OVERRIDE) or {}
      override = {"results": saved.get('results'), "artifacts": saved.get('artifacts'), "reason": saved.get('reason') or '',
                  "project": id, "at": change.get('at'), "by": change.get('by')}
      results = saved.get('results') or results
      artifacts = saved.get('artifacts') or (results if found['artifacts'] == WITH_RESULTS else artifacts)
      artifacts = results if artifacts == WITH_RESULTS else artifacts
      break
  return Retention(results=results, artifacts=artifacts, keep_artifacts=list(found['keep_artifacts']), reference_branch=bool(found['reference_branch']),
                   source=source, source_project=source_project, section=section, override=override, capped=capped, error=error)


def adopt(session, project_id: str) -> None:
  """
  Saves in the settings what a project's qaboard.yaml says, the first time a cleanup follows it: from then on, only the
  settings count. The caller commits.
  """
  from .audit import system_audit
  from .project_settings import save_section
  retention = of_project(session, project_id)
  if retention.source != 'qaboard.yaml' or retention.error or retention.source_project is None:
    return
  save_section(session, retention.source_project, SECTION, retention.section)
  system_audit('project_settings.update', label='qaboard.yaml', target_type='project', target_id=retention.source_project,
               target_label=retention.source_project, project_id=retention.source_project,
               changes={key: {"from": None, "to": value} for key, value in (retention.section or {}).items()},
               meta={"section": SECTION, "from": "storage.garbage in qaboard.yaml"})


def describe(retention: Retention) -> dict:
  return {
    "results": retention.results, "artifacts": retention.artifacts,
    "keep_artifacts": retention.keep_artifacts, "reference_branch": retention.reference_branch,
    "source": retention.source, "source_project": retention.source_project,
    "capped": retention.capped, "error": retention.error,
  }


def serialize(session, project_id: str) -> dict:
  """For the project's Retention page"""
  applies = of_project(session, project_id)
  server = of_server(session)
  data, updated = _rows(session, [project_id]).get(project_id, ({}, {}))
  change = updated.get(SECTION)
  own = data.get(SECTION) if isinstance(data.get(SECTION), dict) else applies.section if applies.source == 'qaboard.yaml' and applies.source_project == project_id else None
  return {
    # what the owners set here, null if they set nothing: `inherited` applies
    "own": own,
    "own_updated": {"at": change.get('at'), "by": change.get('by')} if isinstance(change, dict) else None,
    "applies": describe(applies),
    "inherited": describe(of_project(session, project_id, own=False, overrides=False)),
    "override": applies.override,
    "server": {"default": server.default, "max": server.max},
  }
