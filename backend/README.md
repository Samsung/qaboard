# QA-Board Backend
QA-Board's backend built as a [flask](https://flask.pocoo.org) application, with packages managed by `uv`. It exposes an HTTP API used to read/write all the metadata on QA-Board's runs.

## How to start a development backend
1. First get the code:
```bash
git clone https://github.com/Samsung/qaboard.git
cd qaboard
```

2. If you want to run a frontend, [go to the README](../webapp/README.md) and without docker run `cd webapp; npm install`.

3. The development backend runs as your user (`$USER`) if the container knows it, else as root. To run as you, add your
   user to a _passwd_ file in your site's folder and mount it at `/etc/passwd` from your site overlay, with a line
   like `jdoe:*:1000:1000:Jane Doe:/home/jdoe:/bin/bash`: get yours with `getent passwd $USER`.

4. Start the server:

```bash
docker compose -f docker-compose.yml -f development.yml up -d

# With your site's overlay, from its site directory (website/docs/backend-admin/site-directory.mdx)
export QABOARD_SITE_DIR=../qaboard-site
docker compose -f docker-compose.yml -f development.yml -f "$QABOARD_SITE_DIR"/mysite/mysite.yml up -d

# for more build logs
export BUILDKIT_PROGRESS=plain
```

> **Tip:** If you called `npm install` in the *webapp/*, (see the [README](../webapp)), a frontend connected to the dev backend will also be up on port 3000.

Get logs and a shell with:
```
docker compose -f docker-compose.yml -f development.yml logs -f backend
docker compose -f docker-compose.yml -f development.yml exec backend bash
```

Edit _development.yml_ as suits your needs to e.g. change connect to another database using `QABOARD_DB_HOST`.

Consult also:
- [Starting QA-Board Guide](https://samsung.github.io/qaboard/docs/deploy).
- [Troubleshooting Guide](https://samsung.github.io/qaboard/docs/backend-admin/troubleshooting).
- To learn how to restore from a backup, read [Backups](https://samsung.github.io/qaboard/docs/backend-admin/deployment#backups).

On hosts with many concurrent connections, raise the listen backlog:
```bash
sudo sysctl -w net.core.somaxconn=65536
```

## Running Tests

### Smoke Tests

Smoke Tests must run inside the Docker backend container.  
**Important:** You must set this env var: `BACKEND_TEST_MODE=no-mock` in order to run smoke tests without mocks that are used in unit tests.
```bash
docker compose exec backend bash -c "cd /qaboard/backend && python -m pytest backend/smoke_tests/ -v -p no:cacheprovider "
```

### Unit Tests

See `backend/tests/TESTING.md` for details and how-to.

## Overview
[sqlalchemy](http://docs.sqlalchemy.org/en/latest/orm/tutorial.html) maps our classes (defined in [/models](models/)) to database tables:
  * **Projects**
  * Versions of the code, called **CiCommits**
  * Each commit has **Batches** of related **Outputs**
  * Each output was run on a specific **TestInputs**

Flask helps us create an HTTP server. It exposes API endpoints defined in the [api/](api/) folder.
- `api.py`: read/list data about projects/commits/outputs
- `webhooks.py`: listens for (i) push notification from gitlab (ii) new results sent by `qa`.
- `tuning.py`: ask for new tuning runs, 

`database.py` manages how we access our database, and connects to the git repository via `gitpython`.

## Changing the database schemas
- when you add/rename/delete tables or fields to the database, you should define a migration
  * we use [`alembic`](http://alembic.zzzcomputing.com/en/latest/tutorial.html) to manage migrations
  * you'll find [many examples here](alembic/versions)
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


## Monitoring & Application performance (WIP)
To get information about how much time is spend where in the python code:
```python
from ..utils import profiled
with profiled():
  ... # code to be profiled
```

### SENTRY (Application Monitoring and Error Tracking Software)
To integrate with SENTRY server, add an environment variable __SENTRY_DSN__ to _\<local\>.yml_, for example:
```yml
  backend:
    environment:
    - SENTRY_DSN=https://examplePublicKey@o0.ingest.sentry.io/0
```