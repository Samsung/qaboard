# backend/CLAUDE.md
The Flask API (`backend/backend/`; paths below are from there), served by uWSGI. Most modules start with a docstring that
says how the feature works and what must hold: read it before changing one. Pieces that must agree with `qa` and the web
app: root `CLAUDE.md`, "Change together". Adding a route or a job: skill `new-endpoint`.

**Imports**: `app` comes from `backend.flask_app`, `db_session` and `Base` from `backend.database`, never from `backend` itself:
it imports every route. Modules don't import each other in cycles when they load (`tests/test_layers.py`): move what both
need to its own module, or import inside the function. Migrations are the exception, as they never change.

**Where things are**: `api/` (routes), `models/`, `jobs/` (background work), `inputs/` (inputs and collections), `access/` (roles),
`sign_in/`, `git_hosts/`, `notifications/`, `export_destinations/`. Other features have their own module here.

## Running and testing
- Run it: `uv run tests/scripts/dev.py up` (skill `dev-server`), or docker compose (`README.md`).
- Unit tests, here: `uv run python -m pytest -q -p no:cacheprovider tests` (`-n 4`: in parallel). `tests/TESTING.md`: the
  C headers `uv sync` needs, and the mock strategy (call handlers directly in `dummy_app.test_request_context()`, no
  `test_client()`, no global `@patch`). Tests of SQL are skipped without `QABOARD_TEST_DATABASE_URL`.
- `integration_tests/` run the real app on a database they create. CI runs them all, and they are what fails there
  most often: run the files your change touches. The dev server gives them PostgreSQL and Redis:
  ```bash
  eval "$(uv run tests/scripts/dev.py env)"    # from the repo root, once `up` ran
  cd backend && uv run python -m pytest -q -p no:cacheprovider integration_tests/test_<area>.py
  ```
  Without a Redis that answers at `REDIS_HOST`:`REDIS_PORT`, each test waits tens of seconds. In CI the parallel tests
  share one Redis: don't assert on counters or caches kept there, give the test a fake or keys of its own.
- **Types**: `uv run ty check --project backend` from the repo root (in CI; `[tool.ty]` in `pyproject.toml`). The whole
  backend is at zero, keep it there. Columns are `Mapped[...]`: `X | None` unless `nullable=False`, and always say
  `nullable=` when the type is `Any`, which means NOT NULL otherwise. When `None` can't happen, say why: an `assert` or
  `db_session.get_one`, rather than `# ty: ignore`. What comes from a request's body is checked where it's read.
- The venv has a copy of `qaboard/`: `uv sync --reinstall-package qaboard` before testing changes made there.
- Lists that tests compare with the code, so a new one fails until you add it (all are in CI, not all in `tests/`):
  - a **setting** (`settings.py`): `test_settings_list` in `integration_tests/test_admin.py` (and, untested, its row in
    `website/docs/backend-admin/settings.mdx`)
  - a **route**: the tables of `integration_tests/test_access_matrix.py` (who may call it; its generic request must reach
    the access check), `tests/test_security.py` when it touches a project, `NOT_AUDITED` or an audit event,
    `openapi.yaml` for the prefixes of `DOCUMENTED_PREFIXES` in `tests/test_openapi.py`
  - a **field** of an answer: its schema in `openapi.yaml`, then `uv run tests/scripts/api_types.py` for the web app's types
  - a **metric**: `website/docs/backend-admin/monitoring.mdx` (renamed: the alerts and dashboard in `charts/qaboard/files/`)
  - code that **starts a process, a task or an HTTP request**: `server_actions.py` (below)
- SQL and migrations must work on PostgreSQL 12: some sites still run it, and CI tests it next to the current version.
- Migrations (`alembic/`): never change a merged one, databases that ran it won't run it again. When master got one too,
  set your `down_revision` to it: `alembic upgrade` refuses two heads.
- **Migrations run on a server in use**, next to the previous version. `migration_locks.py` gives up on locks after 2 s and
  `migrate.sh` tries again: yours must be short once it has its lock, and safe to run again. CI checks the usual mistakes
  (`.github/scripts/check_migrations.py`; exceptions: a comment `# online: <why>`).
  - New columns: nullable, or with a constant default. Change one big table per migration.
  - Indexes: `postgresql_concurrently=True` in an `autocommit_block()`, after dropping an invalid one (like `d1f3b5c7e9a0`).
  - Constraints: `NOT VALID`, then `VALIDATE CONSTRAINT` in another transaction. Never change a big column's type: add a
    column, fill it, swap them (like `d3f5b7c9e1a4`).
  - Rows: never an `UPDATE` of a big table in the transaction that alters it. Fill it by chunks in an `autocommit_block()`,
    or better, in a job after the deploy (like `input_dates`), with code that accepts rows not filled yet.
- **No transaction open during slow work** (files, HTTP, git): having read a table is enough to block its migrations, then
  everyone's queries on it. Jobs call `end_transaction(db_session)` (`database.py`) before they work on files.
