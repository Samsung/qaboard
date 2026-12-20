"""Batches with runs started from code (qaboard.start_run()) say so, in data.sdk, and their projects in
data.has_runs_from_code: those get the Runs page in the sidebar. The server marks them when it gets such runs
(backend/runs_list.py mark_runs_from_code). Here, those that already have some: start_run() shipped in November 2026,
we only read the runs created since October (outputs.created_date is indexed), not the whole table.

Repairs first the databases where bdacefe1d00c_moving_to_jsonb was stamped instead of applied (see b8e1d5c3f9a2):
batches.data and ci_commits.data are still json there, the UPDATEs below failed, and so does the code that reads them
with jsonb operators (runs_list.py, api/tuning.py). We convert them to jsonb: it rewrites the tables, which are locked
meanwhile (batches and ci_commits are small next to outputs). d2f4a6b8c0e1 could not create ix_batches_submissions on
json either: we create it.
PostgreSQL refuses to change the type of a column that views use (some sites add views for their dashboards): we drop
them and create them again from their definitions, with their owners, grants and comments. A view that doesn't work
on jsonb (e.g. json_array_elements(data->'x')) stops the migration, which changes nothing: change the view first.

Revision ID: 204d9e088ffa
Revises: bc0e3a61e1fa
Create Date: 2026-11-17 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


# revision identifiers, used by Alembic.
revision = '204d9e088ffa'
down_revision = 'bc0e3a61e1fa'
branch_labels = None
depends_on = None


# The views that use a column, and the views that use those, with how deep they are: we create them again in that order
VIEWS_USING = """
WITH RECURSIVE uses(oid, depth) AS (
  SELECT rewrite.ev_class, 1
  FROM pg_depend dep
  JOIN pg_rewrite rewrite ON rewrite.oid = dep.objid
  JOIN pg_attribute att ON att.attrelid = dep.refobjid AND att.attnum = dep.refobjsubid
  WHERE dep.classid = 'pg_rewrite'::regclass AND dep.refclassid = 'pg_class'::regclass
    AND dep.refobjid = CAST(:table AS regclass) AND att.attname = :column AND rewrite.ev_class <> dep.refobjid
  UNION
  SELECT rewrite.ev_class, uses.depth + 1
  FROM uses
  JOIN pg_depend dep ON dep.refobjid = uses.oid AND dep.classid = 'pg_rewrite'::regclass AND dep.refclassid = 'pg_class'::regclass
  JOIN pg_rewrite rewrite ON rewrite.oid = dep.objid
  WHERE rewrite.ev_class <> uses.oid
)
SELECT uses.oid, max(uses.depth) AS depth, format('%I.%I', nsp.nspname, view.relname) AS name, view.relkind,
       view.relispopulated, pg_get_viewdef(uses.oid) AS definition, view.reloptions,
       format('%I', pg_get_userbyid(view.relowner)) AS owner, obj_description(uses.oid, 'pg_class') AS comment
