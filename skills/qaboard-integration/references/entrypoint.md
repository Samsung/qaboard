# The entrypoint: `run()`, `postprocess()`, metrics and files

`qa run --input X` imports `project.entrypoint` (usually `qa/main.py`), creates and empties `context.output_dir`,
calls `run(context)`, saves what it returns in `metrics.json` and what it prints in `log.txt`, writes a manifest of the
files, and sends the run to the server (unless `--offline`, without a server, or when the project's shared storage, if it sets one, isn't on
this machine: then the run stays in `output/`, and `qa` says why).

## The context
| Property | What it is |
|---|---|
| `input_path` | The input's absolute path. |
| `rel_input_path` | Relative to the database, as given to `qa run --input` and in batches. |
| `database` | The inputs' folder (absolute). |
| `type` | The input type, when `inputs.types` is used. |
| `input_metadata` | From the entrypoint's `metadata()` function, if any. |
| `annotation` | What the run is about when its batch runs on regions of inputs (a collection of them, or `one_run_per: annotation`), else `None`. A dict: `region` (`{type: 'bbox', x, y, w, h}` in the input's pixels, or `{type: 'interval', start, end}` in seconds for some time of a sound or a video, with `x`, `y`, `w`, `h` too when it's about a box), `labels` (a list), and `id`, `set`, `version`, `description`, `color`, `attributes` (what a script or an import says, any JSON) when it's from a set. Crop or cut the input there: a run that never reads it measures the whole input, and `qa` warns about it. |
| `annotations` | All those of the input that the batch's `annotations: {sets, labels}` keep, e.g. the ground truth to score against: a list of such dicts, `[]` when the input has none, `None` when the batch has no `annotations` or without a batch. |
| `configs` | The configurations as given (strings and mappings), then the tuning parameters. |
| `params` | The mappings of `configs` merged, last wins. Usually all you need. |
| `configurations`, `extra_parameters` | `configs` split: the configurations, and the tuning parameters. |
| `platform` | `linux`, `windows`, or what `qa --platform` set. |
| `forwarded_args` | Arguments after the input: `qa run --input A.jpg --verbose` → `['--verbose']`. |
| `output_dir` | Where to write. `pathlib.Path`. |
| `dryrun` | `True` with `qa --dryrun`: print what you would do. |
| `id` | The run's id on the server, `None` for local runs. |

## A complete `run()`
```python
"""qa/main.py: QA-Board runs this file. `qa --config int8 run --input slices/outdoor` calls run(context)."""
import json, subprocess, sys, time
from pathlib import Path

from qaboard import Metric, define_metric

sys.path.insert(0, str(Path(__file__).resolve().parent))   # helpers next to this file
import evaluate, plots                                       # noqa: E402

define_metric("map", label="mAP", smaller_is_better=False, target=0.15,
              description="COCO AP over IoU 0.50:0.95")

def run(context):
    variant = "int8" if "int8" in context.configs else "fp32"
    threshold = context.params.get("score_threshold", 0.2)        # tuning parameters override defaults
    t0 = time.time()
    detections = evaluate.detect(context.input_path, variant, threshold, out_dir=context.output_dir)
    latency_ms = 1000 * (time.time() - t0) / len(detections)
    if not detections:
        return {"is_failed": True, "reason": "no image could be read"}
    ap = evaluate.average_precision(detections, context.input_path / "labels.json")
    plots.precision_recall(ap, context.output_dir / "pr.plotly.json")   # {"data": [...], "layout": {...}}
    (context.output_dir / "detections.json").write_text(json.dumps(detections))
    return {
        "map": ap.map,
        "ap_small": Metric(ap.small, label="AP small", smaller_is_better=False),
        "latency_ms": Metric(latency_ms, suffix=" ms", smaller_is_better=True, target=25),
        "params": {"model": f"detector-{variant}-1.3"},                  # shown as configuration tags, filterable
        "badges": [{"text": "Model card", "href": "https://models.example/detector/1.3", "icon": "cube"}],
        "is_failed": False,
    }
```

`params` can have a `view`: what the run's card opens on, and how its videos' frames are numbered when they are a clip of a
recording (`{"view": {"videos": {"first_frame": 1200, "frame_step": 2}}}`): see *qaboard-yaml.md*.

## Parameters people tune in the web app
Optional. `params(context)` returns the parameters of one configuration (`context.configs`), read with the same code as `run()`:

```python
def params(context):
    settings = load_settings(context.configs)
    return {"version": 1, "params": [
        {"key": "denoise.strength", "type": "Real", "value": settings["denoise.strength"], "min": 0, "max": 1, "description": "Blend"},
        {"key": "denoise.version", "type": "Categorical", "value": "1.1", "categories": ["1.1", "1.2"], "structural": True},
    ]}
```

