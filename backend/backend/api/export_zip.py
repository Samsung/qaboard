"""
Exports downloaded as a zip: the same export as into a folder (api/export_files.py: the request, the plan, its
execution with write_files, its report), written in an archive while it's sent (backend/zip_stream.py). The one
destination on servers whose storage people don't open from their computers (storage.shared_paths).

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
"""
import json
import logging
import os
import re
import stat
import time
from dataclasses import dataclass
from time import monotonic
from typing import ClassVar

from flask import request, jsonify, g, Response, stream_with_context

from qaboard.export_names import ExportNameError
from backend import app
from backend.buckets import human_size
from backend.export_problems import DownloadError, RefusedFile
from backend.storage import UnsafePathError, shared_paths
from backend.zip_stream import ZipStream
from .auth import login_required, reads_only
from .export_files import (
  ExportError, Writer, check_names, check_plan, describe, download_max, downloads, gone_from_bucket, make_plan, primed,
  read_request, report_files, signed_url, stream_download, too_much_to_download, write_files,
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


def check_sendable(path):
  """
  Zips are read by the server for the user: only the files they could open from QA-Board, as the file server checks
  them (backend/files.py is_readable: in its storage, never the server's own files, links resolved; api/files.py
  check_read_access: the rules admins set). Not other files, e.g. a run's link to the server's secrets. Raises
  RefusedFile, without the path: the report names the file
  """
  from backend.files import is_readable
  from .files import check_read_access
  if not is_readable(str(path)):
    raise RefusedFile("QA-Board doesn't send files outside its storage, e.g. a link to another file")
  if check_read_access(str(path)) is not None:
    raise RefusedFile("Your account can't open this file from QA-Board")


def check_entry(name):
  """Names in zips: relative, without "..", which tools would extract elsewhere than where people extract the zip"""
  parts = name.split('/')
  if not name or name.startswith('/') or '\\' in name or any(part in ('', '.', '..') for part in parts):
    raise UnsafePathError(f"{name} can't be a name in a zip")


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


def zip_bytes(plan):
  """About what a zip of the plan weighs: its whole files, on the server or as their bucket listed them. Not crops"""
  total = 0
  for f in plan['files']:
    if f['region']:
      continue
    if f.get('bucket'):
      total += f['bucket'].size
      continue
    try:
      total += os.stat(f['source']).st_size
    except OSError:
      pass
  return total


def too_big_for_a_zip(plan, size, limit):
  text = (f"This zip would be {human_size(size)}: QA-Board sends at most {human_size(limit)} per download. "
          "Export fewer runs or files (a narrower pattern), in several zips, or ask your QA-Board admins to raise the limit.")
  # links and copies on the server move nothing in the request: only downloads from buckets count
  if shared_paths() and downloads(plan)[1] <= limit:
    text += " Or export to a new folder: it has no size limit."
  return text


@dataclass
class Zip:
  """A zip's destination, for export_files.describe: its name, what it sends"""
  filename: str
  kind: ClassVar[str] = 'zip'

  def describe(self, plan) -> dict:
    return {"filename": self.filename}

  def size(self, plan):
    """(what the zip's files weigh, crops not counted, why it's too much or None): also what it downloads from buckets, images it crops included"""
    size, limit = zip_bytes(plan), download_max()
    if size > limit:
      return size, too_big_for_a_zip(plan, size, limit)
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
  """The plan of a zip, checked, and what the preview says: the same for the preview and the download"""
  plan = make_plan(req.items, req.pattern, req.template, req.separator, windows=req.windows, file_in_names=req.file_in_names,
                   whole_files=req.whole_files, folders=req.folders)
  check_plan(plan)
  return plan, {**describe(plan, req.items, Zip(zip_name(req))), "type": "copy", "windows": req.windows}


def send_zip(req, plan, started):
  """The zip's bytes, as they're written: the files (write_files with a ZipWriter), then the report (report_files)"""
  archive = ZipStream()
  writer = ZipWriter(archive, started)
  exported, _, problems = yield from write_files(plan, writer, items=req.items)
  reference = problems.report({"destination": "zip", "user": g.user.get('user_name'), "project_id": req.project_id, "template": req.template,
                               "nb_files": len(plan['files']), "nb_exported": len(exported), "not_attempted": problems.not_attempted}) if problems.count else None
  yield from writer.write_report(report_files(plan, exported, problems, req, reference=reference, where='the zip'))
  yield archive.close()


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
    return jsonify({"error": str(e)}), e.status
  logger.info("Sending an export as a zip", extra={"project": req.project_id, "nb_files": len(plan['files']), "zip_bytes": result['limit']['bytes']})
  return Response(stream_with_context(logged(send_zip(req, plan, started))), mimetype='application/zip', headers={
    "Content-Disposition": f'attachment; filename="{result["filename"]}"',
    # nginx sends it as it comes, rather than writing it to its disk first
    "X-Accel-Buffering": "no",
    "Cache-Control": "no-store",
  })


def logged(chunks):
  """What fails once the zip is being sent can't be an error response anymore: logged, and the download fails"""
  try:
    yield from chunks
  except Exception:
    logger.exception("An export's zip failed while it was sent")
    raise
