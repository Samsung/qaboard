# backend/CLAUDE.md
The Flask API (`backend/backend/`), served by uWSGI. Cross-directory rules ("Change together"): root `CLAUDE.md`.

## Running and testing
- Runs in Docker: `docker compose -f docker-compose.yml -f development.yml up -d` from the repo root; logs, shell,
  running as your user: `README.md`. Without Docker: `uv run scripts/dev.py up` (skill `dev-server`).
- Tests: `uv run python -m pytest -q -p no:cacheprovider tests` here. `tests/TESTING.md`: the C headers `uv sync`
  needs, the mock strategy (`conftest.py` shields imports; call handlers directly in `dummy_app.test_request_context()`,
  no `test_client()`, no global `@patch`), and the SQL tests that need `QABOARD_TEST_DATABASE_URL` (else skipped).
  `integration_tests/` need `BACKEND_TEST_MODE=no-mock QABOARD_TEST_DATABASE_URL=...` and take ~5 s each: run the
  files your change touches, not the whole suite.
  The backend venv installs a non-editable copy of `qaboard/`, which `uv sync` may reuse from its cache: run
  `uv sync --reinstall-package qaboard` before testing changes made there.
  `integration_tests/` run the real app on a database they create (`BACKEND_TEST_MODE=no-mock`).
- Migrations: Alembic (`backend/alembic/`). A merged migration is never changed: databases record which ran by id.
- The HTTP API (e.g. the tuning endpoints) is documented in `backend/openapi.yaml`; `tests/test_openapi.py` checks
  that it is valid and its routes exist, and that every route of the admin pages, projects' settings, storage and
  accounts is documented (`DOCUMENTED_PREFIXES`): a new one there gets its entry, or a reason in `NOT_DOCUMENTED`.
  Scripts and agents configure servers with it (`qa api`, skill `skills/qaboard-server-setup/`). Known
  inconsistencies of those endpoints: `docs/warts.md` ("The settings API").
- **Admin powers**: `@admin_required` for admin endpoints; elsewhere, what admins do beyond a project owner (others'
  runs, server-wide buckets, quotas) checks `g.actor.acts_as_admin`: a session, or a token with the `admin` scope.
  `actor.is_admin` alone would let an admin's everyday `qa` token act as admin.

## Logging
`logger = logging.getLogger(__name__)`, not `print()`: `backend/logs.py` configures the process once (text or JSON,
`QABOARD_LOG_LEVEL`) and adds the request id. Pass structured fields with `extra={...}` (JSON lines show them). No
tokens, passwords, cookies, query strings or bodies; usernames are fine. Requests are already logged, one line each.
Docs: `website/docs/backend-admin/logs.mdx`.

## Metrics
`backend/monitoring.py`: `/metrics` for Prometheus (`QABOARD_METRICS`), answered before the hooks that authenticate.
Count where things already pass (audit events, `Output.set_status`, `jobs/queue.py`); what needs a query goes in
`database_samples`, computed in the background. Labels stay bounded: route templates, no users or run ids, projects
through `project_label()`. A new metric is listed in `website/docs/backend-admin/monitoring.mdx` (a test checks it,
with the alerts and the dashboard in `charts/qaboard/files/`).

