"""
Inputs' embeddings, for the Inputs tab's smart search (backend/embeddings.py). The migration c5e7a9b1d3f6 creates the
table on existing databases: keep both the same, since new databases get the tables from these models
(Base.metadata.create_all). The API and the job read and write it with SQL.
"""
import datetime

from sqlalchemy import Integer, Text, LargeBinary, DateTime, ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


class InputEmbedding(Base):
  __tablename__ = 'input_embeddings'
  test_input_id: Mapped[int] = mapped_column(Integer, ForeignKey('test_inputs.id', ondelete='CASCADE'), primary_key=True)
  # what the embeddings service says it runs (GET /info's `model`): a new model is new rows, the old ones stay unused
  model: Mapped[str] = mapped_column(Text, primary_key=True)
  # the L2-normalized vector, float16, little-endian; null when there is none (`error` says why)
  embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
  # what was embedded: "file" (the server's thumbnail of the input's file) or "preview" (one a project's runs sent)
  source: Mapped[str | None] = mapped_column(Text, nullable=True)
  # the file's modification time (UTC) when it was embedded; null for previews. Changed files aren't embedded again
  # yet: this finds them when they are
  file_mtime: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
  error: Mapped[str | None] = mapped_column(Text, nullable=True)
  computed_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False)

  __table_args__ = (
    Index('ix_input_embeddings_model_computed_at', 'model', 'computed_at'),
  )
