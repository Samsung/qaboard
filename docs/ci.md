# CI: which jobs run, and the end-to-end tests on your computer

`.github/workflows/ci.yaml` starts with a `changes` job: `.github/scripts/ci_changes.py` decides which jobs the
change needs, and the run's summary says why. The mapping of files to jobs is in that script, nowhere else.

| Event | Jobs |
|---|---|
| push to `master`, release, `workflow_dispatch` | every job (a push to master with only docs: none, as before) |
| push to another branch, pull request from a fork | the jobs whose inputs changed since the branch left master |
| a change to `ci.yaml` or `ci_changes.py` | every job |
| docs only (`docs/`, `drafts/`, `*.md`, but not `website/release-notes/`) | none |

The end-to-end jobs (`quickstart`, `helm-e2e`, `kubernetes-runner-e2e`) run on branches only for changes to the
systems they protect (the chart, the Dockerfiles, the Kubernetes runner, the demo data...), or with the **`run-e2e`**
label on the pull request. A push reads the label when it starts: after adding it, re-run the CI workflow, or
push again. To run everything on a branch: Actions > CI > Run workflow.

To see what your branch needs (commits and uncommitted files, compared with `origin/master`):

```bash
uv run .github/scripts/ci_changes.py
```

**When your change can break what an end-to-end job protects, and it didn't run, run it on your computer or add the
`run-e2e` label.** Master runs them all before it publishes images: a failure there blocks the next release.

## Required check

Branch protection requires one check, **`ci-ok`**: it passes when every job passed or wasn't needed, and fails
when one failed or was cancelled. Don't require the other jobs: a job that doesn't run never reports, and its check
would wait forever. Our branches' pull requests get CI from the push; their `pull_request` run reports
`ci-ok (CI runs on push)`, which isn't required.

## Running the jobs locally

From the repository's root. The end-to-end jobs need docker, and kind, kubectl and helm for Kubernetes.

- **python**: `uv sync --extra dev`, then `green tests`, `uv run ruff check backend qaboard`, `uv run ty check` (both configured in `pyproject.toml`),
  `uv run ty check --project backend` (configured in `backend/pyproject.toml`; needs the backend's environment, `uv sync` in `backend/`),
  `uv run website/release-notes/release_notes.py check --strict`. (The sites' packages and their tests live in the site
  repositories, qaboard-site-sirc and qaboard-site-dsk: their CI checks them against the qaboard commit they deploy with.)
  To find tests that depend on each other or on time: `uv run python .github/scripts/shuffled_tests.py --repeat 3`
  (`--load 4` alongside busy processes; a failure prints the seed to run again with `--seed`)
- **webapp**: `cd webapp && npm ci && npm run lint && npm run typecheck && npm test -- --run && npm run build && npm run e2e`
  (the first time: `npx playwright install chromium`). `E2E_BROWSERS=firefox,webkit npm run e2e` runs the Playwright tests in other browsers, which CI
  doesn't, on purpose: `tests/realworld/browsers/run.sh --e2e` has them, in Playwright's image. CI runs it in 4 parallel parts: the unit tests in 2 shards
  (`--shard=1/2`, `--shard=2/2`), and the Playwright tests in 2 shards (`npm run e2e -- --shard=1/2`), the first with lint, types and the app of `qa mcp` in an MCP
  Apps host (`tests/mcp_app/README.md`).

### While you work: the tests your change needs

The whole suites take minutes (Python: about 1.5 min in 4 processes; the web app: about 3.5 min on 4 cores). Run
what your change touches first, then everything once before you push:

```bash
uv run green tests.test_config tests.test_cli                       # some Python modules (green runs them in parallel)
uv run python .github/scripts/shuffled_tests.py tests.test_config   # the same, in a random order
cd webapp && npx vitest related --run src/defaults.js src/viewers/series/series.js   # the tests that import these files
cd webapp && npx vitest run --changed origin/master                  # the tests of every file your branch changed
cd backend && uv run python -m pytest -q -p no:cacheprovider tests/test_milestones.py
```

## Tests in a random order

CI runs the tests in a random order, so that a test that depends on another fails in the pull request that adds it:
the `python` job on Python 3.14 runs `shuffled_tests.py` (the shuffled tests dealt to 4 processes, `--jobs 4`, and it
fails if the tests leave files in the checkout) instead of `green`, and the `webapp` job runs vitest with
`--sequence.shuffle`. The seed is the run's id modulo 100000: a re-run of the job gets the same order. The log prints
it (`--- seed N` for Python, `vitest seed: N` for the web app); to get the same order on your computer:

```bash
uv sync --extra dev --extra celery --extra dask --extra kubernetes --extra dask-kubernetes --extra mlflow  # as the 3.14 job
uv run python .github/scripts/shuffled_tests.py --seed N --jobs 4        # add --failfast; --jobs 1 for one process
cd webapp && npm test -- --run --sequence.shuffle --sequence.seed=N --shard=K/2   # add a file's name to run only it
```

A test that fails in some orders only usually reads state an earlier test left: in Python a module global of `qa`
(`docs/todo/cli-sdk.md`), in the web app a module-level store or registry (reset after each test by
`webapp/src/setupTests.js`: register new ones with `resetAfterEachTest`, `webapp/src/testState.js`).
- **helm**: `helm lint charts/qaboard -f charts/qaboard/quickstart.yaml`, then (kubeconform 0.7.0 on your PATH)
  `python3 .github/scripts/validate_chart.py --cache ~/.cache/kubeconform charts/qaboard charts/qaboard/ci/*.yaml charts/qaboard/quickstart.yaml`.
  It tries again only when the download of a schema fails
- **backend**: its tests, in its image, on docker-compose.yml's PostgreSQL and on 12. On your computer, without docker: `backend/CLAUDE.md`.
  As CI does, after `QABOARD_VERSION=dev docker compose build backend` (another PostgreSQL: `export QABOARD_POSTGRES_VERSION=12`, with other volumes: `COMPOSE_PROJECT_NAME=pg12`):
  ```bash
  ./deployments/deploy.py deployments/production.env compose up -d --wait db redis
  ./deployments/deploy.py deployments/production.env compose run --rm --no-deps -e BACKEND_TEST_MODE=no-mock \
    -e QABOARD_TEST_DATABASE_URL=postgresql://qaboard:password@db:5432/qaboard backend python -m pytest -q -p no:cacheprovider -n 4 integration_tests
  ```
- **docker**: `QABOARD_VERSION=dev docker compose build`, `./deployments/deploy.py deployments/production.env up --no-pull --init`,
  then `uv run --frozen python .github/scripts/uploads_e2e.py http://localhost:5151 --create-admin '...'` (the command is in its docstring)
- **kubernetes-runner-e2e** (creates and deletes its own kind cluster):
  ```bash
  uv sync --locked --extra kubernetes
  python3 .github/scripts/kubernetes_runner_e2e.py --python "$PWD/.venv/bin/python"
  ```
- **helm-e2e**: the chart's quickstart on kind with images of your checkout (the job's `Quickstart` step), then the
  commands in the docstring of `.github/scripts/helm_e2e.py`:
  ```bash
  kubectl port-forward svc/qaboard-proxy 5151:80 &
  uv run --frozen python .github/scripts/helm_e2e.py http://localhost:5151
  uv run --frozen python .github/scripts/helm_e2e.py http://localhost:5151 --kubernetes  # after the helm upgrade it shows
  ```
