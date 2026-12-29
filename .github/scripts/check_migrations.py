#!/usr/bin/env python3
# /// script
# requires-python = ">=3.8"
# dependencies = []
# ///
"""
Fails if migrations that were already on BASE were changed, renamed or deleted, or if new ones would block a server in use.
Usage: check_migrations.py BASE   (compared from the merge base of BASE and HEAD)

1. Merged migrations never change
Databases record the migrations they ran by their revision id: a migration changed after it ran somewhere never runs
again there, its database silently differs from the others. Write a new migration instead.
For the rare edits that are safe (a comment, a migration that failed everywhere), say why in one of the commits,
with a line "Migration-Edit: <why>".

2. New migrations run online
They run while the previous version serves requests. The server gives up on a lock it doesn't get
(backend/backend/migration_locks.py), but once a statement has its lock, everyone waits until it's done: it mustn't
read or rewrite a big table meanwhile. `blocking` finds the usual ones in upgrade(), and says what to write instead.
It reads the source, it doesn't run it: SQL built from variables can get past it. When one is fine (e.g. the table is
always small), say why in the migration, with a comment "# online: <why>".
"""
import ast
import re
import subprocess
import sys

MIGRATIONS = "backend/backend/alembic/versions/"


def git(*args: str) -> str:
  return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


# Tables with a row per run, input, batch or commit: changing all their rows takes minutes
BIG_TABLES = ("outputs", "test_inputs", "batches", "batch_run_counts", "ci_commits", "input_metadata", "input_projects", "audit_events", "usage_events")

INDEX = "an index built without CONCURRENTLY blocks the table's writes: postgresql_concurrently=True, in an autocommit_block()"
TYPE = "changing a column's type rewrites the table: add a column, fill it in small transactions, then swap them (like d3f5b7c9e1a4)"
NOT_NULL = "SET NOT NULL reads the whole table under its lock: add a CHECK (... IS NOT NULL) NOT VALID, and VALIDATE it in another transaction first"
CONSTRAINT = "a constraint on an existing table is checked under its lock: add it NOT VALID, then VALIDATE CONSTRAINT in another transaction (unique: build the index CONCURRENTLY, then ADD CONSTRAINT ... USING INDEX)"
BACKFILL = "changing the rows of a big table in one transaction locks them until it ends: small transactions in an autocommit_block(), or a job"


