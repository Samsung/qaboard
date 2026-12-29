"""
When a run that keeps its files in its project's bucket ends, the files the server had to keep while it ran move to
the bucket: the server's disk doesn't grow with logs, series and media (docs/design/bring-your-own-bucket.md §2).

- **What stays on the server**: `KEPT_FILES`, what server code reads from a run's folder after it ended: the
  manifests (comparisons and bit accuracy: compare.py `read_manifest`; deletes: Output.delete; the run's files:
  api/outputs.py `get_output_manifest`; the storage scan: jobs/scan.py), `run.json` and `metrics.json` (adding
  untracked runs: jobs/storage_actions.py `import_runs`). And files under the bucket's `inline_max` (0 by default),
  for operators who keep small files on their disk. Everything else moves, whatever its name: log.txt, the series,
  media.jsonl, files an older client left on the server.
- **Who moves them**: the jobs worker (jobs/worker.py), in a thread of its own, never the request that ends the run.
  The queue is the runs' own state, saved with their end: runs with a `storage_url` that ended (`finished_at`,
  indexed) and whose `data.files_moved` isn't set. Every few seconds the worker looks at the runs that ended in the
  last days, every few hours at all of them (runs whose bucket was unreachable that long). `files_moved` is cleared
  when the run becomes pending again (Output.set_status): a run that continues moves again when it ends.
- **Smooth**: each file is uploaded and the object checked (its size; the storage checks a SHA-256 of each request
  unless the bucket has `checksums: false`), and only then removed from the server, under the run's row lock (a
  run that became pending again, started again or was deleted keeps its files) and the file's lock (an append in
  flight finishes first: backend/uploads.py `_append`), if it is still the file we sent. nginx serves the
  server's file when there is one, else the bucket's: at every instant the URL has the same bytes.
- **Failures**: a bucket that doesn't answer leaves the files where they are, tried again later (a backoff per run,
  in memory). A worker killed in the middle leaves files in both places, or only in the bucket: the next pass
  sends them again and finishes. Objects sent for a run that started again or was deleted meanwhile are removed.
  Deletes (Output.delete_bucket_files) wait for a move in progress (the same advisory lock). What can never work
  as things are is given up, said once at WARNING and in data.files_moved ({"skipped": why}): a run whose bucket
  isn't connected anymore (`no_bucket`, tried again when a bucket is connected or enabled for its URL), a file the
  server can't open, lock or remove (`cant_remove`: a read-only folder; tried again when the run continues).
  Servers without buckets don't query anything.
- Not audited: like failing silent runs (backend/heartbeats.py), it is the server's housekeeping, and files keep
  their URLs. Logged, and data.files_moved says when and what.
"""
import datetime
import errno
import fcntl
import logging
import os
import stat as stat_module
import time
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.orm.attributes import flag_modified

from . import buckets, clock, locations, uploads

logger = logging.getLogger(__name__)

# What server code reads from a run's folder once it ended: see above
KEPT_FILES = frozenset({'manifest.outputs.json', 'manifest.inputs.json', 'metrics.json', 'run.json'})
# data.files_moved: {"at", "files", "bytes"}, set when the run's files are where they stay. Only the server sets it.
# {"at", "skipped": why} when they never can move as things are: not tried again (see `_give_up`)
MOVED = 'files_moved'
# Why: the run's bucket isn't connected anymore. Cleared when a bucket is connected or enabled (`retry_without_bucket`)
NO_BUCKET = 'no_bucket'
# What the server can't do to a file whatever the time: a read-only or root-owned folder, a lock NFS refuses...
PERMANENT_ERRORS = frozenset({errno.EACCES, errno.EPERM, errno.EROFS, errno.EBADF})
# How often the worker looks at the runs that ended recently, how far back, and how often at all of them
POLL_EVERY = 10  # seconds
RECENT = datetime.timedelta(days=2)
SWEEP_EVERY = 6 * 3600
# At most that many runs per query
BATCH = 50
# A run whose move failed is tried again after that long, doubled each time
BACKOFF_FIRST = 60
BACKOFF_MAX = 3600
# Files are removed from the server in groups, the run's row locked each time: not one transaction per file, and
# no lock held while big files are sent
SETTLE_EVERY = 100
# pg_try_advisory_lock(MOVE_LOCK, run id): one worker at a time moves a run, and deletes wait for it
MOVE_LOCK = 802_518

