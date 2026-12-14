"""
Embeddings of the inputs, for the Inputs tab's smart search (backend/embeddings.py, docs/design/smart-search.md).

The inputs without an embedding of the service's model, newest first: their thumbnail (made and kept when missing,
backend/thumbnails.py), else the preview a project's runs sent (backend/input_previews.py), is sent to the embeddings
service, `batch` at a time, at most `per_minute` a minute, for at most `minutes`: the worker schedules it every 15
minutes when QABOARD_EMBEDDINGS_URL is set (jobs/worker.py), so a big catalog is indexed over hours without taking the
server's disks and CPU from people. Inputs without an image (no file the server reads, no decoder for it...) get a row
with `error`, tried again after `retry_after_days`.
"""
import datetime
import os
import time
from typing import List, Optional

from sqlalchemy import text

from ..database import db_session
from .. import embeddings
from . import params as p
from .report import Reporter, utcnow


PARAMS = ('minutes', 'per_minute', 'batch', 'retry_after_days')
DEFAULTS = {"minutes": 10, "per_minute": 120, "batch": 16, "retry_after_days": 7}
# the grid's thumbnails: made once for both (thumbnails.CACHED_MAX_SIZE)
SIZE = 256
# a thumbnail that waits longer for a decode slot than this: the server is busy with people's, we stop until next time
BUSY_WAIT_S = 30.0

SCHEDULE = {"name": "Smart search of inputs", "kind": "index_inputs", "cron": "*/15 * * * *", "timezone": "UTC", "params": {}}


def number(params: dict, key: str, low: int, high: int) -> int:
  value = params.get(key, DEFAULTS[key])
  if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
    raise p.ParamsError(f"{key} is a whole number from {low} to {high}")
  return value


def validate(params: dict) -> dict:
  p.known_keys(params, PARAMS)
  return {
    "minutes": number(params, 'minutes', 1, 24 * 60),
    "per_minute": number(params, 'per_minute', 1, 10_000),
    "batch": number(params, 'batch', 1, 256),
    "retry_after_days": number(params, 'retry_after_days', 1, 365),
  }


def describe(params: dict) -> str:
  return f"Index inputs for smart search, {params.get('per_minute', DEFAULTS['per_minute'])} a minute for {params.get('minutes', DEFAULTS['minutes'])} minutes"


# {projects}: the inputs of smart_search.projects (embeddings.projects_filter)
TODO_SQL = """
  FROM test_inputs ti LEFT JOIN input_embeddings e ON e.test_input_id = ti.id AND e.model = :model
  WHERE ti.file_missing_since IS NULL
    AND (e.test_input_id IS NULL OR (e.embedding IS NULL AND e.computed_at < :retry_before))
    {projects}
"""


def todo_sql():
  projects, params = embeddings.projects_filter('ti.id')
  return TODO_SQL.format(projects=projects), params


def to_do(model: str, retry_before: datetime.datetime, limit: int) -> List[dict]:
  sql, params = todo_sql()
  rows = db_session.execute(text(f"SELECT ti.id, ti.database, ti.path {sql} ORDER BY ti.id DESC LIMIT :limit"),
                            {"model": model, "retry_before": retry_before, "limit": limit, **params})
  return [dict(row._mapping) for row in rows]


def left(model: str, retry_before: datetime.datetime) -> int:
  sql, params = todo_sql()
  return db_session.execute(text(f"SELECT count(*) {sql}"), {"model": model, "retry_before": retry_before, **params}).scalar() or 0


def preview_of(input_id: int) -> Optional[bytes]:
  """A preview the runs of a project sent of the input, the latest project first"""
  from .. import input_previews
  projects = db_session.execute(text("SELECT project_id FROM input_projects WHERE test_input_id = :id ORDER BY last_run_at DESC LIMIT 20"),
                                {"id": input_id}).scalars().all()
  for project_id in projects:
    data = input_previews.get(project_id, input_id)
    if data:
      return data
  return None


