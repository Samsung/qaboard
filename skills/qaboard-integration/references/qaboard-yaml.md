# qaboard.yaml: the keys that matter

Schema with every key: https://samsung.github.io/qaboard/qaboard.schema.json. Site defaults (a `qaboard-site-*`
package or `QABOARD_SITE_CONFIG`) are merged under the project's file: don't repeat `storage` or runner settings that
the site provides.

## project
| Key | Meaning |
|---|---|
| `name` | `group/repo`, the git host's path, lowercase. Subprojects in a monorepo: a `qaboard.yaml` per folder with `project.name: group/repo/sub` (https://samsung.github.io/qaboard/docs/monorepo-subprojects). |
| `namespace` | For a `name` without namespace (`isp`): where to create it, e.g. your user name: the project is `alice/isp`. Default: `$QABOARD_NAMESPACE`, else none (https://samsung.github.io/qaboard/docs/project-init#the-project-on-the-server). |
| `url` | The repository's URL. The server reads commit messages and avatars from it when it can (https://samsung.github.io/qaboard/docs/backend-admin/git-hosts). |
| `entrypoint` | The Python file with `run()`, relative to the project's root. |
| `reference_branch` | New commits are compared with this branch's latest results. Usually `main`/`master`/`develop`. |
| `description`, `avatar_url` | Shown in the web app's project list. |

## agent
| Key | Meaning |
|---|---|
| `setup` | A command an agent (`qa agent run`, on the team's machine) runs in the project's folder before a commit's batches, e.g. `make`. Docs: https://samsung.github.io/qaboard/docs/backend-admin/agents |

## inputs
| Key | Meaning |
|---|---|
| `database` | Where inputs are: `{linux: ..., windows: ...}` or one path. Relative to the project's root, or absolute. `{project}`, `{subproject}`, `$VARS` expand. Default `/`. |
| `database: s3://bucket/folder` | Inputs in a bucket the project's owners connected to QA-Board for "Inputs" (Admin → Storage): `qa batch` lists them through the server, `qa run` downloads its input, the server reads them for thumbnails and the viewers. The choice when the server doesn't see the machines' disks. https://samsung.github.io/qaboard/docs/inputs-in-buckets |
| `cache` | Where `qa run` downloads inputs from buckets (default `~/.cache/qaboard/inputs`; `$QABOARD_INPUTS_CACHE` wins). On a cluster: a disk the machines share. |
| `mounts` | `{s3://bucket/folder: /mnt/folder}`: where machines already have a bucket's files, read there instead of downloaded (`$QABOARD_INPUTS_MOUNTS="s3://bucket/folder=/mnt/folder,..."` wins). |
| `previews` | `false`: runs don't send a small preview of their input to servers that don't read its file (default `true`; image files, and the formats the site's image readers read). |
| `globs` | How to find inputs under a folder a batch lists: `'*.jpg'`, `labels.json`. A list is fine. |
| `use_parent_folder` | `true`: the input is the folder that contains the matched file (a dataset slice, a recording). |
| `batches` | The batch files, a path or a list (`qa/batches.yaml`). |
| `types` | Several kinds of inputs with their own `globs`/`database`, selected with `qa --type` or per batch (https://samsung.github.io/qaboard/docs/inputs#advanced-handling-multiple-input-types). |

Input metadata (tags, scene, lux...) comes from a `metadata(context)` function in the entrypoint, or from an
external database: https://samsung.github.io/qaboard/docs/metadata-integration-external-databases. The web app filters and
groups runs by it.

## outputs
| Key | Meaning |
|---|---|
| `metrics` | A metrics file (`qa/metrics.yaml`): `default_metric`, `summary_metrics`, `main_metrics`, optional `available_metrics` with definitions. Not required: declare metrics in code, with `key=True` for the few that matter, which replaces these lists. |
| `visualizations` | A list of `{name, path, type?, default_hidden?, cover?, side_by_side?, ...}`. `path` is relative to the run's output folder; `:name` parts make a slider/select. `cover: true`: the image that stands for the run in the Tiles layout; without it, the web app picks a result by its name (not an input, mask, debug image or plot). `side_by_side`, for *\*.plotly.json*: by default the references' curves are drawn dashed on the same axes, unless the plots would hide each other (heatmaps, pies...); `true` or `false` only sets the view people see first, they can switch: leave it out unless the default doesn't suit the plot. Give traces and subplots names: they are matched by them. For CSV files (*.csv*, *.tsv*, or `type: csv`): `x` (the axis of the curves), `columns`, `key` (the column that matches rows with the reference's, or a list), `tolerance` (`0.05`, `2%`, or `{column: ...}`); all optional. |
| `system_metrics` | What runs use of their machine is measured by default (`false` turns it off). `[peak_memory, peak_gpu_memory]` also makes those peaks metrics of each run, in MiB, for tables, Trends and `gate` rules: don't measure them again in the code. https://samsung.github.io/qaboard/docs/system-metrics#metrics |
| `recordings` | Robots' recordings (`.mcap`, `.bag`, `.db3`): `true` has `qa run` count the errors and warnings of their logs (`qa upload` always does; `false`: never). `events: [collision]`: names always counted, in `events/collision`. `topics: {speed: /odom.twist.twist.linear.x}`: plots, and metrics with `{topic, metrics: [max, p95, {time_over: 0.5}], abs: true}`. Needs `qaboard[recordings]`. https://samsung.github.io/qaboard/docs/robot-recordings |
| `style` | CSS for the run cards, e.g. `{width: 840px}`. |
| `controls` | Toggles the UI passes to all viewers (`{type: toggle, name: show_debug, default: false}`). |
| `action_on_existing` | What `qa batch` does for runs that already have results: `run` (default), `postprocess`, `sync`, `skip`. |

## Batch files (`qa/batches.yaml`)
```yaml
ci:                           # qa batch ci
  inputs: [a/, b/x.jpg]       # paths relative to the database; folders are searched with inputs.globs
  configs: [base, {gain: 2}]  # strings and mappings; your run() gives them meaning
  platform: linux             # optional
  database: {linux: /other}   # optional, this batch's inputs live elsewhere
  matrix: {model: [fp32, int8]}   # expands '${matrix.model}' in configs/platform: one run per combination
  lsf: {max_memory: 3072}     # optional: a runner's settings for this batch's runs
  collections: [night/hard-cases@2]   # optional: inputs, or regions of inputs, saved in the web app
  annotations: {sets: labels/cars, labels: [car, van]}   # optional: what people marked on each input, for context.annotations. `sets` is required
  one_run_per: annotation     # optional: a run for each of these, context.annotation. Default: input
aliases:
  all: [ci, nightly]          # qa batch all
```
Labels the team already has become a set with `qa annotations import labels/cars labels.json --images <folder>` (COCO), or `qaboard.annotations.save()`: https://samsung.github.io/qaboard/docs/data-lifecycle#import-labels
`annotations` don't choose the inputs: one without any runs with `[]`, but not with `one_run_per: annotation`. When someone changes one, its runs are
done again in place, also with `--action-on-existing skip`. A renamed set still answers to its old name. For a gate that doesn't move when people correct labels, pin a day that is over (UTC): `sets: labels/cars@2027-09-01`, or a time, `@2027-09-01T14:05Z`. In a script: `start_run(path, annotations=list(qaboard.annotations.find("labels/cars", inputs=[path])))`, so that comparisons know when they changed. The reference must run again too: until then, comparisons and the gate leave these runs out. https://samsung.github.io/qaboard/docs/batches-running-on-multiple-inputs#annotations

Reuse with YAML anchors; select inputs by metadata; several files: https://samsung.github.io/qaboard/docs/batches-advanced

A pipeline runs batches and commands in order, in one run: `{type: pipeline, steps: [{batch: images},
{run: "python calibrate.py {steps.images.output_dirs} --output {output_dir}/calib.yaml"}]}`. Commands use earlier
batch steps with `{steps.<name>.output_dirs}`, `.runs_file`, `.files[<path>]`. QA-Board's pipelines are opt-in:
`pipelines: {engine: builtin}` in qaboard.yaml; without it, runs of type `pipeline` go to the project's own `run()`.
Docs: https://samsung.github.io/qaboard/docs/pipelines

A `view` mapping in `configs` (or in an input's metadata) says what the run's card opens on:
`{view: {show: [Histogram], images: {mode: difference, target: input, diff: {method: deltaE, max: 3, scale: log}}}}`.
`show`: visualization names; `images.mode` (`side-by-side`, `wipe`, `single`, `difference`), `images.analysis`
(`histogram`, `profiles`, `stats`), `images.roi` (`[{x, y, w, h, label, description, color}]`, in the input's pixels: say in `description` what to look at); `images.annotations`: sets of annotations to show besides those the run used
(`[noise/flat-areas]`, short for `[{set: noise/flat-areas}]`; `false`: none); `images.compare` / `images.target`: what images are compared with
instead of the reference, or as the target both are compared with (`input`, or a run file like `gt/{name}`; no need to
save difference images); `images.diff`: `{method, max | gain, scale: linear | log, aggregation: max | rms | mean}`.
`videos.first_frame` / `videos.frame_step`: how the videos' frames are numbered, for clips cut from a recording. A number, or one per
file: `{front.mp4: 1200}`. When the code knows it, `run()` returns it: `{"params": {"view": {"videos": {"first_frame": 1200}}}}`.
Title the x axis of plots by frame *Frame* (or set `frame_axis: true`): a click then shows the frame in the video.
https://samsung.github.io/qaboard/docs/viewers#frame-numbers
Docs: https://samsung.github.io/qaboard/docs/visualizations#per-test-views

## artifacts
What `qa save-artifacts` stores per commit so that runs can be started from the web app later (builds, configuration
files): `{build: {glob: 'build/*.so'}}`. https://samsung.github.io/qaboard/docs/storage/artifacts

## gate (experimental)
Start with `qa gate --init >> qaboard.yaml`, check with `qa gate --explain`, choose limits with `qa gate --backtest 20`.
- `rules`: each has a `metric` (a name, a list, or a pattern like `"latency_*"`) and limits, on the median over the tests:
  `max_regression`, `max_change` (up or down, for results that shouldn't move), `min`, `max`; or on each test: `per_test_max_regression`,
  `per_test_max_change`, `per_test_min`, `per_test_max`. Changes are `5%`, or `1 dB` in the metric's unit.
- A rule's options: `aggregate` (not with per-test limits): median (default), mean, geomean, sum, min, max or a percentile like p99;
  `allowed_tests` (per-test limits: how many may be over, `2` or `5%`); `missing_values: ignore` (by default, a test that stops
  returning a metric fails its rules on changes); `reference` (another one for this rule, e.g. the last release); `on_fail: warn`.
- A rule can check only some runs: `batch`, `label`, `input`, `configuration`, `platform`: a name, a list or patterns.
- `reference` (branch, commit or shared milestone), `labels` (the results to check, as `qa --label` sets them; the CI's is
  `default`; `batches` is its older name), `expect_batches` (the `qa batch` names that must have runs before the gate decides: a
  list, or a list per label).
- `max_failed_runs` (default 0; failed runs aren't in the medians and other aggregates, unless the project's owners turn on
  **Count failed runs** in **Admin → Quality**), `max_missed_runs` (runs that miss their targets), `max_missing_tests` (tests of
  the reference that didn't run): not checked by default. `require_bit_accuracy`: true, or `strict` when no file may be missing.
- `accept`: who may accept a regression, with `/qa accept` in a comment on the pull request: `write` (default, people who can write to the
  repository, or on GitLab merge into the target branch), `others` (not the pull request's author) or `never`. It's a person's decision: never post it, propose the change of `accept` instead of making it.

What isn't in https://samsung.github.io/qaboard/docs/quality-gate is in https://samsung.github.io/qaboard/docs/quality-gate-reference
(`qa` from before August 2027 knows fewer of these keys, and stops with an error for the others).

## bit_accuracy
Which output files `qa check-bit-accuracy` compares byte for byte with the reference's: `patterns`, `ignore`,
`plaintext`/`binary`. Compared with the commit of the reference branch you started from; `compare_with: latest`: with its latest commit. For deterministic pipelines. https://samsung.github.io/qaboard/docs/bit-accuracy

## runners
Where `qa batch` runs: `local: {concurrency: -1}` (all cores; use `1` when measuring latency), `lsf: {queue, max_threads, max_memory}`,
`celery`, `dask`. `default` names the one used without `--runner`. https://samsung.github.io/qaboard/docs/using-the-qa-cli#batch-runners

## storage
Optional. Without it, runs write to `output/` in the project and send their files to the server (`storage: upload` says
it explicitly, e.g. over a site's storage; `QA_STORAGE=upload` for one machine). An optimization for big outputs:
`{linux: /mnt/qaboard, windows: '//server/share/qaboard'}`, a folder that the server and every machine running `qa`
mount at the same path: runs write there and send nothing. Templates like `{project}`, `{user}` are allowed. Servers
without a shared storage refuse runs saved in a folder (`no_shared_storage`). Local-only runs (`qa --offline`, no
server, or a shared storage not mounted here) stay in `output/`. How long results are kept isn't set here: the
project's owners choose in the web app, Admin → Retention (`storage.garbage` is the older way, no longer needed). https://samsung.github.io/qaboard/docs/storage/where-is-the-data

## integrations
Buttons in the web app that link somewhere or trigger a CI job: `[{text: Model registry, icon: cube, href: https://...}]`.
Never write credentials here: webhooks and Jenkins `token` name the project's secrets, `${secrets.NAME}`, that its owners
add in the web app (Admin → Secrets). https://samsung.github.io/qaboard/docs/triggering-third-party-tools#secrets
https://samsung.github.io/qaboard/docs/triggering-third-party-tools
