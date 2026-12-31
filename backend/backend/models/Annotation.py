"""
Annotations of inputs, in sets (docs/rfcs/input-annotations.md, docs/design/annotations.md): regions, with labels, a description and a color.

- annotation_sets: named like paths ("noise/flat-areas", "review/flare"). They're shared like the inputs they're about: seen
  from every project (`project_id` null), by who can open the input. Else restricted to a project (it and its subprojects
  see them), or personal (`shared` false: their creator's only). `visibility` says which: `everyone`, `project`, `personal`.
  Names are unique whoever sees the set, so that who sees it can change, and a name in a batch file is one set.
  Their creator edits them, and everyone who sees them when `editors` is `everyone`.
- annotation_set_names: the names a set has and had: one it had still leads to it, and nobody else takes it.
- annotations: one is about one input, in one set, and a region of it. Deleting one hides it (deleted_at), never removes it.
  `version` grows by one per change: edits send the version they saw, and are refused when someone changed it meanwhile.
- What an import made has an `external_id`, and `imported_version`: when it isn't the annotation's version anymore, someone changed or deleted
  it since, and the next imports leave it alone (inputs/annotation_imports.py).
- annotation_changes: the history, one row per change, written in the same transaction, never updated.

What's a property of the input (its metadata: iso, camera, date...) isn't here: it's in test_inputs.meta.
Sets and annotations have public ids (backend/public_ids.py); changes don't (never in a route).

The API reads and writes them with SQL (backend/inputs/annotation_catalog.py). The migrations a6c8e0f2b4d6, b8d0f2a4c6e8, d2f4b6c8e0a3 (as "facts"),
e4a6c8d0f2b5 f6b8d0e2a4c7 and a9c1e3f5b7d8 create them: keep both the same, since new databases get the tables from these models (Base.metadata.create_all).
Annotations of other apps, read-only, are backend/annotations.py's sources.
"""
import datetime
from typing import Any

from backend import clock

from sqlalchemy import Integer, BigInteger, String, Text, Boolean, DateTime, ForeignKey, Index, CheckConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.public_ids import public_id_column


# visibility follows shared and project_id: personal sets aren't shared, the others are, `everyone`'s have no project
ANNOTATION_SET_VISIBILITY_CHECK = """
  visibility IN ('project', 'everyone', 'personal') AND (visibility = 'personal') = (NOT shared)
  AND (visibility = 'everyone') = (shared AND project_id IS NULL)
"""


class AnnotationSet(Base):
  __tablename__ = 'annotation_sets'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  # what URLs and answers use instead of `id` (backend/public_ids.py)
  public_id = public_id_column()
  # null: seen from every project. Else from this one and those under it
  project_id: Mapped[str | None] = mapped_column(String(), ForeignKey('projects.id', ondelete='CASCADE'), nullable=True)
  # whose name it is, like an input's scope (inputs/scopes.py): '' for the whole server, or 'ns/<namespace>' when namespaces don't share theirs
  scope: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')
  # normalized like collections' names
  name: Mapped[str] = mapped_column(String(), nullable=False)
  # who sees it: everyone | project | personal (ANNOTATION_SET_VISIBILITY_CHECK)
  visibility: Mapped[str] = mapped_column(String(), nullable=False, default='personal', server_default='personal')
  # false: personal, seen and written by its creator only
  shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text('false'))
  # who writes annotations in it: creator | everyone (who sees it). The set itself is its creator's
  editors: Mapped[str] = mapped_column(String(), nullable=False, default='creator', server_default='creator')
  description: Mapped[str] = mapped_column(Text(), nullable=False, default='', server_default='')
  # its boxes', when they don't have their own: "#e5484d" or a CSS name. null: an automatic one
  color: Mapped[str | None] = mapped_column(String(), nullable=True)
  created_by: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # hidden from lists and pickers; its annotations stay readable
  archived_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

  __table_args__ = (
    Index('uq_annotation_sets_scope_name', 'scope', 'name', unique=True),
    CheckConstraint(ANNOTATION_SET_VISIBILITY_CHECK, name='ck_annotation_sets_visibility'),
    CheckConstraint("editors IN ('creator', 'everyone') AND (shared OR editors = 'creator')", name='ck_annotation_sets_editors'),
  )


