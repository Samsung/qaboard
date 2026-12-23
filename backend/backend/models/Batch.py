"""
Represents runs belonging to the same commit.
It might by a CI job, or tuning experiments.
"""
import logging
from backend import clock
from pathlib import Path

from sqlalchemy import ForeignKey, Integer, String, DateTime, Float, Numeric, text, literal_column
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import UniqueConstraint, Column, Index
from sqlalchemy.orm import relationship
from sqlalchemy import func, case, and_, cast
from sqlalchemy.exc import DataError

from qaboard.conventions import batch_folder_name
from qaboard.api import dir_to_url

from backend.models import Base, Output
from backend.models.Output import outputs_of_batches
from backend.metrics_aggregation import metric_names
from backend.storage import UnsafePathError
from backend.run_folders import SharedFolderError
from backend.public_ids import public_id_column

logger = logging.getLogger(__name__)



def with_log_dir_url(submission, batch_id=None):
  """
  Where the webapp can read the logs of a batch started from QA-Board, and if `qa batch` ended, when it ran on the
  server: with `batch_id`, that final status is recorded in the batch, so we read it from storage only once.
  While `qa batch` waits to start, `pending_note` says why, if its runner wrote it.
  """
  from backend.local_jobs import refresh_status, persist_final_status
  from backend.submissions import pending_note
  refreshed = refresh_status(submission)
  if batch_id is not None and isinstance(submission, dict) and refreshed.get('status') != submission.get('status'):
    persist_final_status(batch_id, refreshed)
  submission = refreshed
  note = pending_note(submission)
  if note:
    submission = {**submission, 'pending_note': note}
  if isinstance(submission, dict) and submission.get('runner') == 'agent':
    # an agent of the project runs it (backend/agents.py): no folder of ours, the end of its output is with its request
    if submission.get('agent_status') == 'waiting':
      note = "Waiting for an agent of the project to take it (qa agent run, on its team's machine)."
      if submission.get('dispatched'):
        note = f"Waiting for the CI job that runs it to start ({submission['dispatched']})."
      submission = {**submission, 'pending_note': note}
    return {**submission, 'log_dir_url': f"/api/v1/agents/requests/{submission.get('id')}"}
  try:
    return {**submission, 'log_dir_url': dir_to_url(Path(submission['log_dir']))}
  except Exception:
    return submission


