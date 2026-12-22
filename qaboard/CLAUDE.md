# qaboard/CLAUDE.md
The Python package: the `qa` CLI (`qa.py`, Click) and the SDK. Tests: `tests/` at the repo root (`uv run green tests`).
`qa`'s commands, options, `Choice` values and `QA_*` variables are an API (CI scripts, runners, the server's redo
commands): `tests/test_cli_surface.py` fails when they change. On purpose: `uv run python tests/test_cli_surface.py --update`,
commit `tests/cli_surface.json` with the change, and a release note when users see it.
Cross-directory rules ("Change together"): root `CLAUDE.md`.
Tests that run `qa` in the sample project use a committed copy in a temporary folder (`tests/sample_project.py`),
not `qaboard/sample_project/` itself: its runs, and this checkout's uncommitted changes, would leak into other tests.
The tests that send real jobs to LSF only run with `QA_TESTS_LSF=1` and `bsub` on the PATH; then the copy goes in
the checkout instead (LSF hosts don't see this machine's /tmp; `QA_TESTS_TMPDIR` overrides).
**Process-wide state**: a module-level variable or cache that a `qa` command or `start_run()` sets (a run's reporter,
what was said once, a refusal, an `lru_cache` of what depends on the cwd or environment) is reset by
`reset_process_state()` in `_testing.py`: add yours there, with a comment at the variable pointing to it. The tests'
in-process `qa` helpers call it; a test that runs `qa` code in-process without them calls it in `setUp` (and `addCleanup`).

## Logging
Diagnostics go to `logger = logging.getLogger(__name__)` (`logger.debug` for details, `info` for the steps `qa -v`
shows); what users must read stays `click.echo`/`secho`. Never configure handlers: only `qa`'s entry point does,
with `log_setup.setup()` (`-v`, `QA_LOG_LEVEL`, `--log-file`); as a library, `qaboard` adds a NullHandler only. No
tokens in log messages (handlers scrub them as a backstop); requests log through `http_client.log_response`.
Colors on terminals and in CI: `terminal.py`.

## Standalone modules
Projects import these from their code, so they import only the standard library (`TestIsolation` in each test file
checks it): `benchmarks.py` (+ `.metrics`), `flamegraphs.py`, `series.py`, `media.py` (+ numpy/PIL when the values
are theirs), `local_changes.py`, `system_metrics.py` (+ `.series`). The web app reads the same formats
(benchmarks, series, media): root `CLAUDE.md`.

## Runs from code (SDK)
- `qaboard.start_run()` creates runs from code that starts by itself (training loops, notebooks), without `qa run`:
  `active_run.py`. `plan_run()` says which run it would start (`qa --dryrun upload`). Without a qaboard.yaml it says
  once per project what it chose (`active_run.defaults_chosen`).
