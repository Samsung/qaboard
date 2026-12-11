"""
The writer of exports to the project's bucket (export_destinations/bucket.py, the destination: where, links,
deleting): written by the `export` job (backend/export_jobs.py) into the bucket the project's owners connected for
exports (backend/buckets.py, purpose "exports"), with the same plan and report as every export (export_files.py
write_with_report). Files of buckets are copied inside the storage when the exports' bucket is reached with the same
credentials as the run's (CopyObject, in parts for big files), else downloaded from a URL the server signs and sent as
they come (in parts for big files); the server's files and the crops are sent from the server; then the report
(0.export.csv...). Interrupted, it starts again: objects are written again, not appended.
"""
import io
import logging
import os
import stat
import time

from backend import buckets
from backend.export_problems import DownloadError, RefusedFile
from .export_files import Writer, check_entry, check_sendable, gone_from_bucket, primed, signed_url, stream_download

logger = logging.getLogger(__name__)


# what's read at a time from a bucket, when a file is downloaded and sent again
CHUNK = 1024 * 1024


def transfer_config(size: int, streamed: bool = False):
  """Files from buckets.MULTIPART_MIN go in parts, of the size the bucket's runs' files use. Streams keep fewer parts in memory"""
  from boto3.s3.transfer import TransferConfig
  return TransferConfig(multipart_threshold=buckets.MULTIPART_MIN, multipart_chunksize=buckets.part_size_for(size or 0),
                        max_concurrency=2 if streamed else 4)


def same_storage(a: buckets.Bucket, b: buckets.Bucket) -> bool:
  """Whether the credentials of `b` likely read `a`'s files: the same row, or the same storage and identity. Copies are tried then"""
  if a.id is not None and a.id == b.id:
    return True
  return (buckets.endpoint_of(a.options) == buckets.endpoint_of(b.options)
          and all(a.options.get(key) == b.options.get(key) for key in ('credentials', 'access_key_id', 'role_arn')))


def upload_error(error: Exception) -> DownloadError:
  """What the bucket for exports answered, with the storage's code (export_problems.explain_upload)"""
  if isinstance(error, DownloadError):
    return error
  from botocore.exceptions import ConnectionError as BotoConnectionError, HTTPClientError
  code = buckets.error_code(error) or ('Unreachable' if isinstance(error, (BotoConnectionError, HTTPClientError)) else 'BucketRefused')
  message = str(error) if isinstance(error, buckets.BucketError) else buckets.describe(error)
  return DownloadError(f"The project's bucket for exports didn't take the file: {message}", code)


class ChunksReader(io.RawIOBase):
  """A file object that reads a generator of bytes (stream_download), for boto3. Remembers what the generator raised"""
  def __init__(self, chunks):
    self.chunks, self.left, self.error = chunks, b'', None

  def readable(self):
    return True

  def readinto(self, buffer):
    while not self.left:
      try:
        self.left = next(self.chunks)
      except StopIteration:
        return 0
      except Exception as e:
        self.error = e
        raise
    size = min(len(buffer), len(self.left))
    buffer[:size] = self.left[:size]
    self.left = self.left[size:]
    return size

  def close(self):
    if close := getattr(self.chunks, 'close', None):
      close()
    super().close()


class BucketWriter(Writer):
  """
  Writes an export in a folder of the project's bucket for exports (`prefix`, a key ending with "/"), from the
  server: only files people could open from QA-Board (check_sendable). Nothing to replace: the folder is new, names
  are unique (check_names). Nothing to send. What the bucket refused of the report: `report_error`
  """
  first_step = 'upload'
  file_step = 'upload'
  writer = 'server'

  def __init__(self, bucket: buckets.Bucket, prefix: str):
    self.bucket, self.prefix = bucket, prefix
    self.started = time.monotonic()
    # what's in the folder
    self.objects = self.bytes = 0
    self.doing = None
    self.report_error = None

  def readable(self, path):
    check_sendable(path)

  def place(self, f, doing):
    check_entry(f['to'])
    # what fails after this is the bucket's for exports (upload), unless it's the source's
    self.doing = doing
    return None

  def key(self, name: str) -> str:
    return f"{self.prefix}{name}"

  def _sent(self, size: int):
    self.objects += 1
    self.bytes += size

  def _refused(self, error: Exception) -> DownloadError:
    """What the bucket for exports didn't take: the file failed at the step 'upload'"""
    if self.doing is not None:
      self.doing.step, self.doing.actor = 'upload', 'server'
    return upload_error(error)

  def _send(self, call):
    """Sends something to the bucket: what fails is the bucket's for exports"""
    try:
      call()
    except Exception as e:
      raise self._refused(e) from e

  def _put(self, name: str, data: bytes):
    self._send(lambda: buckets.client(self.bucket).put_object(Bucket=self.bucket.name, Key=self.key(name), Body=data, ContentType='application/octet-stream'))

  def write_file(self, f):
    source = f['source']
    self.readable(source)
    # not a pipe, a device...: reading them could wait forever
    with open(os.open(source, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0)), 'rb') as handle:
      info = os.fstat(handle.fileno())
      if not stat.S_ISREG(info.st_mode):
        raise RefusedFile("QA-Board only sends files, not pipes or devices")
      self._send(lambda: buckets.client(self.bucket).upload_fileobj(handle, self.bucket.name, self.key(f['to']), ExtraArgs={"ContentType": 'application/octet-stream'},
                                                                   Config=transfer_config(info.st_size)))
    self._sent(info.st_size)
    return ()

  def download(self, f, remote):
    if same_storage(remote.bucket, self.bucket):
      try:
        buckets.client(self.bucket).copy({"Bucket": remote.bucket.name, "Key": remote.key}, self.bucket.name, self.key(f['to']),
                                         Config=transfer_config(remote.size))
        self._sent(remote.size)
        return ()
      except Exception as e:
        # e.g. the credentials for exports don't read the runs' folder: downloaded and sent again
        logger.info("Could not copy %s inside the storage, it's downloaded and sent: %s", remote.key, buckets.describe(e))
    try:
      # what the bucket refuses fails before anything is sent
      chunks = primed(stream_download(signed_url(remote), remote.size, chunk_size=CHUNK))
    except DownloadError as e:
      if gone := gone_from_bucket(remote, e):
        raise gone from None
      raise
    reader = ChunksReader(chunks)
    try:
      try:
        buckets.client(self.bucket).upload_fileobj(io.BufferedReader(reader, CHUNK), self.bucket.name, self.key(f['to']),
                                                   ExtraArgs={"ContentType": 'application/octet-stream'}, Config=transfer_config(remote.size, streamed=True))
      except Exception as e:
        # the download failed (step: download), else the upload
        if reader.error is not None:
          raise reader.error from None
        raise self._refused(e) from e
    finally:
      reader.close()
    self._sent(remote.size)
    return ()

  def write_crop(self, f, data):
    self._put(f['to'], data)
    self._sent(len(data))
    return ()

  def write_report(self, files):
    """The report's files. What the bucket refuses is kept in `report_error`: the destination decides"""
    try:
      for name, text in files.items():
        data = text.encode()
        self._put(name, data)
        self._sent(len(data))
    except DownloadError as e:
      self.report_error = e
    return ()
