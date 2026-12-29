"""The branches and tags commits were seen on (backend/git_refs.py)

`ci_commits.refs_saved` is null for the commits whose branch isn't in the new tables yet: the worker saves them after the
upgrade, then the index is nearly empty. Commits created by the previous version meanwhile are null too.

Revision ID: a4c6e8b0d2f5
Revises: 928ba1f0b313
Create Date: 2026-12-26 09:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a4c6e8b0d2f5'
down_revision = '928ba1f0b313'
branch_labels = None
depends_on = None


index_name = 'ix_ci_commits_refs_not_saved'


def upgrade():
  inspector = sa.inspect(op.get_bind())
  if not inspector.has_table('git_refs'):
    op.create_table(
      'git_refs',
      sa.Column('id', sa.BigInteger(), primary_key=True),
      sa.Column('repo', sa.String(), nullable=False),
      sa.Column('kind', sa.String(), nullable=False),
      sa.Column('name', sa.String(), nullable=False),
      sa.Column('created_at', sa.DateTime(), nullable=False),
      sa.UniqueConstraint('repo', 'kind', 'name', name='uq_git_refs_repo_kind_name'),
      sa.Index('ix_git_refs_name', 'name'),
    )
  if not inspector.has_table('commit_refs'):
    op.create_table(
      'commit_refs',
      sa.Column('ref_id', sa.BigInteger(), sa.ForeignKey('git_refs.id', ondelete='CASCADE'), primary_key=True),
      sa.Column('ci_commit_id', sa.Integer(), sa.ForeignKey('ci_commits.id', ondelete='CASCADE'), primary_key=True),
      sa.Column('seen_at', sa.DateTime(), nullable=True),
      sa.Index('ix_commit_refs_ci_commit_id', 'ci_commit_id'),
    )
  if 'refs_saved' not in {column['name'] for column in inspector.get_columns('ci_commits')}:
    # nullable, no default: the table isn't rewritten
    op.add_column('ci_commits', sa.Column('refs_saved', sa.Boolean(), nullable=True))

  # CONCURRENTLY doesn't block writes while the index builds, but can't run in a transaction.
  # If it fails, it leaves an INVALID index that IF NOT EXISTS would keep: we drop it and build it again.
  with op.get_context().autocommit_block():
    is_invalid = op.get_bind().execute(sa.text(
      "SELECT 1 FROM pg_index JOIN pg_class ON pg_class.oid = pg_index.indexrelid WHERE pg_class.relname = :name AND NOT pg_index.indisvalid"
    ), {"name": index_name}).first()
    if is_invalid:
      op.drop_index(index_name, table_name='ci_commits', postgresql_concurrently=True, if_exists=True)
    op.create_index(index_name, 'ci_commits', ['project_id', 'id'], postgresql_where=sa.text('refs_saved IS NULL'),
                    postgresql_concurrently=True, if_not_exists=True)


def downgrade():
  with op.get_context().autocommit_block():
    op.drop_index(index_name, table_name='ci_commits', postgresql_concurrently=True, if_exists=True)
  op.drop_column('ci_commits', 'refs_saved')
  op.drop_table('commit_refs')
  op.drop_table('git_refs')
