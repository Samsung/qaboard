# To do: `qa`, the SDK and what runs log

What each section means: [README.md](README.md).

- **Runs created from code** (`qaboard/active_run.py`, `qaboard/series.py`). Design: `docs/rfcs/python-sdk-runs.md`;
  follow-ups (gaps against experiment trackers): `docs/rfcs/python-sdk-runs-follow-ups.md`.
- **Logged media** (`qaboard/media.py`, `webapp/src/viewers/media/`, the audio viewer). Format: the docstring of
  `qaboard/media.py`, tested with the web app's parser on `tests/fixtures/media/`.
- **W&B and MLflow code**: `qaboard/integrations/wandb/` (drop-in, `mirror()`, `python -m`) and
  `qaboard/integrations/mlflow/` (tracking store plugin, `qaboard:` and `qaboard+<uri>`). What QA-Board lacks as a product
  is in the compatibility matrices of `website/docs/from-wandb.mdx` and `from-mlflow.mdx`, and said at runtime through
  `_common.Unsupported`: keep the three in sync.
- **Local changes** (`data.local_changes`, `qa restore`). Design: `docs/rfcs/local-changes.md` ("Later" lists the features
  left out).

## To fix

### Quality gate
- **GitLab: run the gate again when someone writes `/qa accept`**. No pipeline starts on a comment, so people run the gate's job again. A webhook of the
  project's *comment* events could ask QA-Board's server to do it, with a token that has the `api` scope and the Developer role. [M, behaviour]
- **`qa` in a job of a GitLab with a private CA**: its calls to GitLab fail on the certificate, though the runner gives the CA in
  `CI_SERVER_TLS_CA_FILE`. `website/docs/ci-integration.mdx` has the workaround. `qa` could try again with that file, only for the job's GitLab, when
  the CAs it knows don't do. [S, behaviour]
- The first commit with a `gate:` section lists all its rules under "This commit changes the gate's rules": one line would do. [S, behaviour]
- Two limits of one kind on a metric, like 1% with `allowed_tests: 5%` and a strict 10%, have the same name in `/qa accept`: neither can be
  accepted. One line could accept all the rules of its name that it covers (`qaboard/gate/accept.py`). [S, behaviour]
- The web app's gate settings keep the project's `accept` and don't show it: only the API sets it (`webapp/src/projectAdmin/rules.js`). [S, behaviour]

### CLI
- **`qa` can crash, and maybe hang, as it exits** while its daily check for a new version (`check_for_updates.py`) is in a TLS handshake: the
  check runs in a daemon thread, and `exit()` frees OpenSSL's memory under it. Seen with Python 3.11.5 and OpenSSL 3.0 (conda) in a script that
  does only that: 1% of exits ended with SIGSEGV or SIGABRT ("double free"), in `OPENSSL_cleanup`. Never seen with `qa` itself, but two tests whose
  `qa` made the check hung in a CI (December 2026). Tests don't make it anymore. Fix: check in a separate process, which `qa` doesn't wait
  for either. `analytics.py` has the same thread, waited for 1 s: a slower server leaves it running. [S]
- Runs that send their log to the server sleep at least 0.1 s each time they send it before they end (`wait_for_the_log` in `qa.py`, called
  by `reporting.py`; twice in a short run, a third of its time): they wait for the log's size to stop changing. The thread that
  copies what the run prints (`fd_tee.py`) could say when it wrote everything instead. Seen against a stub server. [S]
- `qa batch` with two batches that list the same run (same input, configurations and label, e.g. `--batch images
  --batch one-image` where both have `a.jpg`) starts it twice. Where runs done again get a new folder (CI, shared
  runs), the second goes to `_attempt2` while the first one's job is checked in the first folder, and fails ("no
  metrics.json"). Fix: start each run once, and list it under each batch. Found by the pipelines' tests (December
  2026). [S, behaviour]
- `qa upload estimate.tum ate.json` counts the files it uploads as uncommitted changes when git doesn't ignore them ("6 files, +803"): on a
  first try, the commit page starts with a banner about them. [S, behaviour]
