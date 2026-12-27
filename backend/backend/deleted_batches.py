"""
Remembering deleted batches (models/DeletedBatch.py): take a `snapshot` of a batch before deleting it, `record` it once
it's deleted. `not_replaced()` filters out the records of batches created again on their commit.
"""
from backend import clock


def snapshot(session, batch, runs=None):
  """
  What to remember of a batch, taken before it's deleted (its row and runs are gone after), or None for batches that
  never had a run. `runs`: how many it has, else counted. Pass it to `record` once the batch is deleted: batch.delete() keeps batches with runs it couldn't delete.
  """
  from backend.models import Output
  if runs is None:
    runs = session.query(Output.id).filter(Output.batch_id == batch.id).count()
  if not runs and batch.latest_output_datetime is None:
    return None
  return {
    "batch_id": batch.id,
    "ci_commit_id": batch.ci_commit_id,
    "label": batch.label or 'default',
    "origin": batch.origin,
    "user_name": batch.user_name,
    "user_id": batch.user_id,
    "runs": runs,
    "latest_output_datetime": batch.latest_output_datetime,
  }


def record(session, snapshot, deleted_by=None):
  """Remembers the batch of the `snapshot`, if it was deleted. Doesn't commit."""
  from backend.models import Batch, DeletedBatch
  if snapshot is None:
    return None
  if session.query(Batch.id).filter(Batch.id == snapshot["batch_id"]).first() is not None:
    return None
  fields = {k: v for k, v in snapshot.items() if k != "batch_id"}
  deleted = DeletedBatch(**fields, deleted_at=clock.utcnow(), deleted_by=deleted_by)
  session.add(deleted)
  return deleted


def not_replaced():
  """Records whose commit doesn't have a batch of the same name again"""
  from sqlalchemy import and_, exists, not_
  from backend.models import Batch, DeletedBatch
  return not_(exists().where(and_(Batch.ci_commit_id == DeletedBatch.ci_commit_id, Batch.label == DeletedBatch.label)))
