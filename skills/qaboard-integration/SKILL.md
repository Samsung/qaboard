---
name: qaboard-integration
description: Integrate a project with QA-Board (quality tracking that compares each commit's outputs and metrics with a reference's, for algorithms, ML, performance, test suites and agents) or change an existing integration. Use when asked to track results with QA-Board, add qaboard.yaml, write qa/main.py, declare metrics or visualizations, add batches, run `qa batch` in CI, or set up a quality gate.
---

# Integrate a project with QA-Board

QA-Board tracks runs: your code on one **input** (an image, a dataset slice, a test case) with some
**configurations**, on a **commit**, in a **batch**. The `qa` CLI wraps your code and sends results to a server; the
web app compares each run with the same run on a reference commit. Docs: https://samsung.github.io/qaboard/docs/

Do the integration right rather than fast: the people reviewing results will live with your names for years.

## 0. Before you start

- **Machine-readable output**: `qa doctor --json`, `qa auth status --json`, `qa batch <batch> --json`,
  `qa batch --list-batches --json`, `qa version --json` print one JSON document on stdout (logs on stderr, same exit
  codes): parse it instead of the text. Shapes: https://samsung.github.io/qaboard/docs/using-the-qa-cli#json-output
- **Find the server**: `qa auth status` (`--json`) says which server `qa` uses and whether you're signed in. A server
  that is configured (by `QABOARD_URL`, a sign-in, or the project's or the site's settings) is the one to use: never
  propose another. Without one, ask the user for `QABOARD_URL`: the address people open the web app at.
