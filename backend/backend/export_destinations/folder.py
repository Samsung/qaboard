"""
Exports into a folder of the shared storage: made in the request (api/export_files.py run_export, its destination
there is export_files.Folder), or found by a scan (backend/exports.py found). Export.path: the folder. Several
exports can go into the same folder: one row per folder.
"""
import contextlib
import io
from pathlib import Path
from typing import ClassVar

from . import Destination


class FolderExport(Destination):
  kind: ClassVar[str] = 'folder'
  offer: ClassVar[str] = 'folder'
  made_by: ClassVar[str] = 'request'
  reused: ClassVar[bool] = True
  label: ClassVar[str] = 'A folder'

  @staticmethod
  def what(export):
    return f"the folder {export.path}"

  @staticmethod
  def details(export):
    # done when the request answered
    return {"where": export.path}

  @staticmethod
  def discard(export):
    from ..storage import check_storage_path
    from ..fs_utils import rmtree, rm_empty_parents
    path = Path(export.path)
    check_storage_path(path)
    # (rmtree prints every file it deletes)
    with contextlib.redirect_stdout(io.StringIO()):
      rmtree(path)
      rm_empty_parents(path)

  @staticmethod
  def measure(export):
    from ..exports import measure_folder
    measure_folder(export)