Stat = Tuple[int, int, int]  # inode, size, mtime_ns


class CantRemove(Exception):
  """A file the server sent can never be removed from its storage as things are: the run's move stops for good"""


class Sent(NamedTuple):
  relative: str
  key: str
  stat: Stat
  etag: Optional[str]


def stays_on_server(relative: str, size: int, bucket: buckets.Bucket) -> bool:
  """Whether a file of an ended run stays in the server's storage"""
  name = relative.rsplit('/', 1)[-1]
  return relative in KEPT_FILES or name.startswith(uploads.TEMPORARY_PREFIX) or size < bucket.inline_max


def _stat(path: Path) -> Optional[Stat]:
  try:
    st = os.lstat(path)
  except OSError:
    return None
  return (st.st_ino, st.st_size, st.st_mtime_ns) if stat_module.S_ISREG(st.st_mode) else None


def files_to_move(folder: Path, bucket: buckets.Bucket) -> List[Tuple[str, Stat]]:
  """The run's files that go to its bucket: (path in the folder, with "/", stat). Links aren't followed"""
  found = []
  # links to folders are in `dirs` and never walked into; links to files aren't regular files: nothing outside is read
  for root, _, names in os.walk(folder):
    for name in names:
      path = Path(root) / name
      st = _stat(path)
      if st is None:
        continue
      relative = path.relative_to(folder).as_posix()
      if not stays_on_server(relative, st[1], bucket):
        found.append((relative, st))
  return sorted(found)


def candidates(since: Optional[datetime.datetime] = None, skip=(), limit: int = BATCH) -> List[int]:
  """The runs whose files must move: in a bucket, ended, not deleted, not moved yet. `since`: those that ended since"""
  from .models import Output
  query = (Output.query.with_entities(Output.id)
           .filter(Output.storage_url.isnot(None), Output.is_pending.isnot(True), Output.deleted.isnot(True),
                   text("(outputs.data->>'uploads_files') = 'true'"), text(f"(outputs.data->'{MOVED}') IS NULL")))
  if since is not None:
    query = query.filter(Output.finished_at >= since)
  else:
    # all of them, with the same partial index (ix_outputs_bucket_finished_at)
    query = query.filter(Output.finished_at.isnot(None))
  if skip:
    query = query.filter(Output.id.notin_(list(skip)))
  # in the index's order: not the primary key's, which PostgreSQL would scan whole to find a few runs with a bucket
  return [row[0] for row in query.order_by(Output.finished_at, Output.id).limit(limit).all()]


class Mover:
  """What the worker runs: looks for runs to move, moves them, and lets those that failed wait before they're tried again"""

  def __init__(self):
    self.backoff: Dict[int, Tuple[float, float]] = {}  # run id => (next try, delay)
    self.swept_at: Optional[float] = None

  def waiting(self, now: float) -> List[int]:
    return [run_id for run_id, (at, _) in self.backoff.items() if at > now]

  def failed(self, run_id: int, now: float) -> None:
    delay = min(BACKOFF_MAX, self.backoff[run_id][1] * 2) if run_id in self.backoff else BACKOFF_FIRST
    self.backoff[run_id] = (now + delay, delay)

  def tick(self, stopping=lambda: False) -> int:
    """One look: the runs that ended recently, or all of them every SWEEP_EVERY. Returns how many runs' files moved"""
    from .database import db_session
    now = time.monotonic()
    sweep = self.swept_at is None or now - self.swept_at > SWEEP_EVERY
    since = None if sweep else clock.utcnow() - RECENT
    moved = 0
    try:
      if buckets.policy() == 'off' or not buckets.buckets():
        # most servers: no query at all
        return 0
      while not stopping():
        ids = candidates(since=since, skip=self.waiting(time.monotonic()))
        db_session.commit()
        if not ids:
          break
        for run_id in ids:
          if stopping():
            break
          state = move_run(run_id, stopping=stopping)
          if state in ('moved', 'stuck'):
            moved += state == 'moved'
            self.backoff.pop(run_id, None)
          else:
            # not now: another worker moves it, its bucket didn't answer, a file changed meanwhile...
            self.failed(run_id, time.monotonic())
      if sweep and not stopping():
        self.swept_at = now
    finally:
      db_session.remove()
    return moved