- `key` (what `run()` reads in `context.params`), `type` (`Integer`, `Real`, `Bool`, `String` or `Categorical`) and `value` are
  required. Optional: `min`, `max`, `categories`, `shape` (a matrix's), `description`, `unit`, `step`, `default`, `group`, `source`,
  `readonly`, `structural` (changing it changes which parameters exist).
- No `context.output_dir` there. Define it in the entrypoint, or import it by name, not with `*`.
- Check it with `qa batch <batch> --list-params`, which warns about what looks wrong. Format and limits:
  https://samsung.github.io/qaboard/docs/tuning-from-the-webapp#describe-your-parameters

## Metrics
- A dict. Numbers are plotted and compared; strings are tags, up to 500 characters; `is_failed` is a boolean. Nested dicts are
  named with "/": `{"latency": {"p99": 12}}` is `latency/p99`. NaN is null. Lists aren't metrics: save a file. Rules:
  https://samsung.github.io/qaboard/docs/computing-quantitative-metrics#values
- Keep them few: what you would put in a pull request's description. Put the details in files that a viewer opens.
- Declare with `Metric(value, label=, short_label=, description=, suffix=, scale=, precision=, smaller_is_better=,
  target=, target_passfail=, tolerance=, key=, plot_scale=, change=)`, or once with `define_metric(name, ...)` at module level, where a name with `*`
  is a pattern (`define_metric("ap/*", suffix="%", scale=100)`), or from another language in `metrics.json`, with the same fields
  (below). Older projects have a metrics file, with `available_metrics`. Without
  `smaller_is_better`, changes show in neutral colors and gate regression rules fail.
- `tolerance="2%"` (of the reference's value), `"0.1 dB"` (as shown, `"2 pts"` for a metric in %) or `0.05` (a value like those
  returned, never a percentage): smaller changes are neither better nor worse. Give one to noisy metrics (run times). It never makes `qa gate` pass, its limits decide:
  https://samsung.github.io/qaboard/docs/computing-quantitative-metrics#tolerance
- `key=True` marks the few metrics that matter (a quality metric, a run time): shown first everywhere, and only they
  decide whether a run regressed. The project's owners can choose others in **Admin → Quality**:
  https://samsung.github.io/qaboard/docs/computing-quantitative-metrics#choosing-the-metrics-shown-by-default
- dB, temperatures, energies: `change="absolute"` shows changes in the metric's unit (-4.7 dB), not in percent. Gate limits are
  written like tolerances: `max_regression: 1 dB` or `5%`. `0.05` isn't 5%.
- Definitions only apply to the metrics the run returns: `define_metric` records how to show a metric *if* it's
  returned, and declaring more is harmless. At the end of the run (after `postprocess()`), `qa` merges them
  (`metrics_definitions.json` < `metrics.json` < `define_metric` < `Metric`) and writes them to `output_dir/metrics_definitions.json`,
  next to `metrics.json`: `qa postprocess` and `qa sync` read them from there.
- The run worked and isn't good enough: it misses its targets, it didn't fail. For a threshold, `Metric(psnr,
  smaller_is_better=False, target=30, target_passfail=True)`; for anything else, return the reason, `"missed": "no face
  found"` (or a list). `qa run` still exits with 0; `gate.max_missed_runs` makes `qa gate` fail: https://samsung.github.io/qaboard/docs/computing-quantitative-metrics#missed-targets
- `qa` adds `compute_time`. Don't name metrics `is_failed`, `missed`, `params`, `badges`, `compute_time`.
- `postprocess(runtime_metrics, context)` runs after `run()`, and alone with `qa postprocess` /
  `qa batch --action-on-existing postprocess`: put slow or often-changed metric code there, reading the files `run()`
  wrote. Return `{**runtime_metrics, **new_metrics}`.

## Files and visualizations
- Write everything under `context.output_dir`. Keep names stable across commits: the web app pairs a run's files with
  the reference's by name.
- Plotly: write `{"data": [traces], "layout": {...}}` to `*.plotly.json`. HTML reports: static HTML (scripts are
  stripped). Flame graphs: what the profiler writes (`*.folded`, `*.speedscope.json`,
  pprof's `*.pb.gz` and `*.pprof`, `*.cpuprofile`), or `qaboard.flamegraphs.save_flame_graph()` for `perf script`. Point clouds: `.pcd`, `.ply` or `.las`
  (`path_groundtruth: truth.pcd` for a ground truth, `color_by: groundtruth` to color by distance to it). Fields (a simulation's temperature, elevations, any 2D array):
  `np.save(output_dir / "temperature.npy", array)`, or NetCDF for units and coordinates: https://samsung.github.io/qaboard/docs/viewers#fields. Volumes (3D scans, stacks): NIfTI `.nii` or `.nii.gz`, from an array with `write_volume(output_dir / "volume.nii.gz", stack, spacing=(dz, dy, dx))` (`from qaboard.volumes import write_volume`; `run.log_volume(name, stack, spacing=)` with `start_run()`: shown without a qaboard.yaml, with the `*label*`, `*seg*` and `*truth*` files next to it), shown slice by slice
  (`path_labels: labels.nii.gz` for the run's label map, `path_groundtruth` for the true one, same grid; `label_names: {1: Lesion, 2: Liver}` names the labels:
  https://samsung.github.io/qaboard/docs/viewers#volumes). Trajectories:
  TUM's format in a `*.tum` file (`t x y z qx qy qz qw`, spaces), shown without a qaboard.yaml with a `truth.tum` next to it; other names, KITTI poses and
  tab-separated values with a header need a `type: 6dof/txt` visualization (`path_groundtruth` for the truth). Nothing is aligned:
  https://samsung.github.io/qaboard/docs/viewers#trajectories. Sounds: `.wav`, `.flac`, `.mp3`... (`view: spectrogram`, `mode: difference` for
  what shows first, moments to loop as `roi: [{label, start, end}]` in seconds in the input's metadata:
  https://samsung.github.io/qaboard/docs/viewers#audio). Robotics recordings: `.mcap` (ROS 2 or Foxglove messages, e.g. written with
  the `foxglove-sdk` package) or Rerun's `.rrd`, shown in the Rerun viewer next to the reference's
  (`target_frame`, `time: end`, `camera: above`: https://samsung.github.io/qaboard/docs/viewers#recordings).
- What went wrong in a robot's recording (`.mcap`, `.bag`, `.db3`; `pip install "qaboard[recordings]"`): `qa upload drive.mcap` gives the
  metrics `events/errors` and `events/warnings` of its log and diagnostics, and lists them in `drive.events.jsonl`. `qa run` does it for
  the recordings under `output_dir` with `outputs: {recordings: true}`; `recordings: {events: [collision], topics: {error: {topic:
  /control/debug.cross_track_error, metrics: [max, p95, {time_over: 0.5}]}}}` adds always-present counts, plots and metrics. No log in the
  recording: no count. For more, `qaboard.read_recording(path, topics={...}).values(name)`:
  https://samsung.github.io/qaboard/docs/robot-recordings.
- Events that your code or simulator writes, like collisions and errors: `events.jsonl` or `*.events.jsonl`, a line each with `time`
  (seconds since the start) and `name`, and optionally `severity` (`error`, `warning`, `info`), `text`, `duration` and `count`. They give the
  same metrics, without the extra install. Keep names stable, and write the file even when nothing happened:
  https://samsung.github.io/qaboard/docs/viewers#events.
- Formats and viewer options: https://samsung.github.io/qaboard/docs/viewers

## Another language or process
```python
def run(context):
    cmd = [str(ROOT / "build" / "my_algo"), str(context.input_path), "--out", str(context.output_dir),
           *context.forwarded_args]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=context.output_dir)
    for line in proc.stdout:          # stream: it lands in log.txt and the terminal
        print(line, end="", flush=True)
    if proc.wait() != 0:
        return {"is_failed": True, "returncode": proc.returncode}
    return {"is_failed": False}        # qa merges output_dir/metrics.json written by the program
```
The program writes values, or values with the fields of `Metric` (`qa` from June 2027; before, the fields go in a
`metrics_definitions.json` next to it):
```json
{"psnr": {"value": 31.2, "label": "PSNR", "suffix": " dB", "smaller_is_better": false, "key": true}, "frames": 240}
```

## Metadata and inputs
```python
def metadata(context):
    """Optional: called per input, before it runs (no output_dir yet). Returned keys show on the run and filter runs."""
    info = json.loads((context.input_path / "info.json").read_text())
    return {"scene": info["scene"], "lux": info["lux"], "tags": info.get("tags", [])}
```
`qa inputs add <batch or paths>` adds inputs to the web app's Inputs page before any run, with this metadata.

## Checking an integration
```bash
qa run --input <input>                       # one run, metrics printed, files in output/
qa --config int8 --tuning '{"score_threshold": 0.3}' run --input <input>
qa --dryrun batch ci                         # the commands a batch would run
qa --offline batch ci                        # local only, results in output/
qa --label try-1 batch ci                    # in the web app, under your name
qa get config                                # the merged qaboard.yaml
qa get --input <input> output_dir
qa -v batch ci                               # also what qa resolved and sends, and tracebacks
```
When `qa` doesn't do what you expect: `qa -v ...` logs what it resolved (qaboard.yaml, project, commit, server,
storage), `qa -vv ...` also each request to the server. https://samsung.github.io/qaboard/docs/using-the-qa-cli#debug-what-qa-does
`qa` reports problems on stderr as `error:` / `warning:` lines, each with a `hint:` saying what to do; stdout
is what scripts read (paths, JSON, metrics). `NO_COLOR=1` removes colors.
