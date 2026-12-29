"""
The batches that ran the same inputs as another: what it can be compared with when the reference's results have none of its
inputs (/api/v1/batches?same_inputs_as=, webapp/src/comparison/sameInputs.js).

Inputs are the same like for the runs compared (backend/compare.py `matching_output`): the same path, else the same
metadata.id. The same path in another database counts too: runs are compared with it when their own database's isn't there.
"""
import time
from typing import Dict, List, Optional, Tuple

from sqlalchemy import text

from ..git_refs import on_branch
from ..models import Batch, CiCommit
from ..runs_list import experiment_of

# The latest batches before it: older ones are rarely what people look for, and we have to read their runs
MAX_CANDIDATES = 300
# ...the latest first, by this many, until it takes too long: where each batch has thousands of runs, on the same inputs
CHUNK = 60
MAX_SECONDS = 1.0

# The batch's inputs, `input` says which, and those that are the same by their path or their metadata.id (which
# input_metadata has as rows, backend/inputs/metadata_sync.py)
SAME_SQL = """
WITH mine AS MATERIALIZED (
  SELECT DISTINCT t.path, nullif(t.meta ->> 'id', '') AS meta_id
  FROM (SELECT DISTINCT test_input_id FROM outputs WHERE batch_id = :batch_id AND deleted IS NOT TRUE) o
  JOIN test_inputs t ON t.id = o.test_input_id
)
SELECT t.id, dense_rank() OVER (ORDER BY t.input) AS input FROM (
  SELECT t.id, m.path AS input FROM mine m JOIN test_inputs t ON t.path = m.path
  UNION
  SELECT i.test_input_id, m.path
  FROM mine m
  JOIN metadata_keys k ON k.key = 'id'
  JOIN metadata_values v ON v.key_id = k.id AND v.value = m.meta_id
  JOIN input_metadata i ON i.key_id = k.id AND i.value_id = v.id
) t
"""

SHARED_SQL = """
SELECT batch_id, count(*) FROM (
  SELECT DISTINCT o.batch_id, s.input
  FROM outputs o JOIN unnest(:ids, :inputs) AS s(id, input) ON s.id = o.test_input_id
  WHERE o.batch_id = ANY(:candidates) AND o.deleted IS NOT TRUE AND o.is_pending IS NOT TRUE AND o.is_failed IS NOT TRUE
) ran GROUP BY batch_id
"""


def batches_with_same_inputs(session, batch: Batch, reference_branch: Optional[str], limit: int = 20) -> List[Tuple[int, Dict[str, int]]]:
  """
  [(batch id, {shared, total})], the best first: how many of the `total` inputs of `batch` they ran without failing. Not how
  many others they ran: the CI's batch of 100 inputs is as good a reference for 8 of them as a batch of those 8.
  With as many inputs: the same experiment's, then the reference branch's, then those of its own branch, then the latest.
  """
  commit = batch.ci_commit
  query = (session.query(Batch.id, Batch.label, CiCommit.branch, on_branch(session, reference_branch or '', commit.project_id).label('on_reference'))
           .join(CiCommit, Batch.ci_commit_id == CiCommit.id)
           .filter(CiCommit.project_id == commit.project_id, Batch.id != batch.id))
  if batch.latest_output_datetime:
    query = query.filter(Batch.latest_output_datetime <= batch.latest_output_datetime)
  candidates = query.order_by(Batch.latest_output_datetime.desc().nulls_last(), Batch.id.desc()).limit(MAX_CANDIDATES).all()
  if not candidates:
    return []
  same = session.execute(text(SAME_SQL), {'batch_id': batch.id}).all()
  total = len({input for _, input in same})
  counts: Dict[int, Dict[str, int]] = {}
  until = time.monotonic() + MAX_SECONDS
  for start in range(0, len(candidates) if same else 0, CHUNK):
    chunk = [c.id for c in candidates[start:start + CHUNK]]
    rows = session.execute(text(SHARED_SQL), {'ids': [id for id, _ in same], 'inputs': [input for _, input in same], 'candidates': chunk})
    counts.update({id: {'shared': shared, 'total': total} for id, shared in rows})
    if time.monotonic() > until:
      break
  experiment = experiment_of(batch.label)
  # (sorted() is stable: the latest first)
  found = sorted((c for c in candidates if c.id in counts), key=lambda c: (
    -counts[c.id]['shared'],
    experiment_of(c.label) != experiment,
    not c.on_reference,
    not commit.branch or c.branch != commit.branch,
  ))
  return [(c.id, counts[c.id]) for c in found[:limit]]
