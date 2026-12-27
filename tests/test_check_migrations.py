"""What CI refuses in new database migrations (.github/scripts/check_migrations.py): what blocks a server in use"""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSIONS = ROOT / "backend" / "backend" / "alembic" / "versions"
spec = importlib.util.spec_from_file_location("check_migrations", ROOT / ".github" / "scripts" / "check_migrations.py")
check_migrations = importlib.util.module_from_spec(spec)  # type: ignore
spec.loader.exec_module(check_migrations)  # type: ignore


def reasons(*upgrade, before=""):
  body = "\n".join(f"  {line}" for line in upgrade)
  source = f"{before}\ndef upgrade():\n{body}\n\ndef downgrade():\n  op.create_index('i', 'outputs', ['a'])\n"
  return [why for _, why in check_migrations.blocking(source)]


class TestBlocking(unittest.TestCase):
  def test_indexes(self):
    self.assertEqual(reasons("op.create_index('i', 'outputs', ['a'])"), [check_migrations.INDEX])
    self.assertEqual(reasons("op.execute('CREATE UNIQUE INDEX IF NOT EXISTS i ON outputs (a)')"), [check_migrations.INDEX])
    self.assertEqual(reasons("op.create_index('i', 'outputs', ['a'], postgresql_concurrently=True)"), [])
    self.assertEqual(reasons("op.execute('CREATE INDEX CONCURRENTLY i ON outputs (a)')"), [])

  def test_tables_the_migration_creates_are_free(self):
    self.assertEqual(reasons("op.create_table(TABLE, sa.Column('a'))", "op.create_index('i', TABLE, ['a'])", before="TABLE = 'things'"), [])
    self.assertEqual(reasons("op.execute('CREATE TABLE IF NOT EXISTS things (a int); CREATE INDEX i ON things (a)')"), [])

  def test_columns(self):
    self.assertEqual(reasons("op.add_column('outputs', sa.Column('a', sa.String(), nullable=True))"), [])
    self.assertEqual(reasons("op.alter_column('outputs', 'a', type_=JSONB)"), [check_migrations.TYPE])
    self.assertEqual(reasons("op.execute('ALTER TABLE outputs ALTER COLUMN a TYPE jsonb')"), [check_migrations.TYPE])
    self.assertEqual(reasons("op.alter_column('outputs', 'a', nullable=False)"), [check_migrations.NOT_NULL])
    self.assertEqual(reasons("op.execute('ALTER TABLE outputs VALIDATE CONSTRAINT c')", "op.execute('ALTER TABLE outputs ALTER a SET NOT NULL')"), [])

  def test_constraints(self):
    self.assertEqual(reasons("op.create_foreign_key('f', 'outputs', 'users', ['a'], ['id'])"), [check_migrations.CONSTRAINT])
    self.assertEqual(reasons("op.create_foreign_key('f', 'outputs', 'users', ['a'], ['id'], postgresql_not_valid=True)"), [])
    self.assertEqual(reasons("op.execute(f'ALTER TABLE outputs ADD CONSTRAINT {C} CHECK (a > 0)')"), [check_migrations.CONSTRAINT])
    self.assertEqual(reasons("op.execute(f'ALTER TABLE outputs ADD CONSTRAINT {C} CHECK (a > 0) NOT VALID')"), [])

  def test_backfills(self):
    update = "op.execute('UPDATE outputs SET a = 1')"
    self.assertEqual(reasons(update), [check_migrations.BACKFILL])
    self.assertEqual(reasons("with op.get_context().autocommit_block():", "  " + update), [])
    self.assertEqual(reasons("op.execute('UPDATE settings SET a = 1')"), [])

  def test_a_migration_can_say_why_it_is_fine(self):
    self.assertEqual(reasons("# online: a row per server", "op.create_index('i', 'buckets', ['a'])"), [])

  def test_docstrings_arent_sql(self):
    self.assertEqual(reasons("pass", before='"""ALTER TABLE outputs ALTER COLUMN a TYPE jsonb would rewrite it"""'), [])

  def test_migrations_written_to_run_online_pass(self):
    for revision in ["c8e0a2b4d6f9", "d1f3b5c7e9a0", "f3a5c7d9e1b4", "d3f5b7c9e1a4", "c1e3a5b7d9f0"]:
      [path] = VERSIONS.glob(f"{revision}_*.py")
      self.assertEqual(check_migrations.blocking(path.read_text()), [], path.name)


if __name__ == "__main__":
  unittest.main()
