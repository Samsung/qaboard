"""
Exports downloaded as a zip: the same export as into a folder (api/export_files.py: the request, the plan, its
execution with write_files, its report), written in an archive while it's sent (backend/zip_stream.py). The one
destination on servers whose storage people don't open from their computers (storage.shared_paths), and where admins
offer it (storage.export_destinations: export_destinations.offered()). Elsewhere it's refused.

- POST /api/v1/exports/zip/preview: what the zip would have, like the preview of a folder (export_files.describe),
  with its `filename`, and `limit`: what its files weigh (crops not counted) against download_max().
- POST /api/v1/exports/zip: checks the export like the preview (access, the plan, the names, the limit: JSON errors,
  before any byte), then sends the zip (Content-Disposition: attachment). The body is the export's JSON, or a form
  whose `request` field holds it: the web app submits a form into a hidden frame, so that the browser saves the zip
  itself, with its progress, and errors show in the dialog. Nothing is kept between requests: downloading again is
  another request, checked again.

Every file is a copy the server reads: only those people could open from QA-Board (check_sendable), the files of
buckets from a URL it signs, crops made in memory. uWSGI ends requests after 300 s (harakiri), streaming included,
and sends at the browser's speed: past ZIP_DEADLINE, the file being sent is dropped from the zip (zip_stream), the
others are left out ('TooSlow'), and the zip ends with its report, valid; 0.export-errors.txt lists what's missing.
Each zip holds one of uWSGI's threads while it's sent (docs/warts.md, Uploads). Nothing is written on the server,
nothing is recorded in Storage usage.

So big zips aren't downloaded at once: the preview says how the web app gets it (`delivery`): "download" up to
storage.export_link_from_mb, else "archive": the same zip, prepared on the server by the `export` job, without
deadline (ArchiveWriter, the destination export_destinations/archive.py), that people download from a link
(api/exports.py), emailed to them when it's ready. Both stop at download_max() (`limit`).
"""
import json
import logging
import os
import re
import stat
import time
from dataclasses import dataclass
from time import monotonic
from typing import ClassVar, Optional

from flask import request, jsonify, g, Response, stream_with_context

from qaboard.export_names import ExportNameError
from backend import app
from backend.buckets import human_size
from backend.export_destinations import refused_offer
from backend.export_problems import DownloadError, RefusedFile
from backend.storage import shared_paths
from backend.zip_stream import ZipStream
from .auth import login_required, reads_only
from .export_files import (
  ExportError, Writer, check_entry, check_names, check_sendable, describe, download_max, downloads, gone_from_bucket, plan_bytes,
  plan_request, primed, read_request, signed_url, stream_download, too_much_to_download, write_with_report,
)

logger = logging.getLogger(__name__)


# uWSGI ends the request after 300 s (harakiri), streaming included: past this many seconds from its start, the file
# being sent is dropped and the others are left out. What's left to send is the report and the central directory, a
# few MB for tens of thousands of files, at the browser's speed
ZIP_DEADLINE = 210
# what's read at a time from files and buckets: a slow browser takes each chunk before the deadline is checked again
ZIP_CHUNK = 256 * 1024
# the export's JSON in a form (the web app's): nginx takes request bodies up to 10 MB
MAX_FORM_BYTES = 10 * 1024 * 1024


def read_chunks(handle, size=None):
  with handle:
    while chunk := handle.read(size or ZIP_CHUNK):
      yield chunk


def in_time(chunks, deadline, too_slow):
  """
  `chunks`, while time.monotonic() is before `deadline`, checked before each chunk (after the previous one was sent):
  then DownloadError 'TooSlow', and ZipStream drops the entry. Closes `chunks`, e.g. the bucket's response
  """
  try:
    for chunk in chunks:
      if monotonic() > deadline:
        raise DownloadError(too_slow, 'TooSlow')
      yield chunk
  finally:
    if close := getattr(chunks, 'close', None):
      close()