def blocking(source: str) -> list:
  """What would block a server in use in a migration's upgrade(): [(line, why)]"""
  if re.search(r"#\s*online:\s*\S", source):
    return []
  tree = ast.parse(source)
  # upgrade(), with the module's constants and helpers: its SQL is often there
  code = [node for node in tree.body if not (isinstance(node, ast.FunctionDef) and node.name == "downgrade")]
  docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                if isinstance(node, (ast.Module, ast.FunctionDef)) and node.body
                and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
  nodes = [node for statement in code for node in ast.walk(statement) if id(node) not in docstrings]
  constants = {t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
               for t in n.targets if isinstance(t, ast.Name)}

  def value(node):
    return node.value if isinstance(node, ast.Constant) else constants.get(node.id) if isinstance(node, ast.Name) else None

  def argument(call, position, name):
    given = next((k.value for k in call.keywords if k.arg == name), call.args[position] if len(call.args) > position else None)
    return value(given) if given is not None else None

  calls = [(node, node.func.attr) for node in nodes if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)]
  sql = []
  pieces = {id(piece) for node in nodes if isinstance(node, ast.JoinedStr) for piece in node.values}
  for node in nodes:
    if isinstance(node, ast.JoinedStr):
      sql.append((node.lineno, "".join(str(value(p.value) or "?") if isinstance(p, ast.FormattedValue) else str(value(p)) for p in node.values)))
    elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in pieces:
      sql.append((node.lineno, node.value))
  # nobody uses the tables it creates yet
  new = {argument(call, 0, "table_name") for call, name in calls if name == "create_table"}
  for _, text in sql:
    new.update(re.findall(r'CREATE TABLE (?:IF NOT EXISTS )?"?(\w+)', text, re.I))
  # with a valid CHECK (... IS NOT NULL), SET NOT NULL doesn't read the table
  validates = any("VALIDATE CONSTRAINT" in text.upper() for _, text in sql)
  autocommit = any(name == "autocommit_block" for _, name in calls)

  found = []
  for call, name in calls:
    line = call.lineno
    keywords = {k.arg: value(k.value) for k in call.keywords}
    if name == "create_index" and argument(call, 1, "table_name") not in new and not keywords.get("postgresql_concurrently"):
      found.append((line, INDEX))
    elif name == "alter_column" and argument(call, 0, "table_name") not in new:
      if any(k.arg == "type_" for k in call.keywords):
        found.append((line, TYPE))
      if keywords.get("nullable") is False and not validates:
        found.append((line, NOT_NULL))
    elif name in ("create_foreign_key", "create_check_constraint", "create_unique_constraint", "create_primary_key"):
      if argument(call, 1, "table_name") not in new and not keywords.get("postgresql_not_valid"):
        found.append((line, CONSTRAINT))
  for line, text in sql:
    for statement in text.split(";"):
      if m := re.search(r'\bCREATE (?:UNIQUE )?INDEX\b(?P<how>.*?)\bON (?:ONLY )?"?(?P<table>[\w?]+)', statement, re.I | re.S):
        if m["table"] not in new and "CONCURRENTLY" not in m["how"].upper():
          found.append((line, INDEX))
      if m := re.search(r'\bALTER TABLE (?:IF EXISTS )?(?:ONLY )?"?(?P<table>[\w?]+)(?P<what>.*)', statement, re.I | re.S):
        if m["table"] in new:
          continue
        if re.search(r"\bALTER (COLUMN )?\S+ (SET DATA )?TYPE\b", m["what"], re.I):
          found.append((line, TYPE))
        if re.search(r"\bSET NOT NULL\b", m["what"], re.I) and not validates:
          found.append((line, NOT_NULL))
        if re.search(r"\bADD (CONSTRAINT|FOREIGN KEY|UNIQUE|CHECK|PRIMARY KEY)\b", m["what"], re.I) and not re.search(r"\bNOT VALID\b|\bUSING INDEX\b", m["what"], re.I):
          found.append((line, CONSTRAINT))
      if m := re.match(r'\s*(?:UPDATE|DELETE FROM) (?:ONLY )?"?(?P<table>\w+)', statement, re.I):
        if m["table"] in BIG_TABLES and not autocommit:
          found.append((line, BACKFILL))
  return sorted(set(found))


def check_unchanged(merge_base: str) -> bool:
  changed = git("diff", "--name-status", "--diff-filter=MDR", merge_base, "HEAD", "--", MIGRATIONS).splitlines()
  if not changed:
    print(f"OK: no migration from {merge_base[:8]} was changed")
    return True
  reasons = [line for line in git("log", "--format=%B", f"{merge_base}..HEAD").splitlines() if line.startswith("Migration-Edit:")]
  print("These migrations were already merged, and were changed:")
  for line in changed:
    print(f"  {line}")
  if reasons:
    print("Allowed by:", *reasons, sep="\n  ")
    return True
  print("Databases that ran them won't run them again: write a new migration instead.")
  print('If the edit is safe (a comment, a migration that failed everywhere), add "Migration-Edit: <why>" to a commit message.')
  return False


def check_online(merge_base: str) -> bool:
  ok = True
  for path in git("diff", "--name-only", "--diff-filter=A", merge_base, "HEAD", "--", MIGRATIONS).splitlines():
    if not path.endswith(".py"):
      continue
    for line, why in blocking(git("show", f"HEAD:{path}")):
      ok = False
      print(f"{path}:{line}: {why}")
  if ok:
    print("OK: the new migrations don't block a server in use")
  else:
    print('If it is fine here (e.g. the table is always small), say why in the migration: "# online: <why>".')
  return ok


def main(base: str) -> int:
  merge_base = git("merge-base", base, "HEAD").strip()
  return 0 if all([check_unchanged(merge_base), check_online(merge_base)]) else 1


if __name__ == "__main__":
  if len(sys.argv) != 2:
    sys.exit(__doc__)
  sys.exit(main(sys.argv[1]))
