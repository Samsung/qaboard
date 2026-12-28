# CLAUDE.md
Guidance for coding agents in this repository. Each top-level directory with its own rules has a `CLAUDE.md`, loaded
when you work on its files: read it before changing code there.

QA-Board is a self-hosted quality tracking platform: every commit's outputs and metrics next to a reference's, with
advanced viewers, reviewed by people and coding agents alike (positioning: "Positioning" in `website/STYLE.md`).
The `qa` CLI / SDK runs user code and sends results; the backend stores them in PostgreSQL; the web app shows them.

## Repository map
| Directory | What | Rules |
|---|---|---|
| `qaboard/` | Python package: the `qa` CLI (Click), the SDK (`qaboard.start_run()`), runners | `qaboard/CLAUDE.md` |
| `backend/` | Flask API (uWSGI), PostgreSQL (SQLAlchemy, Alembic in `backend/backend/alembic/`), a jobs worker. Tests in `backend/tests/` and `backend/integration_tests/` | `backend/CLAUDE.md` |
| `webapp/` | React SPA served by nginx, and the standalone viewers | `webapp/CLAUDE.md` |
| `website/` | Docusaurus docs site and the release notes | `website/CLAUDE.md` |
| `deployments/`, `charts/qaboard/` | Compose env files and `deploy.py`; the Helm chart. Sites' overlays, runbooks and docs pages are in their own repositories | `deployments/CLAUDE.md`, `charts/CLAUDE.md` |
| `services/` | Images and config of the infrastructure: nginx, db, cantaloupe (IIIF image server), embeddings (the model of smart search)... | nginx: `services/nginx/CLAUDE.md` |
| `tests/` | Python tests of `qaboard/`, `scripts/`, nginx's config; `tests/fixtures/` are shared with the web app's tests | |
| `skills/` | Skills for agents working in *users'* projects (`skills/README.md`). The ones for this repository: `.claude/skills/` | |
| `examples/`, `docs-media/` | Demo projects whose history feeds the demo server; the pipeline that captures the docs' screenshots | `README.md` in each |
| `docs/` | Design docs, RFCs, to-do lists (see below) | |
| `qatools/` | Backward-compatibility alias (`import qatools`) | |

## Setup
Python with `uv` (the backend needs 3.11+; CI tests `qa` on 3.11 and 3.14), `npm` for the web app, `yarn` for the website.
```bash
uv sync --extra dev                                     # qaboard and the dev tools; in backend/: uv sync
uv run scripts/dev.py up && uv run scripts/dev.py seed  # a server with sample data, without Docker: skill dev-server
docker compose -f docker-compose.yml -f development.yml up -d   # the full stack (nginx, cantaloupe...)
```

## CI and tests
CI (`.github/workflows/ci.yaml`, helper scripts in `.github/scripts/`) runs the jobs a change needs: the `changes` job
maps files to jobs in `.github/scripts/ci_changes.py`, the only mapping; `uv run .github/scripts/ci_changes.py` shows
what your branch runs. Master, releases and workflow_dispatch run every job. On branches, `quickstart`, `helm-e2e` and
`kubernetes-runner-e2e` run only for changes to what they protect, or with the `run-e2e` PR label: when your change
can break them otherwise, run them locally (`docs/ci.md`) or add the label. `ci-ok` sums up the jobs: a new one needs
an output of `changes`, an `if:` on it, and a place in `ci-ok`'s `needs`.
```bash
uv run green tests                                      # qaboard tests (unittest, green runner)
uv run ruff check backend qaboard && uv run ty check    # lint; types of qaboard/
uv run ty check --project backend                       # types of backend/, once `uv sync` ran there
cd backend && uv run python -m pytest -q -p no:cacheprovider tests   # needs C headers: backend/tests/TESTING.md
cd webapp && npm run lint && npm run typecheck && npm test -- --run  # oxlint, tsc, vitest
cd webapp && npm run build && npm run e2e               # Playwright, on the production build
uv run website/release-notes/release_notes.py check --strict
```
Iterate on the tests your change touches (`uv run green tests.test_config`, `pytest tests/test_<area>.py` in `backend/`,
`npx vitest run src/viewers/series` in `webapp/`), then run the suites once before you push: each takes minutes.
CI runs the tests in a random order: replay one from its seed with `docs/ci.md`.
From change to pull request (what each job runs, `gh api`, reading `ci-ok`, merge conflicts): skill `ship-pr`. A hook
(`.claude/settings.json`) lints each file you edit with oxlint or ruff.

