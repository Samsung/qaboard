---
name: new-endpoint
description: Checklist to add or change a backend API endpoint or a background job in QA-Board - where routes live, how they check permissions, the audit event and its registration in backend/backend/audit_actions.py (or NOT_AUDITED), the tests that check them, docs, release notes, and the pieces in other directories that must change with it. Use before writing or changing a Flask route in backend/backend/api/ or a job kind in backend/backend/jobs/.
---

# A new backend endpoint or job

Read `backend/CLAUDE.md` first (logging, metrics, audit log, runs' files). Paths below are from the repo root.

## 1. Where it goes
- **Routes**: `backend/backend/api/<area>.py`, declared with `@app.route("/api/v1/...", methods=[...])` (or
  `@app.post`...), never `add_url_rule()` (the audit coverage test reads the decorators). List the methods
  literally. If the module's docstring lists its routes (e.g. `api/milestones.py`), add yours. A new module is imported in
  `backend/backend/__init__.py` (the `import backend.api.<area>` lines).
- Keep the rules in a module outside `api/` (e.g. `backend/backend/milestones.py` for `api/milestones.py`): they
  are easier to unit-test.
- **Jobs** (run by `qaboard-admin jobs worker`, `backend/backend/jobs/`): a module with `validate(params)`,
  `describe(params)`, `run(params, report)`, registered in `KINDS` and `LABELS` in `backend/backend/jobs/kinds.py`.
  Starting one from the admin API is already audited (`job.create` in `api/admin_jobs.py`).
- Database changes: an Alembic migration in `backend/backend/alembic/`; a merged migration is never changed
  (`uv run .github/scripts/check_migrations.py origin/master`), and it works on PostgreSQL 12 (CI tests it).
  It runs on a server in use: no index without CONCURRENTLY, no rewrite or `UPDATE` of a big table ("Migrations run on a
  server in use" in `backend/CLAUDE.md`; the same script checks it).

## 2. Who may call it
Authentication happens before the route (`backend/backend/actor.py` sets `g.actor`: a session, an API token, or
nobody). Routes then use the decorators and helpers of `backend/backend/api/auth.py`:
- `@login_required`: a signed-in user; with a token, writes need the `act` scope (reads: `read`); with `?project=`,
  checks the user can read that project. Add `@reads_only` below it for a POST that changes nothing.
- `@admin_required` (admins, tokens need `admin`), `@session_required` (no tokens: for what creates credentials),
  `@authenticated` (any credential, the route checks the rest).
- **On the project of the object you loaded** (not only the `?project=` the client chose):
  ```python
  if forbidden := require_project_access(None, obj.project_id, 'runs.act'):
    return forbidden
  ```
  Permissions and the role/token scope each needs: `PERMISSIONS` in `backend/backend/access/policy.py`
  (`project.read`, `runs.act`, `milestones.write`, `collections.write`, `project.history`, `project.access`...).
- Errors are JSON `{"error": <for people>, "reason": <for programs>}`. Reasons that `qa` reads are in `Reason`,
  `qaboard/conventions.py`: add new ones there, on both sides at once.
- It starts a process, a task, a CI job or a request a project chose: admins can turn that off
  (`backend/backend/server_actions.py`). Start with `if refused := server_actions.refusal('<action>'): return refused`
  and list the function in `GATES` there (or in `NOT_GATED` with why): `backend/tests/test_server_actions.py` checks it.
- Endpoints open without sign-in (`PUBLIC_ENDPOINTS`), what `qa` sends results to (`INGEST_ENDPOINTS`) and what a
  batch's own token may call (`BATCH_TOKEN_ENDPOINTS`, and read: `BATCH_TOKEN_READS`) are lists in `actor.py`: touch
  them only on purpose. A read `qa` or the SDK does during a run must be in `BATCH_TOKEN_READS`, or batches get 403. What
  `qa mcp`'s tools call is in `MCP_TOKEN_ENDPOINTS` (`backend/tests/test_oauth.py` checks it).
- `backend/tests/test_security.py` reads the code: a route that mentions a project, a run, a batch, a commit or a milestone
  calls one of the checks (`PROJECT_CHECKS` there), or is in `UNCHECKED_PROJECT_ROUTES` with why.
- Browser sessions can't write cross-site (`actor.py`): nothing to do, but don't make a write a GET.

## 3. The audit event
An endpoint or job that runs code, deletes or changes something records who did what (root `CLAUDE.md`):
```python
from backend.audit import audit            # api/ modules; system_audit(...) for scripts and jobs without a user
audit('collection.create', 'collection', collection.id, name, project_id=project_id, meta={...})
db_session.commit()                         # the event is saved with the change, in the same transaction
```
Signature: `audit(action, target_type, target_id, target_label, project_id=, changes=, meta=)`;
`backend.audit.diff()` and `capped()` help build `changes` and labels. Secrets in `meta` are redacted.
- Register the action in `ACTIONS` in `backend/backend/audit_actions.py`: `'category.verb': Action("Did something",
  'category', project=True)` (`project=True`: members see it in the project's audit log). Label: a sentence without
  subject, capitalized, no final period. Categories: `CATEGORIES` there.
- A route that changes things but must not be audited (ingest, read-only POSTs): add `'file.py:function': "why"`
  to `NOT_AUDITED` there. If the event is recorded in a model method the test can't follow: `AUDITED_IN_METHODS`.
- The web app reads labels from `/api/v1/audit/actions` and shows `meta` as details: no frontend change.
- `backend/tests/test_audit_actions.py` (reads the code, no app or database) fails on an action missing from
  `ACTIONS`, a POST/PUT/PATCH/DELETE route in `api/` that neither calls `audit()` (itself or through the functions
  it calls, a few levels deep, not through methods) nor is in `NOT_AUDITED`, and stale `NOT_AUDITED` entries:
  ```bash
  cd backend && uv run python -m pytest -q -p no:cacheprovider tests/test_audit_actions.py
  ```
  Jobs aren't scanned for coverage: check yourself that they record their event.

## 4. Tests
- Unit tests in `backend/tests/test_<area>.py`, with the database mocked: follow `backend/tests/TESTING.md` (call
  the handler directly in `dummy_app.test_request_context()`, no `test_client()`, no global `@patch`, import the
  route module inside the test). Copy a working test of a neighbouring endpoint.
  ```bash
  cd backend && uv run python -m pytest -q -p no:cacheprovider tests/test_<area>.py
  ```
- Real SQL, permissions end to end, audit events written: `backend/integration_tests/` (e.g. `test_audit_events.py`,
  `test_access.py`), the real app on a PostgreSQL they create. With the dev server up (skill `dev-server`: it gives them
  PostgreSQL and Redis; without Redis each test waits tens of seconds):
  ```bash
  eval "$(uv run tests/scripts/dev.py env)"
  cd backend && uv run python -m pytest -q -p no:cacheprovider integration_tests/test_<x>.py
  ```
- **Two of them know every route and setting, and are what new ones fail on in CI.** Run them:
  - `integration_tests/test_access_matrix.py` calls every route as people who must be refused. A new route is taken for a
    project's: list it in the tables at the top when it's public, about the caller only, readable by viewers, owners' or
    admins'. Its generic request (`request_for`, with the fixture's ids) must reach the check, not fail on a missing field first.
  - `test_settings_list` in `integration_tests/test_admin.py` lists every setting's key.
- Changed code in `qaboard/` too? `uv sync --reinstall-package qaboard` in `backend/` first (its venv has a copy).

## 5. Change together (root `CLAUDE.md`)
- An endpoint `qa` or the SDK calls (results, progress, files, batches): `tests/test_active_run.py`'s `FakeServer`
  answers like it; change both. What `qa` sends is built in `qaboard/payloads.py`.
- New refusal reasons: `Reason` in `qaboard/conventions.py` (and `qaboard/http_client.py` if `qa` acts on it).
- Public HTTP API (reading results, tuning...), and every route of the admin pages, projects' settings, storage and
  accounts: `backend/backend/openapi.yaml` (`backend/tests/test_openapi.py` checks the ones under `DOCUMENTED_PREFIXES`, or
  say why not in `NOT_DOCUMENTED`); if people script it, `website/docs/http-api.mdx`; if it changes how a server is set up,
  `skills/qaboard-server-setup/`. A new or changed field of an answer: `uv run tests/scripts/api_types.py`, the web app's types come from it.
- Local changes, reference branch, file formats: the other pairs listed there.
- A metric: `backend/backend/monitoring.py`, listed in `website/docs/backend-admin/monitoring.mdx` (`backend/CLAUDE.md`).

## 6. Docs and release notes
- Admin-facing (settings: `settings.mdx`, jobs, audit actions worth mentioning): `website/docs/backend-admin/`.
- Users see it in the web app: its `website/docs/user-guide/` page. New qaboard.yaml keys or `qa` options: `skills/`.
- A release note if users, integrators or admins notice the change: skill `release-notes`.

## 7. Before pushing
```bash
uv run ruff check backend qaboard
cd backend && uv run python -m pytest -q -p no:cacheprovider tests
```
Then skill `ship-pr`.
