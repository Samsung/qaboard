"""Inputs: metadata text with a Unicode space next to a number (U+2003 then 800) can be saved.

In most locales, PostgreSQL's \\s matches Unicode spaces, but its numeric doesn't read them: the triggers that keep
input_metadata in sync (c4e6a8b0d2f4) failed, and the run or the inputs weren't saved. The function they call now
only takes ASCII spaces around a number, like `qa batch` (qaboard/conventions.py NUMERIC_TEXT). No rows change: none
could be saved with such text.

Revision ID: b7d9f1a3c5e8
Revises: f3a5c7d9e1b4
Create Date: 2026-12-22 16:00:00.000000
"""
from alembic import op


# revision identifiers, used by Alembic.
revision = 'b7d9f1a3c5e8'
down_revision = 'f3a5c7d9e1b4'
branch_labels = None
depends_on = None

# input_metadata_add of backend/metadata_sync.py sync_sql(), as of this migration
ADD_SQL = r"""
CREATE OR REPLACE FUNCTION input_metadata_add(ids integer[]) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO metadata_keys (key)
  SELECT DISTINCT e.key FROM test_inputs t CROSS JOIN LATERAL jsonb_each(t.meta) e
  WHERE t.id = ANY(ids) AND jsonb_typeof(e.value) <> 'null' AND length((e.value #>> '{}')) <= 200 AND octet_length(e.key) <= 1000
  ORDER BY 1
  ON CONFLICT (key) DO NOTHING;

  INSERT INTO metadata_values (key_id, value, number)
  SELECT k.id, x.value, CASE WHEN x.value ~ '^[ \t\n\r\f\v]*[-+]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][-+]?[0-9]{1,3})?[ \t\n\r\f\v]*$' THEN x.value::numeric END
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
"""


def upgrade():
  # as it is: the function's text has colons, op.execute would read them as parameters
  op.get_bind().exec_driver_sql(ADD_SQL)


def downgrade():
  # older versions work with this function: going back would only bring the failure back
  pass