def move_run(run_id: int, stopping=lambda: False) -> str:
  """
  Moves an ended run's files to its bucket. Returns 'moved' (data.files_moved is set), 'busy' (another worker moves
  it), 'skipped' (nothing to move now: pending again, deleted, no bucket...), 'changed' (files changed while they
  were sent: they stay, for the next pass), 'stuck' (a file can never be removed from the server, e.g. a read-only
  folder: given up, data.files_moved says why) or 'failed' (the bucket refused or didn't answer). Never raises.
  """
  from .database import db_session, engine
  try:
    with engine.connect() as lock:
      if not lock.execute(text("SELECT pg_try_advisory_lock(:key, :id)"), {"key": MOVE_LOCK, "id": run_id}).scalar():
        return 'busy'
      try:
        return _move(run_id, stopping)
      finally:
        lock.execute(text("SELECT pg_advisory_unlock(:key, :id)"), {"key": MOVE_LOCK, "id": run_id})
        lock.commit()
  except Exception as e:
    db_session.rollback()
    logger.warning("Could not move the files of run %s to its bucket: %s", run_id, e, exc_info=not isinstance(e, buckets.BucketError))
    return 'failed'


def wait_for_move(session, run_id: int) -> None:
  """For what deletes a run's files: waits for a move of them in progress, until the caller's transaction ends"""
  session.execute(text("SELECT pg_advisory_xact_lock(:key, :id)"), {"key": MOVE_LOCK, "id": run_id})


class Snapshot(NamedTuple):
  """What a run was when we started moving its files: it must still be that when we remove them"""
  run_id: int
  project_id: str
  storage_url: str
  folder: Path
  finished_at: Optional[datetime.datetime]


def _snapshot(output) -> Optional[Snapshot]:
  data = (output.data or {}) if output is not None else {}
  if output is None or output.is_pending or output.deleted or not output.storage_url or data.get(MOVED) is not None:
    return None
  if not data.get('uploads_files') or not output.output_dir_override:
    return None
  project_id = output.batch.ci_commit.project_id
  folder = locations.local_path(output.output_dir_override)
  if folder is None or not uploads.is_run_dir(Path(folder), project_id):
    return None
  return Snapshot(output.id, project_id, output.storage_url, Path(folder), output.finished_at)


def _move(run_id: int, stopping) -> str:
  from .database import db_session
  from .models import Output
  snapshot = _snapshot(db_session.get(Output, run_id))
  db_session.commit()
  if snapshot is None or buckets.policy() == 'off':
    return 'skipped'
  bucket = buckets.of_url(snapshot.storage_url, snapshot.project_id)
  if bucket is None:
    # e.g. removed anyway: not tried again until a bucket is connected (retry_without_bucket)
    _give_up(snapshot, NO_BUCKET, f"its bucket isn't connected anymore ({snapshot.storage_url}): its files stay on the server")
    return 'skipped'
  todo = files_to_move(snapshot.folder, bucket) if snapshot.folder.is_dir() else []
  sent: List[Sent] = []
  removed: List[Sent] = []
  complete = True
  for relative, st in todo:
    if stopping():
      break
    key = buckets.key_of(snapshot.storage_url, relative)
    try:
      etag = _upload(bucket, key, snapshot.folder / relative, st[1])
    except buckets.BucketError:
      if _stat(snapshot.folder / relative) is not None:
        raise
      # removed meanwhile, e.g. the run started again: _settle sees why
      complete = False
      continue
    sent.append(Sent(relative, key, st, etag))
    if len(sent) >= SETTLE_EVERY:
      state, done = _settle(snapshot, bucket, sent)
      if state != 'ok':
        return state
      removed += done
      complete = complete and len(done) == len(sent)
      sent = []
  if stopping():
    # the worker stops: what was sent leaves the server, the rest goes with the next pass
    if sent:
      _settle(snapshot, bucket, sent)
    return 'skipped'
  state, done = _settle(snapshot, bucket, sent, removed=removed if complete else None)
  if state != 'ok':
    return state
  # a file written while we sent it stays: the next pass sends it as it is then
  return 'moved' if complete and len(done) == len(sent) else 'changed'