class ZipWriter(Writer):
  """
  Writes an export in a zip, sent while it's written (backend/zip_stream.py): every file is a copy the server reads,
  only files people could open from QA-Board (check_sendable). Nothing to replace: names are unique (check_names).
  Its methods that write return the archive's bytes, to send. A file still being sent at the deadline isn't in the zip.
  """
  first_step = 'copy'
  file_step = 'copy'
  writer = 'server'

  def __init__(self, archive: ZipStream, started: float):
    self.archive, self.started = archive, started

  def deadline(self, f):
    return ZIP_DEADLINE

  def too_slow(self, seconds):
    return f"Not in the zip: sending it would have taken more than {seconds} seconds"

  def readable(self, path):
    check_sendable(path)

  def place(self, f, doing):
    check_entry(f['to'])
    return None

  def _entry(self, f, chunks, size):
    return self.archive.write_chunks(f['to'], in_time(chunks, self.started + ZIP_DEADLINE, self.too_slow(ZIP_DEADLINE)), size)

  def write_file(self, f):
    source = f['source']
    self.readable(source)
    # not a pipe, a device...: reading them could wait forever
    handle = open(os.open(source, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0)), 'rb')
    try:
      info = os.fstat(handle.fileno())
      if not stat.S_ISREG(info.st_mode):
        raise RefusedFile("QA-Board only sends files, not pipes or devices")
    except BaseException:
      handle.close()
      raise
    return self._entry(f, read_chunks(handle), info.st_size)

  def download(self, f, remote):
    try:
      # what the bucket refuses fails before the zip has the file
      chunks = primed(stream_download(signed_url(remote), remote.size, chunk_size=ZIP_CHUNK))
    except DownloadError as e:
      if gone := gone_from_bucket(remote, e):
        raise gone from None
      raise
    return self._entry(f, chunks, remote.size)

  def write_crop(self, f, data):
    return self.archive.write_bytes(f['to'], data)

  def write_report(self, files):
    for name, text in files.items():
      yield from self.archive.write_bytes(name, text.encode())


def unlimited_destinations(project_id) -> list:
  """The destinations without a size limit, that the server offers (storage.export_destinations), that people could export to instead of a zip, for people"""
  from backend import agents, buckets
  from backend.export_destinations import offered as offers
  offered = []
  if project_id and 'bucket' in offers() and buckets.for_project(project_id, 'exports') is not None:
    offered.append("the project's bucket")
  if project_id and 'agent' in offers() and any(a['online'] and a.get('export_roots') for a in agents.serving(project_id)):
    offered.append("a team machine")
  return offered


def too_big_for_a_zip(plan, size, limit, project_id=None):
  from backend.export_destinations import offered
  text = (f"This zip would be {human_size(size)}: QA-Board makes zips of {human_size(limit)} at most. "
          "Export fewer runs or files (a narrower pattern), in several zips, or ask your QA-Board admins to raise the limit.")
  others = unlimited_destinations(project_id)
  # links and copies on the server move nothing in the request: only downloads from buckets count
  if shared_paths() and 'folder' in offered() and downloads(plan)[1] <= limit:
    others.insert(0, "a new folder")
  if others:
    text += f" Or export to {' or '.join(others)}: {'it has' if len(others) == 1 else 'they have'} no size limit."
  return text


@dataclass
class Zip:
  """A zip's destination, for export_files.describe: its name, what it sends. `project_id`: what else it can suggest"""
  filename: str
  project_id: Optional[str] = None
  kind: ClassVar[str] = 'zip'

  def describe(self, plan) -> dict:
    return {"filename": self.filename}

  def size(self, plan):
    """(what the zip's files weigh, crops not counted, why it's too much or None): also what it downloads from buckets, images it crops included"""
    size, limit = plan_bytes(plan), download_max()
    if size > limit:
      return size, too_big_for_a_zip(plan, size, limit, self.project_id)
    nb, downloaded = downloads(plan)
    if downloaded > limit:
      return size, too_much_to_download(nb, downloaded, limit)
    return size, None


