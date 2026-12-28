"""
Exports to the project's bucket for exports (backend/buckets.py, purpose "exports"): the `export` job writes the
files (api/export_bucket.py BucketWriter) in a new folder of the bucket, <the bucket's URL>exports/<user>/<project>/
<date>-<name>-<id>/ (exports.relative_folder): that's Export.path, an s3:// URL ending with "/". People get the
files with their own access to the bucket (`aws s3 sync`, the cloud's console): QA-Board never downloads them again.
Kept until people delete them (the delete_exports job deletes the folder, when the bucket's owners let QA-Board
delete there: `bucket_deletes` says), or the bucket's lifecycle rules do: QA-Board doesn't expire them.
"""
import shlex
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Optional
from urllib.parse import quote

from . import Destination

if TYPE_CHECKING:
  from ..buckets import Bucket

# the folder of exports in the bucket, under its prefix
EXPORTS = 'exports'


def console_url(options: dict, key: str) -> Optional[str]:
  """The folder in the cloud's web console, when we know it: Amazon S3's"""
  if options.get('provider') != 'aws' or not options.get('bucket'):
    return None
  region = options.get('region') or 'us-east-1'
  return f"https://s3.console.aws.amazon.com/s3/buckets/{options['bucket']}?region={region}&prefix={quote(key)}&showversions=false"


def sync_command(options: dict, url: str) -> str:
  """What downloads the folder, with the AWS CLI (which other S3 storages take too, with their endpoint)"""
  folder = url.rstrip('/').rsplit('/', 1)[-1] or 'export'
  endpoint = f" --endpoint-url {shlex.quote(options['endpoint'])}" if options.get('endpoint') else ''
  return f"aws s3 sync {shlex.quote(url)} {shlex.quote(folder)}{endpoint}"


def bucket_of(export):
  """The bucket the export is in, if the project still connects it"""
  from .. import buckets
  return buckets.of_url(export.path, export.project_id or '')


@dataclass
class ProjectBucket(Destination):
  """
  `bucket`: the project's bucket for exports when the export is asked, None if it has none (Export.path then says
  which: buckets.of_url). `user`, `project_id`, `name`, `key`: what its folder is named after
  """
  bucket: "Optional[Bucket]"
  user: str
  project_id: str
  name: str
  kind: ClassVar[str] = 'bucket'
  offer: ClassVar[str] = 'bucket'
  made_by: ClassVar[str] = 'server'
  label: ClassVar[str] = "The project's bucket"

  @classmethod
  def of_request(cls, req, body):
    from .. import buckets
    return cls(buckets.for_project(req.project_id, 'exports'), str(req.details.get('by') or ''), req.project_id, str(req.details.get('name') or ''))

  def refusal(self):
    from qaboard.conventions import Reason
    if self.bucket is None:
      return ("The project has no bucket for exports: its owners connect one in the project's Admin → Storage. Meanwhile, download a zip.",
              Reason.NO_EXPORTS_BUCKET)
    return None

  def folder(self) -> Optional[str]:
    """Where the user's exports of the project go in the bucket: <the bucket's URL>exports/<user>/<project>/"""
    from ..exports import relative_folder
    if self.bucket is None:
      return None
    return f"{self.bucket.url}{EXPORTS}/{relative_folder(self.user, self.project_id)}/"

  def describe(self, plan) -> dict:
    return {"where": self.folder()}

  def path(self, key):
    from ..exports import folder_name
    return f"{self.folder()}{folder_name(self.name, key)}/"

  def row_data(self):
    return {"bucket": self.bucket.url if self.bucket is not None else None}

  def write(self, export, req, plan, tick):
    from .. import buckets
    from ..export_jobs import ExportFailed, Written
    from ..api.export_bucket import BucketWriter
    from ..api.export_files import drain, write_with_report
    bucket = bucket_of(export)
    if bucket is None:
      raise ExportFailed(f"The bucket of {export.path} isn't connected to the project anymore: export again.")
    writer = BucketWriter(bucket, buckets.key_of(export.path))
    exported, _, problems, _ = drain(write_with_report(req, plan, writer, destination='bucket', where="the bucket's folder", tick=tick))
    if writer.report_error is not None and (exported or not plan['files']):
      # (none of the files either: export_jobs says why)
      raise ExportFailed(f"The export's report isn't in the bucket. {writer.report_error}")
    return Written(exported=exported, problems=problems, bytes=writer.bytes, files=writer.objects)

  @staticmethod
  def what(export):
    return "files in the project's bucket"

  @staticmethod
  def details(export):
    bucket = bucket_of(export)
    # whether deleting it deletes its files: the bucket's owners may not let QA-Board delete there
    return {"where": export.path, "bucket_url": export.path, "bucket_deletes": bool(bucket is not None and bucket.deletes)}

  @staticmethod
  def links(export):
    from .. import buckets
    bucket = bucket_of(export)
    options = bucket.options if bucket is not None else {}
    return {"console_url": console_url(options, buckets.key_of(export.path)), "sync_command": sync_command(options, export.path)}

  @staticmethod
  def email(export, serialized):
    from ..notifications.batch_email import plural
    from .archive import human_size
    return "is in the project's bucket", f"{plural(export.files or 0, 'file')}, {human_size(export.bytes)}, in {export.path}"

  @staticmethod
  def discard(export):
    """What it wrote, if QA-Board may delete there"""
    from .. import buckets
    bucket = bucket_of(export)
    if bucket is not None and bucket.deletes:
      buckets.delete_prefix(bucket, buckets.key_of(export.path))

  @classmethod
  def delete(cls, export) -> Optional[str]:
    """Deletes its folder in the bucket. Raises BucketError when the bucket refuses"""
    from .. import buckets
    bucket = bucket_of(export)
    if bucket is None:
      return f"{export.path} is in a bucket the project doesn't connect anymore: its files stay there."
    if not bucket.deletes:
      return f"QA-Board doesn't delete files in {bucket.url} (its owners' choice): the files of {export.path} stay there."
    buckets.delete_prefix(bucket, buckets.key_of(export.path))
    return None
