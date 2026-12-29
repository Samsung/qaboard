"""
input_metadata: the inputs' data.metadata as rows, kept in sync with test_inputs by triggers, for the Inputs page's
metadata facets (backend/inputs/catalog.py metadata_values_sql, backend/inputs/metadata_store.py). Grouping these rows by
integer ids costs ~1/5 of expanding and grouping every input's JSON (docs/design/inputs-and-collections.md, "Cost").

- metadata_keys (id, key): every key some input has.
- metadata_values (id, key_id, value, number): every value of a key, as text (`data.metadata ->> key`), and as a number
  when the text reads as one (NUMERIC_TEXT): "800" and 800 are one value, like the filters compare them. Rows are never
  changed or deleted: values no input has anymore stay (a few bytes each).
- input_metadata (test_input_id, key_id, value_id, type): an input's value of a key and its JSON type (METADATA_TYPES).
  Not kept: JSON nulls, and values longer than MAX_VALUE_LENGTH characters or keys longer than MAX_KEY_BYTES bytes, that
  the facets never listed (filters still compare test_inputs.meta, so they still filter on them).

Triggers on test_inputs (one per statement: a run's update, POST /inputs' thousands, a backfill) rewrite the rows of the
inputs whose metadata (test_inputs.meta) changed, whoever writes it: runs (api/outputs.py), input_catalog.add_inputs,
SQL. New keys and values are inserted in order, so that concurrent writers wait for each other rather than deadlock.

The same SQL creates them in new databases (models/InputMetadata.py, when the app creates the table) and in the
migrations c4e6a8b0d2f4 and b7d9f1a3c5e8 (copies: migrations never change). Metadata per project ("sets", docs/data-plan.md) would add
a column to input_metadata; the dictionaries stay shared.
"""

# NUMERIC_TEXT: text read as a number, the same in `qa batch`. The stored metadata doesn't change.
from qaboard.conventions import NUMERIC_TEXT


def numeric_sql(json_value: str, text_value: str) -> str:
  """The value as a numeric when it's a JSON number or text that reads as one, else NULL"""
  # only those are cast: CASE evaluates the cast after the test
  return (f"(CASE WHEN jsonb_typeof({json_value}) = 'number' "
          f"OR (jsonb_typeof({json_value}) = 'string' AND {text_value} ~ '{NUMERIC_TEXT}') THEN {text_value}::numeric END)")


# input_metadata.type: the JSON type of an input's value
METADATA_TYPES = {'number': 1, 'string': 2, 'boolean': 3, 'object': 4, 'array': 5}

# values longer than this are never listed by the facets (input_catalog.MAX_METADATA_VALUE_LENGTH): not kept
MAX_VALUE_LENGTH = 200
# keys longer than this (in bytes) aren't kept: their dictionary's index couldn't hold them (~2.7 kB)
MAX_KEY_BYTES = 1000


def sync_sql(schema: str = '') -> str:
  """
  The functions and triggers that keep input_metadata in sync (CREATE OR REPLACE: run it again to update them).
  `schema`: of the functions, e.g. 'pg_temp.' for tests' temporary tables.
  """
  value = "(e.value #>> '{}')"
  kept = f"jsonb_typeof(e.value) <> 'null' AND length({value}) <= {MAX_VALUE_LENGTH} AND octet_length(e.key) <= {MAX_KEY_BYTES}"
  types = " ".join(f"WHEN '{name}' THEN {code}" for name, code in METADATA_TYPES.items())
  return f"""
CREATE OR REPLACE FUNCTION {schema}input_metadata_add(ids integer[]) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO metadata_keys (key)
  SELECT DISTINCT e.key FROM test_inputs t CROSS JOIN LATERAL jsonb_each(t.meta) e
  WHERE t.id = ANY(ids) AND {kept}
  ORDER BY 1
  ON CONFLICT (key) DO NOTHING;

  INSERT INTO metadata_values (key_id, value, number)
  SELECT k.id, x.value, CASE WHEN x.value ~ '{NUMERIC_TEXT}' THEN x.value::numeric END
  FROM (
    SELECT DISTINCT e.key, {value} AS value FROM test_inputs t CROSS JOIN LATERAL jsonb_each(t.meta) e
    WHERE t.id = ANY(ids) AND {kept}
  ) x JOIN metadata_keys k ON k.key = x.key
  ORDER BY 1, 2
  ON CONFLICT (key_id, value) DO NOTHING;

  INSERT INTO input_metadata (test_input_id, key_id, value_id, type)
  SELECT t.id, k.id, v.id, CASE jsonb_typeof(e.value) {types} END
  FROM test_inputs t CROSS JOIN LATERAL jsonb_each(t.meta) e
  JOIN metadata_keys k ON k.key = e.key
  JOIN metadata_values v ON v.key_id = k.id AND v.value = {value}
  WHERE t.id = ANY(ids) AND {kept}
  ON CONFLICT (test_input_id, key_id) DO NOTHING;
END $$;

CREATE OR REPLACE FUNCTION {schema}input_metadata_sync() RETURNS trigger LANGUAGE plpgsql AS $$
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
    PERFORM {schema}input_metadata_add(changed);
  END IF;
  RETURN NULL;
END $$;

DROP TRIGGER IF EXISTS test_inputs_metadata_inserted ON test_inputs;
CREATE TRIGGER test_inputs_metadata_inserted AFTER INSERT ON test_inputs
  REFERENCING NEW TABLE AS new_inputs FOR EACH STATEMENT EXECUTE FUNCTION {schema}input_metadata_sync();
DROP TRIGGER IF EXISTS test_inputs_metadata_updated ON test_inputs;
CREATE TRIGGER test_inputs_metadata_updated AFTER UPDATE ON test_inputs
  REFERENCING OLD TABLE AS old_inputs NEW TABLE AS new_inputs FOR EACH STATEMENT EXECUTE FUNCTION {schema}input_metadata_sync();
"""


# The rows of inputs that have none, in batches by id: the migration's backfill (the triggers keep them after)
BACKFILL_BATCH = 20_000
BACKFILL_SQL = """
  SELECT input_metadata_add(ARRAY(
    SELECT t.id FROM test_inputs t
    WHERE t.id > :after AND t.id <= :until AND t.meta IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM input_metadata im WHERE im.test_input_id = t.id)
    ORDER BY t.id
  ))
"""
