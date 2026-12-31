"""
Metrics declared in code, next to those of the metrics file (outputs.metrics in qaboard.yaml).

The CLI sends with each run the definitions of the metrics its code declared (`qaboard.Metric`, `qaboard.define_metric`,
or a metrics_definitions.json the run wrote): `metrics_definitions` in POST /api/v1/output, e.g.
  {"latency": {"suffix": "ms", "smaller_is_better": true}, "frames": {"smaller_is_better": null}}
They are kept in the commit's data, and in the project's for commits on the reference branch (the project's are
what lists of commits use), under `metrics_definitions`: they never replace the metrics file's `qatools_metrics`.
Readers merge both, field by field, the code winning (`available_metrics` below, `merge_metrics_definitions` in
`webapp/src/metrics/metricDefinitions.js`).
"""
from typing import Any, Dict, Optional

from sqlalchemy.orm.attributes import flag_modified

from qaboard.metrics import clean_definition, with_default_direction

from .reference_branch import reference_branch_of


# More is likely a bug, e.g. a metric per frame: we don't let it bloat commits and projects, which most pages load
MAX_DEFINITIONS = 5000
MAX_KEY_LENGTH = 200
# keys that would change the prototype of the web app's objects
FORBIDDEN_KEYS = {'__proto__', 'constructor', 'prototype'}


def clean_definitions(definitions: Any) -> Dict[str, Dict]:
  """
  The definitions we keep: metric keys mapped to their valid fields (`clean_definition` in qaboard/metrics.py, like the
  CLI). The endpoint is not authenticated: we don't trust what clients send.
  """
  if not isinstance(definitions, dict) or len(definitions) > MAX_DEFINITIONS:
    return {}
  cleaned = {}
  for key, definition in definitions.items():
    key = str(key)
    if not key or len(key) > MAX_KEY_LENGTH or key in FORBIDDEN_KEYS:
      continue
    definition, _invalid = clean_definition(definition)
    if definition:
      cleaned[key] = definition
  return cleaned


def merged_definitions(known: Optional[Dict], new: Dict) -> Optional[Dict]:
  """
  The known definitions updated with new ones, each replaced as a whole. None when nothing changes.
  Beyond MAX_DEFINITIONS, we only update the known ones.
  """
  known = known or {}
  changed = {key: definition for key, definition in new.items() if known.get(key) != definition}
  if len(known) + sum(1 for key in changed if key not in known) > MAX_DEFINITIONS:
    changed = {key: definition for key, definition in changed.items() if key in known}
  if not changed:
    return None
  return {**known, **changed}


def available_metrics(qatools_metrics: Optional[Dict], definitions: Optional[Dict]) -> Dict[str, Dict]:
  """The metrics file's available_metrics, with the definitions from code merged in, field by field"""
  metrics = dict((qatools_metrics or {}).get('available_metrics') or {})
  for key, definition in (definitions or {}).items():
    metrics[key] = {**(metrics.get(key) or {}), **definition}
  return metrics


def completed_definitions(definitions: Any, ci_commit) -> Dict[str, Dict]:
  """
  The definitions a script sends with the metrics it adds to a run, which can be partial, e.g. only a unit. The fields it
  leaves out stay as the commit's code declared them. Without a direction anywhere we don't know which way is better:
  null, as leaving it out means "smaller is better" (`with_default_direction`, what `qa` sends with runs).
  """
  data = ci_commit.data if isinstance(ci_commit.data, dict) else {}
  project_data = getattr(ci_commit.project, 'data', None)
  project_data = project_data if isinstance(project_data, dict) else {}
  known = data.get('metrics_definitions') or {}
  metrics_file = (data.get('qatools_metrics') or project_data.get('qatools_metrics') or {}).get('available_metrics')
  completed = {key: {**(known.get(key) or {}), **definition} for key, definition in clean_definitions(definitions).items()}
  return with_default_direction(completed, metrics_file)


def _save(session, obj, definitions: Dict) -> bool:
  """Merges the definitions into obj.data, locking its row so that concurrent runs don't lose each other's"""
  if merged_definitions((obj.data or {}).get('metrics_definitions'), definitions) is None:
    return False
  session.refresh(obj, with_for_update=True)
  if obj.data is None:
    obj.data = {}
  updated = merged_definitions(obj.data.get('metrics_definitions'), definitions)
  if updated is not None:
    obj.data['metrics_definitions'] = updated
    flag_modified(obj, 'data')
  session.commit()
  return updated is not None


def save_metrics_definitions(session, ci_commit, data: Dict, trust_branch: bool = True) -> None:
  """
  Saves the metrics a run declared in its commit, and in its project if the commit is on the reference branch
  (or if the project doesn't know any). Most runs declare what's already saved: then we don't write anything.
  One transaction per row, so that we never hold both locks.
  Without `trust_branch` (batch tokens), the branch and reference branch are QA-Board's, not what the run says.
  """
  definitions = clean_definitions(data.get('metrics_definitions'))
  if not definitions:
    return
  _save(session, ci_commit, definitions)

  project = ci_commit.project
  if not trust_branch:
    if ci_commit.branch and ci_commit.branch == reference_branch_of(project.data):
      _save(session, project, definitions)
    return
  # the reference branch of the qaboard.yaml the run sent, else the project's
  reference = reference_branch_of(project.data, data.get('qaboard_config') or None)
  is_reference = data.get('commit_branch') == reference
  if is_reference:
    # the branch, and which one is the reference, are what the sender says: like for the project's configuration
    from .sender_trust import speaks_for_branch
    is_reference = speaks_for_branch(project.id, reference)
  if is_reference or not (project.data or {}).get('metrics_definitions'):
    _save(session, project, definitions)
