---
name: qaboard-results
description: Read QA-Board results from scripts and agents, and add metrics and files to runs: the runs a web app page shows (metrics, parameters, output files), run.log_metrics() to add what a script computed, a commit compared with its reference, and whether a change improved things. Use when given a QA-Board URL, when asked to post-process runs, compute a metric on existing outputs, or check a change before claiming it's better.
---

# Read QA-Board results, add metrics and files to runs

QA-Board tracks quality: **runs** (one input, some configurations) in **batches**, on **commits**, compared
with the same runs on a **reference** commit. People pick runs in the web app; its URL names them exactly. Docs:
https://samsung.github.io/qaboard/docs/apis

## From a web app URL
When you're given a URL like `https://qaboard.example.com/<project>/commit/<commit>?batch=ci&filter=night`, use it as is:

```python
import qaboard as qb                              # pip install qaboard

for run in qb.runs(url):
    run.input            # 'slices/outdoor', relative to run.database; run.input_path is absolute
    run.configs          # ('int8', 'size-320', {'score_threshold': 0.3}): configurations, then tuning parameters, like context.configs
    run.params           # the mappings of configs merged, plus what the run reported: like context.params
    run.metrics          # {'map': 0.31, 'latency_ms': 21.3, 'is_failed': False, ...}
    run.output_dir       # Path to its files (shared storage); None if deleted
    run.status           # 'pending' | 'running' | 'failed' | 'missed' (worked, misses its targets) | 'finished'
    run.missed           # why it misses its targets: [{'reason': 'no face found'}, {'metric': 'psnr', 'value': 28.1, 'target': 30, ...}], [] if it doesn't
    run.id (the public id on servers that hide integer ids), run.public_id (what links use, random; None on older servers. `qa` and `start_run()` choose it for the runs they create, a run done again keeps its own), run.commit, run.batch, run.project, run.url, run.input_metadata, run.data, run.created_at
```

- The filter in the URL is applied like the web app does, so you see exactly the runs the person saw. Add
  `status:success` to the filter to skip failed and unfinished runs (they may have no files), or `status:missed` for the runs that worked and miss their targets.
- Without a URL: `qb.runs(project="group/repo", commit="main", batch="ci", filter="night")`. `commit` can be a branch
  or tag; `branch=` gives the latest commit with results on it. `side="reference"` gives the reference bar's runs.
- Runs across commits, like the web app's **Runs** page (trainings, `start_run(experiment=...)`):
  `qb.runs(project="group/repo", experiment="backbone/lr-sweep", since=7)` (that experiment and those under it,
  any commit, running first; `scope="mine"`, `status="failed"` or `"missed"`, `include_ci=True`), or the Runs page's address.
  `run.experiment` names it, `run.series("val/loss")` reads what it logged: `(step, value, time)` rows.
  `run.media("val/samples")` lists the images, tables, audio... it logged (`_step`, `kind`, `caption`, `path`):
  `run.local_path(item["path"])` gives the file. Histograms have no `path`.
  https://samsung.github.io/qaboard/docs/user-guide/runs
- Deleted runs and `qa optimize` iterations are left out unless `include_deleted=True` / `include_hidden=True`.
- Shell: `qa runs "<url>"` prints one output folder per line; `--json` prints everything above. Works outside a project.
- Auth: `qa auth login --server <url>` once, or `QABOARD_TOKEN` (only sent to the configured server). A server behind a
  path prefix needs `server="https://host/prefix"`.

### Add metrics and files to runs
```python
from qaboard import Metric
for run in qb.runs(url + "%20status:success", dry_run=True):   # finished runs only; dry_run prints, drop it to send
    run.log_metrics({"sharpness": Metric(measure(run.output_dir / "output.png"), smaller_is_better=False)})
    run.local_path("checkpoints/last.pt")                        # a file of the run as a local path: its folder if mounted here, else downloaded once
    run.log_artifact("sharpness/map.png", png_bytes_or_path)     # a file in the run's folder, shown in the web app
```
What a commit's CI saved with `qa save-artifacts` (models, binaries), the same way:
`qb.artifacts("group/repo", commit="main").local_path("models/net.onnx")`. `commit`: an id, a branch or a milestone.

