"""
Inputs and collections (docs/design/inputs-and-collections.md).

- input_projects: which projects used which input. The Inputs tab reads only this table; it is upserted when runs
  are created (api/outputs.py, backend/inputs/catalog.py:record_run).
- collections: named lists of inputs of a project, versioned. Versions never change once written. Collections are
  archived, never deleted. Subprojects see their ancestors' collections.

The API reads and writes them with SQL (backend/inputs/catalog.py). The migration b8d0f2a4c6e1 creates them: keep both
the same, since new databases get the tables from these models (Base.metadata.create_all).
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import Integer, String, Text, Boolean, DateTime, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.public_ids import public_id_column


class InputProject(Base):
  __tablename__ = 'input_projects'

  test_input_id: Mapped[int] = mapped_column(Integer, ForeignKey('test_inputs.id', ondelete='CASCADE'), primary_key=True)
  project_id: Mapped[str] = mapped_column(String(), ForeignKey('projects.id', ondelete='CASCADE'), primary_key=True)
  first_run_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  last_run_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # how many outputs were created on the input: not decremented when they are deleted
  runs: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
  # the Inputs page's live filter (input_catalog.refresh_hidden): every run of the project on the input was deleted when
  # it had this many runs. Hidden while `runs` is still that: a new run shows it at once. NULL: it has live runs.
  hidden_runs: Mapped[int | None] = mapped_column(Integer, nullable=True)

  __table_args__ = (
    # the Inputs page's order (input_catalog.ORDERS['last_run']): the page reads its rows only. With what the facets'
    # version counts (input_catalog.FACETS_VERSION_SQL), read from the index alone
    Index('ix_input_projects_project_id_last_run_at_id', 'project_id', last_run_at.desc(), test_input_id.desc(),
          postgresql_include=['runs', 'hidden_runs']),
  )


class Collection(Base):
  __tablename__ = 'collections'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py); null for rows from before, until the public_ids job
  public_id: Mapped[str | None] = public_id_column()
  project_id: Mapped[str] = mapped_column(String(), ForeignKey('projects.id', ondelete='CASCADE'), nullable=False)
  # "night/hard-cases": "/" nests groups
  name: Mapped[str] = mapped_column(String(), nullable=False)
  description: Mapped[str] = mapped_column(Text(), nullable=False, default='', server_default='')
  created_by: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # archived: hidden from lists by default, still resolved
  archived_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  latest_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default='1')
  # false: personal, seen only by its creator (created_by), like personal milestones. Names stay unique per project.
  shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text('true'))

  __table_args__ = (
    UniqueConstraint('project_id', 'name', name='uq_collections_project_id_name'),
  )


class CollectionVersion(Base):
  """Immutable once written: saving a collection writes a new version, with all its inputs"""
  __tablename__ = 'collection_versions'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  collection_id: Mapped[int] = mapped_column(Integer, ForeignKey('collections.id', ondelete='CASCADE'), nullable=False)
  version: Mapped[int] = mapped_column(Integer, nullable=False)
  created_by: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  notes: Mapped[str] = mapped_column(Text(), nullable=False, default='', server_default='')
  size: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')

  __table_args__ = (
    UniqueConstraint('collection_id', 'version', name='uq_collection_versions_collection_id_version'),
  )


class CollectionMember(Base):
  __tablename__ = 'collection_members'

  version_id: Mapped[int] = mapped_column(Integer, ForeignKey('collection_versions.id', ondelete='CASCADE'), primary_key=True)
  position: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
  # inputs of collections are never removed
  test_input_id: Mapped[int] = mapped_column(Integer, ForeignKey('test_inputs.id', ondelete='RESTRICT'), nullable=False)
  # reserved for annotations (rollout 2): always null now
  region: Mapped[dict[str, Any] | None] = mapped_column(JSONB(), nullable=True)

  __table_args__ = (
    # the collections that have an input, and deleting inputs (the foreign key's check)
    Index('ix_collection_members_test_input_id', 'test_input_id'),
  )


class CollectionFavorite(Base):
  __tablename__ = 'collection_favorites'

  user_id: Mapped[int] = mapped_column(Integer, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
  collection_id: Mapped[int] = mapped_column(Integer, ForeignKey('collections.id', ondelete='CASCADE'), primary_key=True, index=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)


class CollectionPin(Base):
  """A collection pinned for a group, or for everyone on the project (group_id null)"""
  __tablename__ = 'collection_pins'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  collection_id: Mapped[int] = mapped_column(Integer, ForeignKey('collections.id', ondelete='CASCADE'), nullable=False)
  group_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('groups.id', ondelete='CASCADE'), nullable=True)
  pinned_by: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)

  __table_args__ = (
    UniqueConstraint('collection_id', 'group_id', name='uq_collection_pins_collection_id_group_id'),
    # NULLs are distinct in unique constraints (until PostgreSQL 15's NULLS NOT DISTINCT): one pin for everyone
    Index('uq_collection_pins_everyone', 'collection_id', unique=True, postgresql_where=text('group_id IS NULL')),
  )


class InputEdge(Base):
  """
  Lineage: an input was made from another input, by a run (docs/design/export-to-collection.md, docs/data-plan.md).
  Written when exported files of runs are saved as a collection (api/export_files.py, backend/inputs/lineage.py).
  `producer` keeps what made it, so the edge still says something once the run or the source are deleted.
  The migration e7b3d9f1a5c2 creates it: keep both the same.
  """
  __tablename__ = 'input_edges'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  child_input_id: Mapped[int] = mapped_column(Integer, ForeignKey('test_inputs.id', ondelete='CASCADE'), nullable=False, index=True)
  # null: made from no input (or the source was deleted)
  parent_input_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('test_inputs.id', ondelete='SET NULL'), nullable=True, index=True)
  # null: not made by a run (or the run was deleted)
  output_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('outputs.id', ondelete='SET NULL'), nullable=True)
  # {output, batch, commit, project, configurations, file, region, side, export}
  producer: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict, server_default=text("'{}'::jsonb"))
  created_by: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)

  __table_args__ = (
    # the inputs a run made (and the foreign key's check when outputs are deleted)
    Index('ix_input_edges_output_id', 'output_id', postgresql_where=text('output_id IS NOT NULL')),
  )
