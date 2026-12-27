# CLAUDE.md
Guidance for coding agents in this repository. Each top-level directory with its own rules has a `CLAUDE.md`, loaded
when you work on its files: read it before changing code there.

QA-Board is a self-hosted quality tracking platform: every commit's outputs and metrics next to a reference's, with
advanced viewers, reviewed by people and coding agents alike (positioning: "Positioning" in `website/STYLE.md`).
The `qa` CLI / SDK runs user code and sends results; the backend stores them in PostgreSQL; the web app shows them.

## Repository map
| Directory | What | Rules |
|---|---|---|
| `qaboard/` | Python package: the `qa` CLI (Click), the SDK (`qaboard.start_run()`), runners. Tests in `tests/` | `qaboard/CLAUDE.md` |
| `backend/` | Flask API (uWSGI), PostgreSQL (SQLAlchemy, Alembic in `backend/backend/alembic/`), a jobs worker. Tests in `backend/tests/` | `backend/CLAUDE.md` |
| `webapp/` | React SPA served by nginx, and the standalone viewers | `webapp/CLAUDE.md` |
| `website/` | Docusaurus docs site and the release notes | `website/CLAUDE.md` |
| `deployments/`, `charts/qaboard/` | Compose env files and `deploy.py` (the sites' overlays live in their site repositories, e.g. qaboard-site-sirc); the Helm chart | `deployments/CLAUDE.md` |
| `services/` | Images and config of the infrastructure: nginx, db, cantaloupe (IIIF image server), vips, pgadmin, metabase, flower, embeddings (the model of smart search) | |
| `tests/` | Python tests of `qaboard/`; `tests/fixtures/` are shared with the web app's tests | |
| `skills/` | Skills for agents working in *users'* projects (`skills/README.md`) | |
| `examples/`, `docs-media/` | Demo projects whose history feeds the demo server; the pipeline that captures the docs' screenshots | `README.md` in each |
| `docs/` | Design docs, RFCs, warts, TODO (see below) | |
| `qatools/` | Backward-compatibility alias (`import qatools`) | |

## Setup
Python with `uv` (the backend needs 3.11+; CI tests `qa` on 3.11 and 3.14), `npm` for the web app, `yarn` for the website.
```bash
docker compose -f docker-compose.yml -f development.yml up -d   # full dev stack (SIRC: see deployments/CLAUDE.md)
uv sync --extra dev        # qaboard + dev tools; runner extras: --extra celery --extra dask --extra kubernetes --extra dask-kubernetes --extra mlflow; `qa mcp`: --extra mcp
cd webapp && npm install && npm start      # Vite dev server, proxies the API to localhost:5151
cd website && yarn install && yarn start   # docs site
```
Without Docker (e.g. cloud containers): `uv run scripts/dev.py up && uv run scripts/dev.py seed` runs the server with
sample data; skill `.claude/skills/dev-server/SKILL.md` (sign in, screenshots, integration tests' database).

## CI and tests
CI: `.github/workflows/ci.yaml` (jobs `python`, `webapp`, `docker`, `helm`, `quickstart`, `helm-e2e`,
`kubernetes-runner-e2e`, image/chart publishing), `website.yml`, `docs-media.yml`; helper scripts in `.github/scripts/`.
CI runs the jobs a change needs: the `changes` job maps files to jobs in `.github/scripts/ci_changes.py` (the only
mapping, tested by `tests/test_ci_changes.py`); `uv run .github/scripts/ci_changes.py` shows what your branch runs.
Master, releases and workflow_dispatch run every job. On branches, `quickstart`, `helm-e2e` and `kubernetes-runner-e2e`
run only for changes to what they protect, or with the `run-e2e` PR label: **when your change can break them, run
them locally (commands in `docs/ci.md`) or add the label.** `ci-ok` is the one required check: a new job needs an
output of `changes`, an `if:` on it, and a place in `ci-ok`'s `needs`.
```bash
uv run green tests                                      # qaboard tests (unittest, green runner)
uv run python .github/scripts/shuffled_tests.py --repeat 3   # in random order, in 4 processes (--jobs 1: one; --load N: under load), and checks they leave nothing in the checkout
uv run ruff check backend qaboard                       # lint (config: [tool.ruff] in pyproject.toml)
uv run ty check                                         # types of qaboard/ (config: [tool.ty])
cd backend && uv run python -m pytest -q -p no:cacheprovider tests   # needs C headers, see backend/tests/TESTING.md
cd webapp && npm run lint && npm run typecheck && npm test -- --run  # oxlint, tsc, vitest
cd webapp && npm run build && npm run e2e               # Playwright smoke tests on the production build
uv run website/release-notes/release_notes.py check --strict
```
Iterate on the tests your change touches, then run the suites once before you push (each takes minutes):
`uv run green tests.test_config`, `cd webapp && npx vitest related --run src/<changed files>` (or
`npx vitest run --changed origin/master`), `pytest tests/test_<area>.py` in `backend/`. More: `docs/ci.md`.
CI also checks that merged Alembic migrations are never changed (`.github/scripts/check_migrations.py`) and that
`backend/uv.lock` is up to date (`uv lock --check --directory backend`).
From change to pull request (CI checks, `gh api`, reading `ci-ok`, merge conflicts): skill `ship-pr`. A hook
(`.claude/settings.json`) lints each file you edit with oxlint or ruff.

## Rules that apply everywhere
- **Release notes in the same PR as any user-visible change** (web app, `qa` CLI, qaboard.yaml, server/admin): update
  the current month's `website/release-notes/YYYY-MM.md` (create it with
  `website/release-notes/release_notes.py draft YYYY-MM --write`), edit the feature's bullet rather than append, then
  run `release_notes.py check` and fix its warnings. Skip refactors, CI-only and typo changes. How to write them:
  `website/CLAUDE.md`, skill `release-notes`.
- **Docs in the same PR**: a change to how people use the web app updates its `website/docs/user-guide/` page; a change
  to qaboard.yaml keys, `qa` options or the `Run` object also updates `skills/` (CI checks their docs links).
- **Audit log**: an endpoint or job that runs code, deletes or changes something records an `audit(...)` event,
  registered in `backend/backend/audit_actions.py` (or listed in `NOT_AUDITED` with why). Details: `backend/CLAUDE.md`, skill `new-endpoint`.
- **The repo and website are public**: no internal hostnames, paths, emails, people, commit shas or ticket ids in
  `website/` or release notes. Site-specific pages: `website/site-docs/<site>/`; runbooks: `deployments/<site>/runbooks/`.
- **Attribution**: end commits and PR descriptions with the attribution lines your session gives. Never put a model
  name in commits or code.

## Change together
Pieces in different directories that must agree; each side's `CLAUDE.md` points back here.
- **Reference branch** (`project.reference_branch`, else the repo's default branch sent as `git.default_branch`,
  else `main`): `backend/backend/reference_branch.py`, `reference_branch_of` in `webapp/src/defaults.js`,
  `reference_branch()` in `qaboard/config.py`.
- **File formats read in Python and in the web app**, tested on the same fixtures:
  `qaboard/benchmarks.py` / `webapp/src/viewers/benchmarks/parse.js` (`tests/fixtures/benchmarks/`),
  `qaboard/series.py` / `webapp/src/viewers/series/series.js` (`tests/fixtures/series/`),
  `qaboard/media.py` / `webapp/src/viewers/media/media.js` (`tests/fixtures/media/`),
  test reports: `qaboard/junit.py` + `qaboard/test_reports.py` (go test -json, TRX, CTRF, TAP, Allure results) /
  `webapp/src/viewers/junit/parse.js` + `formats.js` (`tests/fixtures/junit/`, `tests/fixtures/test-reports/`).
- **Tiles from the images' values** (the image viewer's levels and difference): `backend/backend/api/value_tiles.py`
  computes them, `webapp/src/image-viewer/serverTiles.js` reads them (tile size, the log codes of differences, their
  aggregations `max` / `rms` / `mean`: `AGGREGATIONS` in `metrics.js`, sent by `viewers/images/QaboardImageViewer.jsx`) and
  `adjustments.js` `toneOf` / `filterPrimitives` apply the same tone in the same order; the playground fakes them.
