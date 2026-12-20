"""
Archives: zips the server prepares, for big exports (api/export_zip.py: a zip downloaded at once must end within the
request's deadline). The `export` job writes the zip (api/export_zip.py ArchiveWriter, like a zip that's sent, without
the deadline) in <export_jobs.archives_root()>/<16 hex>/<filename>: that's Export.path. The folder is the export's
own: each attempt writes a .part file of its own there, renamed once complete. Downloaded by who asked (and admins)
from GET /api/v1/exports/<id>/download until `expires_at`, `storage.export_link_days` after it's ready.
"""
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Optional

from . import Destination


def human_size(size) -> str:
  from ..buckets import human_size
  return human_size(int(size or 0))


@dataclass
class Archive(Destination):
  """`filename`: the zip's name, api/export_zip.zip_name"""
  filename: str
  project_id: Optional[str] = None
  kind: ClassVar[str] = 'archive'
  offer: ClassVar[str] = 'zip'
  made_by: ClassVar[str] = 'server'
  expires: ClassVar[bool] = True
  downloaded: ClassVar[bool] = True
  label: ClassVar[str] = 'A zip to download'

  @classmethod
  def of_request(cls, req, body):
    from ..api.export_zip import zip_name
    return cls(zip_name(req), req.project_id)

  def refusal(self):
    from qaboard.conventions import Reason
    from ..export_jobs import archives_root
    if archives_root() is None:
      return ("This QA-Board server keeps no zips to download later: ask its admins to set its exports folder (storage.exports_root). "
              "Meanwhile, export fewer files, to download them at once.", Reason.NO_ARCHIVES)
    return None

  def describe(self, plan) -> dict:
    return {"filename": self.filename}

  def size(self, plan):
    """Like a zip downloaded at once: the server makes zips up to download_max()"""
    from ..api.export_zip import Zip
    return Zip(self.filename, self.project_id).size(plan)

  def path(self, key):
    from ..export_jobs import archives_root
    root = archives_root()
    assert root is not None, "refusal() says it first"
    return str(root / key / self.filename)

  def row_data(self):
    return {"filename": self.filename}

  def write(self, export, req, plan, tick):
    import os
    from ..export_jobs import Written
    from ..storage import check_storage_path
    from ..zip_stream import ZipStream
    from ..api.export_zip import ArchiveWriter, zip_chunks
    from ..api.export_files import pump
    path = check_storage_path(Path(export.path))
    path.parent.mkdir(parents=True, exist_ok=True)
    # this attempt's: a worker that took the job over (the first went silent) writes its own
    partial = path.with_name(f".{os.urandom(4).hex()}.part")
    try:
      with open(partial, 'wb') as f:
        exported, problems = pump(zip_chunks(req, plan, ArchiveWriter(ZipStream()), 'archive', tick=tick), f.write, tick)
      os.replace(partial, path)
    except BaseException:
      partial.unlink(missing_ok=True)
      raise
    return Written(exported=exported, problems=problems, bytes=path.stat().st_size, files=len(exported))

  @staticmethod
  def what(export):
    return "a zip to download"

  @staticmethod
  def details(export):
    filename = (export.data or {}).get('filename')
    return {"filename": filename, "where": filename}

  @staticmethod
  def links(export):
    return {"download_url": f"/api/v1/exports/{export.public_id or export.id}/download"}

  @staticmethod
  def email(export, serialized):
    from ..notifications.batch_email import plural
    filename = (export.data or {}).get('filename') or 'a zip'
    return f"is ready to download: {filename}", f"{plural(export.files or 0, 'file')}, {human_size(export.bytes)}, in {filename}."

  @staticmethod
  def folder_of(export) -> Optional[Path]:
    """The archive's own folder, <archives>/<key>/, if it's where QA-Board keeps archives"""
    from ..export_jobs import archives_root
    root = archives_root()
    folder = Path(export.path).parent
    if root is None or folder.parent != root:
      return None
    return folder

  @staticmethod
  def discard(export):
    """Its folder: the zip, and what attempts left (.part)"""
    folder = Archive.folder_of(export)
    if folder is not None:
      shutil.rmtree(folder, ignore_errors=True)
    else:
      Path(export.path).unlink(missing_ok=True)