def image_of(row: dict):
  """
  (JPEG, source, file's mtime, None) or (None, None, None, why not). Raises thumbnails.Busy. The mtime (UTC) is kept
  with the embedding: files changed since aren't embedded again for now, but they can be found.
  """
  from ..input_collections import input_file
  from ..files import is_readable
  from ..thumbnails import thumbnail_of, DecodeFailed
  absolute = input_file(row['database'], row['path'])
  stat = None
  if absolute is not None and is_readable(absolute):
    try:
      stat = os.stat(absolute)
    except OSError:
      stat = None
    if stat is not None:
      try:
        data = thumbnail_of(absolute, stat.st_mtime_ns, SIZE)
      except DecodeFailed as e:
        return None, None, None, f"thumbnail_failed: {e.decoder}: {e.error}"[:300]
      if data:
        mtime = datetime.datetime.fromtimestamp(stat.st_mtime, datetime.timezone.utc).replace(tzinfo=None)
        return data, 'file', mtime, None
  preview = preview_of(row['id'])
  if preview:
    return preview, 'preview', None, None
  if absolute is None or not is_readable(absolute):
    return None, None, None, 'not_on_server'
  return None, None, None, 'no_thumbnail' if stat is not None else 'missing_file'


def save(model: str, rows: List[dict]):
  """rows: {test_input_id, embedding, source, file_mtime, error}"""
  now = utcnow()
  db_session.execute(text("""
    INSERT INTO input_embeddings (test_input_id, model, embedding, source, file_mtime, error, computed_at)
    VALUES (:test_input_id, :model, :embedding, :source, :file_mtime, :error, :computed_at)
    ON CONFLICT (test_input_id, model) DO UPDATE
    SET embedding = excluded.embedding, source = excluded.source, file_mtime = excluded.file_mtime,
        error = excluded.error, computed_at = excluded.computed_at
  """), [{**row, "model": model, "computed_at": now} for row in rows])
  db_session.commit()


def run(params: dict, report: Reporter):
  from ..thumbnails import Busy
  if not embeddings.configured():
    report.log("No embeddings service (QABOARD_EMBEDDINGS_URL): nothing to do.")
    return
  if not embeddings.enabled():
    report.log("Smart search is off (Admin → Settings → Smart search): nothing to do.")
    return
  try:
    model = embeddings.info()['model']
  except embeddings.Unavailable as e:
    report.error_message(str(e))
    return
  report.set(model=model)
  deadline = time.monotonic() + params['minutes'] * 60
  interval = 60.0 / params['per_minute']
  retry_before = utcnow() - datetime.timedelta(days=params['retry_after_days'])
  next_at = time.monotonic()
  while not report.should_stop() and time.monotonic() < deadline:
    todo = to_do(model, retry_before, params['batch'])
    if not todo:
      break
    images, done = [], []
    for row in todo:
      # at most per_minute images: the thumbnails' decodes and the service's work
      time.sleep(max(0.0, next_at - time.monotonic()))
      next_at = max(next_at, time.monotonic()) + interval
      started = time.monotonic()
      while True:
        try:
          data, source, mtime, error = image_of(row)
          break
        except Busy:
          if time.monotonic() - started > BUSY_WAIT_S:
            report.log("The server is busy making thumbnails for people: the next run goes on.")
            return
          time.sleep(1.0)
      if data is None:
        done.append({"test_input_id": row['id'], "embedding": None, "source": None, "file_mtime": None, "error": error})
      else:
        images.append((row['id'], data, source, mtime))
    if images:
      try:
        answered_model, vectors = embeddings.embed_images([data for _, data, _, _ in images])
      except embeddings.Unavailable as e:
        db_session.rollback()
        report.error_message(str(e))
        return
      if answered_model != model:
        report.log(f"The embeddings service now runs {answered_model}, not {model}: the next run goes on with it.")
        return
      done += [{"test_input_id": input_id, "embedding": embeddings.to_bytes(vector), "source": source,
                "file_mtime": mtime, "error": None}
               for (input_id, _, source, mtime), vector in zip(images, vectors)]
    save(model, done)
    report.add(inputs_indexed=len(images), inputs_without_image=len(done) - len(images))
  report.set(inputs_left=left(model, retry_before))
  db_session.commit()