class Batch(Base):
  __tablename__ = 'batches'
  id = Column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id = public_id_column()
  created_date = Column(DateTime, default=clock.utcnow, nullable=False)
  data = Column(
    JSONB(),
    nullable=False,
    default=dict,
    server_default='{}',
    # FIXME?
    # https://stackoverflow.com/questions/38961396/sqlalchemy-set-default-value-for-postgres-json-column
    # says we should use this?
    # default=text("'{}'::jsonb"),
    # server_default=text("'{}'::jsonb"),
  )

  ci_commit_id = Column(Integer(), ForeignKey('ci_commits.id'), index=True)
  ci_commit = relationship("CiCommit", back_populates="batches", foreign_keys=[ci_commit_id])

  # identifies eg whether it is the default CI job, or a tuning experiment...
  label = Column(String(), default="default")

  # Where it comes from: webapp, local or ci, and who started it (backend/origins.py). NULL for batches from before,
  # until the migration e9b1c3d5f7a2 fills them in.
  origin = Column(String())
  user_name = Column(String())
  # the verified user, when it was sent with a token or started from the web app
  user_id = Column(Integer(), ForeignKey('users.id', ondelete='SET NULL', name='fk_batches_user_id'))
  # when it last got a run: lists of recent batches
  latest_output_datetime = Column(DateTime())

  __table_args__ = (
    UniqueConstraint('ci_commit_id', 'label', name='_ci_commit__label'),
    # The batches started from QA-Board: "Activity" shows those that will start soon (backend/run_activity.py)
    Index('ix_batches_submissions', 'id', postgresql_where=text("data ? 'submissions'")),
    # Users' recent batches (the home page, the project page), created by the migration e9b1c3d5f7a2
    Index('ix_batches_user_id_latest_output_datetime', 'user_id', 'latest_output_datetime'),
    Index('ix_batches_user_name_latest_output_datetime', 'user_name', 'latest_output_datetime'),
    Index('ix_batches_latest_output_datetime', 'latest_output_datetime'),
  )

  batch_dir_override = Column(String())

  outputs = relationship("Output",
                         back_populates="batch",
                         cascade="all, delete-orphan"
                        )


  @property
  def batch_dir(self):
    if self.batch_dir_override:
      return Path(self.batch_dir_override)
    else:
      return self.ci_commit.outputs_dir / batch_folder_name(self.label)


  def to_dict(self, session, with_outputs=False, with_aggregation=None, stats=None, outputs=None):
    """
    `stats` are the batch's counts of outputs and aggregated metrics, from batches_stats().
    When serializing many batches, compute them all at once and pass them here.
    `outputs`: with `with_outputs`, the serialized outputs, from outputs_of_batches(). Read here if not given.
    """
    batch_dir = self.batch_dir
    if with_outputs:
      if outputs is None:
        outputs = outputs_of_batches(session, [self])[self.id]
      outputs = {'outputs': outputs}
    else:
      outputs = {}
    if stats is None:
      stats = batches_stats(session, [self.id], with_aggregation).get(self.id, no_stats)
    data = self.data if self.data else {} # None check for old batches (todo: migrate them properly)
    if data.get('submissions'):
      data = {**data, 'submissions': {id: with_log_dir_url(s, self.id) for id, s in data['submissions'].items()}}
    return {
        'id': self.id,
        # what links and clients use (backend/public_ids.py): null for batches from before public ids
        'public_id': self.public_id,
        'commit_id': self.ci_commit.hexsha,
        'label': self.label,
        'created_date': self.created_date.isoformat(),
        'origin': self.origin,
        'user_name': self.user_name,
        'latest_output_datetime': self.latest_output_datetime.isoformat() if self.latest_output_datetime else None,
        'data': data,
        'batch_dir_url': dir_to_url(batch_dir),
        **stats,
        **outputs,
    }

  def __repr__(self):
    return (f"<Batch commit='{self.ci_commit.hexsha}' "
            f"label='{self.label}' "
            f"outputs={len(self.outputs)} />")

  def rename(self, label, db_session):
    # Note that the output directories will still be based on the old label, we don't move/copy anything
    self.label = label
    db_session.add(self)
    db_session.commit()

  def stop(self, session):
    # TODO: it's a bit overkill to stop everything, and may even yield errors...
    # TODO: can we after the stop() just mark all outputs as is_pending:False ?
    # Batch.data.commands is written by unauthenticated API calls, and the runners use those options to build shell
    # commands (e.g. `bkill` via the LSF bridge) or to pick a cluster. So we only forward the few options needed to
    # stop jobs, after validating them: see backend/runner_jobs.py. What we may not stop is a warning.
    from backend.runner_jobs import stop_batch_jobs, mark_drivers_stopped
    from backend.local_jobs import stop_local_submissions
    # first the `qa batch` that run on the server, so that they don't start more runs. Those on another replica of
    # the server are errors, not warnings: their runs go on, and stopping again may reach that replica.
    # the batches an agent of the project runs: their requests end, the agent stops what it runs (backend/agents.py)
    from backend import agents
    if agents.stop_batch(self.id):
      session.commit()
    local = stop_local_submissions(self.data)
    if local["stopped"]:
      self.data = mark_drivers_stopped(self.data, local["stopped"])
      session.add(self)
      session.commit()
    stopped = stop_batch_jobs(self.data, any([o.is_pending for o in self.outputs]), self.ci_commit.project_id)
    if stopped is None:
      if local["errors"]:
        return {"error": local["errors"]}
      self.revoke_tokens()
      return {}
    stopped["errors"] = local["errors"] + stopped["errors"]
    if stopped["stopped_drivers"]:
      self.data = mark_drivers_stopped(self.data, stopped["stopped_drivers"])
      session.add(self)
      session.commit()
    errors = stopped["errors"]
    if errors:
      return {"error": errors}
    else:
      from backend.run_activity import cancel_notifications
      stopped_commands = set()
      for o in self.outputs:
        if o.is_pending:
          o.is_failed = True
          o.set_status(False, False)
          # also says the server ended it: if it still runs, it ends when it says so (api/outputs.py)
          o.data = {**(o.data or {}), 'failed_reason': "Its batch was stopped."}
          session.add(o)
          if o.data.get('root_command_id'):
            stopped_commands.add(o.data['root_command_id'])
      session.commit()
      # users who stop their batch get no "batch ended" email (user guide), but it doesn't wait forever
      cancel_notifications(sorted(stopped_commands), "Its batch was stopped.")
      self.revoke_tokens()
      return {"warnings": stopped["warnings"]} if stopped["warnings"] else {}

  def revoke_tokens(self):
    """The tokens of the batches QA-Board started here (tokens.mint_for_batch): once stopped, their runs send nothing"""
    from backend.tokens import revoke_batch_tokens
    submissions = (self.data or {}).get('submissions') or {}
    if submissions:
      revoke_batch_tokens(list(submissions), reason="its batch was stopped")

  def delete(self, session, soft=False, only_failed=False, filter=None):
    """
    Delete the batch and all related outputs.
    By default it will be a "hard" delete where the metadata+files are deleted from the database/disk.
    With soft deletes, only the files are deleted.
    Note: You should call .stop() before.
    Returns how many runs' files were kept, because other runs' files are in the same folder (backend/run_folders.py).
    """
    still_has_outputs = False
    files_kept = 0
    outputs = [o for o in self.outputs if o.is_failed or not only_failed]
    if len(outputs) < len(self.outputs):
      still_has_outputs = True
    also = [o.id for o in outputs]
    for output in outputs:
      try:
        if output.delete(soft=soft, filter=filter, also=also):
          files_kept += 1
      except UnsafePathError as e:
        files_kept += isinstance(e, SharedFolderError)
        # we keep the output, so that admins can see it and its files are not lost
        logger.warning("Not deleting %s: %s", output, e)
        still_has_outputs = True
        continue
      if not soft:
        session.delete(output)
    if not still_has_outputs and not soft:
      session.delete(self)
    session.commit()
    return files_kept