## Rules that apply everywhere
- **Release notes in the same PR as any user-visible change** (web app, `qa` CLI, qaboard.yaml, server/admin): edit the
  feature's bullet rather than append, in the note being written: the newest `website/release-notes/YYYY-MM.md` with
  `draft: true`, often months ahead of the calendar. Skip refactors, CI-only and typo changes. Skill `release-notes`.
- **Docs in the same PR**: a change to how people use the web app updates its `website/docs/user-guide/` page; a change
  to qaboard.yaml keys, `qa` options or the `Run` object also updates `skills/` (CI checks their docs links).
- **Audit log**: an endpoint or job that runs code, deletes or changes something records an `audit(...)` event,
  registered in `backend/backend/audit_actions.py` (or listed in `NOT_AUDITED` with why). Skill `new-endpoint`.
- **The repo and website are public**: no internal hostnames, paths, emails, people, commit shas or ticket ids in
  `website/` or release notes. What's about one site (docs pages, runbooks, overlays) goes in that site's repository.
- **Attribution**: end commits and PR descriptions with the attribution lines your session gives. Never put a model
  name in commits or code.

## Change together
Pieces in different directories that must agree. The modules' docstrings say what each side does.
- **File formats read in Python and in the web app**, tested on the same fixtures:

  | Python | Web app (`webapp/src/viewers/`) | `tests/fixtures/` |
  |---|---|---|
  | `qaboard/benchmarks.py` | `benchmarks/parse.js` | `benchmarks/` |
  | `qaboard/series.py` | `series/series.js` | `series/` |
  | `qaboard/media.py` | `media/media.js` | `media/` |
  | `qaboard/events.py` | `events/events.js` | `events/` |
  | `qaboard/trajectories.py` | `slam/poses.js` | `trajectories/` |
  | `qaboard/junit.py`, `test_reports.py` | `junit/parse.js`, `formats.js` | `junit/`, `test-reports/` |
  | the file names they read metrics from | `fileTypes.js` | `file-types.json` |
- **The metrics shown first**: `qaboard/key_metrics.py` (emails, lists of batches, `qa mcp`) / `webapp/src/keyMetrics.js`,
  tested on `tests/fixtures/key-metrics.json`. What owners choose (`project_settings.metrics`) wins: `with_key_metrics` in both.
- **Which way is better, guessed from metrics' names** when nobody says it: `qaboard/metric_directions.py` (server, gate, emails,
  `qa mcp`) / `webapp/src/metricDirections.js`, tested on `tests/fixtures/metric-directions.json`. Always with `direction_guessed`.
- **Which changes are too small to matter**: `qaboard/tolerance.py` (comparisons, the gate's words, `qa mcp`) /
  `webapp/src/utils/tolerance.js`, tested on `tests/fixtures/tolerance.json`.
- **Which reference run a run is compared with**: `matching_output` in `backend/backend/compare.py` / `webapp/src/matching/match.js`, tested on
  `tests/fixtures/matching.json`, with `api/export_to_folder.py` and `qaboard/bit_accuracy.py` (`--reference-match closest`).
- **How runs make one number** (a metric's `aggregation`, else the average): `aggregation_of` in `qaboard/metrics.py` /
  `summary_aggregation` in `webapp/src/utils/compare.js` and `webapp/src/trends/model.js`, tested on
  `tests/fixtures/metrics-compare.json`. The gate's own default is the median (`aggregate_of`, `qaboard/gate_checks.py`).
- **What a gate rule says and which keys it has**: `qaboard/gate_config.py` (`qa gate`, and the server's checks of the owners' rules) and
  `gate_sentences.py` (`--explain`) / `webapp/src/projectAdmin/rules.js`, tested on `tests/fixtures/gate-sentences.json`. A new key also goes in
  `qaboard/schemas/`, `openapi.yaml`, `website/docs/quality-gate-reference.mdx` and `skills/`. Design: `docs/rfcs/gate-like-with-like.md`.
- **Reference branch** (`project.reference_branch`, else the repo's default branch sent as `git.default_branch`, else
  `main`): `backend/backend/reference_branch.py`, `reference_branch_of` in `webapp/src/defaults.js`,
  `reference_branch()` in `qaboard/config.py`.
- **Endpoints `qa`, the SDK or `qa mcp` call**: the tests' fake servers answer like them, `FakeServer` in
  `tests/test_active_run.py` and `tests/fake_qaboard.py` (`qa mcp`; also `/api/v1/config`).
- **What `qa` and the SDK send with results**: built only in `qaboard/payloads.py`. Local changes
  (`qaboard/local_changes.py`): the server drops the fields `backend/backend/local_changes.py` doesn't know;
  `webapp/src/components/LocalChanges/` shows them.
- **Whether a run misses its targets**: `qaboard/targets.py`, used by `qa` and by `backend/backend/missed.py`, which saves it
  (`outputs.missed`).
- **Refusal codes** (`Reason`) and the names agents' exports use (`EXPORT_ROOT_NAME`, `ExportFailure`):
  `qaboard/conventions.py`, imported by the backend.
- **Exports agents write**: `qaboard/export_agent.py` / `backend/backend/export_agents.py` and `api/export_agents.py`.
- **`qa api`** lists endpoints from `backend/backend/openapi.yaml`: a new admin or settings endpoint is documented there,
  and in `skills/qaboard-server-setup/` when it changes how a server is set up.
- **The app of `qa mcp`** (`webapp/src/mcp-app/`) shows what `qaboard/evidence.py` and `evidence_files.py` answer (`data.view`, `read_output`, `read_files`).
  The server gives the app and people install `qa`, so their versions differ: the app shows what it doesn't know as text.
- **`/api/v1/config`'s `storage` and `exports`** (do people share the server's folders, where can they export):
  `backend/backend/storage.py` and `offered()` in `export_destinations/` / `useSharedPaths` and `useExportDestinations`
  in `webapp/src/hooks.js`, with defaults for servers that don't say.
- **Inputs in buckets**: the path the server names them by, `/qaboard-bucket-inputs/<bucket>/<key>`, is also built or read
  by `input_file_path` (`webapp/src/utils/paths.js`) and `docs-media/demo/local-stack/fileserver.py`; `qaboard/bucket_inputs.py`
  calls `backend/backend/api/input_buckets.py`. Design: `docs/design/bucket-inputs.md`.
- **What a folder input is** (240 frames, 4 cameras) and the picture that shows it: `qaboard/input_folders.py`, for the
  server (`backend/backend/input_folders.py`: disks and buckets) and the previews `qa` sends (`qaboard/input_previews.py`).
  Said to the web app in the thumbnails' `X-QABoard-Folder` header: `webapp/src/inputs/folders.js` has a word per kind.
- **Tiles from the images' values**: `backend/backend/api/value_tiles.py` / `webapp/src/image-viewer/serverTiles.js` (tile
  size, codes of differences), `metrics.js` (`AGGREGATIONS`), `adjustments.js` (the same tone, in the same order).
