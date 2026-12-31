"""
Describes an Output from `qa run`.
"""
import datetime
import logging
import os
import json
import fnmatch
from urllib.parse import quote
from typing import Any
from backend import clock

from sqlalchemy import CheckConstraint, ForeignKey, Index, event, DDL
from sqlalchemy.orm import Mapped, joinedload, mapped_column, relationship
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.orm.exc import NoResultFound, MultipleResultsFound
from sqlalchemy import text, and_, select, any_, bindparam, Integer, String, Boolean, DateTime, JSON
from sqlalchemy.dialects.postgresql import JSONB, ARRAY

from qaboard.conventions import slugify_hash, serialize_config
from qaboard.manifests import save_outputs_manifest
from qaboard.api import dir_to_url

from backend.database import Base
from backend.models.TestInput import input_output_folder
from backend.fs_utils import rm_empty_parents, rmtree, mkdir_shared, chmod_shared
from backend.storage import check_storage_path, check_inside
from backend.attempts import SENT_LATER, forget_attempts
from backend.locations import local_path
from backend.run_folders import SharedFolderError, other_runs_in
from backend.missed import save_missed
from backend.public_ids import new_public_id
from backend.clock import iso

logger = logging.getLogger(__name__)




def run_output_folder(platform, configurations, extra_parameters, input_path):
  """Where a run saves its outputs, relative to its batch's folder (for runs without output_dir_override)"""
  full_configurations = [platform] if platform != 'lsf' else []
  full_configurations.extend([*configurations, extra_parameters])
  return f'{slugify_hash(full_configurations, maxlength=16)}/{input_output_folder(input_path)}'


# What the API sends about runs, as is
SERIALIZED_COLUMNS = (
  'id',
  'public_id',
  'output_type',
  'platform',
  'configurations',
  'extra_parameters',
  'metrics',
  'is_failed',
  'is_pending',
  'is_running',
  'data',
  'deleted',
  'missed',
  # for its thumbnail, on runs without images (webapp/src/layouts/)
  'test_input_id',
)
# and what else it needs to serialize them
READ_COLUMNS = (*SERIALIZED_COLUMNS, 'created_date', 'queued_at', 'started_at', 'finished_at', 'output_dir_override')


def input_info(database, path, data):
  """What runs send about their input: (database, path, metadata), computed once per input"""
  return str(database), str(path), data['metadata'] if (data and 'metadata' in data) else {}


def is_normalized_path(location: str) -> bool:
  """Whether `location` is an absolute path that Path() leaves as is (not a URL, no "//", "/./" or trailing "/")"""
  return (location.startswith('/') and '//' not in location and '/./' not in location
          and not location.endswith(('/', '/.')))


def serialize_output(columns, test_input, batch_dir):
  """
  A run as the API sends it.
  `columns`: its READ_COLUMNS and test_input_public_id (a dict), `test_input`: its input_info(), `batch_dir`: its
  batch's folder (only used without output_dir_override).
  """
  output_dir_override = columns['output_dir_override']
  if output_dir_override is not None and is_normalized_path(output_dir_override):
    # what dir_to_url gives, without building a Path for each run
    output_dir_url = quote(f"/s{output_dir_override}")
  elif output_dir_override is not None:
    # an absolute path, or a URL in a storage location (backend/locations.py)
    output_dir_url = dir_to_url(local_path(output_dir_override))
  else:
    output_dir_url = dir_to_url(batch_dir / run_output_folder(columns['platform'], columns['configurations'], columns['extra_parameters'], test_input[1]))
  test_input_database, test_input_path, test_input_metadata = test_input
  return {
    **{c: columns[c] for c in SERIALIZED_COLUMNS},
    # the input's public id (null until the public_ids job gave it one): the web app asks for its annotations
    # (GET /inputs/<id>/annotations) and opens it in the Inputs page. Not its integer id: servers that hide them would look
    # up the public id of each run's input (backend/integer_ids.py), and the history page has 25k runs.
    'test_input_public_id': columns.get('test_input_public_id'),
    'created_date': columns['created_date'].isoformat(),
    'queued_at': iso(columns['queued_at']),
    'started_at': iso(columns['started_at']),
    'finished_at': iso(columns['finished_at']),
    'output_dir_url': output_dir_url,
    'test_input_database': test_input_database,
    'test_input_path': test_input_path,
    'test_input_metadata': test_input_metadata,
  }


