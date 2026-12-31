"""
Describes the inputs that runs use: a path relative to a database (a folder).
"""
import datetime
from typing import Any

from pathlib import Path

from sqlalchemy import Index, Integer, String, JSON, Text, Computed, DateTime
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.orm.exc import NoResultFound
from sqlalchemy.exc import IntegrityError

from qaboard.conventions import DATABASE_INPUT_DIR, slugify_hash
from backend.database import Base
from backend.public_ids import public_id_column



def input_output_folder(path):
  """The folder of a run's outputs, relative to its configuration's folder: the input's path without extension"""
  if not Path(path).name: # ".": the database itself
      return Path(DATABASE_INPUT_DIR)
  input_dir = Path(path).with_suffix('')
  if len(input_dir.as_posix()) > 70:
      input_dir = Path(slugify_hash(input_dir.as_posix(), maxlength=70))
  return input_dir


class TestInput(Base):
  __tablename__ = 'test_inputs'
  id: Mapped[int] = mapped_column(Integer(), primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()

  # Relative to the root of the database folder
  path: Mapped[str] = mapped_column(String(), index=True, nullable=False)
  database: Mapped[str] = mapped_column(String(), index=True, nullable=False)
  # Who shares the input: '' every project, 'ns/<namespace>', 'repo/<root project>'. Decided by the server
  # (backend/inputs/scopes.py), never sent by clients.
  scope: Mapped[str] = mapped_column(Text(), nullable=False, default='', server_default='')
  __table_args__ = (
    Index('uq_test_inputs_scope_database_path', 'scope', 'database', 'path', unique=True),
    # For the code of earlier versions (ON CONFLICT (database, path)) while servers share inputs: dropped the first
    # time a scope is used (input_scopes.ensure_scoped_uniqueness)
    UniqueConstraint('database', 'path', name='_database_path'),
  )

  outputs = relationship("Output", back_populates="test_input",
                              # If we delete a recording, the corresponding outputs are kept,
                              # and their recording_id is set to NULL.
                              # To change this behaviour, uncomment
                              # cascade="all, delete, delete-orphan"
  )

  @property
  def output_folder(self):
    """returns test path without any extension"""
    return input_output_folder(self.path)


  @property
  def filename(self):
    """The path without .bin"""
    return self.path.split('/')[-1]

  data: Mapped[dict[str, Any]] = mapped_column(JSON(), nullable=False, default=dict, server_default='{}')
  # Stored, for the Inputs page's filters and facets (backend/inputs/catalog.py): data.metadata as jsonb (NULL unless
  # it's an object), and the full path users see (database/path). PostgreSQL computes them: never write them.
  # Same expressions as the migration d2f4a6c8e0b1.
  meta: Mapped[dict[str, Any] | None] = mapped_column(JSONB(), Computed("CASE WHEN json_typeof(data -> 'metadata') = 'object' THEN (data -> 'metadata')::jsonb END", persisted=True))
  full_path: Mapped[str | None] = mapped_column(Text(), Computed("CASE WHEN database IN ('', '.') THEN path ELSE rtrim(database, '/') || '/' || ltrim(path, '/') END", persisted=True))

  # When the server found the input's file missing, while its folder was reachable (backend/inputs/files.py): the Inputs
  # page hides these inputs. NULL: found, or never checked. Cleared when the file is found again or a run records it.
  file_missing_since: Mapped[datetime.datetime | None] = mapped_column(DateTime(), nullable=True)

  # Its dates, for the Inputs page's filters (backend/inputs/dates.py): when it was recorded, as the clock said there (no
  # time zone); when its file was created, at the latest (UTC), and last modified (UTC). NULL: unknown. Read by the input_dates job, at dates_checked_at:
  # set to NULL to have them read again (its metadata, which may say when it was recorded, changed).
  recorded_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(), nullable=True)
  file_created_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(), nullable=True)
  file_modified_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(), nullable=True)
  dates_checked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(), nullable=True)
  # Who owns its file (a folder input's: the folder), their account's name. '': the server can't tell. NULL: the
  # input_dates job hasn't looked yet, or the server doesn't know the account's name: tried again
  file_owner: Mapped[str | None] = mapped_column(Text(), nullable=True)
  # The size of the input's image as shown (EXIF orientation applied; a video's frames), when the server knows it:
  # recorded when it decodes the input for a thumbnail, or reads its header (backend/thumbnails.py image_size).
  # Annotations are in these pixels, whatever the size of the preview they were drawn on. Migration a6c8e0f2b4d6.
  image_width: Mapped[int | None] = mapped_column(Integer(), nullable=True)
  image_height: Mapped[int | None] = mapped_column(Integer(), nullable=True)

  @property
  def abs_path(self):
    return (self.database + "/" + self.path).replace("//", "/")

  def __init__(self, database, path, scope=''):
    self.path = str(path)
    self.database = str(database)
    self.scope = scope

  def __repr__(self):
    return f"<Input id='{self.id}' path='{self.path}'/>"


  @staticmethod
  def get_or_create(session, database, path, autocommit=False, scope=''):
    """`scope`: input_scopes.scope_of(project, database)"""
    if scope:
      from backend.inputs.scopes import ensure_scoped_uniqueness
      ensure_scoped_uniqueness(session)
    try:
      test_input = (session
                    .query(TestInput)
                    .filter_by(scope=scope, database=str(database), path=str(path))
                    .one()
      )
    except NoResultFound:
      test_input = TestInput(database=str(database), path=str(path), scope=scope)
      if autocommit:
        try:
          session.add(test_input)
          session.commit()
        except IntegrityError:
          session.rollback()
          test_input = (session
            .query(TestInput)
            .filter_by(scope=scope, database=str(database), path=str(path))
            .one()
          )

    if not test_input.data:
      test_input.data = {}
    return test_input


class UnreachableFolder(Base):
  """
  A folder of inputs the server doesn't see: not mounted in its container, or an empty mount point
  (backend/inputs/files.py). The Inputs page hides the inputs under it. Removed once the folder is back.
  """
  __tablename__ = 'unreachable_folders'
  folder: Mapped[str] = mapped_column(Text(), primary_key=True)
  since: Mapped[datetime.datetime] = mapped_column(DateTime(), nullable=False)
  checked_at: Mapped[datetime.datetime] = mapped_column(DateTime(), nullable=False)