- **People's pages** (`/~alice`): `webapp/src/route_paths.js` / `is_valid_project_id` in `backend/backend/access/policy.py`,
  which keeps new project ids from starting with `~`.
- **Parameters projects describe** (`params(context)`): the contract is `qaboard/params_contract.py`, for `qa batch --params`, the
  server (`api/tuning_params.py`, `params_answers.py`) and agents (`qaboard/agent.py` / `backend/backend/params_agents.py`), read by
  `webapp/src/components/tuning/params.js`. How many runs a tuning starts: `TunedParameters` / `count_partial_runs`. Example: `examples/tuning-params`.
- **Links the web app opens filled in**: Run tests (`?prefill=`), from `prepare_tuning` in `qaboard/evidence_work.py` to
  `webapp/src/components/tuning/prefill_link.js`; the Runs page's URL keys, `webapp/src/runs/state.js` / `_runs_page` in
  `qaboard/results.py`.
- **nginx's config**, copied by hand in the Helm chart: `services/nginx/CLAUDE.md`.
- **Text and roles in the web app**: the Playwright tests (`webapp/e2e/`) and the docs' screenshots (`docs-media/shots/`)
  find elements by them. Grep both when you reword or move something: unit tests don't catch it.

## Design docs, to-do lists
- Design: `docs/design/` (ingest/upload/SDK, people's pages, buckets projects bring, storage quotas, Kubernetes runner, logged media, user management, a host for users' files, smart search of inputs, inputs in buckets, robots' recordings...), `docs/rfcs/`
  (SDK runs, local changes, ...). Read the relevant one before changing a subsystem.
- Plans: `docs/quality-ledger-plan.md` (noise, the gate, the decision record), `docs/evals-and-reviews-plan.md`
  (LLM evals, trials, blind reviews by several people), `docs/data-plan.md` (inputs, collections, annotations,
  lineage: what belongs in QA-Board).
  `docs/no-shared-storage-audit.md` (what still assumes a shared storage, for a cloud instance; exports without one).
- **To-do lists**: `docs/todo/`, a file per area (security, backend, cli-sdk, inputs, storage, runners, webapp, deployments,
  docs), each with the same sections: **To fix** (anyone can take it), **To decide** (the owner's call: ask, don't pick),
  **To check** (never tried on the real thing), **Waiting** (blocked outside), **Known limits** (accepted: read them before
  you change the code around). Add what you find but don't fix; delete what you fix in the same PR. Rules:
  `docs/todo/README.md`.