- Reruns' directories (qaboard/attempts.py): `qa batch` writes *latest_attempt.txt* when it reserves a new attempt
  (`reserve_or_keep`), before the job starts. While the job waits in a queue (LSF...), or for good if it never starts
  (batch killed, job lost), `latest_dir()` and its readers (`qa batch --list-output-dirs`, `qa get output_dir`,
  `qa check-bit-accuracy`, run.py's `RunContext`, scripts reading the pointer) get the new, empty directory, while
  the complete results are still in the previous attempt. Why it isn't a quick fix:
  - `qa batch` matches the server's runs to its own by directory (`url_to_dir(o['output_dir_url']) ==
    run_context.output_dir`, after `latest_dir`): the server records the reserved directory for pending runs, so a
    second `qa batch` would stop seeing them pending, and start them again, unless the pointer says so, or matching
    is by run id.
  - The job's `qa run` must get the attempt `qa batch` picked: the command line is the only channel every runner has
    (local, lsf, celery, dask, kubernetes, a site's windows), but a new `qa run` option breaks workers and Windows nodes with an
    older `qa`, and `VAR=x qa run` isn't valid in cmd.exe. Then `qa run` writes the pointer when it starts.
  - `_next_attempt` skips the directories that exist (runners' logs create them before the job starts): it would
    have to skip only those where a run started, and two attempts queued at once must not move the pointer back.
  Tests need: a queued job (pointer still on the previous attempt, which `--list-output-dirs` gives), its start
  (pointer moves), a job that never starts, two batches submitting the same run. [M, behaviour]
- `qa batch --action-on-existing=skip|sync|postprocess|assert-exists` doesn't find the runs that exist when the project's database is
  `.` and its runs send their files (or with `QA_BATCH_COMPLEX_MATCHING`): `assert-exists` fails right after the runs were done, `skip`
  does them again. `matching_output` (`qaboard/api.py`) compares the server's `./a.jpg` with `a.jpg`: normalize both.
  It also leaves pending runs out (`valid_outputs`), so they are started a second time, which `--action-on-pending` should
  decide, as it does for runs matched by their folder. [S, behaviour]
- `qa batch --no-wait` in CI reports the commit as failed on GitLab/GitHub: `JobGroup.start` answers True when it doesn't wait, and `batch`
  takes it for a failure (`set_ci_status`, pinned by `TestCiStatus` in `tests/test_batch.py`). Say `pending`, or nothing? The rest of the
  batch only reports how it ended. [S, behaviour]
- `qa batch` names its commit status `QA ` with a space at the end (`QA  | label`) for projects at the root of their
  repository: `subproject` is then `Path('.')`, true and without a name (`set_ci_status` in `qaboard/qa.py`). Required checks may be
  configured with that name. [S, behaviour]
- `qa batch --list-output-dirs` with a tuning prints the folder of the first parameters only: `batch` leaves the loop on parameters
  at the first one (`break`). [S, behaviour]
- A tuning on a runner that has its own `platform`: the first parameters' runs are saved in this machine's platform's folder, the next
  ones' in the runner's: `batch` (`qaboard/qa.py`) changes `run_context` in the loop, after it named the folder. [S, behaviour]
- `qa batch` keeps the variables it set for its jobs (`restore_local_changes`) when it ends early or raises: only code that calls it
  in-process sees it. A `try`/`finally`. [S, no change]
- Logs (qaboard/log_setup.py): `qa -v` logs a summary of the project it resolved (`log_config`), not each step. [S]
- `look_at_output` (qaboard/evidence/outputs.py) reads files of a format whole up to 32 MB (decompressed too), but the
  parsers have no limit of their own: a 32 MB folded profile of short unique stacks, or a series.jsonl of many keys,
  still takes a few hundred MB while it's compared. series.py's `parse_series` keeps only numbers (or gaps) in a
  series.json's values, min and max; the web app's (webapp/src/viewers/series/series.js) keeps what the file says. [S]
- From the state machines audit (November 2026), not fixed yet: `qa optimize`'s `optimization_status` stays "running"
  after a SIGKILL. [S, behaviour]

### Runs created from code
- Badges (`{"text", "href"}`) given to `log_metrics()` show once the run ends: the server refuses them in the progress reports and
  in what scripts add to finished runs (`invalid_added_metrics`), so `qa` leaves them out. [S, behaviour]
- Results of past commits don't show on Trends. `qa upload --commit <sha>` and `start_run(commit=)` read the commit's date, message
  and parents from the local clone (`_use_commit` in `qaboard/active_run.py`), so its date is right, but not its branch: the server
  creates the commit without one, and Trends filters on the branch (checked in December 2026: a commit of 2024 got its date, and
  an empty branch). Without a clone, the date is now. Missing: `--branch`, or finding it: a commit that `git merge-base
  --is-ancestor` finds in the reference branch belongs to it. [S, behaviour]
- Then, a reader for airspeed velocity's history, `qa upload .asv/results/`: one run per `results/<machine>/<commit>-<env>.json`, the
  machine and the environment as configurations, the benchmarks in the benchmark viewer. What the files need: `commit_hash`,
  `result_columns` (names the values of each entry of `results`), a value per combination of parameters, and the units, that
  are in `results/benchmarks.json`. Projects have thousands of these files: send several at once, like `--each-row` does
  (`upload_rows` in `qaboard/upload_command.py`), and make it safe to start again. [M, behaviour]
- No screenshot shows plotting by epoch (`start_run(x=)`): the demo trainings (`docs-media/demo/training_runs.py`)
  don't log with an axis. `runs/by-epoch` is planned in `docs-media/shots.yaml` once they do. [S, docs]
- The Summary's comparison of runs' series (`SeriesComparison.jsx`) downloads one `series.json` per run, up to 40,
  only for runs started from code; averaging the runs of a group (mean and spread over seeds) isn't done. [M, behaviour]

### Logged media
- Files are written synchronously by `log_media()` (encoding included): a big batch of images slows the step it is
  logged at. A writer thread, like the series'. [S, behaviour]
- The demo stack's runs log every key at the same steps as their reference: the "from step N" chips, reference-only
  keys and the timeline's separate rows never show in its screenshots. Seed one pair whose reference logs at other
  steps and one key only the reference has (`docs-media/demo/local-stack/project/train.py`). [S, no change]
- Maintenance, later: split `qaboard/media.py` into encoders (Image, Audio... with png/wav) and storage (MediaLog,
  read_media); `Table.encode()` raises while `MediaLog._prepare` special-cases tables (let tables encode their cell
  files); `Html`/`Text` tell paths from contents by heuristics (an explicit `path=`); `FullAudioViewer` (~330
  lines): extract its zoom window, region drag and shortcuts; `test_logging_media` is one 50-line script in a
  subprocess (split the warn-and-skip cases from the API's shape). [S, no change]
- The local stack (`docs-media/demo/local-stack/`) assumes Debian or Ubuntu as root (bind mount, `runuser`,
  `/usr/lib/postgresql`, `/mnt/qaboard`), and its ports and defaults are repeated in its scripts: a non-root path
  (`pg_ctl` on `PATH`, results under the stack folder) and one `stack.json` that `stack.py up` writes. [S, no change]

### Robots' recordings
Design: `docs/design/recordings.md`. Code: `qaboard/recordings.py`.
- `qa recordings read <url>`: reads the recordings of runs that are already on the server, and adds their metrics with
  `run.log_metrics` (it works over HTTP). Their events and plots need a server that takes files of finished runs
  (`docs/no-shared-storage-audit.md`). [M, behaviour]

## To decide

### Pipelines
- **Make QA-Board's pipeline engine the default** (`pipelines.engine: builtin`, `qaboard/pipelines.py`). It's opt-in
  while projects that ran pipelines in their own `run()` (HW_ALG's wrapper) check it on their pipelines; their old
  branches keep running in CI. The web app shows every pipeline's steps either way. [S, behaviour]

### CLI
- **Parameters projects describe** (`params(context)`, `qaboard/params_contract.py`), before a release makes it public:
  - What its types can't say: values that may be `null`, lists of any length and dictionaries, bounds that are excluded, a log scale. [S each]
  - `qa batch --list-params` exits with 0 when the hook fails or there is none, as QA-Board reads the errors in its answer. An
    option for CI, that exits with 1 on what it warns about? [S]
  - A helper that describes a dataclass or a pydantic model (`qaboard.params.from_model`): it's most of the code of such hooks. [M]
  - `TunedParameters` (tests get only the parameters they have) applies to `--tuning-search`, not to `--tuning` nor `qa optimize`:
    the same values then give runs with other parameters, so other output folders. Everywhere, or nowhere? If it
    stays, `qa batch` should also say when a name is described for no test (a typo). [M, behaviour]
  - One run's parameters can't be asked: `--list-params` needs a batch, and ignores `--runs-file`. Tuning one run live needs it. [S]
- `qa check-bit-accuracy --batch <batch>` warns and passes when the batch exists but none of its inputs do ("There are
  no runs to compare"), like `qa batch` does. Failing would break the CI jobs that pass this way today. [S, behaviour]
- Batches from a computer are named after the login on it (`@$USER| <label>`, `QA_USER` overrides, qa.py's
  `batch_label`), not after the account `qa auth login` signed in to: a shared or root shell gives `@root| default`
  while the run's `submitted_by` is the signed-in user. Using the token's user needs a `/auth/me` call before every
  run and changes the folders runs are saved in (`{user}` in storage paths), so existing local batches would split.
  Found by an agent integrating a project from the docs only (November 2026). [M, behaviour]

### Quality gate
- **`--post-status gitlab` and `allow_failure`**: a failed status fails the pipeline, also when the gate's job may fail, and GitLab ignores `allow_failure` in a
  status. The docs say to leave the status out while the gate only reports. Or an option that posts `success` with the verdict in its description? Or no status
  in the docs' GitLab example, as the job already blocks and the comment has the link? [S, behaviour]
- A limit on the median hides a minority of runs that collapse, 2 of 5 at -80%, and so does accepting it. Say it in a note? [S, behaviour]
- A configuration that's renamed is compared with the closest name, even when that run already has its own same test. Match by elimination, with the
  reference runs that no other run is? When one configuration is renamed, the gate then compares the right ones. When all are at once, names
  still say little. It changes the web app's matching too (`matching_output`, `match.js`). [M, behaviour]

### Runs created from code
- Every logged series is a metric by default (its last value), the learning rate too: projects with hundreds of
  series get hundreds of metrics (`summary="none"`, or per series), and a cosine schedule's run shows `lr 0` in its
  metric chips. Default `summary="none"` for names like `lr`, or let shims mark them. [S, behaviour]
- Two ideas of "in the CI": `config.is_ci` reads `CI` and `GIT_COMMIT`, `run_context()` also the variable of the providers
  that don't set `CI` (Jenkins, Azure Pipelines, TeamCity). There, without either, a run goes to the person's own batch
  (`@user| ...`, "outside the CI") yet is sent with origin `ci`, which the Runs page hides by default. Making `is_ci`
  follow would move results to the shared storage and the CI's batch, also for people's runs that a Jenkins node
  executes: decide first. [S, behaviour]

### Logged media
- Every logged item is a file, kept: nothing downsamples media like `series.json` does series. A training that logs
  a batch of images at every step fills the storage, and *media.jsonl* (read whole by the web app, histograms inline)
  grows: 1000 steps of 50 histograms of 64 bins is ~20 MB. Keep at most N steps per key in the web app's view, or
  thin out old steps. [M, behaviour]
- Boxes are kept simple, to be redesigned: one list per image, `group` and `label` as texts, no class ids or
  per-class colors and toggles. Masks aren't kept (wandb's `masks=` is said once). [M, decide]
- Only runs started from code log media: `qa run`'s `run()` has no `context.log_media()`. They can write
  *media.jsonl* themselves, but the card adds **Logged media** by itself only for runs with `data.sdk`: others list
  it in *qaboard.yaml* (`type: media`). [S, decide]
- MLflow: in mirror mode, `mlflow/run_id` and `mlflow/url` differ in every run, so the card and the "vs. reference"
  callout show them as changed settings: params that describe a run rather than configure it need a place of their
  own (run metadata, or a prefix the params diff skips). [S, behaviour]
- The step and the opened sample are in `?controls=` (`media_step`, `media_focus` with the run's id), not in
  `src/routing/selection.js`: several cards on a page would collide on a page-level key or sample. [S, decide]

### W&B and MLflow code
- MLflow datasets (`log_input`) are parameters, `datasets/<context>/<name>` = digest and source type, never
  configurations: two runs on different data compare as the same test, with a changed parameter. [S, decide]
- Only Python clients: MLflow's R/Java/REST clients would need the server to accept MLflow's REST API
  (`docs/rfcs/python-sdk-runs-follow-ups.md` D). [L, decide]

## To check

### Pipelines
- `commit:` on a batch step (lists another commit's results by setting `CI_COMMIT_SHA` for `qa batch --list
  --action-on-existing=assert-exists`: it needs a server) and `runner: windows` on a run step (needs the Jenkins
  Windows runner) were ported from the first implementation without a test. [S, behaviour]

### Quality gate
- `/qa accept` on GitHub (`docs/rfcs/gate-accept.md`) worked on real pull requests: status, comment, acceptance, blocking again, and the workflow of the docs that runs
  the gate's job again (green 43 s after the comment). A merge commit's pull request is found from it (`commits/{sha}/pulls`). Not tried: a fork's read-only token,
  comments from GitHub's mobile app and `gh` (without `performed_via_github_app`?), what `commits/{sha}/pulls` answers after a squash, a rebase and in a merge
  queue, `updated_at` when a comment is hidden or gets a reaction, GitHub Enterprise.
- GitLab's statuses, comments and **Pipelines must succeed** are checked on a real GitLab CE 19.7 (`tests/realworld/gitlab`, by hand). Not there: merged
  results pipelines and merge trains (Premium), where the status goes on the pipeline's temporary commit (`gitlab_pipeline` in `qaboard/git_hosts.py`,
  written from GitLab's documentation), gitlab.com, and older versions.

### CI
- The branch, tag and commit of Azure Pipelines, Buildkite, Bitbucket Pipelines, Travis CI, Jenkins multibranch and GitLab's
  merged results come from their documentation (`qaboard/ci_commit.py`), never from a real job.

### Runs created from code
- Verified end to end only without a shared storage (CI's `docker` job, `.github/scripts/uploads_e2e.py`); with a
  shared storage, the SDK's tests use an HTTP server that records requests, the backend's mock the database. In
  Jupyter, checked by hand (November 2026: `jupyter nbconvert --execute`, ipykernel 7.4, against the tests' fake
  server): a cell run twice ends the first run, a run left running ends with the kernel, each cell's output shows
  under it. Not on Windows, or with a site package. [M, no change]

### Robots' recordings
- Read so far: real ROS 2 logs (Nav2 in simulation, drones, a mobile manipulator) and ROS 1 bags with diagnostics. We didn't find a public recording
  with `foxglove.Log` or `foxglove.Event` messages, or with ROS 1's `/rosout`: these are tested on files we made, with Foxglove's SDK too.

## Waiting

### Quality gate
- `/compare` still sends each metric's `median`, `count`, `delta` and `delta_relative` over all the reference's runs on the same inputs
  (`backend/backend/compare.py`), for `qa` from before August 2027. Nothing else should read them: remove them with a major version. [S, API]

### Metrics
- `plain_limits_warning` in `qaboard/gate/checks.py` warns about limits on changes written as plain numbers under 1, that were
  fractions until June 2027. Remove it, and its note in `quality-gate-reference.mdx`, by mid 2028: it also shows for people who mean 0.05
  in the metric's unit, and metrics without a unit can't say it otherwise. [S, cleanup]
- `qa doctor` could suggest to move off a metrics file: definitions in code, `key=True` instead of its lists
  (`website/docs/metrics-file.mdx` says how). Once the version that has them is released, or its advice breaks older `qa`. [S, behaviour]

## Known limits

### Quality gate
- **A value returned as NaN arrives as `null`**: a rule with only `min` or `max` says that the run lost its value, and doesn't fail for it.
  A limit on changes does, and so does a logged series that ended NaN.
- **A rule's own `reference` that changes isn't "looser"** (`rules_changes`): it's listed, and doesn't fail projects that refuse looser rules.
- **A new configuration is compared with the closest one of the reference** when a test of the reference on the same input didn't run, or failed: it may be
  that one, renamed (`with_new_tests` in `qaboard/gate/checks.py`). The gate says how many runs are compared with other settings.
- **What `/qa accept` doesn't stop**: `docs/rfcs/gate-accept.md`, "What it doesn't stop".
- **`qa gate` trusts its CI job and the code it checks**: a commit can remove the step, add `--reference`, or measure otherwise.

### CLI
- Tests and `qa`'s process-wide state: what a run keeps for the process is reset by `qaboard/_testing.py`
  `reset_process_state()`, which the tests' in-process `qa` helpers call. A new global still has to be added there by
  hand (rule in `qaboard/CLAUDE.md`), and `qaboard.api` still reads the server and the token when imported, so the tests
  that need another one reload it. Both would go if that state lived in an object `qa` creates per invocation, like the
  project's (`config.current`). `user` and `is_ci` are read on import too (`tests/environment.py on_a_laptop`). [L, no change]
- `qaboard/gitlab.py` (deprecated), `idb.py`, `qa_aggregate.py` and `runners/celery_app.py` take the project's settings
  when they are imported: another project in the same process isn't seen. [S, no change]
- Messages left out of qaboard/ui.py's style: the SDK's `[ERROR] The run failed.` (active_run.py, asserted by
  tests/test_active_run.py), the `[qaboard] ...` lines that go to workers' and pods' logs (dask_runner.py,
  batch_log.py, the Kubernetes runner's pod script), the output of `bkill`/`scancel`... that the LSF and dask runners'
  `stop_jobs` print on stdout (the server calls them in-process), the integrations' own prefixes (`wandb: WARNING`),
  site_config.py's warnings about secrets files (read when qaboard is imported) and sentry_utils.py's. [S, no change]

### Runs created from code
- Without `project.reference_branch`, the reference is the repository's default branch: the git server's webhooks', else
  the first one a run sends (`project_default_branch`, kept in `project.data.git`), else `main`
  (`backend/backend/reference_branch.py`, `qaboard/config.py reference_branch`). A renamed default branch isn't
  followed, and clients without `origin/HEAD` (a fresh `git init`, some CI checkouts) say `main`, while the server may
  know another. Runs outside git all go to one placeholder commit per user, `<local:user>`, which compares with
  nothing. [S, behaviour]
- Distributed trainings that start the script once per GPU must call `start_run()` in one process only: each call is
  a new attempt, that removes the previous one's files. Forked workers that log are ignored, with a warning: their
  values never reach the run. [M, behaviour]
- A process that changes directory to another project keeps the first one's settings: `qaboard/config.py` reads the
  project once, when it's first needed (the commit is read again for each run). `load_project()` could read it for each. The SDK shares `qa`'s definitions of what is
  sent and where runs are saved (`qaboard/payloads.py`, `config.commit_data`, `read_commit`, `commit_outputs_dir`). [S, behaviour]
- `capture_output` saves what Python prints, not what C libraries write to the file descriptors, unlike `qa run`. [S, behaviour]
- `ActiveRun.run` is a `Run`, whose `log_metrics()` is the script route, refused for running runs: two
  `log_metrics` that look alike. [S, behaviour]
- `finish()` hashes every file of the run's folder for the manifest, like `qa run`: slow with tens of GB of
  checkpoints. [S, behaviour]
- A run that never reached the server isn't listed anywhere but on the machine that has its folder (`qa sync` finds
  its *.qaboard/unsent.json*): nothing tells the web app or the person that runs are waiting, beyond what the run
  printed. [S, behaviour]
- `start_run()` stopped by SIGTERM while it sends its last files ends at once, and the server shows it running until
  the heartbeats fail it: `qa run` tells the server how the run ended before it stops. `qa sync` sends both. [S, behaviour]
- On Python 3.11, a run that nobody finished before the program ends with `raise SystemExit(1)` or `exit(1)` is saved as
  succeeded, and one whose program catches a `sys.exit(1)` and goes on, as failed: only 3.12's `sys.monitoring` sees
  which exits end the program (`qaboard/process_exit.py`). Goes away with 3.11. [S, behaviour]
- The **Runs** page is in the sidebar and the command palette only for projects with runs from code
  (`data.has_runs_from_code`, set when such runs arrive; the migration back-filled runs since October 2026;
  `has_runs_page` in `webapp/src/runs/state.js`). Projects whose runs all come from `qa run` reach
  it only by its address or the Summary's "All the runs of ..., across commits" link, though it lists their runs too.
  By design; the docs say it (`user-guide/runs.mdx`). [S, behaviour]
- The web app shows cards in **Visualizations** for projects without visualizations only when a run of the batch
  was started from code (`data.sdk`): a `series.jsonl` written by another program needs an `outputs.visualizations`
  entry. [S, behaviour]
- Series axes (`set_axis`, `start_run(x=)`, W&B's `step_metric`): *series.json* keeps a series' x only for its
  declared axis. Another series picked in the web app's axis menu is matched by step (`at_steps` in
  `webapp/src/viewers/series/series.js`): exact until that series is downsampled (~1000 points), then the mean of
  its bucket, e.g. a fractional epoch at an epoch's boundary. Points logged before the axis was declared have no x
  (a gap). `qa mcp`'s series comparisons (`qaboard/evidence/outputs.py`) are by step only. [S, behaviour]
- In notebooks, `capture_output` wraps `sys.stdout` and `sys.stderr` until `finish()`: what every cell prints meanwhile
  goes to the run's log.txt too. The wrapper passes ipykernel's `set_parent()` on (`TeeStream.DELEGATED`), not other
  attributes of the stream it wraps. [S, behaviour]

### Logged media
- Videos from frames are GIFs, with Pillow: no MP4 encoding (it needs ffmpeg). [S, behaviour]
- MLflow: `log_image(key=, step=)` keeps one image per key and step (index 0, the last wins); `log_table` is a table at
  the run's last step, re-logged when MLflow appends to it; *.parquet* tables are only files. Tests write MLflow's
  files themselves (`key+step+N+timestamp+T+uuid.png`, `~` for `/`, and the 2.x `%` form): its `log_image` needs
  Pillow. Checked by hand with MLflow 3.18.0's own `log_image(key=, step=)` and `log_table`, standalone and mirrored.
  [S, behaviour]
- wandb: `wandb.plot.*` charts are logged as their tables, not drawn; `Object3D` and `Molecule` from data aren't
  kept; the real wandb's private attributes (`_path`, `_image`, `_boxes`, `_sample_rate`) are read: tests use a fake
  wandb. Checked by hand against wandb 0.31.2: images from arrays, files and Pillow with boxes (`minX`... and
  `middle`/`width`/`height`, pixels and fractions) and masks (said, not kept), audio and videos from data (wandb itself
  needs soundfile and moviepy for them), `Html`, `Plotly`, `Histogram`, a `Table` with image cells, `plot.line_series`.
  [S, behaviour]
- *media.jsonl* has the times things were logged: bit-accuracy checks see differences, like with *series.jsonl*. [S, behaviour]
- Web app: the evolution strip and the contents' thumbnails are for images only. `f` takes the image viewer full
  screen only within the few seconds browsers allow after a key press: when the viewer takes longer to load, it stays
  where it opened. [S, behaviour]
- Web app: the series plots' cursor uses the reference's media steps only when the series view gets the reference run
  (it has the series file too). [S, behaviour]
- Web app: the image viewer draws a set of regions over every image it shows, not per side: the new and reference
  runs' boxes are two sets ("Boxes of <name>"), one shown at a time. [S, behaviour]
- Web app: keys render lazily with placeholders sized from width and height, not a virtualized list; up to 40 images
  of the neighboring steps are prefetched. The audio viewer decodes and draws on the main thread (~2 s for 10 minutes
  of stereo 48 kHz): a worker. [S, behaviour]
- Web app: without an image server, or when it can't read a file, the image viewer shows the file as the browser
  decodes it (PNG, JPEG, WebP, GIF, AVIF, BMP): no tiles (a big image loads whole), and region thumbnails, which are
  IIIF, stay empty. TIFFs and raw formats still need the server. [S, behaviour]

### W&B and MLflow code
- Reading runs back through the trackers' APIs doesn't reach QA-Board: `wandb.Api()` is a no-op in the drop-in
  module, and MLflow's `search_runs` sees only the current process's runs (or the real store's, mirrored). Scripts read
  QA-Board's runs with `qaboard.runs(project=, experiment=)`. [M, behaviour]
- Runs start lazily (at the first metric, log, artifact or end) so that the config or params set after `init` are
  part of the identity: *log.txt* misses what was printed before. [S, behaviour]
- MLflow: all params logged before the first metric become configurations (`QABOARD_MLFLOW_CONFIGS` narrows them):
  autolog's dozens of params make long configurations. Params are parsed back to numbers. [S, behaviour]
- MLflow has steps only: summaries and axes come from the environment (`QABOARD_MLFLOW_SUMMARY`, `QABOARD_MLFLOW_X`),
  for every run of the process, not per run or from the code (a tag like `qaboard.x` would be). A step's metrics are
  one `run.log()` only when they come in one batch (`log_metrics`, `log_batch`): an `epoch` logged by its own
  `log_metric()` after the values at that step is the next points' epoch. Lightning's `autolog(log_every_n_step=N)`
  logs epoch metrics at the epoch's index and step metrics at the global step: by step, their plots don't line up
  (`QABOARD_MLFLOW_X=epoch` only helps when the module logs `epoch` itself; not checked with Lightning). `log_metric(timestamp=)` is dropped: a
  point's time is when it's logged (`ActiveRun.log()` takes no time; `SeriesWriter.append` does). [S, behaviour]
- MLflow standalone: reading runs or artifacts of other processes raises; `synchronous=False` is logged synchronously.
  Mirror: `get_tracking_uri()` and artifact URIs show the `qaboard+`/`qaboard-artifacts:` forms; a hand-written
  `mlflow-artifacts:/` URI doesn't resolve; no Databricks. Checked by hand against MLflow 3.18.0 (November 2026, the
  tests' fake QA-Board server): `qaboard:`, `qaboard+sqlite:`, `qaboard+file:` (MLflow 3 wants
  `MLFLOW_ALLOW_FILE_STORE=true` for any `file:` store) and `qaboard+http:` to a local `mlflow server`, with params,
  tags, metrics with steps, `log_text/dict/image/table/artifact`, `get_run()` and a failed run; the tests pass with it.
  `MirrorRegistry` was checked once, against an MLflow 3.18 server. [M, behaviour]
- wandb: when wandb isn't installed, the runner puts the shim in `sys.modules['wandb']`: libraries that probe for
  wandb (Transformers' `report_to`) may think it's installed and reach submodules the shim lacks (warned no-ops).
  `WANDB_MODE=offline` keeps the QA-Board run local too. Tests use a fake wandb (`TestRunner` is
  skipped where wandb is installed). Checked by hand against wandb 0.31.2 (November 2026, `WANDB_MODE=offline`, the
  run made shared by the test script): `python -m` (exit codes, an exception), `mirror()`, `define_metric`, summary,
  artifacts, `alert`, and without wandb installed; again with wandb 0.31.3 (December 2026): `WANDB_MODE=offline`
  mirrored, `define_metric("val/*", step_metric="epoch", summary="max")`, `hidden=True`, images with boxes,
  histograms and tables per step. [S, behaviour]
- wandb: `define_metric(goal=...)` and `summary="best"` are kept for older wandb versions: wandb 0.31's
  `define_metric()` has no `goal` (a TypeError from wandb itself when mirrored). Goals are process-wide
  (`qaboard.metrics.define_metric`), given to each metric the run logs that matches, a name over patterns: a later
  run in the process with the same names gets them too. `hidden=True` is said, not kept: W&B hides the series from
  its automatic charts only, and keeps it in the summary, so it stays a metric here. [S, behaviour]

### Robots' recordings
- A `.bag` or `.db3` is converted in the temporary folder, which needs as much free space as the bag, and reads slower than an MCAP: every
  message goes through `rosbags`, in Python.
- `qa run` in a shared storage saves a `.bag` and the MCAP made from it: we never delete the project's files, and the server counts both. The
  run's log and the docs say how to avoid it.
- A field is read by decoding its whole message. For one that is a list of thousands of objects (a LiDAR's custom points), it takes 16 ms or
  more per message: a 1.2 GB recording took 2 minutes with such a topic, 2 seconds without.
- The recorder's clock is the only one we use. When it's set while recording (a robot that starts in 1970), the times are wrong and `qa`
  says so.
- Some nodes log at the wrong level (`Subscribed to event...` as a warning). There is no option to ignore a node: errors and warnings have
  their own metric, and a rule on `events/<name>` only looks at one name.

### Local changes
- Runs of a local `qa batch` that start more than 5 seconds after its capture (`FRESH_BATCH_SECONDS`) run `git status`
  again to check the batch's fingerprint: on a repository where status takes seconds, a 1000-run batch still pays
  it for most runs. A longer window would record the batch's patch for runs that started after an edit. [S, behaviour]
- `start_run()` saves no patch when the server, away at the start, only answers once the run ended (`qa run` does),
  nor the unpushed commits' patch of a run without uncommitted changes, whenever it answers. [S, behaviour]
- With a storage shared with the server, `qa` writes the patches itself: `runs.local_changes` is followed by `qa`,
  not enforced. Only uploads are refused. [M, behaviour]

### Pipelines (`qaboard/pipelines.py`)
- **The pipeline's run waits for its batches**: on LSF and the like it holds a job slot while it only waits, and the
  machine it runs on must be able to start runs (`runner: local` on the pipeline runs it where it was started).
- **Where runs went** comes from `qa batch --save-runs`, written once the batch is done: never from a `--list` made
  before (it says where a run *would* go, and runs reused or pending elsewhere stay where they were). `commit:` steps
  still use `--list`: they start nothing. A batch that crashes before saving its runs fails its step.
- **Kept for compatibility**: a step's `batches_file` is also given to the next steps; *batches.json* is keyed by
  batch name, so a batch run twice keeps only its last runs there (the steps' `runs.json` don't have this problem);
  `PIPELINE_OUTPUT_DIR` and `PIPELINE_TUNING_FILE` are set in the process' environment (postprocess code read them);
  a list of commands is joined with `&&`; `{{output_dir}}` ends up replaced too, since commands are formatted until
  they stop changing.
- **Interpolation exposes the environment**: `{ANY_ENV_VAR}` works, like `$ANY_ENV_VAR`. Commands are written by the
  people who can already run code in the project, so it's not a new trust boundary.
- **Steps are not runs**: the web app reads them from `pipeline.json` (or the definition, for pipelines a project's
  own `run()` does). No comparison of a step with the reference's pipeline, no "rerun from this step"
  (`docs/dag-pipelines-proposal.md`). Editing a step changes the pipeline's folder (its configurations), so
  `use_cache` misses on batch steps whose `configs`/`database` use `{output_dir}`.
- **Tuning Analysis** leaves pipelines out when their batch also has other runs; `qa optimize` on a pipeline would
  mix the runs of its batch steps into its objective (they share the `label|iterN` label): give them their own label.
- **Matrices**: siblings that run the same batch step at the same time use each other's pending runs
  (`--action-on-pending=sync`); without a server (`--offline`) they can't see them and run them each.