def _upload(bucket: buckets.Bucket, key: str, path: Path, size: int) -> Optional[str]:
  """Sends a file, then checks the object's size (the storage checked each request's SHA-256). Returns its ETag"""
  buckets.upload_file(bucket, key, path, checksum=True)
  head = buckets.head(bucket, key)
  if head.get('ContentLength') != size:
    raise buckets.BucketError(f"{key} has {head.get('ContentLength')} bytes in the bucket, not {size}", 'bucket_refused', 502)
  return head.get('ETag')


def _remove_if_unchanged(path: Path, expected: Stat) -> bool:
  """
  Removes a file we sent if it is still what we sent. Under its lock: an append in flight (uploads._append) finishes
  first, one that comes after finds the file gone. Raises CantRemove when it never could, e.g. a read-only folder
  """
  try:
    # open for writing, like uploads._append: on NFS, Linux emulates flock with POSIX locks, and an exclusive one
    # needs a descriptor open for writing (else EBADF)
    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
  except OSError as e:
    if e.errno in PERMANENT_ERRORS:
      raise CantRemove(f"can't open {path}: {e.strerror}") from e
    if e.errno != errno.ENOENT:
      logger.warning("Could not open %s: %s", path, e)
    return False
  try:
    fcntl.flock(fd, fcntl.LOCK_EX)
    st = os.fstat(fd)
    if (st.st_ino, st.st_size, st.st_mtime_ns) != expected or _stat(path) != expected:
      return False
    os.unlink(path)
    return True
  except OSError as e:
    if e.errno in PERMANENT_ERRORS:
      raise CantRemove(f"can't lock or remove {path}: {e.strerror}") from e
    if e.errno != errno.ENOENT:
      logger.warning("Could not remove %s: %s", path, e)
    return False
  finally:
    os.close(fd)


def _give_up(snapshot: Snapshot, why: str, message: str, bucket: Optional[buckets.Bucket] = None) -> None:
  """
  Says in the run's data that its files can't move, why, so that it isn't tried again every pass: data.files_moved is
  {"skipped": why}. Like a move, cleared when the run becomes pending again (Output.set_status). With its `bucket`,
  also what the bucket has (data.storage_bucket)
  """
  from .database import db_session
  from .models import Output
  measured = None
  if bucket is not None:
    try:
      measured = buckets.usage(bucket, buckets.key_of(snapshot.storage_url))
    except buckets.BucketError as e:
      logger.debug("Run %s: its bucket wasn't measured: %s", snapshot.run_id, e)
  output = Output.query.filter(Output.id == snapshot.run_id).populate_existing().with_for_update(of=Output).one_or_none()
  if (output is None or output.deleted or output.is_pending or output.storage_url != snapshot.storage_url
      or output.finished_at != snapshot.finished_at or (output.data or {}).get(MOVED) is not None):
    db_session.rollback()
    return
  output.data = {**(output.data or {}), MOVED: {"at": clock.utcnow().isoformat() + 'Z', "skipped": why},
                 **({"storage_bucket": measured['bytes'], "storage_bucket_files": measured['files']} if measured else {})}
  flag_modified(output, 'data')
  db_session.commit()
  logger.warning("Run %s: its files don't move to its bucket: %s", snapshot.run_id, message, extra={"output_id": snapshot.run_id})


def retry_without_bucket(session, url: str) -> int:
  """
  When a bucket is connected or enabled: the runs whose files had no bucket to go to at `url` are tried again.
  Admins do that rarely: a scan of the runs with a storage_url is fine. Returns how many
  """
  pattern = url.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
  return session.execute(text(
    f"UPDATE outputs SET data = (data::jsonb - '{MOVED}')::json WHERE storage_url IS NOT NULL AND storage_url LIKE :pattern "
    f"AND (data->'{MOVED}'->>'skipped') = :why"), {"pattern": pattern, "why": NO_BUCKET}).rowcount