def outputs_of_batches(session, batches):
  """
  {batch.id: {output.id: output.to_dict()}}: the runs of those batches, as the API sends them.
  Thousands of runs are serialized much faster from rows than from ORM objects (the history page has 25k).
  """
  by_id = {b.id: b for b in batches}
  result = {batch_id: {} for batch_id in by_id}
  if not by_id:
    return result
  batch_dirs = lambda batch_ids: {id: by_id[id].batch_dir for id in batch_ids}  # noqa: E731
  for id, batch_id, output in _serialized(session, Output.__table__.c.batch_id, list(by_id), batch_dirs):
    result[batch_id][id] = output
  return result


def outputs_by_id(session, ids):
  """{output.id: (its batch's id, output.to_dict())}, for runs of any batch"""
  from backend.models import Batch
  def batch_dirs(batch_ids):
    batches = session.query(Batch).options(joinedload(Batch.ci_commit)).filter(Batch.id.in_(batch_ids))
    return {batch.id: batch.batch_dir for batch in batches}
  return {id: (batch_id, output) for id, batch_id, output in _serialized(session, Output.__table__.c.id, list(ids), batch_dirs)}


def _serialized(session, column, values, batch_dirs):
  """(id, batch id, to_dict()) of the runs whose `column` is one of the `values`. `batch_dirs(batch_ids)`: the folders of these batches"""
  from backend.models import TestInput
  outputs = Output.__table__
  names = (*READ_COLUMNS, 'batch_id')
  rows = session.execute(
    select(*[outputs.c[name] for name in names])
    .where(column == any_(bindparam('of', values, type_=ARRAY(Integer))))
  ).all()
  # runs of different batches share their inputs: we read each once
  test_inputs = TestInput.__table__
  test_input_ids = list({row.test_input_id for row in rows})
  infos, public_ids = {}, {}
  for id, public_id, database, path, data in (session.execute(
    select(test_inputs.c.id, test_inputs.c.public_id, test_inputs.c.database, test_inputs.c.path, test_inputs.c.data)
    .where(test_inputs.c.id == any_(bindparam('test_input_ids', test_input_ids, type_=ARRAY(Integer))))
  ) if test_input_ids else ()):
    infos[id] = input_info(database, path, data)
    public_ids[id] = public_id
  # only for runs without output_dir_override: it needs the batches' commits
  batch_ids = {row.batch_id for row in rows if row.output_dir_override is None}
  folders = batch_dirs(batch_ids) if batch_ids else {}
  for row in rows:
    columns = dict(zip(names, row))
    columns['test_input_public_id'] = public_ids.get(columns['test_input_id'])
    test_input = infos[columns['test_input_id']]
    yield columns['id'], row.batch_id, serialize_output(columns, test_input, None if columns['output_dir_override'] is not None else folders[row.batch_id])


