#!/bin/bash
# Applies database migrations, and fails if they fail: deployments/deploy.py and the helm chart's Job then stop the
# deploy before changing anything, and the backend doesn't start on a database it doesn't match.
# It's safe to run concurrently on a single host: replicas sharing the /var/qaboard volume wait for each other.
# With replicas on several hosts (kubernetes), run it once before the rollout, and start the backend with QABOARD_RUN_MIGRATIONS=0.
set -ex -o pipefail
cd /qaboard/backend/backend
export PGAPPNAME=qaboard-migrations
exec 9>/var/qaboard/.migrations.lock
flock 9

# Schema changes give up when they don't get their lock soon (backend/migration_locks.py: it logs who holds it), or can
# deadlock with the running version's queries. We try again for 10 minutes: a backup or a long query may end, and
# sessions left idle in a transaction are ended after 5. Migrations that succeeded are kept: we resume from the others.
# Usage: retry_locked LOG COMMAND... The command's output goes to LOG too.
deadline=$((SECONDS + ${QABOARD_MIGRATIONS_RETRY_SECONDS:-600}))
retry_locked() {
  local log=$1
  shift
  while ! "$@" 2>&1 | tee "$log"; do
    if ! grep -Eq "errors\.(LockNotAvailable|DeadlockDetected)" "$log"; then
      return 1
    fi
    if [ "$SECONDS" -ge "$deadline" ]; then
      echo "ERROR: the tables to migrate are still in use, see above by which sessions. End them, SELECT pg_terminate_backend(<session>), or wait, then run the migrations again: they resume."
      return 1
    fi
    echo "WARNING: a table to migrate is in use, trying again in 10s"
    sleep 10
  done
}

# After a rollback, the database may have migrations from a newer version that this one does not know.
# They are additive: we keep them, this version works with them. To undo them, see the "Rollbacks" runbook.
# (Any alembic command also creates the missing tables, see below: it can wait for locks too)
if ! retry_locked /tmp/alembic-current.log alembic current; then
  if grep -q "Can.t locate revision" /tmp/alembic-current.log; then
    echo "WARNING: the database was migrated by a newer version of QA-Board, we keep its migrations: $(grep -o "revision identified by .*" /tmp/alembic-current.log)"
    exit 0
  fi
  exit 1
fi

if grep -Eq '^[0-9a-f]{12}' /tmp/alembic-current.log; then
  retry_locked /tmp/alembic-upgrade.log alembic upgrade head
  exit
fi

# No version. The app creates the tables it's missing when it's imported (Base.metadata.create_all), alembic's env.py
# included: a new database has them all, at the latest version. The baseline migration is empty: we can't upgrade from it.
# A database with data but no version is one we know nothing about: we don't guess.
state=$(python - <<'PYTHON' | tail -n 1
import sqlalchemy as sa
from backend.database import engine
with engine.connect() as connection:
  inspector = sa.inspect(connection)
  def has_rows(table):
    return inspector.has_table(table) and connection.execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first() is not None
  print("data" if has_rows("projects") or has_rows("batches") else "new")
PYTHON
)
if [ "$state" != "new" ]; then
  echo "ERROR: the database has data but no migration version (alembic_version is empty)."
  echo "Find the latest migration it has, then: alembic stamp <revision> && alembic upgrade head"
  exit 1
fi
alembic stamp head