def _drop_sent(bucket: buckets.Bucket, sent: List[Sent], folder: Path, everything: bool) -> None:
  """
  Removes objects we sent that the run doesn't keep: all of them (`everything`: the run was deleted), else those
  whose file is gone from the server (the run started again, a delete) while those still there win and are sent again
  at the run's next end. Not if someone wrote the object since. Never raises
  """
  if not bucket.deletes:
    return
  for file in sent:
    if not everything and os.path.lexists(folder / file.relative):
      continue
    try:
      if file.etag is not None and buckets.head(bucket, file.key).get('ETag') != file.etag:
        continue
      buckets.client(bucket).delete_object(Bucket=bucket.name, Key=file.key)
    except Exception as e:
      logger.debug("Could not remove %s: %s", file.key, buckets.describe(e))


def _remove_empty_folders(folder: Path) -> None:
  """The run's folders we emptied. Not the run's own: it keeps its index, and says the run's files exist"""
  for root, _, _ in os.walk(folder, topdown=False):
    if Path(root) != folder:
      try:
        os.rmdir(root)
      except OSError:
        pass


def _settle(snapshot: Snapshot, bucket: buckets.Bucket, sent: List[Sent], removed: Optional[List[Sent]] = None) -> Tuple[str, List[Sent]]:
  """
  Removes from the server the files we sent, if the run is still the one that ended and they are still what we
  sent: ('ok', those removed), or why we stopped. With `removed` (those removed before), once everything was sent:
  says the run's files moved (data.files_moved, if none stays) and what its bucket has now (data.storage_bucket).
  """
  from .database import db_session
  from .models import Output
  finish = removed is not None
  measured = buckets.usage(bucket, buckets.key_of(snapshot.storage_url)) if finish else None
  # the run's row, locked: a run that becomes pending again (it continues, starts again) waits for us, or we see it
  output = Output.query.filter(Output.id == snapshot.run_id).populate_existing().with_for_update(of=Output).one_or_none()
  if output is None or output.deleted:
    db_session.rollback()
    _drop_sent(bucket, sent, snapshot.folder, everything=True)
    return 'skipped', []
  if (output.is_pending or output.storage_url != snapshot.storage_url or output.finished_at != snapshot.finished_at
      or (output.data or {}).get(MOVED) is not None):
    db_session.rollback()
    _drop_sent(bucket, sent, snapshot.folder, everything=False)
    return 'skipped', []
  done, stuck = [], None
  for file in sent:
    try:
      if _remove_if_unchanged(snapshot.folder / file.relative, file.stat):
        done.append(file)
    except CantRemove as e:
      stuck = stuck or str(e)
  if stuck is not None:
    # never better on the next pass: given up, said once. The objects sent stay: the server's files win in nginx
    db_session.commit()
    _give_up(snapshot, 'cant_remove', stuck, bucket)
    if done:
      logger.info("Run %s: moved to its bucket: %d files", snapshot.run_id, len(done), extra={"output_id": snapshot.run_id})
    return 'stuck', done
  # removed from the server while we sent them (a delete): not files the run keeps
  _drop_sent(bucket, [file for file in sent if file not in done], snapshot.folder, everything=False)
  if removed is not None and measured is not None and len(done) == len(sent):
    _remove_empty_folders(snapshot.folder)
    moved = [*removed, *done]
    data = dict(output.data or {})
    data[MOVED] = {"at": clock.utcnow().isoformat() + 'Z', "files": len(moved), "bytes": sum(file.stat[1] for file in moved)}
    data["storage_bucket"], data["storage_bucket_files"] = measured['bytes'], measured['files']
    output.data = data
    flag_modified(output, 'data')
  db_session.commit()
  if done:
    logger.info("Run %s: moved to its bucket: %d files, %d bytes", snapshot.run_id, len(done), sum(file.stat[1] for file in done),
                extra={"output_id": snapshot.run_id})
  return 'ok', done