class Output(Base):
  __tablename__ = 'outputs'
  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # What URLs and answers use instead of `id`, which tells how many runs the server has (backend/public_ids.py).
  # Null for runs from before it, until the public_ids job gives them one. Unique index: migration a7c3e5f1b9d2.
  public_id: Mapped[str | None] = mapped_column(String(32), default=new_public_id, nullable=True)

  batch_id: Mapped[int | None] = mapped_column(Integer(), ForeignKey('batches.id'), index=True)
  batch = relationship("Batch", back_populates="outputs",)
  created_date: Mapped[datetime.datetime | None] = mapped_column(DateTime, default=clock.utcnow, index=True) # TODO make it desc
  # when we delete an output we still keep the metadata and manifest
  # to *really* delete it, feel free to delete Output.output_dir and remove the row
  deleted: Mapped[bool | None] = mapped_column(Boolean(), default=False)


  ####  Where results are stored (eg logs, images, 6dof, whatever)
  # It is easier if there is a centralized way of storing results, but
  # we let people override this to use disk with different quotas
  # or even random folder (like for the CIS projects) 
  output_dir_override: Mapped[str | None] = mapped_column(String(), index=True)
  # For runs that sent their files to a project's bucket (backend/buckets.py): where the files the server doesn't
  # keep in output_dir are, e.g. "s3://team-a/qaboard/<project>/-/<commit>/output/.../". Set by the server only.
  storage_url: Mapped[str | None] = mapped_column(String())
  #### What we ran
  # Different output types (slam/6dof, cis/siemens...) are visualized differently
  output_type: Mapped[str | None] = mapped_column(String())
  test_input_id: Mapped[int | None] = mapped_column(Integer(), ForeignKey('test_inputs.id'), index=True)
  test_input = relationship("TestInput", lazy='joined', back_populates="outputs")

  platform: Mapped[str | None] = mapped_column(String())
  configurations: Mapped[list[Any]] = mapped_column(JSONB(), nullable=False, default=list, server_default='[]')
  extra_parameters: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')

  # https://stackoverflow.com/questions/6626810/multiple-columns-index-when-using-the-declarative-orm-extension-of-sqlalchemy
  # CREATE INDEX CONCURRENTLY idx_outputs_config_params ON outputs (batch_id, test_input_id, configurations, extra_parameters, platform)
  # CREATE INDEX CONCURRENTLY idx_outputs_configurations ON outputs (configurations)
  # CREATE INDEX CONCURRENTLY idx_outputs_extra_parameters ON outputs (extra_parameters)
  __table_args__ = (
    # A running run is pending (set_status). Created by the migration c1e3a5b7d9f0.
    CheckConstraint("is_running IS NOT TRUE OR is_pending IS TRUE", name='ck_outputs_running_is_pending'),
    # https://stackoverflow.com/questions/30885846/how-to-create-jsonb-index-using-gin-on-sqlalchemy
    # https://www.postgresql.org/docs/8.3/indexes-opclass.html
    # CREATE INDEX idx_outputs_data_user ON outputs((data -> 'user'));
    # ProgrammingError: (psycopg2.errors.UndefinedObject) data type json has no default operator class for access method "btree"
    # https://sqlalche.me/e/14/f405
    Index('idx_outputs_data_user', text("(data->>'user')")),#, postgresql_ops={'user': 'text_pattern_ops'}),
    Index('idx_outputs_filter', "batch_id", "test_input_id", "platform"),
    # Runs found by their public id (backend/public_ids.py)
    Index('ix_outputs_public_id', "public_id", unique=True),
    # The file browser finds the run a folder belongs to
    Index('idx_outputs_output_dir_override', "output_dir_override"),
    # The runs in a folder, before we delete it (backend/run_folders.py). Created by the migration d1f3b5c7e9a0.
    Index('idx_outputs_live_folder', "output_dir_override", postgresql_ops={'output_dir_override': 'text_pattern_ops'},
          postgresql_where=text("deleted IS NOT TRUE")),
    # When a run ends, we check if the `qa batch` command that started it has pending runs (backend/notifications/)
    Index('idx_outputs_pending_root_command', text("(data->>'root_command_id')"), postgresql_where=text("is_pending")),
    # What runs now, for "Activity" (backend/run_activity.py): few runs are pending at a time
    Index('ix_outputs_active', 'batch_id', postgresql_where=text("is_pending")),
    # The batches with failed runs, for the home page (api/commit_lists.py get_batches ?status=failed): few runs fail.
    # Created by the migration a3c5e7f9b1d4.
    Index('ix_outputs_failed', 'batch_id', postgresql_where=text("is_failed AND deleted IS NOT TRUE")),
    # The runs of a period per batch, for Admin > Usage (backend/usage.py runs_sql), from the indexes alone: all, those
    # that say they come from people, those that don't say. Created by the migration a6010756bb8c.
    Index('ix_outputs_created_date_batch', 'created_date', 'batch_id'),
    Index('ix_outputs_created_date_batch_webapp', 'created_date', 'batch_id', postgresql_where=text("(data->>'origin') = 'webapp'")),
    Index('ix_outputs_created_date_batch_local', 'created_date', 'batch_id', postgresql_where=text("(data->>'origin') = 'local'")),
    Index('ix_outputs_created_date_batch_unsaid', 'created_date', 'batch_id', postgresql_where=text("(data->>'origin') IS NULL")),
    # The Inputs tab's "only inputs with runs" (input_catalog.LIVE): from a project's batches, whether one of their runs
    # that weren't deleted used an input. Created by the migration b8d0f2a4c6e1.
    Index('ix_outputs_live_test_input_id_batch_id', 'test_input_id', 'batch_id', postgresql_where=text("deleted IS NOT TRUE")),
    # The cleanup of old results (clean.py) finds the commits with runs that weren't deleted. Created by the migration c4e6a8b0d2f3.
    Index('ix_outputs_live_batch_id', 'batch_id', postgresql_where=text("deleted IS NOT TRUE")),
    # What ended recently. Runs from before we saved when they ended aren't in the index.
    Index('ix_outputs_finished_at', 'finished_at', postgresql_where=text("finished_at IS NOT NULL")),
    # The runs whose files move to their bucket when they end (bucket_moves.candidates): few runs have a bucket.
    # Created by the migration 5d0d16d08c54.
    Index('ix_outputs_bucket_finished_at', 'finished_at', postgresql_where=text("storage_url IS NOT NULL")),
    Index('idx_outputs_batch_user_storage', 
          "batch_id", 
          text("(data->>'user')"),
          postgresql_where=text("NOT deleted AND (data->>'storage') IS NOT NULL")),
    # we can't create an btree index on everything because JSON values can be big
    # https://github.com/doorkeeper-gem/doorkeeper/wiki/How-to-fix-PostgreSQL-error-on-index-row-size
    # https://dba.stackexchange.com/questions/162820/values-larger-than-1-3-of-a-buffer-page-cannot-be-indexed
    # Index('idx_outputs_filter', "batch_id", "test_input_id", "configurations", "extra_parameters", "platform"),
    # Note: we can't use ,postgresql_using='hash' for multiple columns
    # Index('idx_outputs_configurations', "configurations", postgresql_using='hash'),
    # Index('idx_outputs_extra_parameters', "extra_parameters", postgresql_using='hash'),
    # but we could for single columns..
  )

  #### How good we ran
  is_pending: Mapped[bool | None] = mapped_column(Boolean(), default=False)
  is_running: Mapped[bool | None] = mapped_column(Boolean(), default=False) # a running run is pending too: set_status, and a check constraint
  # when a running run last told us something: runs that send heartbeats are failed when they stay silent (backend/heartbeats.py)
  reported_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  is_failed: Mapped[bool | None] = mapped_column(Boolean(), default=False)
  # The latest attempt: when it was queued (e.g. sent to LSF by `qa batch`), started running, and ended.
  # Runs from before we saved them only have created_date. See set_status().
  queued_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  started_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  finished_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

  # JSONB (migration d3f5b7c9e1a4): reading a key doesn't parse the whole object. During a rolling deploy the column
  # may still be JSON: queries cast it, `CAST(metrics AS JSONB)` costs nothing on a JSONB column.
  metrics: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default='{}')
  data: Mapped[dict[str, Any]] = mapped_column(JSON(), nullable=False, default=dict, server_default='{}')
  # the targets it misses, and the reasons it gave: NULL without any (backend/missed.py)
  missed: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)


  def copy(self):
    o = Output()
    o.batch_id = self.batch_id
    o.batch = self.batch
    o.created_date = self.created_date
    o.output_dir_override = self.output_dir_override
    o.storage_url = self.storage_url
    o.output_type = self.output_type
    o.test_input_id = self.test_input_id
    o.test_input = self.test_input
    o.platform = self.platform
    o.configurations = self.configurations
    o.extra_parameters = self.extra_parameters
    o.is_pending = self.is_pending
    o.is_running = self.is_running
    o.is_failed = self.is_failed
    o.queued_at = self.queued_at
    o.started_at = self.started_at
    o.finished_at = self.finished_at
    o.metrics = self.metrics
    o.data = self.data
    o.missed = self.missed
    return o

  @property
  def configuration(self):
    return serialize_config(self.configurations)

  @property
  def output_folder(self):
    return run_output_folder(self.platform, self.configurations, self.extra_parameters, self.test_input.path)

  @property
  def output_dir(self):
    return self.get_output_dir()

  def get_output_dir(self, batch_dir=None):
    """`batch_dir`: the batch's, if you know it already"""
    if self.output_dir_override is not None:
      # an absolute path, or a URL in a storage location (backend/locations.py)
      return local_path(self.output_dir_override)
    return (batch_dir or self.batch.batch_dir) / self.output_folder

  @property
  def output_dir_url(self):
    return dir_to_url(self.output_dir)

  def __repr__(self):
    return (f"[Output "
           f"ci_commit.hexsha='{self.batch.ci_commit.hexsha[:8]}' "
           f"batch='{self.batch.label}' "
           f"platform='{self.platform}' "
           f"config='{self.configuration}' "
           f"filename='{self.test_input.filename}' /]")

  def to_dict(self, batch_dir=None):
    """`batch_dir`: the batch's, when serializing many of its outputs. For many runs, see outputs_of_batches()."""
    if batch_dir is None and self.output_dir_override is None:
      batch_dir = self.batch.batch_dir
    test_input = self.test_input
    columns = {c: getattr(self, c) for c in READ_COLUMNS}
    columns['test_input_public_id'] = test_input.public_id
    return serialize_output(columns, input_info(test_input.database, test_input.path, test_input.data), batch_dir)

  @staticmethod
  def get_or_create(session, **kwargs):
    try:
      return session.query(Output).filter(
          and_(
              Output.batch_id == kwargs['batch'].id,
              Output.test_input_id == kwargs['test_input'].id,
              Output.platform == kwargs['platform'],
              Output.configurations == kwargs['configurations'],
              Output.extra_parameters == kwargs['extra_parameters'],
          )
      ).one()
    except NoResultFound:
      output = Output(
          batch=kwargs['batch'],
          test_input=kwargs['test_input'],
          platform=kwargs['platform'],
          configurations=kwargs['configurations'],
          extra_parameters=kwargs['extra_parameters'],
      )
      # session.add(output)
      # session.commit()
      return output

    except MultipleResultsFound:
      # This should not happen (e.g. concurrent calls for the same run). We keep the newest, the one runs
      # update now. The others' files may be the same folder: we only delete their rows.
      logger.warning("Several runs of %s in batch %s: we keep the newest", kwargs['test_input'].id, kwargs['batch'].id)
      newest, *others = session.query(Output).filter(
          and_(
              Output.batch_id == kwargs['batch'].id,
              Output.test_input_id == kwargs['test_input'].id,
              Output.platform == kwargs['platform'],
              Output.configurations == kwargs['configurations'],
              Output.extra_parameters == kwargs['extra_parameters'],
          )
      ).order_by(Output.id.desc()).all()
      for output in others:
        session.delete(output)
      session.commit()
      return newest


  def set_status(self, is_pending, is_running, now=None):
    """
    Updates whether the run is pending (queued or running) and running, and when its latest attempt was queued,
    started and ended: users see what runs now, and admins the load ("Activity").
    """
    now = now or clock.utcnow()
    is_running = bool(is_running)
    is_pending = bool(is_pending) or is_running
    was_pending, was_running = bool(self.is_pending), bool(self.is_pending and self.is_running)
    if is_pending:
      if not was_pending:
        # a new attempt, e.g. a redo
        self.queued_at, self.started_at, self.finished_at = now, None, None
        # its files move to its bucket again when it ends (backend/bucket_moves.py), and it's not a run sent later
        if isinstance(self.data, dict) and ('files_moved' in self.data or SENT_LATER in self.data):
          self.data = {k: v for k, v in self.data.items() if k not in ('files_moved', SENT_LATER)}
          flag_modified(self, "data")
      if is_running and not was_running:
        self.started_at = now
        self.queued_at = self.queued_at or now
    elif was_pending or self.finished_at is None:
      self.finished_at = now
      # counted for Prometheus once saved (backend/monitoring.py)
      from backend.monitoring import run_ended
      run_ended(self)
    self.is_pending = is_pending
    self.is_running = is_running

  def measure_left(self, output_dir=None, partial=False):
    """
    After deleting files, what's left on disk: soft deletes keep the manifests, and the files they don't list.
    Deleted runs: data.storage_left (users see it in "Storage usage"). Runs whose files were only partly deleted: data.storage.
    """
    from backend.fs_utils import measure
    output_dir = output_dir or self.output_dir
    left = measure(output_dir)["bytes"] if os.path.lexists(output_dir) else 0
    data = dict(self.data or {})
    if partial:
      data['storage'] = left
    else:
      data['storage_left'] = left
      data['deleted_at'] = clock.utcnow().isoformat() + 'Z'
    self.data = data
    flag_modified(self, "data")
    # what the run stores now, for its quotas: not what it was allowed to send before (backend/quotas.py)
    from backend import quotas
    from backend.database import db_session
    in_bucket = data.get('storage_bucket') if self.storage_url else None
    quotas.measured(db_session, self.id, left + (in_bucket if isinstance(in_bucket, int) and in_bucket > 0 else 0))

  def delete(self, soft=True, ignore=None, filter=None, dryrun=False, also=()):
    """
    Delete the output's output files.
    It's soft by default, in that we still keep the metadata.
    For a full hard delete, you'll also want to `session.delete(output)`
    Raises UnsafePathError if the output directory is outside the storage folders.

    Other runs' files are never deleted (backend/run_folders.py): when some are in its folder, a soft delete raises
    SharedFolderError, and a hard delete keeps the folder and returns those runs, for the caller to say so. The run's
    row can go: else two runs with the same folder could never be deleted. `also`: the ids of the runs deleted with it.
    """
    output_dir = check_storage_path(self.output_dir)
    if output_dir.exists() or self.storage_url:
      if others := other_runs_in(output_dir, but=[self.id, *also]):
        error = SharedFolderError(output_dir, others)
        if soft:
          raise error
        logger.warning("Deleting run %s, but not its files: %s", self.id, error)
        return others
    if self.storage_url and not dryrun:
      self.delete_bucket_files(soft=soft, ignore=ignore, filter=filter)
    if not output_dir.exists():
      self.deleted = True
      if not dryrun:
        self.measure_left(output_dir)
      logger.debug("Already deleted: %s", output_dir)
      return

    if not soft:
      logger.debug("Deleting %s", output_dir)
      if dryrun:
        return
      rmtree(output_dir)
      rm_empty_parents(output_dir)
      # a run that was done again leaves its first attempt's folder, with only the latest attempt's number
      forget_attempts(output_dir)
    else:
      # If a run crashes, or in case of network issues, the manifests may not be updated...
      manifest_path = output_dir / 'manifest.outputs.json'
      if manifest_path.exists():
        try:
          with manifest_path.open() as f:
            files = json.load(f)
        except Exception as e:
            logger.warning("Corrupted manifest %s: %s", manifest_path, e)
            if dryrun:
              return
            rmtree(output_dir)
            rm_empty_parents(output_dir)
            self.deleted = True
            self.measure_left(output_dir)
            return
        for file in files.keys():
          if file in ['manifest.outputs.json', 'manifest.inputs.json']:
            continue
          if ignore:
            if any([fnmatch.fnmatch(file, i) for i in ignore]):
              continue
          if filter and not fnmatch.fnmatch(file, filter):
            continue
          # manifests are written by users
          output_file = check_inside(output_dir / file, output_dir)
          if not output_file.exists():
            continue
          logger.debug("Deleting %s", output_file)
          if not dryrun:
            rmtree(output_file)
            # the folders it leaves empty: the manifest stays in the output's
            rm_empty_parents(output_file)
      else:
        self.delete(soft=False, dryrun=dryrun)
        return
    if dryrun:
      return
    if not filter:
      self.deleted = True
      self.measure_left(output_dir)
    else:
      # only some files were deleted: the run stays, with its new size
      self.measure_left(output_dir, partial=True)


  def delete_bucket_files(self, soft=True, ignore=None, filter=None):
    """
    Deletes the run's files in its project's bucket (backend/buckets.py), like `delete` does in the server's storage:
    all of them, or with `soft` those its manifest lists (the log and what isn't an output stay, as on the server:
    they moved to the bucket when the run ended, backend/bucket_moves.py) but those `ignore` matches, and with
    `filter` only those it matches.
    Never raises: a bucket that is gone, or that QA-Board may not delete from, leaves its files to its owners
    (data.bucket_left says why), and the run is deleted all the same.
    """
    from backend import buckets
    from backend.bucket_moves import wait_for_move
    from backend.database import db_session
    data = dict(self.data or {})
    try:
      # a move of its files in progress finishes first: nothing it sends is left behind
      wait_for_move(db_session, self.id)
      project_id = self.batch.ci_commit.project_id
      bucket = buckets.of_url(self.storage_url, project_id)
      listed = self._manifest_files() if soft else None
      if bucket is None or not self.storage_url:
        data['bucket_left'] = 'no bucket is connected for this run anymore'
      elif not bucket.deletes:
        data['bucket_left'] = "QA-Board doesn't delete from this bucket"
      else:
        def keep(path):
          if not soft:
            return False
          if listed is not None and path not in listed:
            return True
          if ignore and any(fnmatch.fnmatch(path, i) for i in ignore):
            return True
          return bool(filter and not fnmatch.fnmatch(path, filter))
        deleted = buckets.delete_prefix(bucket, buckets.key_of(self.storage_url), keep=keep)
        logger.debug("Deleted %s files of output %s in %s", deleted, self.id, self.storage_url)
        left = buckets.usage(bucket, buckets.key_of(self.storage_url)) if (soft and (ignore or filter or listed is not None)) else {"bytes": 0, "files": 0}
        data['storage_bucket'], data['storage_bucket_files'] = left['bytes'], left['files']
        data.pop('bucket_left', None)
    except Exception as e:
      logger.warning("Could not delete the files of output %s in %s: %s", self.id, self.storage_url, e)
      data['bucket_left'] = str(e)[:300]
    self.data = data
    flag_modified(self, "data")

  def _manifest_files(self):
    """The files the run's manifest lists, None without a readable one"""
    try:
      with (self.output_dir / 'manifest.outputs.json').open() as f:
        files = json.load(f)
      return set(files) if isinstance(files, dict) else None
    except Exception:
      return None

  def update_manifest(self, compute_hashes=True):
    qatools_config = self.batch.ci_commit.project.data.get('qatools_config', {})
    check_storage_path(self.output_dir)
    # Runs that keep files in their project's bucket: the folder isn't all their files (and when they ended, most moved
    # to the bucket: backend/bucket_moves.py). Their manifest is the one they sent, never rebuilt from the folder:
    # what it lists now, from both places
    if self.storage_url:
      from backend.bucket_files import run_manifest
      return run_manifest(self, qatools_config)
    # users' runs, under their own accounts, rewrite the manifest (and write in the folder if we create it)
    mkdir_shared(self.output_dir)
    manifest = save_outputs_manifest(self.output_dir, config=qatools_config, compute_hashes=compute_hashes)
    chmod_shared(self.output_dir / 'manifest.outputs.json')
    return manifest

  def update_metrics(self, filepath=None):
    """Updates the metrics from a file"""
    if not filepath:
      filepath = self.output_dir / 'metrics.json'
    try:
      with filepath.open() as f:
        metrics = json.load(f)
        is_serializable = lambda v: not v != v  # avoid NaN values
        metrics = {k:v for k, v in metrics.items() if is_serializable(v)}
        setattr(self, 'metrics', metrics)
        if 'is_failed' in metrics: setattr(self, 'is_failed', metrics['is_failed'])
    except:
      logger.warning("Could not read the metrics of run %s in %s", self.id, filepath)
      # we *could* return False then consider the run crashed if more than X time has passed...
      # metrics = {'is_failed': True}
      # metrics = {}
    self.set_status(False, False)
    save_missed(self, self.batch, self.batch.ci_commit)


# Older versions call json_typeof() on metrics, which was json: on databases this version creates, they keep working
# after a rollback, like on those the migration d3f5b7c9e1a4 converted
event.listen(Output.__table__, 'after_create', DDL(
  "CREATE OR REPLACE FUNCTION json_typeof(jsonb) RETURNS text LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS 'SELECT jsonb_typeof($1)'"))
