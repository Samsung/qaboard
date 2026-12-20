"""Inputs: their metadata as rows (input_metadata, metadata_keys, metadata_values), kept in sync by triggers, for the
Inputs page's metadata facets: grouping integer ids instead of expanding every input's JSON (backend/metadata_sync.py).

The app creates the tables when it starts (Base.metadata.create_all, with the triggers), maybe before this ran: then
they're there, and only the inputs without rows are filled. The triggers are created before the backfill, so inputs
written meanwhile are kept in sync.

Revision ID: c4e6a8b0d2f4
Revises: b9d1f3a5c7e2
Create Date: 2026-12-02 18:00:00.000000
"""
import logging

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c4e6a8b0d2f4'
down_revision = 'b9d1f3a5c7e2'
branch_labels = None
depends_on = None

logger = logging.getLogger('alembic.runtime.migration')


def has_table(table):
  return sa.inspect(op.get_bind()).has_table(table)


# backend/metadata_sync.py sync_sql(), as of this migration
SYNC_SQL = r"""
CREATE OR REPLACE FUNCTION input_metadata_add(ids integer[]) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO metadata_keys (key)
  SELECT DISTINCT e.key FROM test_inputs t CROSS JOIN LATERAL jsonb_each(t.meta) e
  WHERE t.id = ANY(ids) AND jsonb_typeof(e.value) <> 'null' AND length((e.value #>> '{}')) <= 200 AND octet_length(e.key) <= 1000
  ORDER BY 1
  ON CONFLICT (key) DO NOTHING;

  INSERT INTO metadata_values (key_id, value, number)
  SELECT k.id, x.value, CASE WHEN x.value ~ '^\s*[-+]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][-+]?[0-9]{1,3})?\s*$' THEN x.value::numeric END
  FROM (
    SELECT DISTINCT e.key, (e.value #>> '{}') AS value FROM test_inputs t CROSS JOIN LATERAL jsonb_each(t.meta) e
    WHERE t.id = ANY(ids) AND jsonb_typeof(e.value) <> 'null' AND length((e.value #>> '{}')) <= 200 AND octet_length(e.key) <= 1000
  ) x JOIN metadata_keys k ON k.key = x.key
  ORDER BY 1, 2
  ON CONFLICT (key_id, value) DO NOTHING;

  INSERT INTO input_metadata (test_input_id, key_id, value_id, type)
  SELECT t.id, k.id, v.id, CASE jsonb_typeof(e.value) WHEN 'number' THEN 1 WHEN 'string' THEN 2 WHEN 'boolean' THEN 3 WHEN 'object' THEN 4 WHEN 'array' THEN 5 END
  FROM test_inputs t CROSS JOIN LATERAL jsonb_each(t.meta) e
  JOIN metadata_keys k ON k.key = e.key
  JOIN metadata_values v ON v.key_id = k.id AND v.value = (e.value #>> '{}')
  WHERE t.id = ANY(ids) AND jsonb_typeof(e.value) <> 'null' AND length((e.value #>> '{}')) <= 200 AND octet_length(e.key) <= 1000
  ON CONFLICT (test_input_id, key_id) DO NOTHING;
END $$;

CREATE OR REPLACE FUNCTION input_metadata_sync() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  changed integer[];
BEGIN
  IF TG_OP = 'INSERT' THEN
    changed := ARRAY(SELECT n.id FROM new_inputs n WHERE n.meta IS NOT NULL ORDER BY n.id);
  ELSE
    -- a set operation, not a join: transition tables have no statistics, and PostgreSQL 12 joined 20k rows with a
    -- nested loop (3 minutes to mark 20k files missing). NULLs compare equal, like IS NOT DISTINCT FROM.
    changed := ARRAY(SELECT x.id FROM (SELECT n.id, n.meta FROM new_inputs n EXCEPT SELECT o.id, o.meta FROM old_inputs o) x ORDER BY x.id);
    IF cardinality(changed) > 0 THEN
      DELETE FROM input_metadata WHERE test_input_id = ANY(changed);
    END IF;
  END IF;
  IF cardinality(changed) > 0 THEN
    PERFORM input_metadata_add(changed);
  END IF;
  RETURN NULL;
END $$;

DROP TRIGGER IF EXISTS test_inputs_metadata_inserted ON test_inputs;
CREATE TRIGGER test_inputs_metadata_inserted AFTER INSERT ON test_inputs
  REFERENCING NEW TABLE AS new_inputs FOR EACH STATEMENT EXECUTE FUNCTION input_metadata_sync();
DROP TRIGGER IF EXISTS test_inputs_metadata_updated ON test_inputs;
CREATE TRIGGER test_inputs_metadata_updated AFTER UPDATE ON test_inputs
  REFERENCING OLD TABLE AS old_inputs NEW TABLE AS new_inputs FOR EACH STATEMENT EXECUTE FUNCTION input_metadata_sync();
"""

