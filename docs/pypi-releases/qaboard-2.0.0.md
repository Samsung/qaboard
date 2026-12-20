# qaboard 2.0.0

The `qa` CLI and Python SDK. Changes since 1.2.0 (November 17, 2026). It's a major version because defaults change: results are always shared, projects without a `storage` setting send their files over HTTP, the reference branch is the repository's default branch, and it needs Python 3.11. Runs now get their id from `qa` itself, training scripts log media from code, results reach QA-Board without a shared storage, and coding agents and scripts get JSON and an MCP server.

**Security fix: please upgrade.** `qa batch` read quotes and `$(...)` in labels, inputs and databases as shell code, e.g. in a batch started from the web app, and so did `qa optimize` in the arguments it forwards. LSF bridges now get commands with their quotes unchanged when `QA_RUNNERS_LSF_BRIDGE` puts `{bsub_command}` in quotes ([bridge host](https://samsung.github.io/qaboard/docs/lsf-integration#connecting-to-lsf-via-a-bridge-host)).

## Before you upgrade

- **Python 3.11 or newer.** On older Pythons, `pip install --upgrade qaboard` keeps 1.2.0. Check your CI runners, cluster nodes and projects' virtual environments with `python3 --version` ([installation](https://samsung.github.io/qaboard/docs/installation#install)).
- **Upgrade `qaboard` on every machine at once:** your computers, the machines that start batches and those that run them.
- **Results always go to QA-Board.** `qa run` and `qa batch` show their results in the web app from your computer too, in a batch of your own, so you don't need `--share` anymore (it still works but does nothing). `qa --offline` keeps results in *output/* without contacting the server. On servers that require tokens, run `qa auth login` once ([see results in the web app](https://samsung.github.io/qaboard/docs/using-the-qa-cli#see-results-in-the-web-app)).
- **A project without a `storage` setting now sends its runs' files to the server over HTTP** (experimental), which needs a server that accepts files. To keep using the shared storage, set `storage` in *qaboard.yaml* or install your site package ([without a shared storage](https://samsung.github.io/qaboard/docs/storage/uploads)).
- **The default reference branch changed.** Without `project.reference_branch`, the reference is now your repository's default branch, else `main`. Set it in *qaboard.yaml* to keep comparing with `master` ([references](https://samsung.github.io/qaboard/docs/references-and-milestones)).
- **Dependencies:** `qaboard` no longer installs scikit-learn and simplejson, so if your code imports them, add them to your project's requirements. It now installs Pillow and SciPy, and needs click 8.2+ and rich 13+. Tuning searches give the same combinations as before.
- **Bit accuracy:** runs now save *system.series.json*. Compare them with this `qa` or a later one, because older versions don't ignore that file ([memory, CPU and GPUs](https://samsung.github.io/qaboard/docs/system-metrics)).
- **Scripts that build run paths themselves** should read where runs went with `qa batch --save-runs runs.json`. The 1.2.0 notes mentioned this option, but it only ships now ([reruns](https://samsung.github.io/qaboard/docs/storage/where-is-the-data#reruns)).
- **HTTP API:** to list a run's files again, send a `POST` to `/api/v1/output/<id>/manifest` instead of a `GET` with `?refresh=true` ([run files](https://samsung.github.io/qaboard/docs/http-api#run-files)).

`qa` 2.0.0 works with older servers and skips what they don't support. Uploads, buckets, agents and the Runs and Trends pages need the server upgraded too. Servers that turn on `api.hide_integer_ids` need `qa` 2.0.0 everywhere: 1.2.0 and older fail on their answers ([hide integer ids](https://samsung.github.io/qaboard/docs/backend-admin/project-access#servers-shared-by-several-organizations)).

## What's new

### Run ids chosen by `qa`
- `qa run`, `qa batch`, `qa optimize` and `qaboard.start_run()` choose the random id of the runs they create, so a request sent again after a network error never creates a second run. `qa run` prints the run's link, so you can find each run from its log. Runs that are done again keep their id. With older servers, `qa` uses the id the server returns ([run ids](https://samsung.github.io/qaboard/docs/apis#runs-in-scripts)).

### Runs from Python
- Log media at each step: `run.log({"loss": loss, "samples": [qaboard.Image(x)]}, step=step)` takes images, sounds, videos, tables and histograms. Plot by epoch with `start_run(x="epoch")`. If a run's server was unreachable, send the run later with `qa sync` ([log from your code](https://samsung.github.io/qaboard/docs/log-from-code), [send later](https://samsung.github.io/qaboard/docs/log-from-code#send-later)).
- Name experiments with slashes (`start_run(experiment="backbone/lr-sweep")`), link runs to their model card with `run.log_link()`, and read runs across commits with `qaboard.runs(project=..., experiment=..., since=7)` ([experiments](https://samsung.github.io/qaboard/docs/log-from-code#experiments)).
- Keep your W&B or MLflow code (experimental): run `python -m qaboard.integrations.wandb train.py`, or set `MLFLOW_TRACKING_URI=qaboard:` (`pip install "qaboard[mlflow]"`). When a run ends, `qa` lists what QA-Board can't keep ([from W&B](https://samsung.github.io/qaboard/docs/from-wandb), [from MLflow](https://samsung.github.io/qaboard/docs/from-mlflow)).
- Read a run's files on any machine: `run.local_path("checkpoints/last.pt")` returns the file in the run's folder where that folder is mounted. Otherwise it downloads the file once, into a local cache with a size limit ([local path](https://samsung.github.io/qaboard/docs/apis#local-path)).
- Find a project's inputs and save collections from Python with `qaboard.inputs.find()`, or from the shell with `qa inputs add` ([managing data](https://samsung.github.io/qaboard/docs/data-lifecycle)).

### Results without a shared storage (experimental)
- `qa upload junit.xml pytest.benchmarks.json` saves files that other tools wrote as a run, without a `run()` function, and reads their metrics ([tests and benchmarks over time](https://samsung.github.io/qaboard/docs/tests-and-benchmarks-over-time)).
- With `storage: upload`, runs send their files to the server over HTTP, e.g. from GitHub-hosted runners. `qa save-artifacts` and `qa fetch-artifacts` do the same for a commit's artifacts. When a project connects its own S3 bucket, files go straight to the bucket, and the machine never holds bucket credentials ([uploads](https://samsung.github.io/qaboard/docs/storage/uploads), [buckets](https://samsung.github.io/qaboard/docs/storage/buckets#qa)).
- Runs report every two minutes, and the server fails runs that go silent, e.g. when their machine is killed. When the server or a load balancer restarts, `qa` retries for about two minutes before giving up on a run's end. During maintenance it keeps retrying for up to 10 minutes (`QA_MAINTENANCE_WAIT`).

### Scripts and coding agents
- `qa batch`, `qa doctor`, `qa auth status` and `qa version` take `--json`. `qa batch --json` gives each run's id and metrics, and `qa batch --list-batches` lists the batch names ([JSON output](https://samsung.github.io/qaboard/docs/using-the-qa-cli#json-output)).
- `qa mcp` (experimental, read-only, `pip install "qaboard[mcp]"`) connects coding agents and chat clients to QA-Board. They can find recent work, compare a commit with its reference, explain failures, and look at outputs in the web app's viewers ([MCP server](https://samsung.github.io/qaboard/docs/mcp)).
- `qa agent run` runs the batches that people start from the web app or with `qa batch --commit`, on machines the server can't reach. It runs automated tunings and redoes too, and `--export-to` writes exports to that machine ([agents](https://samsung.github.io/qaboard/docs/backend-admin/agents)).

### What your runs ran
- `qa run`, `qa batch` and `start_run()` save the patch of your uncommitted changes, and `qa restore <run>` gets that code back ([local changes](https://samsung.github.io/qaboard/docs/local-changes)).
- Runs sample their memory, CPU and GPUs every 5 seconds without any setup. Turn it off with `outputs: {system_metrics: false}` ([memory, CPU and GPUs](https://samsung.github.io/qaboard/docs/system-metrics)).
- The run's *log.txt* now includes what executables and native code print, not only Python's output (except on Windows) ([running an executable](https://samsung.github.io/qaboard/docs/running-your-code#run-an-executable)).

### A friendlier CLI
- Errors come as `error:`, `warning:` and `hint:` lines, with the value involved and what you likely meant, instead of tracebacks. `qa batch` ends with a summary and the logs of failed runs ([troubleshooting](https://samsung.github.io/qaboard/docs/installation#troubleshooting)).
- See what `qa` does with `qa -v` and `qa -vv`, or with `QA_LOG_LEVEL` and `--log-file` in CI. Tokens are never logged ([debug what qa does](https://samsung.github.io/qaboard/docs/using-the-qa-cli#debug-what-qa-does)).
- Run `qa completion install` once for shell completion in bash, zsh, fish and PowerShell. `qa --help` starts about twice as fast ([shell completion](https://samsung.github.io/qaboard/docs/using-the-qa-cli#shell-completion)).
- `qa project create` creates a project before its first results. `qa init` ignores `output/` in git, and `.venv/bin/qa batch` or `uv run qa batch` work without activating the environment ([project init](https://samsung.github.io/qaboard/docs/project-init)).

## Fixes
- `qa run` saves metrics that are numpy values instead of crashing, and a half-written *metrics.json* no longer stops a run. `qa batch` now ends runs that never reported (e.g. a lost Celery worker, or LSF's `bwait` giving up) instead of leaving them pending forever.
- A `qa optimize` that stops on an error shows as failed, not interrupted.
- Bit-accuracy manifests keep the bytes of text files that aren't valid UTF-8, and no longer change the line endings of files that contain NUL bytes ([line endings](https://samsung.github.io/qaboard/docs/bit-accuracy#line-endings)).
- On Windows, `qa` no longer crashes when project files contain non-ASCII characters, or on `\\server\share` paths.
- `qa` no longer crashes on a *qaboard.yaml* without `project.url`, or warns about a missing `postprocess` you never set up.

The server, web app and admin changes in this release are in the [release notes](https://samsung.github.io/qaboard/release-notes).