def zip_name(req):
  """<project>-<commit, 8 characters>-<the export's name, else its id>.zip, with characters every system accepts"""
  commit = str((req.sides.get('new') or {}).get('commit') or req.first.batch.ci_commit.hexsha or '')[:8]
  text = '-'.join(part for part in (req.project_id.replace('/', '-'), commit, req.details.get('name') or req.key) if part)
  return re.sub(r'[^A-Za-z0-9._-]+', '-', text).strip('-.')[:120] + '.zip'


def zip_plan(req):
  """
  The plan of a zip, checked, and what the preview says: the same for the preview and the download. With how the web
  app gets it (`delivery`): "download" at once, or "archive" for big zips (prepared: export_jobs.delivery), and
  `archive`, `email` (export_jobs.later_info)
  """
  from backend import export_jobs
  plan = plan_request(req)
  result = {**describe(plan, req.items, Zip(zip_name(req), req.project_id)), "type": "copy", "windows": req.windows}
  return plan, {**result, "delivery": export_jobs.delivery(result["limit"]["bytes"]), **export_jobs.later_info(g.user.get('user_name'))}


def zip_chunks(req, plan, writer, destination='zip', tick=None):
  """
  The zip's bytes, as they're written: the files, then the report (write_with_report), then its end. Returns
  (exported, problems)
  """
  exported, _, problems, _ = yield from write_with_report(req, plan, writer, destination=destination, where='the zip', tick=tick)
  yield writer.archive.close()
  return exported, problems


def send_zip(req, plan, started):
  """The zip's bytes, as they're sent"""
  yield from zip_chunks(req, plan, ZipWriter(ZipStream(), started))


def request_body():
  """The export's JSON: the request's body, or the `request` field of a form (the web app's). None if it isn't JSON"""
  if request.is_json:
    return request.get_json(silent=True) or {}
  request.max_form_memory_size = MAX_FORM_BYTES
  try:
    body = json.loads(request.form.get('request') or '{}')
  except ValueError:
    return None
  return body if isinstance(body, dict) else None


@app.route("/api/v1/exports/zip/preview", methods=['POST'])
@app.route("/api/v1/exports/zip", methods=['POST'])
@login_required
@reads_only
def export_zip():
  """
  The preview of a zip, or the zip: checked (the caller's access, the plan, the names, the limit), then sent while
  it's written. Errors before the first byte are JSON
  """
  started = time.monotonic()
  dry_run = request.path.rstrip('/').endswith('/preview')
  # where people open the server's storage, exports go to folders, unless admins offer zips (storage.export_destinations)
  if refused := refused_offer('zip'):
    return refused
  body = request_body()
  if body is None:
    return jsonify({"error": "The export's request is JSON: the body, or a form's `request` field"}), 400
  try:
    req, refused = read_request(body, 'zip')
    if refused:
      return refused
    plan, result = zip_plan(req)
    if dry_run:
      return jsonify(result)
    if result["limit"]["error"]:
      raise ExportError(result["limit"]["error"], 413)
    check_names(plan)
  except ExportNameError as e:
    return jsonify({"error": str(e)}), 400
  except ExportError as e:
    return jsonify(e.body()), e.status
  logger.info("Sending an export as a zip", extra={"project": req.project_id, "nb_files": len(plan['files']), "zip_bytes": result['limit']['bytes']})
  return Response(stream_with_context(logged(send_zip(req, plan, started))), mimetype='application/zip', headers={
    "Content-Disposition": f'attachment; filename="{result["filename"]}"',
    # nginx sends it as it comes, rather than writing it to its disk first
    "X-Accel-Buffering": "no",
    "Cache-Control": "no-store",
  })


class ArchiveWriter(ZipWriter):
  """
  Writes an export in a zip on the server, for its owner to download later (export_destinations/archive.py): like
  ZipWriter, without deadline, in a job
  """
  def __init__(self, archive: ZipStream):
    super().__init__(archive, time.monotonic())

  def deadline(self, f):
    return None


def logged(chunks):
  """What fails once the zip is being sent can't be an error response anymore: logged, and the download fails"""
  try:
    yield from chunks
  except Exception:
    logger.exception("An export's zip failed while it was sent")
    raise