- **quickstart**: with images of your checkout (`QABOARD_IMAGE`, `QABOARD_VERSION`) and a demo-data image
  (`.github/scripts/demo_data_fixture.sh "$QABOARD_IMAGE:demo-data-$QABOARD_VERSION"`), start
  `deployments/quickstart/compose.yml`, then `uv run .github/scripts/demo_data_e2e.py http://localhost:5151`

## Actions

Workflows name actions by their commit, with the version as a comment (`actions/checkout@<sha> # v7.0.1`): a tag can be
moved to other code, which would run with our jobs' tokens. A test checks it. To pin an action you add, or update them
all, use [pinact](https://github.com/suzuki-shunsuke/pinact) and read what changed:

```bash
pinact run            # tags to commits
pinact run --update   # latest versions
```

## Keep it fast

A run takes as long as its longest job (`docker`, then `webapp`; on master, `helm-e2e`). What made it slow before:
- **Steps one after the other in one job** that don't need each other: give them a job, with its files in `ci_changes.py`.
  Not too many: runners start a limited number of jobs at a time, for all the branches.
- **Saving the images' layers in the cache**: 15 to 90 s at the end of the `docker` job's build. Branches read master's, and only
  save theirs when they change the dependencies or a Dockerfile (`IMAGE_CACHE` in `ci_changes.py`).
- **Ubuntu's mirror**, slow at times (18 minutes once for a few fonts): don't install packages the runners' image has
  (`.github/scripts/install_chromium.sh`).
- **The integration tests' cleanup**, after each of 1,500 tests: `empty_tables()` in `backend/integration_tests/conftest.py`.
- **`*ByRole` queries** in the web app's tests: jsdom computes the style of each element. Its version matters: 29.1
  is about twice as fast as 28 on our biggest files (30 and later: `docs/todo/webapp.md`).
- Runners' CPUs differ: the same tests take up to twice as long. Compare several runs, or on one computer.

## Changing the mapping

Edit `JOBS` in `.github/scripts/ci_changes.py`, and its cases in `tests/test_ci_changes.py`. When in doubt, run the
job: a file the mapping doesn't know runs the Python tests. A new job in `ci.yaml` needs an output of `changes`,
an `if:` on it, and a place in `ci-ok`'s `needs` (the test checks it).

The sites' pipelines (in their site repositories, e.g. SIRC's `sirc/qaboard.gitlab-ci.yml`, set as the mirror's
`ci_config_path`): merge requests skip `lint`, `type-check` and `webapp-tests` when they don't change their
inputs; their default branch, which deploys, runs everything. Its `unit-tests` check asks this mapping
(`ci_changes.py --check python`): off the default branch, a change the Python tests don't read (the web app, the
chart...) runs none. The tests that send real jobs
to LSF (`QA_TESTS_LSF=1`, `tests/sample_project.py`) run on master, and elsewhere only for changes to what they
protect (`SITE_CHECKS["lsf"]`, `--check lsf`); without them the sample projects' copies stay off the NFS checkout.
