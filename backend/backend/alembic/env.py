from __future__ import with_statement
from alembic import context
from sqlalchemy import create_engine

from backend.database import engine_url, engine

# this could be used for automatic migrations
# context.configure(compare_type = True)

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# The migrations log like the rest of the backend: $QABOARD_LOG_LEVEL, $QABOARD_LOG_FORMAT (backend/logs.py).
# Not alembic.ini's logging sections: they'd disable the backend's loggers.
from backend.logs import configure as configure_logs
configure_logs()

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
from backend.models import Base
from backend.migration_locks import guarded
target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline():
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=engine_url, target_metadata=target_metadata, literal_binds=True)

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            # Each migration commits, and releases its locks. In a single transaction, a migration's lock on a table is
            # held while the next ones wait for theirs: pages that read both tables wait for it, or deadlock with it.
            # When one fails, those before it stay applied: running the migrations again resumes from there.
            transaction_per_migration=True,
        )

        # Migrations give up quickly on locks they don't get, and log who holds them (backend/migration_locks.py)
        with guarded(connection), context.begin_transaction():
            context.run_migrations()

if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
