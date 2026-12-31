# qaboard/CLAUDE.md
The Python package: the `qa` CLI (`qa.py`, Click) and the SDK. Most modules start with a docstring that says how the feature
works, who calls it and where its design is: read it before changing one. Pieces that must agree with the backend and the
web app: root `CLAUDE.md`, "Change together".

## Tests
`tests/` at the repo root: `uv run green tests.test_<area>`.
- **`qa`'s commands, options, `Choice` values and `QA_*` variables are an API** (CI scripts, runners, the server's redo
  commands): `tests/test_cli_surface.py` fails when they change. On purpose: `uv run python tests/test_cli_surface.py --update`,
  commit `tests/cli_surface.json` with the change, and a release note when users see it.
- **Process-wide state**: a module-level variable or cache that a `qa` command or `start_run()` sets (a run's reporter,
  what was said once, a refusal, an `lru_cache` of what depends on the cwd or environment) is reset by
  `reset_process_state()` in `_testing.py`: add yours there, with a comment at the variable pointing to it. The tests'
  in-process `qa` helpers call it; a test that runs `qa` code in-process without them calls it in `setUp` (and `addCleanup`).
  Else tests fail in some orders only, and CI runs them in random ones.
- Run `qa` in a copy of the sample project (`tests/sample_project.py`), not in `qaboard/sample_project/`: its runs, and
  this checkout's uncommitted changes, would leak into other tests.
- The tests that send real jobs to LSF only run with `QA_TESTS_LSF=1` and `bsub` on the PATH; the copy then goes in the
  checkout (LSF hosts don't see this machine's /tmp; `QA_TESTS_TMPDIR` overrides).
- The app of `qa mcp` in a real MCP host: `tests/mcp_app/README.md`. The Kubernetes runner on kind:
  `.github/scripts/kubernetes_runner_e2e.py`, and `helm_e2e.py --kubernetes` for batches the server starts.

## Where things are
`gate/`: `qa gate`. `evidence/`: the answers of `qa mcp`. `runners/`: where batches run. `integrations/`: the MLflow and W&B
shims. Their `__init__.py` say what each module does. The rest is flat: one module per feature or file format.

## What a module may import
- **`qa` and `import qaboard` start fast**: a batch starts a `qa run` per input. `tests/test_startup.py` lists what they don't
  import. A command in its own module is added with `qa.add_lazy_command` (`qa.py`), and what's slow (requests, yaml,
  asyncio, importlib.metadata) is imported in the functions that use it. Find what costs with `python -X importtime -m qaboard <command>`.
  Read YAML with `yaml_files.safe_load` (libyaml), entry points with `site_config.site_entry_points`.
- Optional dependencies (celery, dask, kubernetes, mlflow, mcp) are extras: import them where they're used, and code must
  work without them. CI's Python 3.14 job installs them all, 3.11 none.
- Projects import these from their own code, so they import only the standard library (`TestIsolation` in each test file):
  `benchmarks.py` (+ `.metrics`), `flamegraphs.py`, `series.py`, `media.py` (+ numpy/PIL when the values are theirs),
  `local_changes.py`, `system_metrics.py` (+ `.series`). `bucket_inputs.py`: at import.
- `utils.py` still gives the names moved out of it (`_MOVED`): scripts of projects and sites import them from there. Our code doesn't.

## The project (`config.py`)
`Project` has all we know of the project, the commit and where they are saved; `current()` reads it when it's first
needed. Import what you use of it **inside functions** (`from .config import commit_id`), never at the top of a module:
`import qaboard.qa` reads no qaboard.yaml. Reading prints and creates nothing: `qa` does, in `use_project()` (`qa.py`),
for the commands that aren't in `COMMANDS_WITHOUT_PROJECT`. Options' defaults from qaboard.yaml: `default_options()`.

## Logging
Diagnostics go to `logger = logging.getLogger(__name__)` (`debug` for details, `info` for the steps `qa -v` shows); what
users must read stays `click.echo`/`secho`. Never configure handlers: only `qa`'s entry point does (`log_setup.setup()`),
as `qaboard` is also a library. No tokens in log messages (handlers scrub them as a backstop).

## Talking to the server
- Requests go through `http_client.py`, which retries only when a call asks for it: retry only what can be sent twice.
- What is sent with results is built in `payloads.py` only; what a run says besides them (files, heartbeats, its input's
  preview) goes through `reporting.RunReporter`, for `qa run` and `start_run()` alike.
- A shared storage is optional, an optimization that messages suggest second: without `storage` in qaboard.yaml (what
  `qa init` writes, or with `storage: upload`), runs are saved in the project's `output/` and their files sent to the server. Code that reads another run's files can't assume its folder is here:
  `run_files.py`, `Run.local_path(name)`.
- Our token never goes to a bucket: `http_client.put_to_storage` and `download_from_storage`, with the URL the server signed.
- **Databases can be buckets** (`s3://bucket/folder`): resolve one with `bucket_inputs.location(x) or Path(x)`, never
  `Path(url)`, and send `bucket_inputs.name_of(database)`.
- A new read during a run or a batch is added to `BATCH_TOKEN_READS` in `backend/backend/actor.py`, else batches the server
  starts get a 403.

## `qa mcp`
- Tools answer tasks, not one per endpoint, and only read: agents prepare (`prepare_tuning`), people start. Answers are built
  in `evidence/`, without MCP.
- A tool's new API call is added to `MCP_TOKEN_ENDPOINTS` in `backend/backend/actor.py` (`backend/tests/test_oauth.py` fails
  until it is) and to `tests/fake_qaboard.py`.
- Runs' files are anyone's: read them with limits (once decompressed too), and show content of an unexpected shape as text,
  never as a tool error.
- `qa mcp --http` serves many people: each call uses its caller's token, never the machine's, and keeps no cookies.

## Agents (`qa agent run`)
An agent trusts its own checkout, not the server: which repositories and branches it runs are its own lists, commands are
built as lists of arguments, a batch never gets the agent's token, exports only go in new folders inside `--export-to`.
Keep that when you add to what the server can ask (`docs/design/batch-agents.md`).

## Pipelines
A batch with `type: pipeline` (`steps:`, or steps among its `configurations`) runs batches and commands one after the
other, in one run. QA-Board's engine (`pipelines.py`, called by `qa run`) is opt-in for now: `pipelines.engine:
builtin` in qaboard.yaml or `$QABOARD_PIPELINES_ENGINE=builtin`; otherwise these runs go to the project's own
`run()`, as before. Either way the web app shows pipelines first, with their steps
(`webapp/src/components/PipelineSteps.jsx`: `pipeline.json` from our engine, else the definition, with each step's
status from the `step N: ...` metrics projects' own engines return). Batch steps read where runs went from
`qa batch --save-runs`, never from a `--list` made before. Commands are interpolated like the first implementation
did (`interpolate`, `str.format` on the whole text): keep that compatible. Docs: `website/docs/pipelines.mdx`; next
steps: `docs/dag-pipelines-proposal.md`; limits: `docs/todo/cli-sdk.md` (Pipelines).
