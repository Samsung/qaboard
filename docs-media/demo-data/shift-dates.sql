-- Moves the dates of the demo database by :demo_shift seconds, so that the demo's T0 (its "now") becomes the time of
-- the restore, or of a later start: the demo commits look as recent to a new user as they were at T0.
-- Only the dates up to :demo_before (the demo's T0 before the move; 'infinity' when restoring): dates in the future
-- stay there (e.g. when sign-ins expire), and nothing moves past now.
-- Only the rows of the projects in :demo_projects (a PostgreSQL array, e.g. {kitefin/slam,kitefin/detector}), or every
-- row when it's empty: when restoring, the database is the demo's; later, a server may have other projects too.
-- restore.sh runs it with psql in a transaction: right after db.sql when it restores the database, and alone when the
-- demo's dates are behind (restore.sh, "Dates follow the time").
--   psql --single-transaction -v demo_shift=<seconds> -v demo_before=<timestamp> -v demo_projects=<array> -f shift-dates.sql
-- - Every timestamp column of every table, whatever the backend's models have (commits, batches, runs, milestones...).
--   With :demo_projects, the rows of those projects: the projects themselves, rows with their project_id, and rows of
--   their commits (ci_commit_id), batches (batch_id) and runs (output_id). Other tables (users, sessions...) stay.
-- - The dates the web app shows from JSON columns, in the same format:
--   batches.data: commands.*.command_created_at_datetime (`qa batch`), submissions.*.created_at (from the web app);
--   ci_commits.data: artifacts_deleted.at, artifacts_recreation.at and .done_at; projects.data: latest_output_datetime.
-- - Not what has dates in its text: paths (e.g. qa-batch-logs/<date>-<id>/), logs, configurations, metrics.
-- CI checks that the quickstarts' commits moved (.github/scripts/demo_data_e2e.py).

-- pg_dump's db.sql empties the search path
SET LOCAL search_path TO public;
SET LOCAL TimeZone TO 'UTC';

-- An ISO 8601 date and time up to `before` moved by `shift`, written like it was (without a time zone: UTC, like the
-- backend's). Anything else is returned as it is.
CREATE FUNCTION pg_temp.qaboard_demo_shift_date(value text, shift interval, before timestamp) RETURNS text
LANGUAGE plpgsql STABLE AS $$
DECLARE
  parts text[] := regexp_match(value, '^\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d(:?\d\d)?)?$');
  moved timestamp;
BEGIN
  IF parts IS NULL THEN
    RETURN value;
  END IF;
  moved := CASE WHEN parts[2] IS NULL THEN value::timestamp ELSE value::timestamptz AT TIME ZONE 'UTC' END;
  IF moved > before THEN
    RETURN value;
  END IF;
  moved := moved + shift;
  RETURN to_char(moved, 'YYYY-MM-DD"T"HH24:MI:SS')
    || CASE WHEN parts[1] IS NULL THEN '' ELSE to_char(moved, '.US') END
    || CASE WHEN parts[2] IS NULL THEN '' WHEN parts[2] = 'Z' THEN 'Z' ELSE '+00:00' END;
EXCEPTION WHEN datetime_field_overflow OR invalid_datetime_format OR invalid_parameter_value THEN
  RETURN value;  -- e.g. 2026-13-45T00:00:00
END $$;

-- An object with the dates in its `keys` moved. Anything else is returned as it is.
CREATE FUNCTION pg_temp.qaboard_demo_shift_keys(item jsonb, keys text[], shift interval, before timestamp) RETURNS jsonb
LANGUAGE plpgsql STABLE AS $$
DECLARE
  key text;
BEGIN
  IF jsonb_typeof(item) IS DISTINCT FROM 'object' THEN
    RETURN item;
  END IF;
  FOREACH key IN ARRAY keys LOOP
    IF jsonb_typeof(item -> key) = 'string' THEN
      item := jsonb_set(item, ARRAY[key], to_jsonb(pg_temp.qaboard_demo_shift_date(item ->> key, shift, before)));
    END IF;
  END LOOP;
  RETURN item;
END $$;

-- {id: item}, with the dates in each item's `keys` moved. Anything else is returned as it is.
CREATE FUNCTION pg_temp.qaboard_demo_shift_items(items jsonb, keys text[], shift interval, before timestamp) RETURNS jsonb
LANGUAGE plpgsql STABLE AS $$
BEGIN
  IF jsonb_typeof(items) IS DISTINCT FROM 'object' OR items = '{}'::jsonb THEN
    RETURN items;
  END IF;
  RETURN (SELECT jsonb_object_agg(key, pg_temp.qaboard_demo_shift_keys(value, keys, shift, before)) FROM jsonb_each(items));
END $$;

-- data, with the object under `field` changed by `shift_keys` or `shift_items`. Without that object, data as it is.
CREATE FUNCTION pg_temp.qaboard_demo_shift_field(data jsonb, field text, keys text[], items boolean, shift interval, before timestamp) RETURNS jsonb
LANGUAGE plpgsql STABLE AS $$
BEGIN
  IF jsonb_typeof(data -> field) IS DISTINCT FROM 'object' THEN
    RETURN data;
  END IF;
  RETURN jsonb_set(data, ARRAY[field], CASE
    WHEN items THEN pg_temp.qaboard_demo_shift_items(data -> field, keys, shift, before)
    ELSE pg_temp.qaboard_demo_shift_keys(data -> field, keys, shift, before)
  END);
END $$;

-- The rows of `projects` in a table (NULL: every row), as a condition on its columns. NULL when it has none of theirs.
-- $3 is `projects`.
CREATE FUNCTION pg_temp.qaboard_demo_scope(tbl text, projects text[]) RETURNS text
LANGUAGE plpgsql STABLE AS $$
DECLARE
  commits CONSTANT text := 'SELECT c.id FROM public.ci_commits c WHERE c.project_id::text = ANY($3)';
  batches CONSTANT text := 'SELECT b.id FROM public.batches b WHERE b.ci_commit_id IN (' || commits || ')';
  runs CONSTANT text := 'SELECT o.id FROM public.outputs o WHERE o.batch_id IN (' || batches || ')';
BEGIN
  IF projects IS NULL THEN
    RETURN 'true';
  ELSIF tbl = 'projects' THEN
    RETURN 'id::text = ANY($3)';
  END IF;
  RETURN CASE
    WHEN EXISTS (SELECT FROM information_schema.columns WHERE table_schema = 'public' AND table_name = tbl AND column_name = 'project_id')
      THEN 'project_id::text = ANY($3)'
    WHEN EXISTS (SELECT FROM information_schema.columns WHERE table_schema = 'public' AND table_name = tbl AND column_name = 'ci_commit_id')
      THEN 'ci_commit_id IN (' || commits || ')'
    WHEN EXISTS (SELECT FROM information_schema.columns WHERE table_schema = 'public' AND table_name = tbl AND column_name = 'batch_id')
      THEN 'batch_id IN (' || batches || ')'
    WHEN EXISTS (SELECT FROM information_schema.columns WHERE table_schema = 'public' AND table_name = tbl AND column_name = 'output_id')
      THEN 'output_id IN (' || runs || ')'
  END;
END $$;

-- Every timestamp column, its values up to `before`, in the rows of `projects` (NULL: every row): one UPDATE per table
CREATE FUNCTION pg_temp.qaboard_demo_shift_columns(shift interval, before timestamp, projects text[]) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
  tbl record;
  scope text;
BEGIN
  FOR tbl IN
    SELECT c.table_name,
      string_agg(format('%1$I = CASE WHEN %1$I <= $2 THEN %1$I + $1 ELSE %1$I END', c.column_name), ', ' ORDER BY c.column_name) AS assignments,
      string_agg(format('%I <= $2', c.column_name), ' OR ' ORDER BY c.column_name) AS moved
    FROM information_schema.columns c
    JOIN information_schema.tables t ON t.table_schema = c.table_schema AND t.table_name = c.table_name
    WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE' AND c.is_generated = 'NEVER'
      AND c.data_type IN ('timestamp without time zone', 'timestamp with time zone')
    GROUP BY c.table_name
    ORDER BY c.table_name
  LOOP
    scope := pg_temp.qaboard_demo_scope(tbl.table_name, projects);
    CONTINUE WHEN scope IS NULL;
    EXECUTE format('UPDATE public.%I SET %s WHERE (%s) AND (%s)', tbl.table_name, tbl.assignments, tbl.moved, scope)
      USING shift, before, projects;
  END LOOP;
END $$;

-- The seconds-only interval doesn't depend on time zones (days would, around DST changes)
SELECT pg_temp.qaboard_demo_shift_columns(make_interval(secs => :demo_shift), :'demo_before'::timestamp,
  nullif(:'demo_projects', '')::text[]);

UPDATE batches SET data = pg_temp.qaboard_demo_shift_field(
    pg_temp.qaboard_demo_shift_field(data::jsonb, 'commands', '{command_created_at_datetime}', true, make_interval(secs => :demo_shift), :'demo_before'::timestamp),
    'submissions', '{created_at}', true, make_interval(secs => :demo_shift), :'demo_before'::timestamp)
  WHERE (jsonb_typeof(data::jsonb -> 'commands') = 'object' OR jsonb_typeof(data::jsonb -> 'submissions') = 'object')
    AND (nullif(:'demo_projects', '') IS NULL OR ci_commit_id IN (
      SELECT id FROM ci_commits WHERE project_id::text = ANY(nullif(:'demo_projects', '')::text[])));

UPDATE ci_commits SET data = pg_temp.qaboard_demo_shift_field(
    pg_temp.qaboard_demo_shift_field(data::jsonb, 'artifacts_deleted', '{at}', false, make_interval(secs => :demo_shift), :'demo_before'::timestamp),
    'artifacts_recreation', '{at,done_at}', false, make_interval(secs => :demo_shift), :'demo_before'::timestamp)
  WHERE (jsonb_typeof(data::jsonb -> 'artifacts_deleted') = 'object' OR jsonb_typeof(data::jsonb -> 'artifacts_recreation') = 'object')
    AND (nullif(:'demo_projects', '') IS NULL OR project_id::text = ANY(nullif(:'demo_projects', '')::text[]));

UPDATE projects SET data = pg_temp.qaboard_demo_shift_keys(data::jsonb, '{latest_output_datetime}', make_interval(secs => :demo_shift), :'demo_before'::timestamp)
  WHERE jsonb_typeof(data::jsonb -> 'latest_output_datetime') = 'string'
    AND (nullif(:'demo_projects', '') IS NULL OR id::text = ANY(nullif(:'demo_projects', '')::text[]));

DROP FUNCTION pg_temp.qaboard_demo_shift_columns(interval, timestamp, text[]), pg_temp.qaboard_demo_scope(text, text[]),
  pg_temp.qaboard_demo_shift_field(jsonb, text, text[], boolean, interval, timestamp),
  pg_temp.qaboard_demo_shift_items(jsonb, text[], interval, timestamp), pg_temp.qaboard_demo_shift_keys(jsonb, text[], interval, timestamp),
  pg_temp.qaboard_demo_shift_date(text, interval, timestamp);
