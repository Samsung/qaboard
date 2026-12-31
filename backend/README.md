# QA-Board's backend
The server's HTTP API: a [Flask](https://flask.palletsprojects.com) application, with PostgreSQL, and a worker for
background jobs. Packages are managed with [`uv`](https://docs.astral.sh/uv/). The rules to follow when you change it are in
[CLAUDE.md](CLAUDE.md).

## Start a development backend
### Without Docker Compose
The quickest: the database, the backend and the web app from your checkout, with sample data. From the top level of the
repository ([what it needs](../CONTRIBUTING.md#start-a-development-server)):
```bash
uv run tests/scripts/dev.py up && uv run tests/scripts/dev.py seed
```

### With Docker Compose
The full stack, with nginx and the image server:
```bash
(cd webapp && npm install)   # for the web app, on port 3000: see webapp/README.md
docker compose -f docker-compose.yml -f development.yml up -d

# With your site's overlay, from its site directory (website/docs/backend-admin/site-directory.mdx)
export QABOARD_SITE_DIR=../qaboard-site
docker compose -f docker-compose.yml -f development.yml -f "$QABOARD_SITE_DIR"/mysite/mysite.yml up -d

# for more build logs
export BUILDKIT_PROGRESS=plain
```

The development backend runs as your user (`$USER`) if the container knows it, else as root. To run as you, add your
user to a _passwd_ file in your site's folder and mount it at `/etc/passwd` from your site overlay, with a line
like `jdoe:*:1000:1000:Jane Doe:/home/jdoe:/bin/bash`: get yours with `getent passwd $USER`.

Get logs and a shell with:
```bash
docker compose -f docker-compose.yml -f development.yml logs -f backend
docker compose -f docker-compose.yml -f development.yml exec backend bash
```

To connect to another database, set `QABOARD_DEV_DB_HOST`.

See also, for admins: [Start a server](https://samsung.github.io/qaboard/docs/deploy),
[Troubleshooting](https://samsung.github.io/qaboard/docs/backend-admin/troubleshooting) and
[Backups](https://samsung.github.io/qaboard/docs/backend-admin/deployment#backups).

On hosts with many concurrent connections, raise the listen backlog:
```bash
sudo sysctl -w net.core.somaxconn=65536
```

## Tests
- **Unit tests** (`tests/`): `uv run python -m pytest -q -p no:cacheprovider tests`. The C headers they need, and how they
  mock things: [TESTING.md](tests/TESTING.md).
- **Integration tests** (`integration_tests/`): the real API on a real PostgreSQL, e.g. the development server's
  ([how](CLAUDE.md)).
- **Smoke tests** (`smoke_tests/`), in the backend's container, without the unit tests' mocks:
  ```bash
  docker compose exec -e BACKEND_TEST_MODE=no-mock backend python -m pytest smoke_tests/ -v -p no:cacheprovider
  ```

## Overview
[SQLAlchemy](https://docs.sqlalchemy.org) maps our classes, in [`backend/models/`](backend/models/), to database tables:
  * **Projects**
  * Versions of the code, called **CiCommits**
  * Each commit has **Batches** of related **Outputs**
  * Each output was run on a specific **TestInputs**

The API's endpoints are in [`backend/api/`](backend/api/), a file per area, e.g. `projects.py`, `commit.py`, `outputs.py`,
`tuning.py`, or `webhooks.py` for the push notifications of GitLab and GitHub. They're described in
[`openapi.yaml`](backend/openapi.yaml). `database.py` connects to the database, `jobs/` has the background jobs, and
`git_utils.py` reads the projects' repositories.

## Changing the database schemas
- when you add/rename/delete tables or fields to the database, you should define a migration
  * we use [`alembic`](https://alembic.sqlalchemy.org/en/latest/tutorial.html) to manage migrations
  * you'll find [many examples here](backend/alembic/versions)
  * never change a migration once it's merged: databases that ran it won't run it again. Write a new one
    (CI checks it, see `.github/scripts/check_migrations.py`)
  * each migration runs in its own transaction, while the previous version serves requests. They give up on locks after 2s,
    log which sessions hold them, and `migrate.sh` tries again (`backend/migration_locks.py`). How to write one that
    doesn't block the server: "Migrations" in `CLAUDE.md`, and CI checks it
  * `migrate.sh` fails when a migration fails, and the deploy stops: fix the migration (or the database), and deploy again

It's useful to connect to `pgadmin`: at `localhost:5050` on the server's host, with `PGADMIN_DEFAULT_EMAIL` and
`PGADMIN_DEFAULT_PASSWORD` (see `docker-compose.yml`). Sites whose nginx includes `services/nginx/snippets/pgadmin.conf`
serve it at `<qaboard>/pgadmin4/`, where QA-Board's admins are signed in.


## Adding or upgrading packages, migrations...
Start a shell in the container to access `uv` or `alembic`:  
```bash
# you'd run something like this
docker compose -f docker-compose.yml -f development.yml build backend
su $USER
uv sync
# ..
cd backend
alembic --help
```


## SQL performance
### Benchmarks
`backend/benchmarks/bench_api.py` fills a throwaway Postgres with realistic data (800 projects, a project with 5000 commits x 3 batches x 200 outputs...)
and times the endpoints behind the projects list, the lists of commits and the branch filter, with the number of SQL queries and the response sizes.
Run it with `--backend` pointing to another checkout to compare versions. See the script's docstring.
`backend/benchmarks/bench_memory.py` measures the memory of the server's processes on this data, with the real *uwsgi.ini*.

### Custom database config
`services/db/qaboard.conf` holds the PostgreSQL settings that differ from the defaults (sized for a host with 8 cores and 31 GB of RAM, shared with other services).
`services/db/init.sh` loads it: use it as the `db` service's entrypoint (the folder is mounted at `/opt` by *docker-compose.yml*),
and point `QABOARD_DB_CONFIG` to your own file to size it for your host:
```yaml
  db:
    entrypoint: /opt/init.sh
    # environment:
    # - QABOARD_DB_CONFIG=/opt/mysite.conf  # default: qaboard.conf next to init.sh
```
It copies the file into `$PGDATA` and includes it at the end of `postgresql.conf`, at every start (and after `initdb` for a new
database, where it also creates the `pg_stat_statements` extension). Changes need a restart: `docker compose restart db`.
`ALTER SYSTEM` values (`postgresql.auto.conf`) win over the file. See [Deployments](https://samsung.github.io/qaboard/docs/backend-admin/deployment).

### Tuning
Queries:
- In the backend, set `QABOARD_DB_ECHO=true` to see all SQL queries
- Get an SQL prompt with `docker compose exec db psql -U qaboard` and play with `EXPLAIN ANALYZE my-query`.
- `pgadmin` is available by default on port 5050, on the server's host only (`ssh -L 5050:localhost:5050 <host>`).

Tuning:
- [Read here](https://wiki.postgresql.org/wiki/Tuning_Your_PostgreSQL_Server) about how to investigate the database's performance.

```bash
# Check performance issues with
# https://github.com/jfcoz/postgresqltuner
apt-get install -y libdbd-pg-perl
postgresqltuner.pl --host=localhost --database=qaboard --user=qaboard --password="$QABOARD_DB_PASSWORD"

# or we can also use pgbadger:
# https://github.com/dalibo/pgbadger
```


## Profiling and errors
To see where the Python code spends its time:
```python
from backend.utils import profiled
with profiled():
  ... # code to be profiled
```

### Sentry
To send errors to a Sentry server, set `SENTRY_DSN` on the backend, e.g. in your overlay:
```yml
  backend:
    environment:
    - SENTRY_DSN=https://examplePublicKey@o0.ingest.sentry.io/0
```