- Series it logs: `series.py`; media per step: `media.py` (*media.jsonl* and *media/*).
- `qaboard.runs(project=, experiment=, since=...)` and `qaboard.runs(<Runs page URL>)` read runs across commits
  (`results.py` `_project_runs`, `_runs_page`: the web app's `src/runs/state.js` writes the same URL keys).
  `experiment=` is the batch, slashes nest it; `run.log_link()` adds badges (`data.params.badges`).
- Design and what's left out: `docs/rfcs/python-sdk-runs.md`, next steps `docs/rfcs/python-sdk-runs-follow-ups.md`;
  user docs: `website/docs/logging-from-code.mdx`.

## Sending results
- What `qa` and the SDK send with results is built in `payloads.py` only.
- `qa` always shares results (`config.default_share`: not with `--offline`, without a server, or without the storage
  here). `--share` is a hidden no-op.
- Reference branch: `reference_branch()` in `config.py`, in sync with the backend and web app (root `CLAUDE.md`).
- `qa agent run --export-to`: `export_agent.py` talks to the backend's `api/export_agents.py` (root `CLAUDE.md`).
- **No shared storage needed**: without `storage` in qaboard.yaml (or `storage: upload`), `qa run` and `start_run()`
  save runs in the project's `output/` and send their files (`upload.py`) to the server's `QABOARD_UPLOAD_ROOT`.
- When the project connected a bucket (`docs/design/bring-your-own-bucket.md`), the uploader asks the server where
  each big file goes (`Uploader._plan`) and sends it there with `http_client.put_to_storage`: never with our token.
- `qa upload` (`upload_command.py`) is `start_run()` from the shell, for files other tools wrote; `junit.py` (with
  `test_reports.py` for go test -json, TRX, CTRF, TAP, Allure) and `benchmarks.py` read their metrics, by the file names the
  web app's viewers recognize.
- Everything a run tells the server besides its results (files, heartbeats): `reporting.py` `RunReporter`, used by
  `qa run` and `start_run()`. Runs report at least every 2 minutes, else the server fails them (`heartbeat.py`).
- Requests go through `http_client.py` (retries only when a call asks for them); a few older callers still use
  `requests` directly (`api.notify_qa_database` its thread's session; `qa batch` sends its runs from a few threads,
  `api.notify_runs`). Refusal codes: `conventions.py` `Reason`, shared with the backend.
- A run's files fetched from the server, and their cache: `run_files.py` (manifests for bit accuracy; `local_path`,
  behind `Run.local_path(name)`: the folder's file when mounted, else a copy in a cache kept under a size).
- A preview of the run's input, when the server's answer to the run's start asks for one (it doesn't read the file):
  `input_previews.py`, sent from a thread by `RunReporter.send_input_preview`. Made by the site's thumbnail
  decoders (`thumbnails.py`: the entry points the server uses too, and `from_pixels`), else by Pillow.
- **Inputs in buckets** (`bucket_inputs.py`, standard library only at import): a database named `s3://bucket/folder` is a
  local folder for the rest of `qa` (a mount, `inputs.mounts` / `$QABOARD_INPUTS_MOUNTS`, else the cache,
  `inputs.cache` / `$QABOARD_INPUTS_CACHE`): resolve databases with `bucket_inputs.location(x) or Path(x)`, never
  `Path(url)`, and send `name_of(database)`. `qa batch` globs the server's listing, `qa run` fetches its input.
  Server side: `backend/backend/bucket_inputs.py`; design: `docs/design/bucket-inputs.md`.
- `tests/test_active_run.py` has a fake server that answers like the real endpoints: change them together.
- Design and decisions: `docs/design/ingest-upload-sdk.md` (what's left: §3); limits: `docs/todo/storage.md`.

## MCP server
`qa mcp` (`mcp_server.py`, the `mcp` extra) serves read-only MCP tools shaped for tasks, not one per
endpoint: compare with the reference, failures grouped by error, outputs next to the reference's, metrics over
commits, the person's own work and links to start tunings (`evidence_work.py`: agents prepare, people start). Their
answers are built in `evidence.py` (no MCP dependency), outputs by type in `evidence_outputs.py`
(reusing the parsers above, and the web app's file-type rules: `tests/fixtures/file-types.json`), on what both share
in `evidence_base.py` (the API, answers, errors, formatting). Files come from runs: read them with limits (sizes,
decompressed too), and content of an unexpected shape is shown as text, never a tool error. The MCP App hosts
render isn't in this package: the web app's build makes it (`webapp/src/mcp-app/`, `webapp/CLAUDE.md`), QA-Board
serves it at `/mcp-app.html`, and `qa mcp` asks the server for it (`fetch_app` in `mcp_server.py`); a server without
it gets the tools without an app. Its viewers read whole files with `read_output`, and stream images with
`image_access` (a token for those images only, from the server), tools only the app sees (`output_content`,
`image_access` in `evidence.py`); models get `look_at_output`. The token only goes to the server's origin.
`qa mcp --http` (`mcp_http.py`) is the remote server, an OAuth protected resource: each call uses its caller's token,
never the machine's, and keeps no cookies (threads answer every caller). The tokens apps get for it only call the
endpoints in `MCP_TOKEN_ENDPOINTS` (`backend/backend/actor.py`): a tool's new API call is added there (the backend's
`tests/test_oauth.py` fails until it is). Tests: `tests/test_mcp_server.py` against `tests/fake_qaboard.py` (answers like the real
endpoints: change them together), `tests/test_mcp_http.py`; the app in a real host: `tests/mcp_app/README.md`.
Design and what's left: `docs/rfcs/mcp-server.md`; user docs: `website/docs/mcp.mdx`.

## Local changes
Local runs record how their code differs from their commit (`local_changes.py`): a summary in `data.local_changes`,
the patches in the run's `.qaboard/` (out of manifests). `qa batch` computes them once for its runs, which check a
fingerprint. `qa restore` (`restore.py`) gets the code back. Design: `docs/rfcs/local-changes.md`.

## Runners
- `qa batch` starts runs with a runner (`runners/`): local, lsf, celery, dask (workers on LSF, Slurm, PBS, SGE,
  HTCondor, OAR, Moab, Kubernetes or local: `runners.dask.cluster.type`), kubernetes (Indexed Jobs), windows (Jenkins).
- Optional dependencies are extras (`--extra celery --extra dask --extra kubernetes --extra dask-kubernetes`; also
  `mlflow`). CI's Python 3.14 job installs them all, 3.11 none: code must work without them.
- `qa doctor [--runner X] [--test-job]` checks a setup and prints fixes; runners implement `doctor()`.
- `qa batch --commit <sha>` (`on_server.py`) has the server start the batch on a pushed commit, through the web app's
  tuning endpoints (`backend/backend/api/tuning.py`); `--run-on agent[:name]` sends it to an agent where the server runs batches too.
- `qa agent run` (`agent.py`): on a team's machine, asks the server for the batches people start and runs
  `qa batch` (or `qa optimize`, its search sent to the server so any agent continues it) for them from its own clone, `--jobs` at a time, as who started them with `--run-as-command`; one working copy per commit, built once (`acquire_build`), with the commit's saved artifacts added around tracked files (`fetch_artifacts`); it redoes runs the server lists (`redo_runs`), and gives back what another agent may run (`Declined`). It trusts its checkout, not the server: the repositories (`--repos`) and
  branches (`--refs`) it runs are its own lists, the command is built as arguments, the batch's environment is
  chosen (never the agent's token). Server side: `backend/backend/agents.py`. Design: `docs/design/batch-agents.md`.
  With `--export-to NAME=FOLDER` it also writes exports (`export_agent.py`) into new folders inside FOLDER, never
  outside, with the token of who asked that the claim gives; server side `backend/backend/export_agents.py`.
- An image per commit (`{commit}` in `runners.kubernetes.image`, with `workdir`) is looked up in its registry before
  pods start (`runners/registry.py`).
- Without a shared storage, `qa save-artifacts` sends a commit's artifacts to the server and `qa fetch-artifacts`
  downloads them into a cache keyed by their hash (`commit_artifacts.py`); with a bucket for artifacts, both go
  straight to and from the bucket, and `$QABOARD_ARTIFACTS_FILES` caches files by SHA-256.
- End-to-end: `.github/scripts/kubernetes_runner_e2e.py` (on kind); server-started batches on the Helm chart without a
  shared storage: `.github/scripts/helm_e2e.py --kubernetes` (CI's `helm-e2e` job).
- Design and trust model: `docs/design/kubernetes-runner.md`; limits: `docs/todo/runners.md`.
