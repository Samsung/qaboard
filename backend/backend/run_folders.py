"""
Whose files are in a run's folder: deleting a run must never delete other runs' files.

Runs normally have a folder of their own, but clients choose it: `qa run --output`, `start_run(output_dir=...)`, runs
of `qa optimize` that stand for a whole iteration, a batch that was renamed then run again under its old name... Then a
run's folder can be another run's too, or hold a whole project's runs, milestones included. Before it deletes a folder,
the server asks `other_runs_in`.

Not found: runs whose folder isn't saved (outputs.output_dir_override is null: saved before 2020), and runs saved under
another path to the same folder (symlinks) than the one asked about or its real path.
"""
import os
from pathlib import Path
from typing import Collection, List, NamedTuple

from . import locations
from .public_ids import ref_of
from .storage import UnsafePathError


# to say which runs are there: we only need to know that there is one
MAX_LISTED = 20


class RunFolder(NamedTuple):
  id: int
  # null for runs from before public ids
  public_id: str | None
  folder: str


class SharedFolderError(UnsafePathError):
  """A run's files can't be deleted: other runs' files are in its folder"""
  def __init__(self, folder, others: List[RunFolder]):
    self.folder, self.others = folder, others
    super().__init__(f"{folder} also has the files of {describe(others)}: its files are kept")


def describe(others: List[RunFolder]) -> str:
  count = f"at least {len(others)}" if len(others) >= MAX_LISTED else str(len(others))
  return f"{count} other run{'s' if len(others) > 1 else ''} (e.g. run {ref_of(others[0])})"


def _saved_as(folder) -> List[str]:
  """How runs in the folder may have saved it: as a path, or as the URL of a storage location (backend/locations.py)"""
  forms = []
  for path in dict.fromkeys([os.path.normpath(folder), os.path.realpath(folder)]):
    forms += [path, locations.location_of(path)]
    # the folder holds whole locations
    forms += [known.url for known in locations.locations() if known.url and Path(known.path).is_relative_to(path)]
  return list(dict.fromkeys(form.rstrip('/') for form in forms))


def other_runs_in(folder, but: Collection[int] = ()) -> List[RunFolder]:
  """
  The runs that weren't deleted whose folder is this one, or is inside: at most MAX_LISTED.
  `but`: the ids of the runs being deleted. Uses the index idx_outputs_live_folder.
  """
  from sqlalchemy import or_
  from .database import db_session
  from .models import Output
  column = Output.output_dir_override
  query = db_session.query(Output.id, Output.public_id, column).filter(
    Output.deleted.isnot(True),
    or_(*(match for form in _saved_as(folder) for match in (column == form, column.startswith(f"{form}/", autoescape=True)))),
  )
  # not `NOT IN (...)`: a batch can have 100k runs
  but = set(but)
  rows = query.limit(MAX_LISTED + len(but))
  return [RunFolder(id, public_id, folder) for id, public_id, folder in rows if id not in but and folder][:MAX_LISTED]
