"""
Represents runs belonging to the same commit.
It might by a CI job, or tuning experiments.
"""
import datetime
import hashlib
import itertools
import logging
from backend import clock
from backend import hybrid_cache, run_counts
from pathlib import Path
from typing import Any

from sqlalchemy import ForeignKey, Integer, String, DateTime, Float, Numeric, text, literal_column
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by
from sqlalchemy import UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import func, case, cast
from sqlalchemy.exc import DataError

from qaboard.conventions import batch_folder_name
from qaboard.api import dir_to_url
from qaboard.metrics import AGGREGATIONS

from backend.database import Base
from .Output import Output, outputs_of_batches
from backend.metrics_aggregation import metric_names
from backend.storage import UnsafePathError
from backend.run_folders import SharedFolderError
from backend.public_ids import public_id_column
from backend.clock import iso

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
  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()
  created_date: Mapped[datetime.datetime] = mapped_column(DateTime, default=clock.utcnow, nullable=False)
  data: Mapped[dict[str, Any]] = mapped_column(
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

  ci_commit_id: Mapped[int | None] = mapped_column(Integer(), ForeignKey('ci_commits.id'), index=True)
  ci_commit = relationship("CiCommit", back_populates="batches", foreign_keys=[ci_commit_id])

  # identifies eg whether it is the default CI job, or a tuning experiment...
  label: Mapped[str | None] = mapped_column(String(), default="default")

  # Where it comes from: webapp, local or ci, and who started it (backend/origins.py). NULL for batches from before,
  # until the migration e9b1c3d5f7a2 fills them in.
  origin: Mapped[str | None] = mapped_column(String())
  user_name: Mapped[str | None] = mapped_column(String())
  # the verified user, when it was sent with a token or started from the web app
  user_id: Mapped[int | None] = mapped_column(Integer(), ForeignKey('users.id', ondelete='SET NULL', name='fk_batches_user_id'))
  # when it last got a run: lists of recent batches
  latest_output_datetime: Mapped[datetime.datetime | None] = mapped_column(DateTime())

  __table_args__ = (
    UniqueConstraint('ci_commit_id', 'label', name='_ci_commit__label'),
    # The batches started from QA-Board: "Activity" shows those that will start soon (backend/run_activity.py)
    Index('ix_batches_submissions', 'id', postgresql_where=text("data ? 'submissions'")),
    # Users' recent batches (the home page, the project page), created by the migration e9b1c3d5f7a2
    Index('ix_batches_user_id_latest_output_datetime', 'user_id', 'latest_output_datetime'),
    Index('ix_batches_user_name_latest_output_datetime', 'user_name', 'latest_output_datetime'),
    Index('ix_batches_latest_output_datetime', 'latest_output_datetime'),
  )

  batch_dir_override: Mapped[str | None] = mapped_column(String())

  outputs = relationship("Output",
                         back_populates="batch",
                         cascade="all, delete-orphan"
                        )


  @property
  def batch_dir(self):
    return self.batch_dir_in()

  def batch_dir_in(self, outputs_dir=None):
    """`outputs_dir`: the commit's, when we have it already"""
    if self.batch_dir_override:
      return Path(self.batch_dir_override)
    return (outputs_dir or self.ci_commit.outputs_dir) / batch_folder_name(self.label)


  def to_dict(self, session, with_outputs=False, with_aggregation=None, stats=None, outputs=None, outputs_dir=None):
    """
    `stats` are the batch's counts of outputs and aggregated metrics, from batches_stats().
    When serializing many batches, compute them all at once and pass them here.
    `outputs`: with `with_outputs`, the serialized outputs, from outputs_of_batches(). Read here if not given.
    `outputs_dir`: the commit's, when serializing all its batches: each needs it, and it depends on many settings.
    """
    batch_dir = self.batch_dir_in(outputs_dir)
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
      # Read again, and locked: cancelling the jobs took a while, some runs started or ended since
      pending = (session.query(Output).filter(Output.batch_id == self.id, Output.is_pending).order_by(Output.id)
        .with_for_update(of=Output).populate_existing().all())
      for o in pending:
        o.is_failed = True
        o.set_status(False, False)
        # also says the server ended it: if it still runs, it ends when it says so (api/outputs.py)
        o.data = {**(o.data or {}), 'failed_reason': "Its batch was stopped."}
        session.add(o)
        if o.data.get('root_command_id'):
          stopped_commands.add(o.data['root_command_id'])
      session.commit()
      if stopped_commands:
        # A `qa batch` that waits for its runs asks (GET /api/v1/output/<id>): else it starts other jobs for those we cancelled.
        # Read again too: someone may have started runs in the batch since. Locked on its own, never with its runs
        session.refresh(self, with_for_update=True)
        data = self.data or {}
        now = iso(clock.utcnow())
        self.data = {**data, 'stopped_commands': {**(data.get('stopped_commands') or {}), **dict.fromkeys(stopped_commands, now)}}
        session.add(self)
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
  'metrics_not_aggregated': [],
  'valid_outputs': 0,
  'pending_outputs': 0,
  'running_outputs': 0,
  'failed_outputs': 0,
  'missed_outputs': 0,
  'deleted_outputs': 0,
}
# keeps the query reasonable whatever clients ask for
max_aggregated_metrics = 20