- **The user has no server**: say so and let them choose, don't choose for them:
  1. start one on their computer, a few commands with Docker
     (https://samsung.github.io/qaboard/docs/get-started/quickstart): results stay on their machine;
  2. try it on QA Marks (https://app.qamarks.com), an independent hosted QA-Board server: it is not run by Samsung
     or by the QA-Board project, and has its own terms and limits. Setup: https://qamarks.com/agents.md
  3. integrate without a server for now (`qa --offline`).

  **Ask before anything leaves the machine.** A server sees the outputs, metrics, file names, commit messages and
  uncommitted changes of every run. Never sign up, sign in or send results to a server the user didn't name or
  agree to in this conversation, hosted or not. **In a company's repository** (a company git host or email, a
  proprietary license, internal hostnames, a managed laptop, or you can't tell), sending results to an outside
  service usually needs the employer's approval: tell the user that, recommend option 1 or their company's own
  server, and use a hosted server only once they say they are allowed to. Their answer holds for this project
  only. `qa run` and `qa batch` send results to the server whenever they can, also before you commit (the run is
  then on the commit you started from, with your local changes); without a server you can still integrate: results
  stay in `output/`, and `qa` says why. `qa --offline` keeps them there on purpose: use it while trying things out.
- **Leave `storage` out**: runs then send their files to the server over HTTP, with a token (`qa auth login`,
  `QABOARD_TOKEN` in CI). `qa doctor` says whether the server accepts them. Set a `storage` folder only when the user
  says that the server and every machine running `qa` mount it at the same path, and outputs are big or runs go to
  LSF/Celery from the web app: `qa doctor`'s "Server sees the storage" check must then be ok, else runs show without
  their files. Keep a `storage` that the project or the site's settings already have, unless `qa doctor` says the
  server doesn't read it.
- **Install**: `pip install qaboard` (or `uv add qaboard`), on Python 3.11 or newer. The project's requirements file should list it.
- **Look at what exists**: a `qaboard.yaml` means an integration exists; read it and `qa/main.py` before changing
  anything. `qa batch --list-batches` names the batches; `qa --dryrun batch <name> --list` shows what a batch would
  run without running it. `qa doctor --json` says what's missing (each check's `status` and `fix`).
- **Pick the shape** (decide, say why):
  - **Wrap** (default): `qa run --input X` calls your `run(context)` once per input. Use it for evaluation code,
    pipelines, simulators, benchmarks: anything that processes an input and writes files.
  - **Import**: results already exist (a benchmark, a vendor's outputs): `run()` copies or links them and computes
    metrics. See https://samsung.github.io/qaboard/docs/running-your-code#import-existing-results
  - **Import a table** (CSV, TSV: hap.py's extended.csv, a sweep): a run per row, without code:
    `qa upload --each-row results.csv --input-from scene` (`--config-from lr,seed`, `--where Filter=PASS`; `qa --dryrun upload`
    prints what the columns become). https://samsung.github.io/qaboard/docs/upload-results#each-row
  - **Import a benchmark suite**: the project has pytest-benchmark, Google Benchmark, hyperfine, Criterion, JMH,
    BenchmarkDotNet, Catch2 or `go test -bench`, or load tests with k6, vegeta or Locust. Don't convert results by hand: `run()` runs the harness, saves its file in `output_dir`, lists
    it in `outputs.visualizations`, and returns `benchmark_metrics(path)` (`from qaboard.benchmarks import
    benchmark_metrics`). One input per suite or binary is enough. Configure the harness to repeat measurements:
    QA-Board calls changes within the reported spread noise, it doesn't repeat runs.
    https://samsung.github.io/qaboard/docs/benchmarks
  - **Training loops and notebooks** don't fit a wrapper: create the run from the code itself with
    `qaboard.start_run()`, `run.log({...}, step=...)` at each step (log `epoch` too, with
    `start_run(x={"val/*": "epoch"})` to plot validation metrics by it), `run.log_metrics()` at the end
    (https://samsung.github.io/qaboard/docs/log-from-code). Name experiments `<area>/<question>`
    (`experiment="backbone/lr-sweep"`), seeds in `configs`, and save checkpoints under
    `run.output_dir / "checkpoints"`: the web app's Runs page lists them. What describes the input (device, scene, activity)
    goes in `metadata={...}`: the web app groups runs by it, and it doesn't identify the run
    (https://samsung.github.io/qaboard/docs/log-from-code#metadata). Evaluate the trained model with a `run()`
    that takes the model id as a tuning parameter (https://samsung.github.io/qaboard/docs/deep-learning).
    Trainings on machines without network: `start_run(share="later")`, then `qa sync <run folder>` from a machine
    that reaches the server; runs whose server was away are kept to send the same way
    (https://samsung.github.io/qaboard/docs/log-from-code#send-later).
    Code that already logs with Weights & Biases or MLflow needs no rewrite: `python -m qaboard.integrations.wandb
    train.py` (its `define_metric(step_metric="epoch")` plots by epoch;
    https://samsung.github.io/qaboard/docs/from-wandb), or `MLFLOW_TRACKING_URI=qaboard: python train.py`
    (`QABOARD_MLFLOW_X=epoch` plots by epoch; https://samsung.github.io/qaboard/docs/from-mlflow).

## 1. Create the files
`qa init` writes a commented `qaboard.yaml` and `qa/main.py`; prefer editing those to writing from scratch. Minimal
`qaboard.yaml`:

```yaml
# yaml-language-server: $schema=https://samsung.github.io/qaboard/qaboard.schema.json
project:
  name: group/repo             # as on the git host, lowercase
  url: https://git.example.com/group/repo
  entrypoint: qa/main.py
  reference_branch: main       # commits are compared with the latest results on this branch
inputs:
  database:
    linux: inputs              # inputs are paths relative to this folder (absolute paths are fine, {project} and $VARS expand)
                               # server that doesn't see the machines' disks: `database: s3://bucket/folder`, see references/qaboard-yaml.md
  globs: labels.json           # how to recognize an input when a batch lists a folder
  use_parent_folder: true      # the input is the folder containing the matched file
  batches: qa/batches.yaml
outputs:
  visualizations: []           # what each run card shows, see step 4
# no `storage`: runs save their files in output/ and send them to the server
```

Every key: `references/qaboard-yaml.md`. Check the file in the editor with the schema above, or run `qa get config`.

The first results `qa` sends create the project on the server, if the server lets you: `qa project check` says
whether you can, else whom to ask, or which namespace to use instead (e.g. `project.name: <your user name>/repo`).
`qa project create` creates it before any run. Don't rename `project.name` afterwards: results are stored under it
(https://samsung.github.io/qaboard/docs/project-init#the-project-on-the-server).

## 2. Write `run()` in `qa/main.py`
```python
from qaboard import Metric

def run(context):
    result = my_code(context.input_path, params=context.params)     # your code
    result.image.save(context.output_dir / "output.png")           # files to look at
    return {
        "psnr": Metric(result.psnr, label="PSNR", suffix=" dB", smaller_is_better=False, target=30),
        "runtime": Metric(result.seconds, suffix=" s", smaller_is_better=True),
        "is_failed": False,
    }
```
- `context.input_path` (absolute), `context.output_dir` (created and emptied by `qa`), `context.params` (the merge of
  the configurations' mappings and tuning parameters), `context.configs` (the list), `context.platform`,
  `context.forwarded_args`. Full list: https://samsung.github.io/qaboard/docs/running-your-code#useful-context-properties-reference
- `qa/main.py`'s folder is on the import path: keep helpers next to it, import the project's own code.
- Return a flat dict of numbers. Wrap them in `Metric(...)` where they're returned (the default), or call
  `define_metric("psnr", ...)` once at module level for a metric returned from many places: the web app then knows the
  unit, the target and which way is better, and the gate can use them. Without it, QA-Board guesses the direction of a few
  names only (`rmse`, `psnr`...) and says it's a guess: declare them. Only the metrics a run returns get definitions:
  `define_metric` for a metric the run doesn't return does nothing. Don't write `metrics_definitions.json` from
  Python: `qa` writes it at the end of the run. Strings become tags; `"params": {...}` adds configuration tags (e.g.
  the model evaluated), `"badges": [...]` links (model card, training run).
- Don't write a field's usual scores yourself: `from qaboard.scoring import bd_rate, x_at, ranking_metrics, coco_metrics`
  gives the BD-rate of a codec, where a curve reaches a value (SNR at 10% BLER), NDCG/recall/MRR with the count of
  unjudged documents, and COCO's AP per size and class (`qaboard[coco]`). What wasn't measured is `None` or left out:
  don't turn it into 0. https://samsung.github.io/qaboard/docs/scoring
- Return `"is_failed": True` when the output is unusable; don't raise for expected failures. A bad result isn't a
  failure: give the metric a pass/fail target (`target=30, target_passfail=True`), or return `"missed": "why"`.
- Code in another language: run it with `subprocess`, stream its output (it goes to the run's `log.txt`), and read
  its `metrics.json` from `output_dir` (`qa` merges it). It can write `metrics_definitions.json` next to it (your
  Python's `Metric`/`define_metric` win over it).
- Expensive metrics from files: put them in `postprocess(runtime_metrics, context)`, which `qa postprocess` and
  `qa batch --action-on-existing postprocess` can redo without rerunning. Metrics a one-off script adds to existing
  runs (`run.log_metrics()`, see the `qaboard-results` skill) don't belong in the project's code; metrics the project should
  always have do.

- To help people tune from the web app, add an optional `params(context)` that returns the parameters of
  `context.configs` (key, type, current value, range...): the form then suggests them and checks values. Check it with
  `qa batch <batch> --list-params`. Format: https://samsung.github.io/qaboard/docs/tuning-from-the-webapp#describe-your-parameters
  If the code is a pipeline, also return its `blocks` (order, streams read and written, the `file` each output is saved
  to): people can then open a run's **Simulation**, change it block by block, and stop it after a block or bypass some (`stop`, `bypass`). Format: https://samsung.github.io/qaboard/docs/tuning-from-the-webapp#describe-your-blocks

Details and a complete example: `references/entrypoint.md`.

## 3. Batches
`qa/batches.yaml`: named lists of inputs and configurations. Name the CI batch `ci`, keep it small enough to run on
every push, and give it the inputs that matter for the decision ("does this commit regress?").

```yaml
ci:
  inputs: [slices/indoor, slices/outdoor]
  configs: ['${matrix.model}', size-320]
  matrix:
    model: [fp32, int8]
nightly:
  inputs: [slices/*]
  configs: [fp32]
```

Configurations are strings or mappings; the project decides what they mean (names of config files, mappings merged
into `context.params`). Check with `qa --dryrun batch ci`, then run `qa batch ci`: it prints the link to the results in the web app
(`qa --offline batch ci` keeps them in `output/`). https://samsung.github.io/qaboard/docs/batches-running-on-multiple-inputs

## 4. Visualizations
List the files `run()` writes that people should see, in `outputs.visualizations`. The extension picks the viewer:
images (`.png`, `.jpg`, `.tif`...), videos, Plotly plots (`*.plotly.json`: `{"data": [...], "layout": {...}}`), flame
graphs (profilers' files as they are: `*.folded`, `*.speedscope.json`, pprof's `*.pb.gz`, `*.cpuprofile`; `perf script` through
`qaboard.flamegraphs.save_flame_graph`, https://samsung.github.io/qaboard/docs/flame-graphs), benchmark files
(`*.benchmarks.json`, `*-bench.json`...), LLM conversations (`transcript.json`: `{"messages": [...]}` in OpenAI's, Anthropic's or Inspect's shape; Inspect
JSON logs with `type: transcript`; promptfoo's `results.json`: `qa upload results.json` makes a run per test, with its pass rate and cost), HTML reports (no scripts), point clouds (`.pcd`, `.ply`, `.las`), 2D fields of numbers (`.npy`, `.npz`, NetCDF `.nc`, `.fits`, float or georeferenced `.tif`: save the array, not a PNG of it), 3D volumes (NIfTI `.nii`, MRC `.mrc` and `.map`, gzipped too; `unit: Å` when the file can't say it; `path_labels: labels.nii.gz` draws a label map over them), robotics recordings
(`.mcap`, `.rrd`: the Rerun viewer, https://samsung.github.io/qaboard/docs/viewers#recordings), what happened during the run and when
(`events.jsonl`, `*.events.jsonl`: a JSON object per line, `{"time": 12.4, "name": "collision", "severity": "error", "text": "with pallet_3"}`, shown without configuration as what is new and gone against the reference; write the file even when it's empty, https://samsung.github.io/qaboard/docs/viewers#events), CSV and TSV (`.csv`, `.tsv`; other names with `type: csv`: signals over time open as curves on the reference's axes, lists as a table; `key: peak` matches rows, https://samsung.github.io/qaboard/docs/viewers#csv), S-parameters (`.s2p`...) and ngspice's or LTspice's `.raw` as curves (`columns: [V(out)]` picks the signals, https://samsung.github.io/qaboard/docs/viewers#signals), binary files (`.bin`, `.dat`, or `type: binary`: say how to read what C code dumps, `layout: uint16 640x480` for a matrix, `struct: "uint32_t id; float x, y;"` for records, https://samsung.github.io/qaboard/docs/viewers#binary-files), text (diffed; `path_groundtruth: truth.txt` marks the words of transcripts and translations that are wrong).
`path: "frames/:frame.png"` makes one visualization with a slider over the files; `default_hidden: true` for debug
files. https://samsung.github.io/qaboard/docs/visualizations

Write the files people need to judge a run next to the reference's: the output, the input, an error map or a plot.
Don't write hundreds of MB per run by default.

## 5. CI and the quality gate
Add a job that installs `qaboard`, builds, and runs `qa batch ci` with `QABOARD_URL` set (results are always sent in
CI; `QABOARD_TOKEN` with the `ingest` scope marks them verified). Run it on the reference branch too, or there is
nothing to compare with. Templates: https://samsung.github.io/qaboard/docs/ci-integration

Then `qa gate` after `qa batch`, with rules in `qaboard.yaml` (experimental). Don't invent limits: get them from results.
1. `qa gate --init >> qaboard.yaml` writes rules for the key metrics, with limits above what they usually move by (it needs
   results of the reference branch, and refuses if there's a `gate:` section). Keep those worth stopping a change for.
2. `qa gate --explain` (or `--explain --json`) says what each rule does and what's wrong with it. Exit 1: fix the errors.
3. `qa gate --backtest 20` says which of the reference branch's last commits they'd have failed. Show the user: are they the
   ones they'd have wanted to stop? Where they aren't sure, `on_fail: warn` in the rule says it without failing.

```yaml
gate:
  reference: main
  expect_batches: [ci]         # undecidable until `qa batch ci` has runs
  rules:
    - {metric: ap_small, max_regression: 10%}                      # the median over the tests
    - {metric: map, min: 0.15, per_test_max_regression: 25%}       # and no test much worse than in the reference
    - {metric: unsafe_actions, per_test_max: 0}                    # not once: `max: 0` would check the median
    - {metric: latency_p99, per_test_max_regression: 10%, allowed_tests: 2, on_fail: warn}   # noisy, and new
  max_failed_runs: 0
  max_missing_tests: 0         # when CI always runs every test. Without it, dropped tests are only said
  max_missed_runs: 0           # runs that worked and miss their targets. Not checked without it
```
Rules by need (noisy numbers, pass/fail metrics, simulations, platforms, evals): https://samsung.github.io/qaboard/docs/quality-gate#recipes
Once CI saves the artifacts (`qa save-artifacts`), anyone can run a batch on a pushed commit as the web app does:
`qa --label <name> batch --commit <sha> <batch>`, without a checkout of that commit.
https://samsung.github.io/qaboard/docs/tuning-from-the-webapp#from-the-command-line

Rules about regressions need the metric's `smaller_is_better`; `max_change` and `per_test_max_change` don't, for
results that shouldn't move either way. A rule with `batch: perf` checks only the runs of
`qa batch perf`, one with `input: metals/*` only the runs on those inputs: the gate can't decide until those exist. `qa gate --post-status github --post-comment github`
reports on the pull request; whether it blocks the merge is the user's choice, a required check:
https://samsung.github.io/qaboard/docs/quality-gate-pull-requests#block-the-merge. From a laptop, `qa --label X batch ci` saves `@<user>| X`: `qa gate --label X
--reference-label default` compares it with the reference branch's CI results. Without `gate.rules` on metrics, PASS
only means no run failed. https://samsung.github.io/qaboard/docs/quality-gate#local

## 6. Tell the agents of the project
Add the snippet in `templates/AGENTS.md` to the project's `AGENTS.md` or `CLAUDE.md`: how to run the batch, and that a
change is "better" only after comparing its runs with the reference's in the Metrics diff. Pair it with the
`qaboard-results` skill.

## Checklist before saying it's done
- [ ] `qa run --input <one input>` works from a clean checkout, prints the metrics (as JSON, on its last line of stdout), exits 0; `output/...` has the files.
- [ ] `qa --dryrun batch ci` lists the expected runs; `qa batch ci` passes (`--json`: `"ok": true`); a failing input returns `is_failed: True`.
- [ ] `qa doctor` reports no error. If the user wants it, `qa completion install` completes batch names and options in their shell.
- [ ] Metrics are declared (`Metric`/`define_metric`/metrics file) with `smaller_is_better`, units and targets where
      they exist. Names are stable snake_case keys; labels are for people.
- [ ] `qa batch ci` shows the runs in the web app with their visualizations (ask the user to look, or use the
      `qaboard-results` skill to read them back).
- [ ] CI job added; the reference branch runs it; `qa gate` has rules for the metrics that matter, `--explain` has no error, and the user saw `--backtest`.
- [ ] `qaboard.yaml` has no secrets, no absolute user paths; `output/` is in `.gitignore`.
- [ ] Nothing in the repository deletes or rewrites files under `storage`: runs' folders are shared.

## Mistakes to avoid
- Using the metric key as its label (`psnr_db_mean_over_frames`): keys are code, labels are UI.
- Returning nested dicts as metrics: flatten (`ap_small`, not `ap: {small: ...}`).
- Writing outputs anywhere but `context.output_dir`.
- Making `run()` depend on the current directory: `qa` changes to the project's root.
- Big inputs in the repository: the database is a path, keep data where it is.
- One huge batch: CI should answer in minutes; nightly batches can be large.