class AnnotationSetName(Base):
  """
  A name that leads to a set: the one it has, and those it had before it was renamed. Batches name sets: none of them breaks, nor reads the
  annotations of someone who took the name. Only who made the set gives a name it had to another one: then `until` says when
  """
  __tablename__ = 'annotation_set_names'

  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  set_id: Mapped[int] = mapped_column(Integer, ForeignKey('annotation_sets.id', ondelete='CASCADE'), nullable=False)
  # the set's
  scope: Mapped[str] = mapped_column(String(), nullable=False, default='', server_default='')
  name: Mapped[str] = mapped_column(String(), nullable=False)
  since: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # null: it still leads to the set
  until: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

  __table_args__ = (
    Index('uq_annotation_set_names_scope_name', 'scope', 'name', unique=True, postgresql_where=text('until IS NULL')),
    Index('ix_annotation_set_names_set_id', 'set_id'),
  )


class Annotation(Base):
  __tablename__ = 'annotations'

  id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
  public_id = public_id_column()
  set_id: Mapped[int] = mapped_column(Integer, ForeignKey('annotation_sets.id', ondelete='CASCADE'), nullable=False)
  input_id: Mapped[int] = mapped_column(Integer, ForeignKey('test_inputs.id', ondelete='CASCADE'), nullable=False)
  # null: about the whole input. Else {type: 'bbox', x, y, w, h, image_width, image_height}: integers in the input's pixels, as the
  # image is shown (EXIF orientation applied), and the input's size when it was drawn. Or {type: 'interval', start, end}, in seconds,
  # with a box too or not (inputs/annotations.py: clean_region)
  region: Mapped[dict[str, Any] | None] = mapped_column(JSONB(), nullable=True)
  # ["car", "occluded"], as they were given: their order doesn't mean anything. Empty for a region without labels
  labels: Mapped[list[str]] = mapped_column(ARRAY(Text()), nullable=False, default=list, server_default='{}')
  description: Mapped[str] = mapped_column(Text(), nullable=False, default='', server_default='')
  # "#e5484d" or a CSS name. null: its set's
  color: Mapped[str | None] = mapped_column(String(), nullable=True)
  # what tools and scripts say: {occluded: true, score: 0.9}
  attributes: Mapped[dict[str, Any] | None] = mapped_column(JSONB(), nullable=True)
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
  # what the file or the tool it was imported from calls it, unique for its set and input. null: people or scripts added it one by one
  external_id: Mapped[str | None] = mapped_column(String(), nullable=True)
  # the version the last import left it at
  imported_version: Mapped[int | None] = mapped_column(Integer, nullable=True)

  __table_args__ = (
    # an input's annotations (the viewer, the Inputs page's filters and counts: EXISTS per input)
    Index('ix_annotations_live_input_id', 'input_id', postgresql_where=text('deleted_at IS NULL')),
    # a set's annotations, by input: counts, and its labels (autocomplete)
    Index('ix_annotations_set_id_input_id', 'set_id', 'input_id'),
    Index('uq_annotations_external_id', 'set_id', 'input_id', 'external_id', unique=True, postgresql_where=text('external_id IS NOT NULL')),
    # deleting runs (the foreign key's check): few annotations have one
    Index('ix_annotations_output_id', 'output_id', postgresql_where=text('output_id IS NOT NULL')),
  )


class AnnotationChange(Base):
  """The history of an annotation: one row per change, never updated"""
  __tablename__ = 'annotation_changes'

  id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
  annotation_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('annotations.id', ondelete='CASCADE'), nullable=False)
  # the annotation's version after the change
  version: Mapped[int] = mapped_column(Integer, nullable=False)
  # create | update | delete | restore
  action: Mapped[str] = mapped_column(String(), nullable=False)
  changed_by: Mapped[int | None] = mapped_column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  changed_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=clock.utcnow)
  # null for create: {region, labels, description, color, attributes, method}
  before: Mapped[dict[str, Any] | None] = mapped_column(JSONB(), nullable=True)
  after: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False)

  __table_args__ = (
    Index('ix_annotation_changes_annotation_id_version', 'annotation_id', 'version'),
  )
