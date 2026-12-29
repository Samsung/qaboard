"""
The inputs' data.metadata as rows, for the Inputs page's metadata facets: backend/inputs/metadata_sync.py says what they keep
and how triggers on test_inputs keep them in sync. The migration c4e6a8b0d2f4 creates them on existing databases (and
fills them): keep both the same, since new databases get the tables from these models (Base.metadata.create_all).
"""
import decimal

from sqlalchemy import Integer, SmallInteger, Text, Numeric, ForeignKey, PrimaryKeyConstraint, UniqueConstraint, DDL, event
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.inputs.metadata_sync import sync_sql


class MetadataKey(Base):
  __tablename__ = 'metadata_keys'
  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  key: Mapped[str] = mapped_column(Text, nullable=False)
  __table_args__ = (UniqueConstraint('key', name='uq_metadata_keys_key'),)


class MetadataValue(Base):
  __tablename__ = 'metadata_values'
  id: Mapped[int] = mapped_column(Integer, primary_key=True)
  key_id: Mapped[int] = mapped_column(Integer, nullable=False)
  # data.metadata ->> key
  value: Mapped[str] = mapped_column(Text, nullable=False)
  # the value as a number, when it reads as one (metadata_sync.NUMERIC_TEXT)
  number: Mapped[decimal.Decimal | None] = mapped_column(Numeric, nullable=True)
  __table_args__ = (UniqueConstraint('key_id', 'value', name='uq_metadata_values_key_id_value'),)


class InputMetadata(Base):
  __tablename__ = 'input_metadata'
  test_input_id: Mapped[int] = mapped_column(Integer, ForeignKey('test_inputs.id', ondelete='CASCADE'), nullable=False)
  key_id: Mapped[int] = mapped_column(Integer, nullable=False)
  value_id: Mapped[int] = mapped_column(Integer, nullable=False)
  # the value's JSON type: metadata_sync.METADATA_TYPES
  type: Mapped[int] = mapped_column(SmallInteger, nullable=False)
  # the facets read an input's rows from the index alone
  __table_args__ = (PrimaryKeyConstraint('test_input_id', 'key_id', name='pk_input_metadata', postgresql_include=['value_id', 'type']),)


# the triggers, once the tables exist (create_all creates test_inputs and the dictionaries first: input_metadata
# references test_inputs, and the functions only name the others)
event.listen(InputMetadata.__table__, 'after_create', DDL(sync_sql()))