## Audit log
An endpoint or job that runs code, deletes or changes something records an event with `audit('category.verb', ...)`
(`backend/audit.py`), in the same transaction as the change, and registers it in `backend/audit_actions.py` (label,
category, `project=True` to show it in the project's audit log); otherwise it says why in `NOT_AUDITED` there.
`tests/test_audit_actions.py` checks both. The web app reads labels from `/api/v1/audit/actions` and shows `meta` as
details: a new action needs no frontend change. Docs: `website/docs/backend-admin/audit-log.mdx`.

## Runs and their files
- **Locations**: runs store their full location in `outputs.output_dir_override`: a path, or a URL like `s3://...`
  resolved by the storage locations admins add (`backend/locations.py`). Never resolve it with `Path()`: use
  `Output.output_dir` or `locations.local_path`.
- **Uploads**: runs without a shared storage send their files to the one folder the server keeps for that,
  `QABOARD_UPLOAD_ROOT` (`backend/uploads.py`). Client side: `qaboard/CLAUDE.md`.
- **Shared storage or not**: `storage.shared_paths()` (`backend/storage.py`) is sent in /api/v1/config's `storage`:
  anything that gives people a server path, or writes a folder for them, checks it (root `CLAUDE.md`, "Change together").
  Where people export follows from it (`export_destinations.offered()`, /api/v1/config's `exports`): folders where
  shared, zips elsewhere, buckets and team machines only when admins list them (`storage.export_destinations`). An
  endpoint that makes exports refuses the others (`refused_offer`). People's Windows paths go through
  `api/export_files.py` `chosen_folder` (quotes, shares in any case, a clear refusal for shares the server doesn't map).
- **Buckets**: a project's owners connect an S3 bucket (Admin → Storage); the server keeps each run's index, the
  big files go to the bucket with URLs the server signs, and are read back through nginx (`backend/buckets.py`,
  `bucket_files.py`, `outputs.storage_url`). Code that reads a run's files by path must go through `readable_file`
  or `bucket_files`: the file may not be in `Output.output_dir`. Once such a run ended, the jobs worker moves all
  but `bucket_moves.KEPT_FILES` (manifests, `metrics.json`, `run.json`) to the bucket, the log included: server code
  that reads another file of ended runs goes through `bucket_files` (a ranged GET for a log's tail, not a whole copy), or adds it there.
  Quotas (limits per project, group, user, member; admission before any byte; requests for more; emails when one
  fills: `quota_alerts.py`, after the storage usage job): `backend/quotas.py`,
  `api/quotas.py`, design `docs/design/storage-quotas.md`. A new way for files to reach the server calls `quotas.admit`. Buckets have purposes (runs, artifacts): commits' artifacts in one are in `ci_commits.storage_url`, the server
  keeps what it reads (`api/commit_artifacts.py` `server_keeps`).
  Design, threat model, what's left: `docs/design/bring-your-own-bucket.md`.
- **Tokens for images** (`tokens.mint_for_images`, `POST /api/v1/output/image/access`): for viewers where the user's
  session isn't (the app of `qa mcp`, in a chat client's frame). They read the images they were made for through the
  image server, and are refused everywhere else, first thing in `actor.resolve_actor`: a new way to read files must
  not answer them (`integration_tests/test_image_tokens.py` lists what refuses them: add yours). Design:
  `docs/rfcs/mcp-server.md`.
- **Inputs** (`test_inputs`): unique per (scope, database, path). The scope says who shares the input and is decided
  by the server (`backend/input_scopes.py` `scope_of`, setting `inputs.shared_by`): code that creates or looks up an
  input by its database and path passes it. Design: `docs/design/input-identity.md`.
- **Inputs in buckets** (`backend/bucket_inputs.py`): databases named `s3://bucket/folder`, read through buckets
  connected for `inputs` (several per scope, never written). Path-based code gets them as
  `/qaboard-bucket-inputs/<bucket>/<key>` (`input_collections.input_file`), which `bucket_files.find` resolves: never
  `os.path` on it, read through `readable_file`, `bucket_files.local_copy` or `bucket_inputs.stat`. Files are signed
  with a bucket whose scope the reader reads (`bucket_for`, `api/files.py` `reads_scope`). `qa` lists and fetches
  through `api/input_buckets.py`. Design and threat model: `docs/design/bucket-inputs.md` (root `CLAUDE.md`, "Change together").
- **Dates of inputs** (recorded: metadata or EXIF, else the file's creation, else the first run; modified: the file's): `backend/input_dates.py`, read by the
  `input_dates` job. Code that changes an input's metadata sets `dates_checked_at` to null. Design: "Dates" in
  `docs/design/inputs-and-collections.md`.
- **Previews of inputs** the server doesn't read: runs send them when the answer to their start asks
  (`backend/input_previews.py`, `PUT /inputs/<id>/preview`), kept per project in the thumbnails' folder, encoded again
  here. Client: `qaboard/input_previews.py`.
- **Smart search of inputs** (`ask=`, `similar=` on GET /inputs): `backend/embeddings.py` (the model is a service of its
  own, `QABOARD_EMBEDDINGS_URL`, `services/embeddings/`), vectors made by the `index_inputs` job, which skips inputs
  without an image for good when their file won't change (`index_inputs.FINAL`). Where it stands, for admins:
  `index_inputs.stats()`, `api/admin_smart_search.py`. Design and directions: `docs/design/smart-search.md`.
- **Heartbeats**: runs report at least every 2 minutes and are failed when silent (`backend/heartbeats.py`).
- **Runs across commits** (the web app's Runs page, `qaboard.runs(project=, experiment=)`): `api/runs.py`
  (`/api/v1/runs`, `/api/v1/experiments`) on `runs_list.py`, which also marks batches and projects with runs from code
  (`mark_runs_from_code`, called when such runs arrive).
- **Local changes**: the server caps `runs.local_changes` and keeps only known fields (`backend/local_changes.py`).
- **Reference branch**: `backend/reference_branch.py`, kept in sync with the web app and `qa` (root `CLAUDE.md`).
- **Exports agents write**: `api/export_agents.py` and `export_agents.py` answer `qaboard/export_agent.py` (root `CLAUDE.md`).
  A new export destination is a module of `export_destinations/`: nothing else branches on its name.
- Refusal codes are `qaboard/conventions.py` `Reason`, shared with `qa`. `tests/test_active_run.py` (repo root) fakes
  these endpoints: change it with them.
- Design and decisions: `docs/design/ingest-upload-sdk.md`; limits: `docs/warts.md` (Backend, Uploads).

## Batches the server starts
- `QABOARD_TUNING_RUNNER`, decided in `backend/server_runner.py`: unset, the server starts no batches; `local` and
  `celery` (in its own container) are opt-ins (`runner_jobs.py`, `local_jobs.py`).
- `qa batch --commit <sha>` and the web app start batches through the tuning endpoints (`backend/api/tuning.py`).
- Commit artifacts sent with `qa save-artifacts`: `backend/api/commit_artifacts.py`. They belong to who sent them
  (`claim_artifacts`): owners and service accounts replace anyone's, a developer only their own (`sender_trust.py`,
  which also says who changes the project's configuration from its reference branch: `models/CiCommit.py`). Batches started from them get a
  token of the user that only changes that batch (a redo's: its runs) and reads what its runs need:
  `tokens.mint_for_batch`, `batch_allows`, `run_allowed` in `backend/tokens.py`, `actor.BATCH_TOKEN_ENDPOINTS` and
  `BATCH_TOKEN_READS` (an endpoint `qa` or the SDK reads from a batch's runs goes there).
- **Agents** (`backend/agents.py`, `api/agents.py`, `models/BatchRequest.py`): a team's `qa agent run` claims the
  batches people start in its projects and runs them on its machine: all of them on servers without
  `QABOARD_TUNING_RUNNER`, those that ask on the others (`run_on: agent` or `agent:<name>`, `agents.wanted`). Redo goes to them too (`redo.redo_with_agent`); requests carry the batches files kept in QA-Board (`batches_files_of`), and agents fetch a commit's artifacts with `GET .../artifacts?shared=1` (also from a shared storage); an agent that isn't the one to run a request gives it back (`agents.decline`). An agent's token is a service account's (a developer where it runs batches: `agents.AGENT_PERMISSION`) with the `agent` scope alone, refused everywhere but
  `actor.AGENT_ENDPOINTS`. We send agents data only (commit, batch names, label, tuning values): they trust their
  own checkout. When none is online, a CI workflow the project's owners set is started to be the agent
  (`agent_dispatch.py`: GitHub `workflow_dispatch`, no inputs, the project's token encrypted or the server's with
  `actions.ci_jobs`; or a GitLab pipeline, with the project's trigger token). Design: `docs/design/batch-agents.md`.
- Design and trust model: `docs/design/kubernetes-runner.md`; limits: `docs/warts.md` (Runners).

## What the server does for projects
`backend/server_actions.py`: starting batches, restoring artifacts from the source code, starting CI jobs, sending
projects' webhooks are actions admins turn off (`actions.*` settings; batches: `QABOARD_TUNING_RUNNER`). Code that
starts a process, a Celery task or an HTTP request is listed there: in `GATES` with its action, and it calls
`server_actions.require('<action>')` (endpoints: `refusal()` first), or in `NOT_GATED` with why.
`tests/test_server_actions.py` reads the code and fails on a new one that isn't listed. Docs:
`website/docs/backend-admin/server-actions.mdx`.

## Limits
`backend/limits.py`: what admins cap (`limits.*` settings, off by default): API requests per person and minute
(checked last in `actor.resolve_actor`; an endpoint nginx calls for each file goes in `UNCOUNTED_PATHS`), new runs
per project and day (where runs are created), projects per namespace (`projects.check_create`). Counted in Redis,
refused with 429 `rate_limited` and Retry-After. Admin → Overview lists what isn't set. Storage: `quotas.py`.
New runs per person and month are counted in the database (`run_counters`, in the run's transaction:
`count_new_run` in `api/outputs.py`), the server's per day from `outputs.created_date`; a new way to create runs
calls `new_run_refusal` and `count_new_run`, a new way to start batches `batch_refusal`. Admins set limits per
person (`users.limits`, `api/limits.py`).

## Other
- Sign-in (`backend/sign_in/`): local, LDAP, SAML and OpenID Connect providers.
- Background jobs (deletes, cleanups, schedules, storage usage): `backend/jobs/`, a queue in the database run by
  `qaboard-admin jobs worker` next to the web server (`jobs/worker.py`). Celery/RabbitMQ is only a runner for batches.
