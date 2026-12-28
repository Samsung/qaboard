"""
Whether runs miss their targets: `outputs.missed`, saved when their results arrive.

[{"reason": "no face found"}, {"metric": "psnr", "value": 28.1, "target": 30, "smaller_is_better": false}], or NULL.
Saved, not computed when we read them: lists of commits count the runs of hundreds of batches in one query
(`missed_outputs`, models/Batch.py), and raising a target doesn't change what past commits say.
A column, not a key of `data`: counting NULLs doesn't read the runs' JSON.
The rules are `qa`'s too: qaboard/targets.py. Design: docs/rfcs/missed-targets.md
"""
from typing import Any, Dict, List, Optional

from qaboard.key_metrics import with_owners_definitions
from qaboard.targets import as_reasons, missed_targets, split_reasons, MAX_REASONS

from .metrics_definitions import available_metrics, clean_definitions


def _data(obj) -> Dict:
  data = getattr(obj, 'data', None)
  return data if isinstance(data, dict) else {}


def _owners_settings(ci_commit) -> Optional[Dict]:
  """What the owners of the commit's project set about its metrics (its Quality page)"""
  from sqlalchemy.orm import object_session
  from sqlalchemy.orm.exc import UnmappedInstanceError
  from .project_settings import metrics_settings
  try:
    session = object_session(ci_commit)
  except UnmappedInstanceError:
    return None
  return metrics_settings(session, ci_commit.project_id) if session is not None else None


def definitions_of(batch, ci_commit) -> Dict[str, Dict]:
  """How the metrics of a batch's runs are defined, with the directions the project's owners set: a commit can't change these"""
  return with_owners_definitions(declared_definitions(batch, ci_commit), _owners_settings(ci_commit))


def declared_definitions(batch, ci_commit) -> Dict[str, Dict]:
  """
  What a commit says about its metrics, like the web app (compute_config in webapp/src/selectors/batches.js):
  the batch's metrics file, else the commit's, else the project's, with the metrics declared in code.
  An empty metrics file ({}, the CLI's when projects have none) counts, like `??` in JavaScript.
  """
  batch_metrics, commit_data = _data(batch).get('qatools_metrics'), _data(ci_commit)
  if batch_metrics is not None or commit_data.get('qatools_metrics') is not None or commit_data.get('metrics_definitions'):
    return available_metrics(batch_metrics if batch_metrics is not None else commit_data.get('qatools_metrics'), commit_data.get('metrics_definitions'))
  project_data = _data(getattr(ci_commit, 'project', None))
  return available_metrics(project_data.get('qatools_metrics'), project_data.get('metrics_definitions'))


def save_missed(output, batch, ci_commit, declared: Any = None, keep_reasons: bool = False) -> None:
  """
  Sets what the run misses, from its metrics. The reasons it gave leave its metrics: they aren't values to compare.
  - declared: the definitions sent with the metrics, not saved yet
  - keep_reasons: metrics were added to the run, it doesn't take back what it said
  """
  if output.is_pending:
    output.missed = None
    return
  metrics, reasons = split_reasons(output.metrics or {})
  if len(metrics) != len(output.metrics or {}):
    output.metrics = metrics
  if keep_reasons:
    reasons = as_reasons([*reasons_of(output.missed), *reasons]) or []
  definitions = available_metrics({'available_metrics': declared_definitions(batch, ci_commit)}, clean_definitions(declared))
  definitions = with_owners_definitions(definitions, _owners_settings(ci_commit))
  missed: List[Dict] = [*({'reason': reason} for reason in reasons[:MAX_REASONS]), *missed_targets(metrics, definitions)]
  output.missed = missed or None


def reasons_of(missed: Optional[List[Dict]]) -> List[str]:
  return [m['reason'] for m in missed or [] if isinstance(m, dict) and isinstance(m.get('reason'), str)]
