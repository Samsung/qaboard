"""
Facts about inputs, in sets (docs/rfcs/input-facts.md, docs/design/annotations.md). Step 1: boxes, with labels, a description and a color.

- fact_sets: named like paths ("noise/flat-areas", "review/flare"). They're shared like the inputs they're about: seen
  from every project (`project_id` null), by who can open the input. Else restricted to a project (it and its subprojects
  see them), or personal (`shared` false: their creator's only). `kind` says which: `everyone`, `project`, `personal`
  (step 2 adds `base`, the project's runs' metadata). Their creator edits them, and everyone who sees them with `others_can_edit`.
- facts: one fact says something about one input, in one set, optionally about a region of it. A box is a fact with
  a region: `key` its main label ('' for a box without labels), `value` {labels: [the others], description, color} (null without
  either). Deleting one hides it (deleted_at), never removes it. `version` grows by one per change: edits send the
  version they saw, and are refused when someone changed it meanwhile.
- fact_changes: the history, one row per change, written in the same transaction, never updated.

Sets and facts have public ids (backend/public_ids.py); changes don't (never in a route).

The API reads and writes them with SQL (backend/inputs/fact_catalog.py). The migrations a6c8e0f2b4d6, b8d0f2a4c6e8 and d2f4b6c8e0a3 create them: keep both
the same, since new databases get the tables from these models (Base.metadata.create_all).
Annotations of other apps, read-only, are backend/annotations.py's sources.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import Integer, BigInteger, String, Text, Boolean, DateTime, ForeignKey, Index, CheckConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.public_ids import public_id_column


# kind follows shared and project_id: personal sets aren't shared, the others are, `everyone`'s have no project
FACT_SET_KIND_CHECK = """
  kind IN ('base', 'project', 'everyone', 'personal') AND (kind = 'personal') = (NOT shared)
  AND (kind = 'everyone') = (shared AND project_id IS NULL)
"""


class FactSet(Base):
  __tablename__ = 'fact_sets'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py)
  public_id = public_id_column()
  # null: seen from every project. Else from this one and those under it
  project_id: Mapped[str | None] = mapped_column(String(), ForeignKey('projects.id', ondelete='CASCADE'), nullable=True)
  # normalized like collections' names
  name: Mapped[str] = mapped_column(String(), nullable=False)
  # everyone | project | personal (| base, step 2): see FACT_SET_KIND_CHECK
  kind: Mapped[str] = mapped_column(String(), nullable=False, default='personal', server_default='personal')
  # false: personal, seen and written by its creator only
  shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text('false'))
  # whether everyone who sees it edits it and its facts, not only who created it
  others_can_edit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text('false'))
  description: Mapped[str] = mapped_column(Text(), nullable=False, default='', server_default='')
  # its boxes', when they don't have their own: "#e5484d" or a CSS name. null: an automatic one
  color: Mapped[str | None] = mapped_column(String(), nullable=True)
  created_by: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # hidden from lists and pickers; its facts stay readable
  archived_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

  __table_args__ = (
    # names are unique among the sets seen from everywhere, in a project, and for each person
    Index('uq_fact_sets_everyone_name', 'name', unique=True, postgresql_where=text('shared AND project_id IS NULL')),
    Index('uq_fact_sets_project_name', 'project_id', 'name', unique=True, postgresql_where=text('shared AND project_id IS NOT NULL')),
    Index('uq_fact_sets_personal_name', 'created_by', text("coalesce(project_id, '')"), 'name', unique=True, postgresql_where=text('NOT shared')),
    CheckConstraint(FACT_SET_KIND_CHECK, name='ck_fact_sets_kind'),
  )


class Fact(Base):
  __tablename__ = 'facts'

  id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
  public_id = public_id_column()
  set_id: Mapped[int] = mapped_column(Integer, ForeignKey('fact_sets.id', ondelete='CASCADE'), nullable=False)
  input_id: Mapped[int] = mapped_column(Integer, ForeignKey('test_inputs.id', ondelete='CASCADE'), nullable=False)
  # null: about the whole input. Else {type: 'bbox', x, y, w, h, image_width, image_height}: integers in the input's pixels, as the
  # image is shown (EXIF orientation applied), and the input's size when it was drawn. Or {type: 'interval', start, end}, in seconds,
  # with a box too or not (inputs/facts.py: clean_region)
  region: Mapped[dict[str, Any] | None] = mapped_column(JSONB(), nullable=True)
  # a label ("flare"); '' for a box without labels. Metadata keys in step 2
  key: Mapped[str] = mapped_column(Text(), nullable=False, default='', server_default='')
  # {labels: [...], description: "...", color: "#e5484d", attributes: {...}} (the labels after the first; what tools say), null without any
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
