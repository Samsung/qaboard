"""
Facts about inputs, in sets (docs/rfcs/input-facts.md, docs/design/annotations.md). Step 1: boxes, labels and notes.

- fact_sets: named like paths ("review/flare", "labels/pedestrians"), of a project (its subprojects see them, like
  collections). Permissions are collections': personal (`shared` false, the default) sets are their creator's; shared
  ones are seen by who reads the project and written by its developers (collections.write). `kind` is the set's place
  in views (step 2 adds `base`, the project's runs' metadata): `personal` while not shared, `project` once shared.
- facts: one fact says something about one input, in one set, optionally about a region of it. A box is a fact with
  a region: `key` its main label ('' for a box without labels), `value` {labels: [the others], note} (null without
  either). Deleting one hides it (deleted_at), never removes it. `version` grows by one per change: edits send the
  version they saw, and are refused when someone changed it meanwhile.
- fact_changes: the history, one row per change, written in the same transaction, never updated.

Sets and facts have public ids (backend/public_ids.py); changes don't (never in a route).

The API reads and writes them with SQL (backend/inputs/fact_catalog.py). The migration a6c8e0f2b4d6 creates them: keep both
the same, since new databases get the tables from these models (Base.metadata.create_all).
Annotations of other apps, read-only, are backend/annotations.py's sources.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import Integer, BigInteger, String, Text, Boolean, DateTime, ForeignKey, Index, UniqueConstraint, CheckConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.public_ids import public_id_column


# kind follows shared: personal sets aren't shared, project (and step 2's base) sets are
FACT_SET_KIND_CHECK = "kind IN ('base', 'project', 'personal') AND (kind = 'personal') = (NOT shared)"


class FactSet(Base):
  __tablename__ = 'fact_sets'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py)
  public_id = public_id_column()
  project_id: Mapped[str] = mapped_column(String(), ForeignKey('projects.id', ondelete='CASCADE'), nullable=False)
  # normalized like collections' names
  name: Mapped[str] = mapped_column(String(), nullable=False)
  # personal | project (| base, step 2): see FACT_SET_KIND_CHECK
  kind: Mapped[str] = mapped_column(String(), nullable=False, default='personal', server_default='personal')
  # false: personal, seen and written by its creator only
  shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text('false'))
  description: Mapped[str] = mapped_column(Text(), nullable=False, default='', server_default='')
  created_by: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # hidden from lists and pickers; its facts stay readable
  archived_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

  __table_args__ = (
    UniqueConstraint('project_id', 'name', name='uq_fact_sets_project_id_name'),
    CheckConstraint(FACT_SET_KIND_CHECK, name='ck_fact_sets_kind'),
  )


class Fact(Base):
  __tablename__ = 'facts'

  id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
  public_id = public_id_column()
  set_id: Mapped[int] = mapped_column(Integer, ForeignKey('fact_sets.id', ondelete='CASCADE'), nullable=False)
  input_id: Mapped[int] = mapped_column(Integer, ForeignKey('test_inputs.id', ondelete='CASCADE'), nullable=False)
  # null: about the whole input. Else {type: 'bbox', x, y, w, h, image_width, image_height}: integers in the input's pixels, as the
  # image is shown (EXIF orientation applied), and the input's size when it was drawn
  region: Mapped[dict[str, Any] | None] = mapped_column(JSONB(), nullable=True)
  # a label ("flare"); '' for a box without labels. Metadata keys in step 2
  key: Mapped[str] = mapped_column(Text(), nullable=False, default='', server_default='')
  # {labels: [...], note: "...", attributes: {...}} (the labels after the first; what tools say), null without any
  value: Mapped[dict[str, Any] | None] = mapped_column(JSONB(), nullable=True)
  # manual | script | import | model:<name>
  method: Mapped[str] = mapped_column(String(), nullable=False, default='manual', server_default='manual')
  # the run that wrote it, for scripts and models
  output_id: Mapped[int | None] = mapped_column(Integer, ForeignKey('outputs.id', ondelete='SET NULL'), nullable=True)
  created_by: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  updated_by: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # deleted: hidden, kept with its history
  deleted_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  # +1 per change
  version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default='1')

  __table_args__ = (
    # an input's facts (the viewer, the Inputs page's filters and counts: EXISTS per input)
    Index('ix_facts_live_input_id', 'input_id', postgresql_where=text('deleted_at IS NULL')),
    # a set's facts, by input (counts), and its labels (autocomplete)
    Index('ix_facts_set_id_input_id', 'set_id', 'input_id'),
    Index('ix_facts_set_id_key', 'set_id', 'key'),
    # deleting runs (the foreign key's check): few facts have one
    Index('ix_facts_output_id', 'output_id', postgresql_where=text('output_id IS NOT NULL')),
  )


class FactChange(Base):
  """The history of a fact: one row per change, never updated"""
  __tablename__ = 'fact_changes'

  id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
  fact_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('facts.id', ondelete='CASCADE'), nullable=False)
  # the fact's version after the change
  version: Mapped[int] = mapped_column(Integer, nullable=False)
  # create | update | delete | restore
  action: Mapped[str] = mapped_column(String(), nullable=False)
  changed_by: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  changed_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # null for create: {region, key, value, method}
  before: Mapped[dict[str, Any] | None] = mapped_column(JSONB(), nullable=True)
  after: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False)

  __table_args__ = (
    Index('ix_fact_changes_fact_id_version', 'fact_id', 'version'),
  )
