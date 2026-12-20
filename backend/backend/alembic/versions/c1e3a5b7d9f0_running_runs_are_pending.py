"""A running run is pending: outputs.is_running implies outputs.is_pending (Output.set_status).

Older versions of Batch.stop() ended runs with is_pending = false but left is_running: the web app showed them
running, and polled their files, forever. They ended: is_running becomes false. Then a check constraint keeps it so.
Also declared in the models, for databases created by the app.

outputs can be big: one UPDATE of the few inconsistent rows (it reads the table once); the constraint is added
NOT VALID (a short lock, we give up after a few seconds rather than wait behind long queries; run the migration
again if it times out), then validated without blocking writes. Running it again is harmless.

Revision ID: c1e3a5b7d9f0
Revises: a7c9e1b3d5f8
Create Date: 2026-11-30 18:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c1e3a5b7d9f0'
down_revision = 'a7c9e1b3d5f8'
branch_labels = None
depends_on = None

CONSTRAINT = 'ck_outputs_running_is_pending'


def upgrade():
  bind = op.get_bind()
  with op.get_context().autocommit_block():
    bind.execute(sa.text("UPDATE outputs SET is_running = false WHERE is_running AND is_pending IS NOT TRUE"))
    exists = bind.execute(sa.text("SELECT 1 FROM pg_constraint WHERE conname = :name"), {"name": CONSTRAINT}).scalar()
    if not exists:
      bind.execute(sa.text("SET lock_timeout = '10s'"))
      bind.execute(sa.text(f"ALTER TABLE outputs ADD CONSTRAINT {CONSTRAINT} CHECK (is_running IS NOT TRUE OR is_pending IS TRUE) NOT VALID"))
      bind.execute(sa.text("RESET lock_timeout"))
    bind.execute(sa.text(f"ALTER TABLE outputs VALIDATE CONSTRAINT {CONSTRAINT}"))


def downgrade():
  op.execute(f"ALTER TABLE outputs DROP CONSTRAINT IF EXISTS {CONSTRAINT}")