- `uv.lock` changes with `pyproject.toml`, the root's too: `uv lock --directory backend`.

## Memory
uWSGI's workers share what the master imported, until they write to it. What a request loads stays with its worker, times 8: select
the values you need of `Project.data` (configurations, metrics), never `Project.query.all()`. `benchmarks/bench_memory.py` measures it.

## Access
- **Admin powers**: `@admin_required` for admin endpoints; elsewhere, what admins do beyond a project owner (others'
  runs, server-wide buckets, quotas) checks `g.actor.acts_as_admin`: a session, or a token with the `admin` scope.
  `actor.is_admin` alone would let an admin's everyday `qa` token act as admin.
- **Tokens for one use** are refused everywhere but on the endpoints listed in `actor.py`. Add yours there when its
  callers need it: `BATCH_TOKEN_ENDPOINTS` and `BATCH_TOKEN_READS` (what `qa` and the SDK call from the batches the server
  or an agent starts), `MCP_TOKEN_ENDPOINTS` (what `qa mcp`'s tools call), `AGENT_ENDPOINTS`, `EXPORT_TOKEN_ENDPOINTS`.
- Tokens for images (`tokens.mint_for_images`) read the images they were made for and nothing else: a new way to read
  files must refuse them, and is added to `integration_tests/test_image_tokens.py`.
- What others get from what a developer sends (a commit's artifacts, the project's configuration): `sender_trust.py`.

## Logging, metrics, audit log
- `logger = logging.getLogger(__name__)`, not `print()`; fields with `extra={...}`. No tokens, passwords, cookies, query
  strings or bodies; usernames are fine. Requests are already logged, one line each (`logs.py`).
- Metrics (`monitoring.py`): count where things already pass (audit events, `Output.set_status`, `jobs/queue.py`); what
  needs a query goes in `database_samples`, computed in the background. Labels stay bounded: route templates, no users or
  run ids, projects through `project_label()`.
- `audit('category.verb', ...)` in the same transaction as the change, registered in `audit_actions.py`. The coverage
  test reads routes only: check yourself that a job records its event.

## Runs' files
- **Where they are**: runs store their full location in `outputs.output_dir_override`, a path or a URL like `s3://...`.
  Never resolve it with `Path()`: use `Output.output_dir` or `locations.local_path`.
- **Buckets**: with a project's bucket, files may not be on the server's disk: the big ones never, and once the run ended
  only `bucket_moves.KEPT_FILES` are, not the log. Read them through `readable_file` or `bucket_files` (a ranged GET for
  a log's tail, not a whole copy), or add the file to `KEPT_FILES`; list them with `bucket_files.merge_listing`.
- **A new way for files to reach the server** calls `quotas.admit` before it receives a byte.
- **Server paths**: what gives people a path of the server, or writes a folder for them, checks `storage.shared_paths()`.
  An endpoint that makes exports refuses destinations the server doesn't offer (`export_destinations.refused_offer`), and
  reads the folder people type with `chosen_folder` (`api/export_files.py`). A new destination is a module of
  `export_destinations/`: nothing else branches on its name.

## Inputs
- Unique per (scope, database, path): the server decides the scope, never clients. Code that creates or looks up an input
  by its database and path passes `input_scopes.scope_of`.
- Inputs in buckets have a path nothing is at, `/qaboard-bucket-inputs/...` (`input_collections.input_file`): never
  `os.path` on it, read through `readable_file`, `bucket_files.local_copy` or `bucket_inputs.stat`.
- Code that changes an input's metadata sets `dates_checked_at` to null: the `input_dates` job reads its dates again.

## Batches, jobs and limits
- **What the server does for projects** (`server_actions.py`): starting batches, restoring artifacts, starting CI jobs and
  sending webhooks are actions admins turn off. Code that starts a process, a Celery task or an HTTP request is listed there:
  in `GATES`, and it calls `server_actions.require('<action>')` (endpoints: `refusal()` first), or in `NOT_GATED` with why.
- Unless `QABOARD_TUNING_RUNNER` is set, the server starts no batches (`server_runner.py`): teams' agents do (`agents.py`).
  We send agents data only (commit, batch names, label, tuning values), never code or commands: they trust their checkout.
- **Parameters for the tuning form** (`api/tuning_params.py`): answers are kept in Redis under everything they depend on
  (`params_answers.py`): a new input of the project's hook goes in `get_params`' key.
- **Limits admins set** (`limits.py`): a new way to create runs calls `new_run_refusal` and `count_new_run`, a new way to
  start batches `batch_refusal`; an endpoint nginx calls for each file goes in `UNCOUNTED_PATHS`.
- Background work is a job (`jobs/`, a queue in the database run by `qaboard-admin jobs worker`). Celery and RabbitMQ are
  only a runner for batches.
- A refusal's `reason` is a `Reason` of `qaboard/conventions.py`, shared with `qa`.
