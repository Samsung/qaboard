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
| `tests/` | Python tests of `qaboard/`, `tests/scripts/`, nginx's config; `tests/fixtures/` are shared with the web app's tests | |
| `tests/scripts/` | What developers run: the development server (`dev.py`), the web app's API types, which docs a change touches | |
| `tests/realworld/` | QA-Board on real servers (S3, job schedulers, browsers, GitLab...), a command per case: what unit tests' fakes can't prove. Run by hand, not in CI | `README.md` in each |
| `skills/` | Skills for agents working in *users'* projects (`skills/README.md`). The ones for this repository: `.claude/skills/` | |
| `examples/`, `docs-media/` | Demo projects whose history feeds the demo server; the pipeline that captures the docs' screenshots | `README.md` in each |
| `docs/` | Design docs, RFCs, to-do lists (see below) | |
| `qatools/` | Backward-compatibility alias (`import qatools`) | |

## Setup
Python with `uv` (the backend needs 3.11+; CI tests `qa` on 3.11 and 3.14), `npm` for the web app, `yarn` for the website.
```bash
uv sync --extra dev                                     # qaboard and the dev tools; in backend/: uv sync
# a server with sample data, without Docker: skill dev-server
uv run tests/scripts/dev.py up && uv run tests/scripts/dev.py seed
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
  feature's bullet rather than append, in the current month's `website/release-notes/YYYY-MM.md`, also once it's published as a
  preview. When it's full, group its bullets: don't open another month ahead. Skip refactors, CI-only and typo changes. Skill `release-notes`.
- **Docs in the same PR**: a change to how people use the web app updates its `website/docs/user-guide/` page; a change
  to qaboard.yaml keys, `qa` options or the `Run` object also updates `skills/` (CI checks their docs links). Before you
  finish, `uv run tests/scripts/docs_for_change.py` lists the pages, skills and examples your change may have made wrong: open them.
- **Audit log**: an endpoint or job that runs code, deletes or changes something records an `audit(...)` event,
  registered in `backend/backend/audit_actions.py` (or listed in `NOT_AUDITED` with why). Skill `new-endpoint`.
- **The repo and website are public**: no internal hostnames, paths, emails, people, commit shas or ticket ids in
  `website/` or release notes. What's about one site (docs pages, runbooks, overlays) goes in that site's repository.
- **Attribution**: end commits and PR descriptions with the attribution lines your session gives. Never put a model
  name in commits or code.

## Change together
Pieces in different directories that must agree. **Tests compare most of them, and say what else to change**: when you
change one side, run `uv run green tests.test_same_names tests.test_same_answers tests.test_change_together`,
`pytest tests/test_same_names.py tests/test_same_answers.py` in `backend/`, `npx vitest run src/__tests__/same` in `webapp/`.

- **Names and constants** (a metric's aggregations, runs' statuses, kinds of folder inputs, headers, export destinations,
  fields of links, tiles' sizes...): `tests/fixtures/same-names.json` has each value and every place it's written. A new one goes there.
- **The same answer computed in Python and in the web app**, tested on the same cases of `tests/fixtures/`. Add a case with your change:

  | | Python | Web app (`webapp/src/`) | `tests/fixtures/` |
  |---|---|---|---|
  | Benchmarks | `qaboard/benchmarks.py` | `viewers/benchmarks/parse.js` | `benchmarks/` |
  | Series | `qaboard/series.py` | `viewers/series/series.js` | `series/` |
  | Logged media | `qaboard/media.py` | `viewers/media/media.js` | `media/` |
  | Events | `qaboard/events.py` | `viewers/events/events.js` | `events/` |
  | Trajectories | `qaboard/trajectories.py` | `viewers/slam/poses.js` | `trajectories/` |
  | Binary files: what they may be, what changed in words, layouts, structs | `qaboard/binary.py`, `binary_diff.py` | `viewers/binary/` | `binary/` |
  | Tests' reports | `qaboard/junit.py`, `test_reports.py` | `viewers/junit/parse.js`, `formats.js` | `junit/`, `test-reports/` |
  | Files' names | what reads metrics from them | `viewers/fileTypes.js` | `file-types.json` |
  | Metrics shown first; what owners choose wins (`with_key_metrics`) | `qaboard/key_metrics.py` | `keyMetrics.js` | `key-metrics.json` |
  | Which way is better, guessed from names, always with `direction_guessed` | `qaboard/metric_directions.py` | `metricDirections.js` | `metric-directions.json` |
  | Changes too small to matter | `qaboard/tolerance.py` | `utils/tolerance.js` | `tolerance.json` |
  | Comparisons; how runs make one number (the gate's default is the median: `aggregate_of`, `qaboard/gate/checks.py`) | `backend/backend/compare.py`, `aggregation_of` in `qaboard/metrics.py` | `utils/compare.js`, `trends/model.js` | `metrics-compare.json` |
  | Which reference run a run is compared with; also `api/export_to_folder.py`, `qaboard/bit_accuracy.py` | `matching_output` in `backend/backend/compare.py`, `area_rank` in `qaboard/matching.py` | `matching/match.js`, `utils/runArea.js` | `matching.json` |
  | How the annotations a run used changed since its reference's run | `annotations_change` in `qaboard/run_annotations.py` | `utils/annotationsChange.js` | `annotations-change.json` |
  | What to call the region of its input a run is about | `area_labels` in `qaboard/matching.py` | `utils/runArea.js` | `area-labels.json` |
  | What a gate rule says, its keys. A new key also goes in `qaboard/schemas/`, `openapi.yaml`, `website/docs/quality-gate-reference.mdx`, `skills/`. Design: `docs/rfcs/gate-like-with-like.md` | `qaboard/gate/config.py`, `gate_sentences.py` | `projectAdmin/rules.js` | `gate-sentences.json` |
  | Which runs a filter keeps | `qaboard/filters.py` | `filter_batch` | `filters.json` |
  | The reference branch | `reference_branch()` in `qaboard/config.py`, `backend/backend/reference_branch.py` | `reference_branch_of` in `defaults.js` | `reference-branch.json` |
  | The Runs page's address | `_runs_page` in `qaboard/results.py` | `runs/state.js` | `runs-page.json` |
- **Endpoints `qa` calls** exist on the server and in the tests' fake servers (`FakeServer` in `tests/test_active_run.py`,
  `tests/fake_qaboard.py` for `qa mcp`): checked. That the fakes *answer* like the server isn't: change them with it.
- **nginx's server block**, for compose and in the Helm chart: checked. The rest: `services/nginx/CLAUDE.md`.
- **Texts the docs' screenshots look for** (`docs-media/shots/`): checked. The Playwright tests (`webapp/e2e/`) find
  elements by their texts and roles too: grep them when you reword or move something, unit tests don't catch it.

No test compares these:
- **What `qa` and the SDK send with results**: built only in `qaboard/payloads.py`. Local changes (`qaboard/local_changes.py`):
  the server drops the fields `backend/backend/local_changes.py` doesn't know; `webapp/src/components/LocalChanges/` shows them.
- **Whether a run misses its targets**: `qaboard/targets.py`, used by `qa` and by `backend/backend/missed.py`, which saves it
  (`outputs.missed`).
- **Refusal codes** (`Reason`) and the names agents' exports use (`EXPORT_ROOT_NAME`, `ExportFailure`):
  `qaboard/conventions.py`, imported by the backend. The exports: `qaboard/export_agent.py` / `backend/backend/export_agents.py`
  and `api/export_agents.py`.
- **`qa api`** lists endpoints from `backend/backend/openapi.yaml`: a new admin or settings endpoint is documented there,
  and in `skills/qaboard-server-setup/` when it changes how a server is set up.
- **What the server answers**: `openapi.yaml` (checked on real answers: `backend/integration_tests/test_openapi.py`) gives the web app
  its types, `webapp/src/api/schema.d.ts`. After you change a schema: `uv run tests/scripts/api_types.py`.
- **The docs' reference of `qa`** (`website/reference/qa-cli.json`) is made from its code, checked: `uv run tests/scripts/cli_reference.py`
  after you change a command, an option or its help.
- **The app of `qa mcp`** (`webapp/src/mcp-app/`) shows what `qaboard/evidence/answers.py` and `files.py` answer (`data.view`, `read_output`, `read_files`).
  The server gives the app and people install `qa`, so their versions differ: the app shows what it doesn't know as text.
- **`/api/v1/config`'s `storage` and `exports`** (do people share the server's folders, where can they export):
  `backend/backend/storage.py` and `offered()` in `export_destinations/` / `useSharedPaths` and `useExportDestinations`
  in `webapp/src/hooks/server.js`, with defaults for servers that don't say.
- **What a folder input is** (240 frames, 4 cameras) and the picture that shows it: `qaboard/input_folders.py`, for the
  server (`backend/backend/inputs/folders.py`: disks and buckets) and the previews `qa` sends (`qaboard/input_previews.py`).
- **Inputs in buckets**: `qaboard/bucket_inputs.py` calls `backend/backend/api/input_buckets.py`. Design: `docs/design/bucket-inputs.md`.
- **Levels applied to images' tiles**, the same tone in the same order: `backend/backend/api/value_tiles.py` / `webapp/src/image-viewer/adjustments.js`.
- **Parameters projects describe** (`params(context)`): the contract is `qaboard/params_contract.py`, for `qa batch --list-params`, the
  server (`api/tuning_params.py`, `params_answers.py`) and agents (`qaboard/agent.py` / `backend/backend/params_agents.py`), read by
  `webapp/src/components/tuning/params.js`. Example: `examples/tuning-params`.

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