FROM uses
JOIN pg_class view ON view.oid = uses.oid
JOIN pg_namespace nsp ON nsp.oid = view.relnamespace
GROUP BY uses.oid, nsp.nspname, view.relname, view.relkind, view.relispopulated, view.reloptions, view.relowner
"""


def save_view(bind, view):
  """The statements that create the view again as it is"""
  kind = 'MATERIALIZED VIEW' if view.relkind == 'm' else 'VIEW'
  extra = bind.execute(sa.text("""
    SELECT (SELECT count(*) FROM pg_trigger WHERE tgrelid = :oid) + (SELECT count(*) FROM pg_rewrite WHERE ev_class = :oid AND rulename <> '_RETURN')
  """), {"oid": view.oid}).scalar()
  if extra:
    raise RuntimeError(f"{view.name} has triggers or rules: we don't know how to create it again. Drop it, migrate, and create it again.")
  options = f" WITH ({', '.join(view.reloptions)})" if view.reloptions and kind == 'VIEW' else ''
  data = (' WITH DATA' if view.relispopulated else ' WITH NO DATA') if kind == 'MATERIALIZED VIEW' else ''
  statements = [f"CREATE {kind} {view.name}{options} AS {view.definition.rstrip().rstrip(';')}{data}"]
  if kind == 'MATERIALIZED VIEW':
    statements += [row[0] for row in bind.execute(sa.text("SELECT pg_get_indexdef(indexrelid) FROM pg_index WHERE indrelid = :oid"), {"oid": view.oid})]
  statements.append(f"ALTER {kind} {view.name} OWNER TO {view.owner}")
  grants = bind.execute(sa.text("""
    SELECT CASE WHEN acl.grantee = 0 THEN 'PUBLIC' ELSE format('%I', pg_get_userbyid(acl.grantee)) END, acl.privilege_type, acl.is_grantable
    FROM pg_class, aclexplode(pg_class.relacl) acl WHERE pg_class.oid = :oid AND acl.grantee <> pg_class.relowner
  """), {"oid": view.oid}).fetchall()
  statements += [f"GRANT {privilege} ON {view.name} TO {grantee}{' WITH GRANT OPTION' if grantable else ''}" for grantee, privilege, grantable in grants]
  quote = lambda text: bind.execute(sa.text("SELECT quote_literal(:text)"), {"text": text}).scalar()  # noqa: E731
  if view.comment is not None:
    statements.append(f"COMMENT ON {kind} {view.name} IS {quote(view.comment)}")
  columns = bind.execute(sa.text("""
    SELECT format('%I', attname), col_description(attrelid, attnum) FROM pg_attribute
    WHERE attrelid = :oid AND attnum > 0 AND col_description(attrelid, attnum) IS NOT NULL
  """), {"oid": view.oid}).fetchall()
  statements += [f"COMMENT ON COLUMN {view.name}.{column} IS {quote(comment)}" for column, comment in columns]
  return kind, statements


def upgrade():
  bind = op.get_bind()
  json_tables = [table for table in ('batches', 'ci_commits') if bind.execute(sa.text(
    "SELECT data_type FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = :table AND column_name = 'data'"
  ), {"table": table}).scalar() == 'json']
  if json_tables:
    # wait a little for the locks, not behind long queries (which would block every query queued behind us): if it
    # times out, run the migration again
    op.execute("SET LOCAL lock_timeout = '10s'")
    views = {}
    for table in json_tables:
      for view in bind.execute(sa.text(VIEWS_USING), {"table": table, "column": "data"}).fetchall():
        if view.oid not in views or views[view.oid].depth < view.depth:
          views[view.oid] = view
    views = sorted(views.values(), key=lambda view: view.depth)
    saved = [(view, *save_view(bind, view)) for view in views]
    for view, kind, _ in reversed(saved):
      print(f"dropping {view.name}, which uses the columns, to create it again after")
      op.execute(f"DROP {kind} {view.name}")
    for table in json_tables:
      print(f"{table}.data is json: converting it to jsonb")
      op.alter_column(table, 'data', existing_type=sa.JSON, type_=JSONB, postgresql_using="data::jsonb")
    for view, _, statements in saved:
      print(f"creating {view.name} again")
      try:
        for statement in statements:
          op.execute(sa.text(statement.replace(':', r'\:')))
      except Exception as e:
        raise RuntimeError(
          f"{view.name} can't be created again now that its tables' data columns are jsonb: nothing was changed. "
          f"Change the view so it works on jsonb (or drop it), then migrate again. Its definition:\n{view.definition}"
        ) from e
  op.execute("CREATE INDEX IF NOT EXISTS ix_batches_submissions ON batches (id) WHERE data ? 'submissions'")

  op.execute(sa.text("""
    UPDATE batches SET data = coalesce(data, '{}'::jsonb) || '{"sdk": true}'::jsonb
    WHERE id IN (
      SELECT DISTINCT batch_id FROM outputs
      WHERE created_date >= '2026-10-01' AND (data->>'sdk') IS NOT NULL
    )
    AND NOT (coalesce(data, '{}'::jsonb) ? 'sdk')
  """))
  op.execute(sa.text("""
    UPDATE projects SET data = coalesce(data, '{}'::jsonb) || '{"has_runs_from_code": true}'::jsonb
    WHERE id IN (
      SELECT DISTINCT ci_commits.project_id FROM batches JOIN ci_commits ON ci_commits.id = batches.ci_commit_id
      WHERE batches.data ? 'sdk' AND batches.latest_output_datetime >= '2026-10-01'
    )
    AND NOT (coalesce(data, '{}'::jsonb) ? 'has_runs_from_code')
  """))


def downgrade():
  # the marks are harmless: older versions ignore them
  pass