no_stats = {
  'aggregated_metrics': {},
  'valid_outputs': 0,
  'pending_outputs': 0,
  'running_outputs': 0,
  'failed_outputs': 0,
  'missed_outputs': 0,
  'deleted_outputs': 0,
}
# keeps the query reasonable whatever clients ask for
max_aggregated_metrics = 20


def batches_stats(session, batch_ids, metrics_to_aggregate=None):
  """
  In one query for many batches: their number of outputs per status, and the median, average
  and sum of some metrics over their valid outputs (`metrics_to_aggregate`: {name: target}).
  Returns {batch_id: {'valid_outputs': 10, ..., 'aggregated_metrics': {'loss_median': 0.1, 'loss_average': 0.2, 'loss_sum': 2}}}
  Batches without outputs are missing.
  """
  if not batch_ids:
    return {}
  # e.g. {"loss": 0.1}, a list of names, or anything clients send
  metrics = metric_names(metrics_to_aggregate)[:max_aggregated_metrics]
  # Output.metrics is JSONB. While a rolling deploy still has it as JSON (text), the cast parses it, once per output.
  # We read each metric once per output too: OFFSET 0 keeps postgres from inlining subqueries, it would read them
  # again for each use.
  rows = (session
    .query(
      Output.batch_id,
      and_(~Output.is_failed, ~Output.is_pending).label('is_valid'),
      # The metrics of runs from old clients, with NULL statuses, count. Deleted runs' don't.
      and_(Output.is_failed.isnot(True), Output.is_pending.isnot(True), Output.deleted.isnot(True)).label('is_aggregated'),
      Output.is_pending, Output.is_running, Output.is_failed, Output.deleted,
      Output.missed.isnot(None).label('is_missed'),
      *([cast(Output.metrics, JSONB).label('metrics')] if metrics else []),
    )
    .filter(Output.batch_id.in_(batch_ids))
    .offset(0)
    .subquery()
  )
  outputs = (session
    .query(
      rows.c.batch_id, rows.c.is_valid, rows.c.is_aggregated,
      rows.c.is_pending, rows.c.is_running, rows.c.is_failed, rows.c.deleted, rows.c.is_missed,
      *[rows.c.metrics[metric].label(f'metric_{index}') for index, metric in enumerate(metrics)],
    )
    .offset(0)
    .subquery()
  ) if metrics else rows
  # We only aggregate numbers (not strings, booleans...), from valid outputs (not failed, pending or deleted),
  # well within floats: one value whose sum overflows would fail the query, and every batch would lose its metrics.
  # Below 1e300, sums overflow only past 1e8 values, and medians stay finite. jsonb can't hold Infinity or NaN.
  # Aggregates ignore NULLs. Like backend/metrics_aggregation.py, in the same query as the counts.
  def as_float(value):
    # jsonb numbers cast to numeric directly: through text, it costs a third of the query's time
    number = cast(value, Numeric)
    # nested CASEs: postgres evaluates them in order, but not the terms of AND
    return case((func.jsonb_typeof(value) == 'number', case((func.abs(number) < literal_column('1e300::numeric'), cast(number, Float)))))
  values = (session
    .query(
      outputs,
      *[case((outputs.c.is_aggregated, as_float(outputs.c[f'metric_{index}']))).label(f'value_{index}') for index in range(len(metrics))],
    )
    .offset(0)
    .subquery()
  )
  columns = [
    values.c.batch_id,
    func.sum(case((values.c.is_valid, 1), else_=0)),
    func.sum(case((values.c.is_pending, 1), else_=0)),
    func.sum(case((values.c.is_running, 1), else_=0)),
    func.sum(case((values.c.is_failed, 1), else_=0)),
    # among the valid ones: failed runs are failed
    func.sum(case((and_(values.c.is_valid, values.c.is_missed), 1), else_=0)),
    func.sum(case((values.c.deleted, 1), else_=0)),
  ]
  for index in range(len(metrics)):
    value = values.c[f'value_{index}']
    columns.append(func.percentile_cont(0.5).within_group(value))
    # not avg(): over floats it also sums the squares, which overflow from 1e154. Over the same rows, sum()
    # adds them in the same order as avg(): the same float.
    columns.append(func.sum(value) / cast(func.count(value), Float))
    columns.append(func.sum(value))
  query = session.query(*columns).group_by(values.c.batch_id)
  if metrics:
    try:
      # if anything still fails: we'd rather show batches without metrics than an error
      with session.begin_nested():
        rows = query.all()
    except DataError as e:
      logger.warning("Could not aggregate %s: %s", metrics, e)
      return batches_stats(session, batch_ids)
  else:
    rows = query.all()

  stats = {}
  for batch_id, valid, pending, running, failed, missed, deleted, *aggregates in rows:
    aggregated = {}
    for index, metric in enumerate(metrics):
      median, average, total = aggregates[3 * index:3 * index + 3]
      if median is not None:
        aggregated[f'{metric}_median'] = median
      if average is not None:
        aggregated[f'{metric}_average'] = average
      if total is not None:
        aggregated[f'{metric}_sum'] = total
    stats[batch_id] = {
      'aggregated_metrics': aggregated,
      'valid_outputs': valid or 0,
      'pending_outputs': pending or 0,
      'running_outputs': running or 0,
      'failed_outputs': failed or 0,
      'missed_outputs': missed or 0,
      'deleted_outputs': deleted or 0,
    }
  return stats