- **File names the viewers recognize** (`webapp/src/viewers/fileTypes.js`) are the ones `qaboard/test_reports.py` and
  `qaboard/benchmarks.py` read metrics from (`tests/fixtures/file-types.json`).
- **The tests' fake server** (`tests/test_active_run.py`) answers like the real backend endpoints.
- **`qa api`** (`qaboard/api_command.py`) lists and describes endpoints from the server's `backend/backend/openapi.yaml`:
  a new setting or admin endpoint is documented there (test: `backend/tests/test_openapi.py`), and when it changes
  how a server is set up, in `skills/qaboard-server-setup/`.
- **Refusal codes**: `Reason` in `qaboard/conventions.py`, shared with the backend.
- **Exports agents write** (`qa agent run --export-to`): `qaboard/export_agent.py` (the agent: claim, plan, files,
  report) and `backend/backend/api/export_agents.py`, `backend/backend/export_agents.py` (the server). Their shared
  names (root names, file failure codes) are in `qaboard/conventions.py` (`EXPORT_ROOT_NAME`, `ExportFailure`).
- **Local changes** (`data.local_changes`): written by `qaboard/local_changes.py`, capped to known fields by
  `backend/backend/local_changes.py`, shown by `webapp/src/components/LocalChanges/`.
- **What `qa` and the SDK send with results** is built in one place: `qaboard/payloads.py`.
- **The app of `qa mcp`**: `webapp/src/mcp-app/` shows what `qaboard/evidence.py` answers (`data.view`, `read_output`'s
  content). The web app's build writes it (`build/mcp-app.html`), `qa mcp` gets it from the server (`fetch_app` in
  `qaboard/mcp_server.py`, which knows the page by its `<meta name="qaboard-mcp-app">`): a `qa` and a server of
  different versions meet there, so the app shows answers it doesn't know as text. Its check in an MCP host
  (`tests/mcp_app/`, CI's `webapp` job) runs the tools on `tests/fake_qaboard.py`, which answers like the backend
  and the image server (tokens for images: `backend/backend/tokens.py`, `services/nginx/cors`).
- **Whether people and runs share the server's storage** (`/api/v1/config`'s `storage`): sent by `backend/backend/storage.py`,
  read by the web app (`useSharedPaths` in `webapp/src/hooks.js`), `qaboard/doctor.py` and `tests/fake_qaboard.py`. With
  it, **where people export** (`exports.destinations`: folders where shared, else zips, or `storage.export_destinations`):
  `offered()` in `backend/backend/export_destinations/`, read by `useExportDestinations` (`webapp/src/hooks.js`,
  `exportDestinations` in `utils/paths.js`, the default of servers that don't say) and `tests/fake_qaboard.py`.
- **Inputs in buckets** (`database: s3://bucket/folder`, a bucket connected for `inputs`): the server names them by a
  path nothing is at, `/qaboard-bucket-inputs/<bucket>/<key>` (`backend/backend/bucket_inputs.py`), which the web app
  builds too (`input_file_path` in `webapp/src/utils/paths.js`) and the dev file server relays
  (`docs-media/demo/local-stack/fileserver.py`); `qaboard/bucket_inputs.py` asks `backend/backend/api/input_buckets.py`
  for listings and signed URLs. Design: `docs/design/bucket-inputs.md`.
- **People's pages** (`/~alice`): the route in `webapp/src/route_paths.js` and `is_valid_project_id(new=True)` in
  `backend/backend/access/policy.py`, which keeps new project ids from starting with `~`. Whose work `?user=` lists:
  `mine.strict_identity_of` (`backend/backend/mine.py`). Design: `docs/design/user-pages.md`.
- **Parameters projects describe** (`params(context)`): the contract is `qaboard/params_contract.py`, used by `qa batch --params`,
  the server (`backend/backend/api/tuning_params.py`) and agents (`qaboard/agent.py`, `kind: "params"`; server side:
  `backend/backend/params_agents.py`), and read by `webapp/src/components/tuning/params.js`. The `pending` of a `202`:
  `ProjectParams.jsx`. Its `blocks`, `label` and `flag` are for the simulation of a run (`webapp/src/simulation/`).
  Example project: `examples/tuning-params`.
- **Links that open Run tests / tuning filled in** (`?selected_views=tuning&prefill=<JSON>`): built by
  `prepare_tuning` in `qaboard/evidence_work.py`, read by `webapp/src/components/tuning/prefill_link.js`.

## Design docs, known warts, TODO
- Design: `docs/design/` (ingest/upload/SDK, people's pages, buckets projects bring, storage quotas, Kubernetes runner, logged media, user management, a host for users' files, smart search of inputs, inputs in buckets...), `docs/rfcs/`
  (SDK runs, local changes, ...). Read the relevant one before changing a subsystem.
- Plans: `docs/quality-ledger-plan.md` (noise, the gate, the decision record), `docs/evals-and-reviews-plan.md`
  (LLM evals, trials, blind reviews by several people), `docs/data-plan.md` (inputs, collections, annotations,
  lineage: what belongs in QA-Board).
  `docs/no-shared-storage-audit.md` (what still assumes a shared storage, for a cloud instance; exports without one).
- **Known warts**: `docs/warts.md`, by area (Security, Backend, CLI, SDK runs, Local changes, Logged media, Uploads,
  Runners, Webapp, Deployments). Add what you find but don't fix there, under its area.
- Site-specific leftovers: `docs/known-issues.md`. Docs to-dos: `docs/TODO.md`; web app follow-ups: `webapp/TODO.md`.