`log_metrics`: the server merges the metrics into the run's and records who (the token's user), when and which
script (`run.data["added_metrics"]`, a pencil mark in the web app). Needs `qa auth login` (a token with the `ingest`
scope, developer role). Values: finite numbers, booleans, short texts, None. A metric the run itself returned is
refused unless `overwrite=True` (the run's value is kept as `replaced`); if the run runs again and returns the name,
its value wins. `log_artifact`: writes under the run's folder as you (write access needed), never overwrites unless
`overwrite=True`, keeps your files in a subfolder of their own; the web app lists them at once. Never write in runs'
folders yourself. For metrics the project's code should own, add them to `postprocess()` and run
`qa batch <batch> --action-on-existing postprocess`.

The script's `# /// script` header must list the site's package next to `qaboard` when the server has one (the web
app's **Script** button writes it; `GET /api/v1/config` gives `cli_requirements`).

## Did my change help? (before saying so)
A change is better when its runs beat the *same* runs on the reference, not when a mean moved.

When the `qaboard` MCP server is connected (`qa mcp`, https://samsung.github.io/qaboard/docs/mcp), its tools do the
steps below for you: `compare` (step 3-4, with the tests that moved most and a sign test), `failures` (failed runs
grouped by error, new or not, then those that only miss their targets), `look_at_output` (a run's image next to the reference's, crops of where they differ, binary files: give `layout` when you know how the code writes them, or
a text diff), `look_at_run` (all of one run: metrics, parameters, log, files), `tuning_results` (which values were best, what each
parameter does), `find_runs` (runs across commits, by input, parameter or metric), `compare_files` (the same for any two files, by path or URL: no run needed), `metric_history`, `check_gate` (step 2), `my_work` (what the person, or with `person` a colleague, ran lately, not the CI's).
Still run the batch (step 1) and report with the links they give. When the person should start a tuning
themselves, `prepare_tuning` gives a link to the web app's form filled in. When they'd rather look by themselves, `open_qaboard`
(offered by apps that show views) opens QA-Board's pages in the conversation.

1. Run the batch the project uses in CI, shared under a label:
   `qa --label <topic> batch ci --json`: once it's done, stdout has `ok`, `url` (the results' page) and the `runs`
   with their `output_dir` (what the runs print goes to stderr). Local-only: `qa --offline batch ci` keeps them in `output/`.
   On a pushed commit whose CI saved its artifacts, prefer `qa --label <topic> batch --commit <sha> ci`: QA-Board runs
   the commit's code as from its web app, so results can't come from uncommitted changes. It prints the batch's page
   and returns without waiting (exit 2: the artifacts are being recreated, try later; `--json`: `started`, `url`); `--batches-file` sends batch
   files you didn't commit. Then `qa gate --label <topic> --json` exits `2` while runs are missing or still running.
   Outside CI the batch is saved as `@<user>| <topic>` (the `Results:` link shows it): the gate checks it when the
   commit has no `<topic>`, against the reference's runs with that label, else `<topic>`. When the reference has
   neither (no CI ran `<topic>` there), add `--reference-label default` (the reference branch's CI results) or
   `--reference-label "@<user>| default"` (your `qa batch ci` on it). The messages say which pair was compared.
2. Ask the gate: `qa gate --json` compares the current commit's CI results (label `default`, once CI ran on the
   pushed commit) with the reference (`gate:` in `qaboard.yaml`, else `project.reference_branch`). Exit `0` pass, `1`
   fail, `2` can't decide (reference missing, runs still running or a batch missing: the messages say which,
   https://samsung.github.io/qaboard/docs/quality-gate#undecidable). Read `batches[].checks[]` (`batches[]` has one entry per label)
   for each rule's `status` (pass/fail/warn/skip/unknown; `warn`: a broken rule that doesn't fail the gate, report it), new and reference values, which runs broke it (`worst`, `new_run`,
   `over_limit_tests`), any `note` (runs over a limit that the median respects: a pass, but say it),
   `batches[].missing_tests` (tests of the reference that didn't run) and a check's `lost_values` (tests that stopped returning the
   metric): a pass without them isn't a pass on the same tests, so say it and find out why,
   `batches[].commit.runs.missed` for the runs that miss their targets (they worked: report them apart from failures.
   `missed_tests` says why when `max_missed_runs` fails),
   `batches[].reruns` for the runs that only passed after being done again, and `rules_changes` when the commit
   changed the gate's rules: report both. **Never loosen a rule, drop a test, change the reference or ignore missing values to make
   the gate pass**: fix the regression, or explain it and let a person decide. Nor post `/qa accept` on the pull request: it's how people accept one. To choose limits for new rules, `qa gate --backtest 20`.
   Checks with `"source": "project"` are the project owners' rules, set in the web app: nothing in the repository
   changes them, so fix the regression or ask an owner. A check with `batch` only looked at the runs of those
   `qa batch` names, one with `input` at those on some inputs; `unknown` with "no runs from `qa batch perf` yet" means the results aren't complete: wait or run
   that batch, don't conclude. `qa gate --label nightly` checks other results (`gate.labels`).
3. For other labels, or another reference, use the compare API the gate uses:
   ```bash
   curl -G "$QABOARD_URL/api/v1/commit/<sha>/compare" --data-urlencode project=<project> --data-urlencode reference=main \
     --data-urlencode "batch=@<user>| <topic>" --data-urlencode reference_batch=default
   ```
   `batch` is the label as saved (`@<user>| <topic>` for local runs, `default` for CI's); `reference_batch` is the
   reference's, by default the same.
   `metrics[<name>]`: new and reference `value` (what the Summary shows: the average, or the metric's `aggregation`, input by input: over the new runs that have a reference run, `compared` of them, each against its own) (`median`, `delta` and `delta_relative` are over all the reference's runs on the same inputs, for older versions of `qa`: don't use them); failed runs aren't in these numbers, unless the answer's `count_failed_runs` is true (`?count_failed_runs=true` asks for it); share of runs meeting the target.
   `tests[]`: each run, its reference run and the change per metric, and its `batch` (the `qa batch` name);
   `reference_mismatch` when the pairing isn't exact, `annotations_changed` when the two weren't scored against the same annotations (their numbers aren't compared, `delta` is null): someone changed them since the
   reference's run, that has to run again, or their batches ask for others (`asked`), or only one got some (`only`), `lost_metrics` when the reference run has values it doesn't.
   `reference_only[]`: the reference's tests that didn't run.
   `status` must be `complete`; `running`/`missing` say why.
4. Report per test: which inputs improved, which regressed, which failed; the metric's direction
   (`smaller_is_better`); and the link to the Metrics diff
   (`<server>/<project>/commit/<sha>?batch=<label>&selected_views=table-compare`). Say when a reference run is
   missing or the comparison is partial.

## The HTTP API, when the SDK isn't enough
Base: `$QABOARD_URL/api/v1`. Reading is anonymous unless the server restricts the project; send
`Authorization: Bearer $QABOARD_TOKEN` otherwise.

| Need | Call |
|---|---|
| Recent commits with results | `GET /commits?project=<p>&limit=20&only_ci_batches=true` (`?q=branch:release -wip`, `?from=&to=`, `?with_outputs=true`) |
| A commit's batches and runs | `GET /commit/<sha or branch>?project=<p>` → `batches[label].outputs[id]` (`test_input_path`, `configurations`, `extra_parameters`, `metrics`, `is_failed`, `output_dir_url`; the SDK's `Run` renames them like `run()`'s context) |
| Latest commit with results on a branch | `GET /commit?project=<p>&branch=<b>` |
| A run's files | `GET /output/<id>/manifest` (paths, sizes, hashes); files are at `<server>/s<path>` from `output_dir_url` |
| Compare with a reference | `GET /commit/<sha>/compare?project=<p>&reference=<ref>&batch=<label>` (`&reference_batch=<label>` when the reference's differs) |
| Milestones | `GET /milestones?project=<p>` |
| Projects, branches | `GET /projects?summary=true`, `GET /project/branches?project=<p>` |
| Start a batch on a pushed commit (`act` scope) | `POST /commit/<sha>/batch?project=<p>` `{"batch_label", "selected_group", "tuning_search"?, "batches_files"?, "notify": false}`; `/batch/check` only checks. Same as `qa batch --commit` |

Every parameter and field: `$QABOARD_URL/api/v1/openapi.json` (OpenAPI 3.1), or the guide
https://samsung.github.io/qaboard/docs/http-api. Starting runs or batches needs a token with the `act`
scope: prefer `qa batch --commit <sha>` for a pushed commit, or `qa batch` from a checkout. Where the project has agents on
other machines or sites and the server runs batches too, `--run-on agent` (or `agent:<name>`) sends it to one.

## Don'ts
- Don't modify or delete anything under the results storage (`/mnt/qaboard`-like paths from `output_dir`): folders
  are shared with everyone; write your own outputs elsewhere.
- Don't build the paths of results yourself: a shared run that was done again is in `<folder>_attempt2`, `_attempt3`...
  (`<folder>/latest_attempt.txt` has the number). `run.output_dir`, `qa batch --list-output-dirs` and
  `qa get --input <input> output_dir` give the latest attempt's folder.
- Don't read reruns as repeated measurements: `run.data.get("attempt")` and `run.data.get("previous_attempts")` say a
  run was done again and how earlier attempts ended (status, metrics, who, when), e.g. after a retry; their logs are
  `run.output_dir / "log.attempt<N>.txt"`. Say so when you report a run that passed on a later attempt, and read
  the failed attempt's log before you call it flaky. For statistics, repeat the measurement inside `run()` and
  return what you computed.
- Don't compute statistics across runs with different inputs or configurations as if they were the same test.
- Don't claim "better" from a single run or from `compute_time` alone; latency needs a quiet machine and repeats.
- Don't paste tokens into URLs (`?token=` is read-only and logged).