BACKFILL_SQL = """
  SELECT input_metadata_add(ARRAY(
    SELECT t.id FROM test_inputs t
    WHERE t.id > :after AND t.id <= :until AND t.meta IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM input_metadata im WHERE im.test_input_id = t.id)
    ORDER BY t.id
  ))
"""


def upgrade():
  bind = op.get_bind()
  if not has_table('metadata_keys'):
    op.create_table(
      'metadata_keys',
      sa.Column('id', sa.Integer(), primary_key=True),
      sa.Column('key', sa.Text(), nullable=False),
      sa.UniqueConstraint('key', name='uq_metadata_keys_key'),
    )
  if not has_table('metadata_values'):
    op.create_table(
      'metadata_values',
      sa.Column('id', sa.Integer(), primary_key=True),
      sa.Column('key_id', sa.Integer(), nullable=False),
      sa.Column('value', sa.Text(), nullable=False),
      sa.Column('number', sa.Numeric(), nullable=True),
      sa.UniqueConstraint('key_id', 'value', name='uq_metadata_values_key_id_value'),
    )
  if not has_table('input_metadata'):
    op.create_table(
      'input_metadata',
      sa.Column('test_input_id', sa.Integer(), sa.ForeignKey('test_inputs.id', ondelete='CASCADE'), nullable=False),
      sa.Column('key_id', sa.Integer(), nullable=False),
      sa.Column('value_id', sa.Integer(), nullable=False),
      sa.Column('type', sa.SmallInteger(), nullable=False),
      sa.PrimaryKeyConstraint('test_input_id', 'key_id', name='pk_input_metadata', postgresql_include=['value_id', 'type']),
    )
  # the triggers take a lock on test_inputs: don't wait behind long transactions (the deploy stops, and is run again)
  bind.execute(sa.text("SET LOCAL lock_timeout = '10s'"))
  bind.exec_driver_sql(SYNC_SQL)
  bind.execute(sa.text("SET LOCAL lock_timeout = 0"))
  last = bind.execute(sa.text("SELECT coalesce(max(id), 0) FROM test_inputs")).scalar()
  batch = 20_000
  for after in range(0, last, batch):
    bind.execute(sa.text(BACKFILL_SQL), {"after": after, "until": after + batch})
    if after and after % (10 * batch) == 0:
      logger.info(f"input_metadata: inputs up to id {after} of {last}")
  bind.execute(sa.text("ANALYZE metadata_keys, metadata_values, input_metadata"))


def downgrade():
  op.execute("DROP TRIGGER IF EXISTS test_inputs_metadata_inserted ON test_inputs")
  op.execute("DROP TRIGGER IF EXISTS test_inputs_metadata_updated ON test_inputs")
  op.execute("DROP FUNCTION IF EXISTS input_metadata_sync()")
  op.execute("DROP FUNCTION IF EXISTS input_metadata_add(integer[])")
  op.execute("DROP TABLE IF EXISTS input_metadata")
  op.execute("DROP TABLE IF EXISTS metadata_values")
  op.execute("DROP TABLE IF EXISTS metadata_keys")