def batches_stats(session, batch_ids, metrics_to_aggregate=None, with_annotations=False):
  """
  For many batches at once: their number of outputs per status, and the median, average, sum
  and geometric mean of some metrics over their valid outputs (`metrics_to_aggregate`: {name: target}).
  Returns {batch_id: {'valid_outputs': 10, ..., 'aggregated_metrics': {'loss_median': 0.1, 'loss_average': 0.2, 'loss_sum': 2}}}
  Batches without outputs are missing. The metrics past max_aggregated_metrics are named: {'metrics_not_aggregated': [...]}
  `with_annotations`: also `annotations_used`, what tells whether two batches ran the same tests with other annotations (_annotations_used)

  The counts come from batch_run_counts, a few rows per batch, never from the runs (backend/run_counts.py). Aggregating
  metrics reads all of them, and most batches don't change anymore: the processes share the aggregates in Redis, saved
  with the batch's fingerprint, that we read with the counts. Whatever changes a run (the API, a job, SQL by hand...)
  changes the fingerprint, so nothing has to invalidate them.
  """
  if not batch_ids:
    return {}
  # e.g. {"loss": 0.1}, a list of names, or anything clients send
  metrics = metric_names(metrics_to_aggregate)
  metrics, not_aggregated = metrics[:max_aggregated_metrics], metrics[max_aggregated_metrics:]
  stats, fingerprints = {}, {}
  for batch_id, counts in run_counts.read(session, batch_ids).items():
    stats[batch_id] = {
      'aggregated_metrics': {},
      'metrics_not_aggregated': not_aggregated,
      **{f'{status}_outputs': counts[status] for status in ('valid', 'pending', 'running', 'failed', 'missed', 'deleted')},
    }
    # 0: no run to aggregate
    if counts['fingerprint']:
      fingerprints[batch_id] = counts['fingerprint']
  if metrics and fingerprints:
    for batch_id, aggregated in _cached(session, fingerprints, 'aggregates', metrics, lambda ids: _aggregate(session, ids, metrics)).items():
      stats[batch_id]['aggregated_metrics'] = aggregated
  if with_annotations and fingerprints:
    for batch_id, used in _cached(session, fingerprints, 'annotations', 1, lambda ids: _annotations_used(session, ids)).items():
      stats[batch_id]['annotations_used'] = used or None
  return stats


# Fingerprints say when aggregates are outdated: this only bounds what Redis keeps
AGGREGATES_TTL = 7 * 24 * 3600
# changes with what we compute, or servers would use the aggregates of the version before
AGGREGATES_VERSION = 3


def _cached(session, fingerprints, name, what, compute):
  """{batch_id: what compute([batch_id]) says of its runs, {} for those it leaves out}, computed only for the batches ({batch_id: fingerprint}) whose runs changed"""
  # the ids, transactions and metrics are those of this database: others may use the same Redis
  of = hashlib.sha256(repr((str(session.get_bind().url), AGGREGATES_VERSION, what)).encode()).hexdigest()
  keys = {batch_id: f"batch-{name}:{of}:{batch_id}:{fingerprint}" for batch_id, fingerprint in fingerprints.items()}
  cached = hybrid_cache.get_many(list(keys.values()))
  aggregates = {batch_id: cached[key] for batch_id, key in keys.items() if key in cached}
  outdated = [batch_id for batch_id in keys if batch_id not in aggregates]
  if outdated:
    computed = compute(outdated)
    if computed is not None:
      # Runs may have changed since we read the fingerprints: these aggregates are then newer than their key, but no one
      # asks for it anymore. Batches without valid runs have no row: that's cached too.
      computed = {batch_id: computed.get(batch_id, {}) for batch_id in outdated}
      hybrid_cache.set_many({keys[batch_id]: aggregated for batch_id, aggregated in computed.items()}, ttl=AGGREGATES_TTL)
      aggregates.update(computed)
  return aggregates


def _annotations_used(session, batch_ids):
  """
  {batch_id: {tests, digest, versions}}, for the batches whose runs got annotations. Two batches with the same `tests` and another `digest` ran the same
  tests with other annotations. `versions`: of the runs' digests (qaboard/run_annotations.py), that only compare with the same. The runs that _aggregate reads
  """
  used = case((cast(Output.data, String).contains('"annotations_used"'), cast(Output.data, JSONB)['annotations_used']))
  runs = (session
    .query(Output.batch_id, used['digest'].astext.label('digest'), used['version'].astext.label('version'),
           func.concat(Output.test_input_id, ':', Output.extra_parameters['input_region'].astext).label('test'))
    .filter(Output.batch_id.in_(batch_ids), Output.is_failed.isnot(True), Output.is_pending.isnot(True), Output.deleted.isnot(True))
    .offset(0)
    .subquery()
  )
  line = func.concat(runs.c.test, ':', runs.c.digest)
  rows = (session
    .query(runs.c.batch_id, func.md5(func.string_agg(runs.c.test, aggregate_order_by(literal_column("','"), runs.c.test))),
           func.md5(func.string_agg(line, aggregate_order_by(literal_column("','"), line))), func.string_agg(runs.c.version.distinct(), literal_column("','")))
    .group_by(runs.c.batch_id).having(func.count(runs.c.digest) > 0))
  return {batch_id: {'tests': tests, 'digest': digest, 'versions': versions} for batch_id, tests, digest, versions in rows}


def _aggregate(session, batch_ids, metrics):
  """{batch_id: {'loss_median': 0.1, 'loss_average': 0.2, 'loss_sum': 2, 'loss_geomean': 0.15}} in one query, None if it fails"""
  # Output.metrics is JSONB. While a rolling deploy still has it as JSON (text), the cast parses it, once per output.
  # We read each metric once per output too: OFFSET 0 keeps postgres from inlining subqueries, it would read them
  # again for each use.
  rows = (session
    .query(Output.batch_id, cast(Output.metrics, JSONB).label('metrics'))
    .filter(
      Output.batch_id.in_(batch_ids),
      # The metrics of runs from old clients, with NULL statuses, count. Deleted runs' don't. The same as run_counts.AGGREGATED.
      Output.is_failed.isnot(True), Output.is_pending.isnot(True), Output.deleted.isnot(True),
    )
    .offset(0)
    .subquery()
  )
  outputs = (session
    .query(rows.c.batch_id, *[rows.c.metrics[metric].label(f'metric_{index}') for index, metric in enumerate(metrics)])
    .offset(0)
    .subquery()
  )
  # We only aggregate numbers (not strings, booleans...), from valid outputs (not failed, pending or deleted),
  # well within floats: one value whose sum overflows would fail the query, and every batch would lose its metrics.
  # Below 1e300, sums overflow only past 1e8 values, and medians stay finite. jsonb can't hold Infinity or NaN.
  # Aggregates ignore NULLs.
  def as_float(value):
    # jsonb numbers cast to numeric directly: through text, it costs a third of the query's time
    number = cast(value, Numeric)
    # nested CASEs: postgres evaluates them in order, but not the terms of AND
    return case((func.jsonb_typeof(value) == 'number', case((func.abs(number) < literal_column('1e300::numeric'), cast(number, Float)))))
  values = (session
    .query(outputs.c.batch_id, *[as_float(outputs.c[f'metric_{index}']).label(f'value_{index}') for index in range(len(metrics))])
    .offset(0)
    .subquery()
  )
  columns = [values.c.batch_id]
  for index in range(len(metrics)):
    value = values.c[f'value_{index}']
    aggregations = {
      'median': func.percentile_cont(0.5).within_group(value),
      # not avg(): over floats it also sums the squares, which overflow from 1e154. Over the same rows, sum()
      # adds them in the same order as avg(): the same float.
      'average': func.sum(value) / cast(func.count(value), Float),
      'sum': func.sum(value),
      # the geometric mean, null if a value isn't above 0. ln() is only given those above
      'geomean': case((func.min(value) > 0, func.exp(func.avg(func.ln(case((value > 0, value))))))),
    }
    columns += [aggregations[name] for name in AGGREGATIONS]
  try:
    # if anything still fails: we'd rather show batches without metrics than an error
    with session.begin_nested():
      rows = session.query(*columns).group_by(values.c.batch_id).all()
  except DataError as e:
    logger.warning("Could not aggregate %s: %s", metrics, e)
    return None

  aggregates = {}
  for batch_id, *numbers in rows:
    aggregated = aggregates[batch_id] = {}
    for (metric, name), number in zip(itertools.product(metrics, AGGREGATIONS), numbers):
      if number is not None:
        aggregated[f'{metric}_{name}'] = number
  return aggregates
